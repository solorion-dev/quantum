import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import morning_gate as mg  # noqa: E402

NOW = "2026-01-15T12:00:00+00:00"


def snapshot(event_count=0, missing=False):
    scans = []
    if not missing:
        scans.append({
            "calendar": "primary", "fetched_at": "2026-01-15T11:30:00+00:00",
            "window_start": "2026-01-15T00:00:00+00:00",
            "window_end": "2026-01-16T00:00:00+00:00",
            "event_count": event_count, "status": "ok",
        })
    return {
        "required_calendars": ["primary"],
        "window": {"start": "2026-01-15T00:00:00+00:00",
                   "end": "2026-01-16T00:00:00+00:00"},
        "scans": scans,
    }


class GateTests(unittest.TestCase):
    def run_gate(self, tmp, snap, draft, extra=()):
        sp = Path(tmp) / "snap.json"; dp = Path(tmp) / "draft.txt"
        sp.write_text(json.dumps(snap)); dp.write_text(draft)
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = mg.main(["--snapshot", str(sp), "--draft", str(dp),
                            "--now", NOW, "--json", *extra])
        return code, json.loads(buf.getvalue())

    def test_clear_allowed_when_covered_zero(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(0), "Good morning. The day is clear.")
            self.assertEqual(code, 0); self.assertEqual(r["verdict"], "ALLOWED")

    def test_clear_blocked_when_gaps(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(0, missing=True), "Nothing scheduled today.")
            self.assertEqual(code, 1); self.assertEqual(r["verdict"], "BLOCKED")
            self.assertEqual(r["findings"][0]["reason"], "coverage_not_covered")

    def test_clear_blocked_when_events_exist(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(2), "No events today.")
            self.assertEqual(code, 1)
            self.assertEqual(r["findings"][0]["reason"], "events_exist")

    def test_count_match_allowed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(3), "You have 3 events today.")
            self.assertEqual(code, 0)

    def test_count_mismatch_blocked(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(3), "You have 2 events today.")
            self.assertEqual(code, 1)
            self.assertEqual(r["findings"][0]["reason"], "count_mismatch")

    def test_count_blocked_under_gaps(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(0, missing=True), "You have 0 events today.")
            self.assertEqual(code, 1)

    def test_no_claims_allowed_under_gaps(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(0, missing=True), "Good morning. Rain later.")
            self.assertEqual(code, 0); self.assertEqual(r["coverage_verdict"], "GAPS")

    def test_incomplete_snapshot_dominates(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, {"bad": True}, "The day is clear.")
            self.assertEqual(code, 2); self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_empty_draft_incomplete(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            code, r = self.run_gate(t, snapshot(0), "   ")
            self.assertEqual(code, 2)

    def test_missing_draft_incomplete(self):
        import tempfile, io, contextlib
        with tempfile.TemporaryDirectory() as t:
            sp = Path(t) / "s.json"; sp.write_text(json.dumps(snapshot(0)))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = mg.main(["--snapshot", str(sp), "--draft", str(Path(t) / "nope.txt"),
                                "--now", NOW, "--json"])
            self.assertEqual(code, 2)

    def test_missing_snapshot_incomplete(self):
        import tempfile, io, contextlib
        with tempfile.TemporaryDirectory() as t:
            dp = Path(t) / "d.txt"; dp.write_text("hi")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = mg.main(["--snapshot", str(Path(t) / "nope.json"), "--draft", str(dp),
                                "--now", NOW, "--json"])
            self.assertEqual(code, 2)

    def test_case_insensitive_phrases(self):
        clear, counts = mg.find_claims("NOTHING ON THE CALENDAR. A FREE DAY!")
        self.assertTrue(clear); self.assertEqual(counts, [])

    def test_find_claims_counts(self):
        clear, counts = mg.find_claims("1 event in the morning, 12 events total")
        self.assertEqual(counts, [1, 12])

    def test_usage_error_no_verdict(self):
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            with self.assertRaises(SystemExit) as cm:
                mg.main(["--snapshot"])
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
