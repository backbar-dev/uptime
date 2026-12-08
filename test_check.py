#!/usr/bin/env python3
"""Tests for check.py (no network, except for one connection to a closed local port)."""

import copy
import datetime as dt
import http.client
import json
import os
import tempfile
import unittest
from unittest import mock

import check

CONFIG = {"interval_seconds": 900, "targets": [
    {"name": "a", "url": "https://a.example/", "marker": "Alpha"},
    {"name": "b", "url": "https://b.example/", "marker": "Beta"}]}
NOW = dt.datetime(2026, 12, 8, 10, 7, tzinfo=dt.timezone.utc)
OK = (200, 120, True, None)
SCHEMA = "backbar.uptime-history/2"


def history(a_checks=None, b_checks=None, **extra):
    h = {"schema": SCHEMA, "vantage": check.VANTAGE, "interval_seconds": 900, "gaps": [], "targets": {
        "a": {"url": "https://a.example/", "marker": "Alpha", "checks": a_checks or []},
        "b": {"url": "https://b.example/", "marker": "Beta", "checks": b_checks or []}}}
    h.update(extra)
    return h


def with_check(c):
    return history([["2026-12-08T09:00:00Z", 200, 10, True, None], c])


class FakeResponse:
    def __init__(self, status, body=b"", error=None):
        self.status, self.body, self.error = status, body, error

    def read(self, n):
        if self.error:
            raise self.error
        return self.body[:n]


class FakeConnection:
    response = None

    def __init__(self, *a, **k):
        pass

    def request(self, *a, **k):
        pass

    def getresponse(self):
        return self.response

    def close(self):
        pass


def run_check(response):
    FakeConnection.response = response
    with mock.patch.object(http.client, "HTTPSConnection", FakeConnection):
        return check.check("https://a.example/", "Alpha")


class Fetching(unittest.TestCase):
    def test_marker_found(self):
        s, l, found, err = run_check(FakeResponse(200, b"<html><title>Alpha</title>"))
        self.assertEqual((s, found, err), (200, True, None))
        self.assertGreaterEqual(l, 0)

    def test_a_200_without_the_marker_is_its_own_failure(self):
        s, l, found, err = run_check(FakeResponse(200, b"<html>An error page</html>"))
        self.assertEqual((s, found, err), (200, False, None))
        self.assertEqual(check.outcome(["t", s, l, found, err]), "marker_missing")

    def test_marker_beyond_the_first_part_is_not_found(self):
        body = b"x" * check.READ_BYTES + b"Alpha"
        self.assertFalse(run_check(FakeResponse(200, body))[2])

    def test_body_read_failure_keeps_status_and_latency(self):
        s, l, found, err = run_check(FakeResponse(200, error=TimeoutError("slow")))
        self.assertEqual(s, 200)
        self.assertIsNotNone(l)
        self.assertEqual(err, "TimeoutError")
        self.assertEqual(check.outcome(["t", s, l, found, err]), "read_error")

    def test_incomplete_read_keeps_what_arrived(self):
        s, l, found, err = run_check(FakeResponse(200, error=http.client.IncompleteRead(b"Alpha", 100)))
        self.assertEqual((s, found, err), (200, True, "IncompleteRead"))
        self.assertEqual(check.outcome(["t", s, l, found, err]), "read_error")

    def test_outcomes(self):
        o = check.outcome
        self.assertEqual(o(["t", 200, 5, True, None]), "answered")
        self.assertEqual(o(["t", 500, 5, True, None]), "bad_status")
        self.assertEqual(o(["t", 301, 5, False, None]), "bad_status")
        self.assertEqual(o(["t", None, None, None, None]), "unreachable")

    def test_unreachable_is_recorded_as_null(self):
        self.assertEqual(check.check("https://127.0.0.1:9/", "x", timeout=2), (None, None, None, None))


class Times(unittest.TestCase):
    def test_parsing(self):
        self.assertIsNotNone(check.parse_time("2026-12-08T10:07:00Z"))
        for bad in ("2026-13-08T10:07:00Z", "2026-12-08T10:07:00+00:00", "2026-12-08T10:07:00.5Z",
                    "2026-12-08 10:07:00Z", "2026-02-30T10:07:00Z", "yesterday", None, 5, "2026-12-08T25:00:00Z"):
            self.assertIsNone(check.parse_time(bad), bad)

    def test_sound_history_passes(self):
        h = history([["2026-12-08T09:00:00Z", 200, 10, True, None], ["2026-12-08T09:15:00Z", None, None, None, None]])
        self.assertEqual(check.validate(h, CONFIG, NOW), [])

    def test_a_future_time_is_refused(self):
        self.assertTrue(check.validate(history([["2026-12-08T10:13:00Z", 200, 1, True, None]]), CONFIG, NOW))
        self.assertEqual(check.validate(history([["2026-12-08T10:12:00Z", 200, 1, True, None]]), CONFIG, NOW), [])

    def test_unparseable_time_is_refused(self):
        self.assertTrue(check.validate(history([["2026-99-08T10:00:00Z", 200, 1, True, None]]), CONFIG, NOW))

    def test_order_must_strictly_increase(self):
        dup = [["2026-12-08T09:00:00Z", 200, 1, True, None]] * 2
        back = [["2026-12-08T09:15:00Z", 200, 1, True, None], ["2026-12-08T09:00:00Z", 200, 1, True, None]]
        self.assertTrue(check.validate(history(dup), CONFIG, NOW))
        self.assertTrue(check.validate(history(back), CONFIG, NOW))

    def test_an_order_that_only_sorts_as_text_is_still_checked_as_time(self):
        # Equal as text length and suffix; the second is a later time but the first is invalid.
        self.assertTrue(check.validate(history([["2026-12-08T09:00:60Z", 200, 1, True, None]]), CONFIG, NOW))


class Ranges(unittest.TestCase):
    def bad(self, c):
        self.assertTrue(check.validate(with_check(["2026-12-08T09:15:00Z", *c]), CONFIG, NOW), c)

    def good(self, c):
        self.assertEqual(check.validate(with_check(["2026-12-08T09:15:00Z", *c]), CONFIG, NOW), [], c)

    def test_negative_latency(self):
        self.bad([200, -1, True, None])

    def test_latency_above_the_timeout(self):
        self.bad([200, check.TIMEOUT * 1000 + 1, True, None])
        self.good([200, check.TIMEOUT * 1000, True, None])
        self.good([200, 0, True, None])

    def test_status_range(self):
        for s in (0, 99, 600, 700, -5, 200.0, True, "200"):
            self.bad([s, 5, True, None])
        for s in (100, 200, 404, 599, None):
            self.good([s, 5, True, None])

    def test_other_fields(self):
        self.bad([200, 5, "yes", None])
        self.bad([200, 5, True, ""])
        self.bad([200, 5, True, 7])
        self.bad([200, 1.5, True, None])

    def test_interval_seconds(self):
        for v in (0, 59, 86401, "900", 900.0, True, None):
            self.assertTrue(check.valid_config({**CONFIG, "interval_seconds": v}), v)
        self.assertEqual(check.valid_config(CONFIG), [])
        h = history()
        h["interval_seconds"] = 300
        self.assertTrue(check.validate(h, CONFIG, NOW))

    def test_configured_targets_need_a_marker(self):
        c = copy.deepcopy(CONFIG)
        del c["targets"][0]["marker"]
        self.assertTrue(check.valid_config(c))
        with open(os.path.join(check.HERE, "targets.json"), encoding="utf-8") as f:
            self.assertEqual(check.valid_config(json.load(f)), [])

    def test_vantage_is_stated(self):
        self.assertEqual(check.VANTAGE, "GitHub Actions hosted runner, one provider")
        h = history()
        del h["vantage"]
        self.assertTrue(check.validate(h, CONFIG, NOW))


class Updating(unittest.TestCase):
    R = {"a": OK, "b": (200, 6, True, None)}

    def test_new_history(self):
        h, notes = check.update(check.fresh(CONFIG), CONFIG, NOW, {"a": OK, "b": (None, None, None, None)})
        self.assertEqual(h["schema"], SCHEMA)
        self.assertEqual(h["vantage"], "GitHub Actions hosted runner, one provider")
        self.assertEqual(h["targets"]["a"]["checks"], [["2026-12-08T10:07:00Z", 200, 120, True, None]])
        self.assertEqual(h["targets"]["a"]["marker"], "Alpha")
        self.assertEqual(h["targets"]["b"]["checks"], [["2026-12-08T10:07:00Z", None, None, None, None]])
        self.assertEqual(notes, [])
        self.assertEqual(check.validate(h, CONFIG, NOW), [])

    def test_rolling_window_and_removed_targets_leave_a_gap(self):
        old = history([["2026-11-01T00:00:00Z", 200, 1, True, None], ["2026-12-01T00:00:00Z", 502, 9, False, None]])
        old["targets"]["gone"] = {"url": "https://gone.example/", "marker": "x",
                                  "checks": [["2026-12-01T00:00:00Z", 200, 1, True, None]]}
        h, _ = check.update(old, CONFIG, NOW, self.R)
        self.assertEqual([c[0] for c in h["targets"]["a"]["checks"]], ["2026-12-01T00:00:00Z", "2026-12-08T10:07:00Z"])
        self.assertNotIn("gone", h["targets"])
        self.assertIn("gone", h["gaps"][-1]["reason"])

    def test_a_changed_url_or_marker_starts_afresh_with_a_gap(self):
        old = history([["2026-12-01T00:00:00Z", 200, 1, True, None]])
        old["targets"]["a"]["marker"] = "Old"
        h, _ = check.update(old, CONFIG, NOW, self.R)
        self.assertEqual(len(h["targets"]["a"]["checks"]), 1)
        self.assertIn("a:", h["gaps"][-1]["reason"])

    def test_a_clock_not_after_the_last_check_is_not_recorded_and_is_noted(self):
        old = history([["2026-12-08T10:07:00Z", 200, 1, True, None]])
        h, notes = check.update(old, CONFIG, NOW, self.R)
        self.assertEqual(len(h["targets"]["a"]["checks"]), 1)
        self.assertEqual(len(notes), 1)
        self.assertEqual(check.validate(h, CONFIG, NOW), [])

    def test_thirty_days_fit_well_under_a_mebibyte(self):
        h = check.fresh(CONFIG)
        cfg = CONFIG | {"targets": CONFIG["targets"] + [{"name": "c", "url": "https://c.example/", "marker": "C"}]}
        for i in range(30 * 96):
            h, _ = check.update(h, cfg, NOW - dt.timedelta(minutes=15 * (30 * 96 - i)),
                                {"a": (200, 123, True, None), "b": (200, 1234, True, None), "c": (None, None, None, None)})
        self.assertLess(len(json.dumps(h, separators=(",", ":"))), 512 * 1024)


class Damage(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        with open(os.path.join(self.d, "targets.json"), "w", encoding="utf-8") as f:
            json.dump(CONFIG, f)
        self.p = os.path.join(self.d, "history.json")

    def fake(self, url, marker):
        return OK

    def write(self, text):
        with open(self.p, "w", encoding="utf-8") as f:
            f.write(text)

    def run_main(self, *argv):
        return check.main(list(argv), now=NOW, run_check=self.fake, directory=self.d)

    def damaged(self):
        return [n for n in os.listdir(self.d) if n.startswith("history.damaged-")]

    def test_a_damaged_file_is_kept_gapped_and_fails_the_run(self):
        bad_texts = ["not json", "[]", '{"schema": "x"}', "[" * 10000 + "]" * 10000,
                     json.dumps(history([["2026-12-08T11:00:00Z", 200, 1, True, None]])),
                     json.dumps(history([["2026-12-08T09:00:00Z", 700, 1, True, None]])),
                     json.dumps(history([["2026-12-08T09:00:00Z", 0, 1, True, None]])),
                     json.dumps(history([["2026-12-08T09:00:00Z", 200, -3, True, None]]))]
        for text in bad_texts:
            for n in self.damaged():
                os.remove(os.path.join(self.d, n))
            self.write(text)
            self.assertEqual(self.run_main(), 1, text[:40])
            names = self.damaged()
            self.assertEqual(names, ["history.damaged-20261208T100700Z.json"])
            with open(os.path.join(self.d, names[0]), encoding="utf-8") as f:
                self.assertEqual(f.read(), text)
            with open(self.p, encoding="utf-8") as f:
                h = json.load(f)
            self.assertEqual(len(h["gaps"]), 1)
            self.assertIn("history.json", h["gaps"][0]["reason"])
            self.assertEqual(len(h["targets"]["a"]["checks"]), 1)
            self.assertEqual(check.validate(h, CONFIG, NOW), [])

    def test_a_missing_file_is_a_gap_and_fails_unless_it_is_the_first_run(self):
        self.assertEqual(self.run_main(), 1)
        with open(self.p, encoding="utf-8") as f:
            self.assertIn("missing", json.load(f)["gaps"][0]["reason"])
        self.assertEqual(self.damaged(), [])
        os.remove(self.p)
        self.assertEqual(self.run_main("--new"), 0)
        with open(self.p, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["gaps"], [])

    def test_a_sound_file_carries_on_and_succeeds(self):
        self.write(json.dumps(history([["2026-12-08T09:00:00Z", 200, 1, True, None]])))
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.damaged(), [])
        with open(self.p, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["targets"]["a"]["checks"]), 2)

    def test_an_invalid_targets_file_fails_without_touching_history(self):
        with open(os.path.join(self.d, "targets.json"), "w", encoding="utf-8") as f:
            json.dump({"interval_seconds": 900, "targets": [{"name": "a", "url": "https://a.example/"}]}, f)
        self.assertEqual(self.run_main("--new"), 2)
        self.assertFalse(os.path.exists(self.p))


class Workflows(unittest.TestCase):
    def test_the_scheduled_workflow_runs_the_tests_first(self):
        with open(os.path.join(check.HERE, ".github", "workflows", "check.yml"), encoding="utf-8") as f:
            text = f.read()
        self.assertLess(text.index("unittest"), text.index("python3 check.py"))
        self.assertIn("contents: write", text)


if __name__ == "__main__":
    unittest.main()
