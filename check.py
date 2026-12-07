#!/usr/bin/env python3
"""Check each public page once and add the results to history.json.

Run by .github/workflows/check.yml every 15 minutes. Standard library only.
For each target in targets.json it sends one GET, without following
redirects, and records the time, the HTTP status and the time to the
response's headers in milliseconds. A page that cannot be reached is
recorded with a null status and latency. Nothing about visitors is ever
read or kept. Checks older than 30 days are dropped.

history.json (backbar.uptime-history/1):

    {"schema": "backbar.uptime-history/1",
     "interval_seconds": 900,
     "targets": {"club-site": {"url": "https://...",
                               "checks": [["2026-12-08T10:07:00Z", 200, 183], ...]}}}

A check is answered when its status is 200.
"""

import datetime as dt
import http.client
import json
import os
import ssl
import sys
import time
import urllib.parse

SCHEMA = "backbar.uptime-history/1"
WINDOW = dt.timedelta(days=30)
TIMEOUT = 20
HERE = os.path.dirname(os.path.abspath(__file__))


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check(url, timeout=TIMEOUT):
    """(status, latency in ms) for one GET with no redirect followed, or
    (None, None) when the page could not be reached."""
    u = urllib.parse.urlsplit(url)
    conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout,
                                       context=ssl.create_default_context())
    try:
        start = time.monotonic()
        conn.request("GET", (u.path or "/") + ("?" + u.query if u.query else ""),
                     headers={"User-Agent": "backbar-uptime-check", "Accept-Encoding": "identity"})
        resp = conn.getresponse()
        latency = round((time.monotonic() - start) * 1000)
        resp.read(65536)
        return resp.status, latency
    except Exception:  # noqa: BLE001 - any failure to answer is recorded as not answered
        return None, None
    finally:
        conn.close()


def load(path, config):
    """The history, or a fresh one when the file is missing or of the wrong
    shape, so a damaged file never stops the schedule."""
    fresh = {"schema": SCHEMA, "interval_seconds": config["interval_seconds"], "targets": {}}
    try:
        with open(path, encoding="utf-8") as f:
            h = json.load(f)
    except (OSError, ValueError, RecursionError):
        return fresh
    if (not isinstance(h, dict) or h.get("schema") != SCHEMA
            or h.get("interval_seconds") != config["interval_seconds"]
            or not isinstance(h.get("targets"), dict)):
        return fresh
    h["targets"] = {k: v for k, v in h["targets"].items()
                    if isinstance(v, dict) and isinstance(v.get("checks"), list)}
    return h


def well_formed(c, cutoff):
    """A check kept: [time, status, latency], the time a UTC string in the
    window, the status and latency each a whole number or null."""
    def num(v):
        return v is None or (isinstance(v, int) and not isinstance(v, bool))
    return (isinstance(c, list) and len(c) == 3 and isinstance(c[0], str) and len(c[0]) == 20
            and c[0].endswith("Z") and c[0] >= cutoff and num(c[1]) and num(c[2]))


def update(history, config, now, results):
    """Add one result per target, keep only configured targets, and drop
    checks older than 30 days."""
    targets = {}
    for t in config["targets"]:
        old = history.get("targets", {}).get(t["name"], {})
        checks = old.get("checks", []) if old.get("url") == t["url"] else []
        status, latency = results[t["name"]]
        checks.append([iso(now), status, latency])
        # The times are fixed-width UTC strings, so they compare as text.
        cutoff = iso(now - WINDOW)
        targets[t["name"]] = {"url": t["url"], "checks": [c for c in checks if well_formed(c, cutoff)]}
    return {"schema": SCHEMA, "interval_seconds": config["interval_seconds"], "targets": targets}


def save(path, history):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(history, f, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, path)


def main():
    with open(os.path.join(HERE, "targets.json"), encoding="utf-8") as f:
        config = json.load(f)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    results = {t["name"]: check(t["url"]) for t in config["targets"]}
    path = os.path.join(HERE, "history.json")
    save(path, update(load(path, config), config, now, results))
    for name, (status, latency) in results.items():
        print(f"{name}: {status} {latency} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
