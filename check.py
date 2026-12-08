#!/usr/bin/env python3
"""Check each public page once and add the results to history.json.

Run by .github/workflows/check.yml every 15 minutes. Standard library only.
For each target in targets.json it sends one GET, without following
redirects, reads up to the first 64 KiB of the body and records:

    the time, the HTTP status, the time to the response's headers in
    milliseconds, whether the target's marker text was found in that part of
    the body, and the name of any error raised while reading the body.

A page that cannot be reached is recorded with a null status and latency.
Nothing about visitors is ever read or kept. Checks older than 30 days are
dropped.

history.json (backbar.uptime-history/2):

    {"schema": "backbar.uptime-history/2",
     "vantage": "GitHub Actions hosted runner, one provider",
     "interval_seconds": 900,
     "gaps": [{"at": "2026-12-08T10:07:00Z", "reason": "..."}],
     "targets": {"club-site": {"url": "https://...",
                               "marker": "South Bay Sailing Club",
                               "checks": [["2026-12-08T10:07:00Z", 200, 183, true, null], ...]}}}

A check is [time, status, latency_ms, marker_found, read_error]. A page has
answered only when the status is 200, the marker was found and the body was
read without error. Any other result is a failure of one of these kinds:
unreachable, bad_status, marker_missing or read_error (see outcome()).

The history is never discarded silently. A history that fails validation is
kept as history.damaged-<UTC timestamp>.json, a new history is started with a
gap entry that names the reason, and the run exits 1.
"""

import datetime as dt
import http.client
import json
import os
import re
import shutil
import ssl
import sys
import time
import urllib.parse

SCHEMA = "backbar.uptime-history/2"
VANTAGE = "GitHub Actions hosted runner, one provider"
WINDOW = dt.timedelta(days=30)
FUTURE_SLACK = dt.timedelta(minutes=5)
TIMEOUT = 20
READ_BYTES = 65536
MIN_INTERVAL = 60
MAX_INTERVAL = 86400
MAX_REASON = 300
HERE = os.path.dirname(os.path.abspath(__file__))
TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,39}")


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s):
    """A UTC RFC 3339 time with a Z suffix and whole seconds, as a datetime,
    or None when it is not one or names a time that does not exist."""
    if not isinstance(s, str) or not TIME_RE.fullmatch(s):
        return None
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def check(url, marker, timeout=TIMEOUT):
    """One GET with no redirect followed. Returns (status, latency in ms,
    marker_found, read_error). The status and latency are kept whatever
    happens afterwards. When the page cannot be reached all four are None
    (read_error holds the error's name when a connection error occurred).
    marker_found is None when no body was read at all."""
    u = urllib.parse.urlsplit(url)
    conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout,
                                       context=ssl.create_default_context())
    status = latency = None
    try:
        start = time.monotonic()
        conn.request("GET", (u.path or "/") + ("?" + u.query if u.query else ""),
                     headers={"User-Agent": "backbar-uptime-check", "Accept-Encoding": "identity"})
        resp = conn.getresponse()
        latency = round((time.monotonic() - start) * 1000)
        status = resp.status
    except Exception:  # noqa: BLE001 - any failure to answer is recorded as not answered
        return None, None, None, None
    try:
        try:
            body = resp.read(READ_BYTES)
            error = None
        except Exception as e:  # noqa: BLE001 - kept as its own outcome
            body = getattr(e, "partial", b"") or b""
            error = type(e).__name__
        found = marker in body.decode("utf-8", errors="replace")
        return status, latency, found, error
    finally:
        conn.close()


def outcome(c):
    """The kind of one check: answered, unreachable, bad_status,
    read_error or marker_missing. c is [time, status, latency, marker_found,
    read_error]."""
    status, found, error = c[1], c[3], c[4]
    if status is None:
        return "unreachable"
    if status != 200:
        return "bad_status"
    if error is not None:
        return "read_error"
    return "answered" if found is True else "marker_missing"


# ----------------------------------------------------------------- validation

def valid_config(config):
    """Problems with targets.json, as a list of sentences (empty when fine)."""
    problems = []
    iv = config.get("interval_seconds")
    if not is_int(iv) or not MIN_INTERVAL <= iv <= MAX_INTERVAL:
        problems.append(f"interval_seconds must be a whole number from {MIN_INTERVAL} to {MAX_INTERVAL}")
    targets = config.get("targets")
    if not isinstance(targets, list) or not targets:
        return problems + ["targets must be a non-empty list"]
    names = set()
    for t in targets:
        if (not isinstance(t, dict) or not isinstance(t.get("name"), str) or not NAME_RE.fullmatch(t["name"])
                or not isinstance(t.get("url"), str) or not t["url"].startswith("https://")
                or not isinstance(t.get("marker"), str) or not 1 <= len(t["marker"]) <= 200):
            problems.append(f"target {str(t)[:60]} needs a name, an https url and a marker of 1 to 200 characters")
        elif t["name"] in names:
            problems.append(f"target {t['name']} is listed twice")
        else:
            names.add(t["name"])
    return problems


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate(h, config, now):
    """Problems with a loaded history, as a list of sentences (empty when it
    is sound). Times must be strict UTC, no more than 5 minutes after now and
    strictly increasing for each target; status, latency and the other fields
    must be in range."""
    if not isinstance(h, dict):
        return ["the file is not a JSON object"]
    problems = []
    if h.get("schema") != SCHEMA:
        problems.append(f"schema is {str(h.get('schema'))[:40]!r}, expected {SCHEMA!r}")
    if h.get("interval_seconds") != config["interval_seconds"] or not is_int(h.get("interval_seconds")):
        problems.append("interval_seconds does not match targets.json")
    if h.get("vantage") != VANTAGE:
        problems.append("vantage is missing or wrong")
    limit = now + FUTURE_SLACK
    gaps = h.get("gaps")
    if not isinstance(gaps, list):
        problems.append("gaps is not a list")
    else:
        for g in gaps:
            if (not isinstance(g, dict) or parse_time(g.get("at")) is None or parse_time(g["at"]) > limit
                    or not isinstance(g.get("reason"), str) or not 1 <= len(g["reason"]) <= MAX_REASON):
                problems.append(f"a gap entry is malformed: {str(g)[:60]}")
                break
    targets = h.get("targets")
    if not isinstance(targets, dict):
        return problems + ["targets is not an object"]
    max_ms = TIMEOUT * 1000
    for name, t in targets.items():
        if not isinstance(t, dict) or not isinstance(t.get("url"), str) or not isinstance(t.get("marker"), str) \
                or not isinstance(t.get("checks"), list):
            problems.append(f"target {name[:40]} lacks a url, a marker or a list of checks")
            continue
        last = None
        for i, c in enumerate(t["checks"]):
            where = f"{name[:40]} check {i}"
            if not isinstance(c, list) or len(c) != 5:
                problems.append(f"{where} is not a list of five values")
                break
            when = parse_time(c[0])
            if when is None:
                problems.append(f"{where} has a time that is not a UTC RFC 3339 time")
                break
            if when > limit:
                problems.append(f"{where} is more than 5 minutes in the future")
                break
            if last is not None and when <= last:
                problems.append(f"{where} is not later than the check before it")
                break
            last = when
            status, latency, found, error = c[1:]
            if status is not None and (not is_int(status) or not 100 <= status <= 599):
                problems.append(f"{where} has a status outside 100 to 599")
                break
            if latency is not None and (not is_int(latency) or not 0 <= latency <= max_ms):
                problems.append(f"{where} has a latency outside 0 to {max_ms} ms")
                break
            if found is not None and not isinstance(found, bool):
                problems.append(f"{where} has a marker_found that is not true, false or null")
                break
            if error is not None and (not isinstance(error, str) or not 1 <= len(error) <= 64):
                problems.append(f"{where} has a read_error that is not a short name")
                break
    return problems


# --------------------------------------------------------------- the history

def fresh(config):
    return {"schema": SCHEMA, "vantage": VANTAGE, "interval_seconds": config["interval_seconds"],
            "gaps": [], "targets": {}}


def reason_text(problems):
    return ("history.json failed validation: " + "; ".join(problems))[:MAX_REASON]


def load(path, config, now, allow_missing=False):
    """(history, problem). A sound history comes back with problem None. A
    missing, unreadable or invalid file comes back as a fresh history whose
    first gap entry names why, with the reason as problem. A missing file is
    not a problem only when allow_missing is true (the very first run)."""
    try:
        with open(path, encoding="utf-8") as f:
            h = json.load(f)
    except FileNotFoundError:
        if allow_missing:
            return fresh(config), None
        problems = ["history.json was missing"]
    except (OSError, ValueError, RecursionError) as e:
        problems = [f"history.json could not be read ({type(e).__name__})"]
    else:
        problems = validate(h, config, now)
        if not problems:
            return h, None
    reason = problems[0] if problems == ["history.json was missing"] or problems[0].startswith("history.json") \
        else reason_text(problems)
    new = fresh(config)
    new["gaps"].append({"at": iso(now), "reason": reason[:MAX_REASON]})
    return new, reason


def keep_damaged(path, now):
    """Copy a damaged history to history.damaged-<UTC timestamp>.json beside
    it, and return the new name, or None when there was no file."""
    if not os.path.exists(path):
        return None
    dest = os.path.join(os.path.dirname(path) or ".",
                        "history.damaged-" + now.strftime("%Y%m%dT%H%M%SZ") + ".json")
    shutil.copyfile(path, dest)
    return dest


def update(history, config, now, results):
    """Add one result per target, keep only configured targets and drop
    checks older than 30 days. Returns (history, notes): notes are gap
    reasons added during this update, which make the run exit non-zero when
    they mean data was not recorded as usual."""
    cutoff = now - WINDOW
    notes = []
    gaps = [g for g in history.get("gaps", []) if parse_time(g["at"]) >= cutoff]
    targets = {}
    for t in config["targets"]:
        old = history.get("targets", {}).get(t["name"])
        checks = []
        if old is not None:
            if old.get("url") == t["url"] and old.get("marker") == t["marker"]:
                checks = old["checks"]
            else:
                gaps.append({"at": iso(now), "reason": f"{t['name']}: the url or marker changed, so its checks start afresh"})
        status, latency, found, error = results[t["name"]]
        if checks and parse_time(checks[-1][0]) >= now:
            notes.append(f"{t['name']}: the clock is not later than the last check, so this check was not recorded")
        else:
            checks.append([iso(now), status, latency, found, error])
        targets[t["name"]] = {"url": t["url"], "marker": t["marker"],
                              "checks": [c for c in checks if parse_time(c[0]) >= cutoff]}
    for name in history.get("targets", {}):
        if name not in targets:
            gaps.append({"at": iso(now), "reason": f"{name} is no longer a target, so its checks were dropped"})
    for n in notes:
        gaps.append({"at": iso(now), "reason": n})
    out = fresh(config)
    out["gaps"] = gaps
    out["targets"] = targets
    return out, notes


def save(path, history):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(history, f, separators=(",", ":"), ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def main(argv=None, now=None, run_check=check, directory=HERE):
    argv = sys.argv[1:] if argv is None else argv
    allow_missing = "--new" in argv
    with open(os.path.join(directory, "targets.json"), encoding="utf-8") as f:
        config = json.load(f)
    bad = valid_config(config)
    if bad:
        print("targets.json is not valid: " + "; ".join(bad))
        return 2
    now = now or dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    path = os.path.join(directory, "history.json")
    history, problem = load(path, config, now, allow_missing)
    code = 0
    if problem:
        kept = keep_damaged(path, now)
        print(f"{problem}. " + (f"The damaged file was kept as {os.path.basename(kept)}." if kept else "No file to keep."))
        code = 1
    results = {t["name"]: run_check(t["url"], t["marker"]) for t in config["targets"]}
    history, notes = update(history, config, now, results)
    if notes:
        code = 1
    save(path, history)
    for name, r in results.items():
        c = [None, *r]
        print(f"{name}: {outcome(c)} status={r[0]} latency={r[1]} ms marker_found={r[2]} read_error={r[3]}")
    for n in notes:
        print(n)
    return code


if __name__ == "__main__":
    sys.exit(main())
