#!/usr/bin/env python3
"""Tests for check.py's history handling (no network)."""

import datetime as dt
import json
import os
import tempfile
import unittest

import check

CONFIG = {"interval_seconds": 900, "targets": [{"name": "a", "url": "https://a.example/"},
                                               {"name": "b", "url": "https://b.example/"}]}
NOW = dt.datetime(2026, 12, 8, 10, 7, tzinfo=dt.timezone.utc)


class History(unittest.TestCase):
    def test_new_history(self):
        h = check.update(check.load("/nonexistent", CONFIG), CONFIG, NOW, {"a": (200, 120), "b": (None, None)})
        self.assertEqual(h["schema"], "backbar.uptime-history/1")
        self.assertEqual(h["targets"]["a"]["checks"], [["2026-12-08T10:07:00Z", 200, 120]])
        self.assertEqual(h["targets"]["b"]["checks"], [["2026-12-08T10:07:00Z", None, None]])

    def test_rolling_window_and_removed_targets(self):
        old = {"schema": "backbar.uptime-history/1", "interval_seconds": 900, "targets": {
            "a": {"url": "https://a.example/", "checks": [["2026-11-01T00:00:00Z", 200, 1],
                                                          ["2026-12-01T00:00:00Z", 502, 9]]},
            "gone": {"url": "https://gone.example/", "checks": [["2026-12-01T00:00:00Z", 200, 1]]}}}
        h = check.update(old, CONFIG, NOW, {"a": (200, 5), "b": (200, 6)})
        self.assertEqual([c[0] for c in h["targets"]["a"]["checks"]], ["2026-12-01T00:00:00Z", "2026-12-08T10:07:00Z"])
        self.assertNotIn("gone", h["targets"])

    def test_a_changed_url_starts_afresh(self):
        old = {"schema": "backbar.uptime-history/1", "interval_seconds": 900, "targets": {
            "a": {"url": "https://old.example/", "checks": [["2026-12-01T00:00:00Z", 200, 1]]}}}
        h = check.update(old, CONFIG, NOW, {"a": (200, 5), "b": (200, 6)})
        self.assertEqual(len(h["targets"]["a"]["checks"]), 1)

    def test_a_changed_interval_starts_afresh(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "history.json")
        with open(p, "w") as f:
            json.dump({"schema": "backbar.uptime-history/1", "interval_seconds": 300, "targets": {"a": {}}}, f)
        self.assertEqual(check.load(p, CONFIG)["targets"], {})

    def test_thirty_days_fit_well_under_a_mebibyte(self):
        h = {"schema": "backbar.uptime-history/1", "interval_seconds": 900, "targets": {}}
        for i in range(30 * 96):
            h = check.update(h, CONFIG | {"targets": CONFIG["targets"] + [{"name": "c", "url": "https://c.example/"}]},
                             NOW - dt.timedelta(minutes=15 * (30 * 96 - i)),
                             {"a": (200, 123), "b": (200, 1234), "c": (None, None)})
        size = len(json.dumps(h, separators=(",", ":")))
        self.assertLess(size, 512 * 1024, size)

    def test_a_malformed_file_starts_afresh(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "history.json")
        for bad in ("[]", '{"schema": "backbar.uptime-history/1", "interval_seconds": 900, "targets": []}',
                    '{"schema": "backbar.uptime-history/1", "interval_seconds": 900, "targets": {"a": "x"}}',
                    "not json", "[" * 10000 + "]" * 10000):
            with open(p, "w") as f:
                f.write(bad)
            h = check.update(check.load(p, CONFIG), CONFIG, NOW, {"a": (200, 5), "b": (200, 6)})
            self.assertEqual(len(h["targets"]["a"]["checks"]), 1, bad[:40])

    def test_malformed_checks_are_dropped(self):
        old = {"schema": "backbar.uptime-history/1", "interval_seconds": 900, "targets": {
            "a": {"url": "https://a.example/", "checks": [
                ["2026-12-07T00:00:00Z", "up", "fast"], ["2026-12-07T00:15:00Z", True, 1],
                ["2026-12-07T00:30:00Z", 200], "x", ["yesterday", 200, 1], ["2026-12-07T00:45:00Z", 200, 1.5],
                ["2026-12-07T01:00:00Z", 502, 90], ["2026-12-07T01:15:00Z", None, None]]}}}
        h = check.update(old, CONFIG, NOW, {"a": (200, 5), "b": (200, 6)})
        self.assertEqual(h["targets"]["a"]["checks"], [["2026-12-07T01:00:00Z", 502, 90],
                                                       ["2026-12-07T01:15:00Z", None, None],
                                                       ["2026-12-08T10:07:00Z", 200, 5]])

    def test_unreachable_is_recorded_as_null(self):
        self.assertEqual(check.check("https://127.0.0.1:9/", timeout=2), (None, None))


if __name__ == "__main__":
    unittest.main()
