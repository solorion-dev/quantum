import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "calendar_coverage_check.py"
NOW = "2026-01-15T12:00:00+00:00"
START = "2026-01-15T00:00:00-05:00"
END = "2026-01-16T00:00:00-05:00"


def scan(calendar, events=0, **kw):
    base = {"calendar": calendar, "fetched_at": "2026-01-15T11:30:00+00:00",
            "window_start": START, "window_end": END, "event_count": events}
    base.update(kw)
    return base


def snapshot(**kw):
    base = {"required_calendars": ["primary", "work", "family"],
            "window": {"start": START, "end": END},
            "scans": [scan("primary", 2), scan("work", 1), scan("family", 0)]}
    base.update(kw)
    return base


class CalendarCoverageCheck(unittest.TestCase):
    def run_cli(self, data=None, extra=(), raw=None, now=NOW, snapshot_arg=True):
        args = [sys.executable, str(SRC)]
        if snapshot_arg:
            tmp = tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False)
            tmp.write(raw if raw is not None else json.dumps(data))
            tmp.close()
            self.addCleanup(lambda: Path(tmp.name).unlink(missing_ok=True))
            args += ["--snapshot", tmp.name]
        if now is not None:
            args += ["--now", now]
        args += list(extra)
        return subprocess.run(args, capture_output=True, text=True)

    def run_json(self, data=None, **kw):
        extra = list(kw.pop("extra", ())) + ["--json"]
        proc = self.run_cli(data, extra=extra, **kw)
        return proc.returncode, json.loads(proc.stdout)

    # COVERED
    def test_covered(self):
        code, r = self.run_json(snapshot())
        self.assertEqual((code, r["verdict"]), (0, "COVERED"))
        self.assertEqual((r["required_count"], r["covered_count"],
                          r["total_events"]), (3, 3, 3))
        self.assertFalse(r["clear_claim_supported"])
        self.assertEqual(r["findings"], [])

    def test_zero_event_covered_supports_clear(self):
        data = snapshot(scans=[scan(c, 0) for c in
                               ("primary", "work", "family")])
        code, r = self.run_json(data)
        self.assertEqual(code, 0)
        self.assertTrue(r["clear_claim_supported"])

    def test_wider_scan_window_covers(self):
        data = snapshot()
        data["scans"][0]["window_start"] = "2026-01-14T00:00:00-05:00"
        data["scans"][0]["window_end"] = "2026-01-17T00:00:00-05:00"
        self.assertEqual(self.run_json(data)[0], 0)

    def test_exactly_max_age_is_fresh(self):
        data = snapshot()
        data["scans"][0]["fetched_at"] = "2026-01-15T11:00:00+00:00"
        self.assertEqual(self.run_json(data)[0], 0)

    def test_custom_max_age(self):
        data = snapshot()
        data["scans"][0]["fetched_at"] = "2026-01-15T09:00:00+00:00"
        self.assertEqual(self.run_json(data)[0], 1)
        self.assertEqual(
            self.run_json(data, extra=("--max-age-minutes", "180"))[0], 0)

    def test_z_suffix_and_offsets(self):
        data = snapshot()
        data["scans"][0]["fetched_at"] = "2026-01-15T11:30:00Z"
        data["scans"][1]["fetched_at"] = "2026-01-15T06:30:00-05:00"
        self.assertEqual(self.run_json(data)[0], 0)

    def test_extra_scan_reported_never_blocks(self):
        data = snapshot()
        data["scans"].append(scan("sports", 9, status="error",
                                  fetched_at="2026-01-10T00:00:00+00:00"))
        code, r = self.run_json(data)
        self.assertEqual(code, 0)
        self.assertEqual(r["extra_calendars"], ["sports"])
        self.assertEqual(r["extra_scan_count"], 1)
        self.assertEqual(r["total_events"], 3)

    def test_explicit_ok_status(self):
        data = snapshot()
        data["scans"][0]["status"] = "ok"
        self.assertEqual(self.run_json(data)[0], 0)

    # GAPS
    def assert_gap(self, data, calendar, reason):
        code, r = self.run_json(data)
        self.assertEqual((code, r["verdict"]), (1, "GAPS"))
        self.assertIn((calendar, reason),
                      [(f["calendar"], f["reason"]) for f in r["findings"]])
        self.assertFalse(r["clear_claim_supported"])
        return r

    def test_missing_required(self):
        data = snapshot(scans=[scan("primary", 0)])
        r = self.assert_gap(data, "work", "missing")
        self.assert_gap(data, "family", "missing")
        self.assertEqual(r["covered_count"], 1)

    def test_empty_scans_is_gaps_not_clear(self):
        r = self.assert_gap(snapshot(scans=[]), "primary", "missing")
        self.assertEqual(r["total_events"], 0)

    def test_stale_one_second_past_max_age(self):
        data = snapshot()
        data["scans"][0]["fetched_at"] = "2026-01-15T10:59:59+00:00"
        self.assert_gap(data, "primary", "stale")

    def test_future_fetch(self):
        data = snapshot()
        data["scans"][0]["fetched_at"] = "2026-01-15T12:00:01+00:00"
        self.assert_gap(data, "primary", "future")

    def test_window_starts_late(self):
        data = snapshot()
        data["scans"][1]["window_start"] = "2026-01-15T08:00:00-05:00"
        r = self.assert_gap(data, "work", "window_not_covered")
        self.assertIn("starts after", r["findings"][0]["detail"])

    def test_window_ends_early(self):
        data = snapshot()
        data["scans"][1]["window_end"] = "2026-01-15T18:00:00-05:00"
        r = self.assert_gap(data, "work", "window_not_covered")
        self.assertIn("ends before", r["findings"][0]["detail"])

    def test_window_truncated_both_ends_one_finding(self):
        data = snapshot()
        data["scans"][1]["window_start"] = "2026-01-15T08:00:00-05:00"
        data["scans"][1]["window_end"] = "2026-01-15T18:00:00-05:00"
        r = self.assert_gap(data, "work", "window_not_covered")
        self.assertEqual(len(r["findings"]), 1)

    def test_error_status(self):
        data = snapshot()
        data["scans"][2]["status"] = "error"
        r = self.assert_gap(data, "family", "error_status")
        self.assertEqual(r["total_events"], 3)

    def test_duplicate_required(self):
        data = snapshot()
        data["scans"].append(scan("primary", 2))
        self.assert_gap(data, "primary", "duplicate")

    def test_multiple_problems_one_scan(self):
        data = snapshot()
        data["scans"][0].update(status="error",
                                fetched_at="2026-01-15T08:00:00+00:00")
        code, r = self.run_json(data)
        self.assertEqual(code, 1)
        self.assertEqual({f["reason"] for f in r["findings"]},
                         {"error_status", "stale"})

    # INCOMPLETE
    def assert_incomplete(self, data=None, **kw):
        code, r = self.run_json(data, **kw)
        self.assertEqual((code, r["verdict"]), (2, "INCOMPLETE"))
        self.assertTrue(r["errors"])
        self.assertFalse(r["clear_claim_supported"])
        return r

    def test_missing_file(self):
        proc = subprocess.run(
            [sys.executable, str(SRC), "--snapshot", "/nonexistent/x.json",
             "--json"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "INCOMPLETE")

    def test_unparseable_json(self):
        self.assert_incomplete(raw="{not json")

    def test_top_level_not_object(self):
        self.assert_incomplete(raw="[]")

    def test_empty_required(self):
        self.assert_incomplete(snapshot(required_calendars=[]))

    def test_duplicate_required_names(self):
        self.assert_incomplete(
            snapshot(required_calendars=["primary", "primary"]))

    def test_blank_required_name(self):
        self.assert_incomplete(snapshot(required_calendars=["  "]))

    def test_naive_window(self):
        self.assert_incomplete(snapshot(
            window={"start": "2026-01-15T00:00:00", "end": END}))

    def test_naive_fetched_at(self):
        data = snapshot()
        data["scans"][0]["fetched_at"] = "2026-01-15T11:30:00"
        self.assert_incomplete(data)

    def test_invalid_window(self):
        self.assert_incomplete(snapshot(window={"start": END, "end": START}))
        self.assert_incomplete(snapshot(window={"start": START, "end": START}))

    def test_invalid_scan_window(self):
        data = snapshot()
        data["scans"][0]["window_end"] = START
        self.assert_incomplete(data)

    def test_negative_event_count(self):
        data = snapshot()
        data["scans"][0]["event_count"] = -1
        self.assert_incomplete(data)

    def test_non_int_event_count(self):
        for bad in (1.5, "2", True, None):
            data = snapshot()
            data["scans"][0]["event_count"] = bad
            self.assert_incomplete(data)

    def test_unknown_status(self):
        data = snapshot()
        data["scans"][0]["status"] = "partial"
        self.assert_incomplete(data)

    def test_scans_not_list(self):
        self.assert_incomplete(snapshot(scans={}))

    def test_scan_missing_field(self):
        data = snapshot()
        del data["scans"][0]["fetched_at"]
        self.assert_incomplete(data)

    def test_malformed_extra_scan_incomplete(self):
        data = snapshot()
        data["scans"].append(scan("sports", -3))
        self.assert_incomplete(data)

    def test_incomplete_dominates_gaps(self):
        data = snapshot(scans=[scan("sports", -3)])  # missing all + malformed
        self.assert_incomplete(data)

    def test_bad_max_age(self):
        for bad in ("0", "-5", "1.5", "soon", "6_0"):
            self.assert_incomplete(snapshot(),
                                   extra=("--max-age-minutes", bad))

    def test_naive_now(self):
        self.assert_incomplete(snapshot(), now="2026-01-15T12:00:00")

    def test_missing_snapshot_arg(self):
        self.assert_incomplete(snapshot_arg=False)

    # Output shape
    def test_json_shape(self):
        code, r = self.run_json(snapshot())
        self.assertEqual(set(r), {
            "verdict", "exit_code", "required_count", "covered_count",
            "total_events", "clear_claim_supported", "required_calendars",
            "extra_calendars", "extra_scan_count", "window", "now",
            "max_age_minutes", "findings", "errors"})
        self.assertEqual(r["exit_code"], code)
        self.assertEqual(r["max_age_minutes"], 60)

    def test_human_covered_names_scope(self):
        proc = self.run_cli(snapshot())
        self.assertEqual(proc.returncode, 0)
        self.assertIn("VERDICT: COVERED", proc.stdout)
        self.assertIn("3/3 required calendars", proc.stdout)
        self.assertIn("3 events", proc.stdout)

    def test_human_gaps_names_calendar_and_reason(self):
        proc = self.run_cli(snapshot(scans=[scan("primary", 0)]))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FINDING work: missing", proc.stdout)
        self.assertIn("Clear claim supported: no", proc.stdout)

    def test_human_incomplete(self):
        proc = self.run_cli(raw="nope")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("VERDICT: INCOMPLETE", proc.stdout)

    def test_default_now_runs(self):
        # A snapshot fetched in 2026-01 judged against the real clock is
        # stale or future -- either way a verdict, never a crash.
        proc = self.run_cli(snapshot(), now=None, extra=("--json",))
        self.assertIn(proc.returncode, (0, 1))
        self.assertIsNotNone(json.loads(proc.stdout)["now"])

    def test_snapshot_not_mutated_on_disk(self):
        data = snapshot()
        before = copy.deepcopy(data)
        self.run_json(data)
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
