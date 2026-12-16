import json, subprocess, sys, tempfile, unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "calendar_snapshot_recorder.py"
START, END = "2026-01-15T00:00:00-05:00", "2026-01-16T00:00:00-05:00"
FETCH, NOW = "2026-01-15T11:30:00+00:00", "2026-01-15T12:00:00+00:00"

class Recorder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.snap = Path(self.dir.name) / "snapshot.json"
    def tearDown(self): self.dir.cleanup()
    def run_cli(self, *a):
        return subprocess.run([sys.executable, str(SRC), *a],
                              capture_output=True, text=True)
    def init(self, *extra):
        return self.run_cli("init", "--snapshot", str(self.snap),
            "--required", "primary", "--required", "work",
            "--window-start", START, "--window-end", END, *extra)
    def record(self, cal="primary", count="0", *extra):
        return self.run_cli("record", "--snapshot", str(self.snap),
            "--calendar", cal, "--event-count", count,
            "--fetched-at", FETCH, *extra)
    def data(self): return json.loads(self.snap.read_text())
    def check(self, *extra):
        return self.run_cli("check", "--snapshot", str(self.snap),
                            "--now", NOW, *extra)

    def test_init_creates_empty_snapshot(self):
        r = self.init(); self.assertEqual(r.returncode, 0, r.stderr)
        d = self.data()
        self.assertEqual(d["required_calendars"], ["primary", "work"])
        self.assertEqual(d["window"], {"start": START, "end": END})
        self.assertEqual(d["scans"], [])
    def test_init_refuses_overwrite_nonempty(self):
        self.init(); before = self.snap.read_bytes()
        r = self.init(); self.assertEqual(r.returncode, 2)
        self.assertEqual(self.snap.read_bytes(), before)
    def test_init_force_overwrites(self):
        self.init(); self.record()
        r = self.init("--force"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.data()["scans"], [])
    def test_init_allows_empty_existing_file(self):
        self.snap.write_text(""); self.assertEqual(self.init().returncode, 0)
    def test_init_naive_window_refused_no_file(self):
        r = self.run_cli("init", "--snapshot", str(self.snap), "--required", "primary",
            "--window-start", "2026-01-15T00:00:00", "--window-end", END)
        self.assertEqual(r.returncode, 2); self.assertFalse(self.snap.exists())
    def test_init_inverted_window_and_duplicate_required_refused(self):
        for req, s, e in [(["primary"], END, START),
                          (["primary", "primary"], START, END)]:
            a = ["init", "--snapshot", str(self.snap), "--window-start", s, "--window-end", e]
            for c in req: a += ["--required", c]
            self.assertEqual(self.run_cli(*a).returncode, 2)
            self.assertFalse(self.snap.exists())
    def test_record_defaults_window_and_reports_missing(self):
        self.init(); r = self.record(count="3")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("work", r.stdout)
        s = self.data()["scans"][0]
        self.assertEqual((s["window_start"], s["window_end"], s["event_count"], s["status"]),
                         (START, END, 3, "ok"))
    def test_record_fetched_at_defaults_to_tzaware_now(self):
        self.init()
        r = self.run_cli("record", "--snapshot", str(self.snap),
                         "--calendar", "primary", "--event-count", "0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("+00:00", self.data()["scans"][0]["fetched_at"])
    def test_record_duplicate_refused_untouched(self):
        self.init(); self.record(); before = self.snap.read_bytes()
        r = self.record(count="9"); self.assertEqual(r.returncode, 2)
        self.assertEqual(self.snap.read_bytes(), before)
    def test_record_replace_collapses_to_one(self):
        self.init(); self.record()
        r = self.record("primary", "9", "--replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        scans = self.data()["scans"]
        self.assertEqual(len(scans), 1); self.assertEqual(scans[0]["event_count"], 9)
    def test_record_error_status_and_truncated_window_kept_honestly(self):
        self.init()
        r = self.record("primary", "0", "--status", "error",
                        "--window-start", "2026-01-15T06:00:00-05:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.data()["scans"][0]
        self.assertEqual(s["status"], "error")
        self.assertEqual(s["window_start"], "2026-01-15T06:00:00-05:00")
        self.assertEqual(self.check().returncode, 1)
    def test_record_bad_values_refused_untouched(self):
        self.init(); before = self.snap.read_bytes()
        cases = [self.record(count="-1"), self.record(count="1.5"),
                 self.record(count="many"),
                 self.run_cli("record", "--snapshot", str(self.snap), "--calendar", "primary",
                              "--event-count", "0", "--fetched-at", "2026-01-15T11:30:00"),
                 self.record("primary", "0", "--window-end", START),
                 self.record("primary", "0", "--status", "maybe")]
        for r in cases:
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertEqual(self.snap.read_bytes(), before)
    def test_record_missing_snapshot_exit2(self):
        self.assertEqual(self.record().returncode, 2)
        self.assertFalse(self.snap.exists())
    def test_corrupt_snapshot_untouched_all_commands(self):
        self.snap.write_text("{not json"); before = self.snap.read_bytes()
        for r in [self.record(), self.check(),
                  self.run_cli("status", "--snapshot", str(self.snap))]:
            self.assertEqual(r.returncode, 2)
            self.assertEqual(self.snap.read_bytes(), before)
    def test_invalid_existing_snapshot_untouched(self):
        self.snap.write_text(json.dumps({"required_calendars": [], "window": {}, "scans": []}))
        before = self.snap.read_bytes()
        self.assertEqual(self.record().returncode, 2)
        self.assertEqual(self.snap.read_bytes(), before)
    def test_no_temp_files_left(self):
        self.init(); self.record()
        self.assertEqual([p.name for p in Path(self.dir.name).iterdir()], ["snapshot.json"])
    def test_check_covered_clear(self):
        self.init(); self.record("primary"); self.record("work")
        r = self.check("--json"); self.assertEqual(r.returncode, 0, r.stdout)
        d = json.loads(r.stdout)
        self.assertEqual(d["verdict"], "COVERED"); self.assertTrue(d["clear_claim_supported"])
    def test_check_covered_with_events_not_clear(self):
        self.init(); self.record("primary", "2"); self.record("work")
        d = json.loads(self.check("--json").stdout)
        self.assertEqual(d["verdict"], "COVERED"); self.assertFalse(d["clear_claim_supported"])
    def test_check_missing_is_gaps_1(self):
        self.init(); self.record("primary")
        r = self.check(); self.assertEqual(r.returncode, 1); self.assertIn("GAPS", r.stdout)
    def test_check_empty_scans_gaps_never_clear(self):
        self.init(); self.assertEqual(self.check().returncode, 1)
    def test_check_max_age_and_stale(self):
        self.init(); self.record("primary"); self.record("work")
        self.assertEqual(self.check("--max-age-minutes", "30").returncode, 0)  # exactly 30
        self.assertEqual(self.check("--max-age-minutes", "29").returncode, 1)
        self.assertEqual(self.check("--max-age-minutes", "0").returncode, 2)
        self.assertEqual(self.check("--max-age-minutes", "x").returncode, 2)
    def test_check_naive_now_incomplete(self):
        self.init()
        r = self.run_cli("check", "--snapshot", str(self.snap), "--now", "2026-01-15T12:00:00")
        self.assertEqual(r.returncode, 2); self.assertIn("INCOMPLETE", r.stdout)
    def test_status_scanned_missing_extra(self):
        self.init(); self.record("primary"); self.record("holidays", "5")
        r = self.run_cli("status", "--snapshot", str(self.snap), "--json")
        self.assertEqual(r.returncode, 0)
        d = json.loads(r.stdout)
        self.assertEqual(d["scanned"], ["primary"]); self.assertEqual(d["missing"], ["work"])
        self.assertEqual(d["extra_calendars"], ["holidays"])
    def test_extra_scan_never_blocks_covered(self):
        self.init(); self.record("primary"); self.record("work"); self.record("holidays", "5")
        self.assertEqual(self.check().returncode, 0)
    def test_usage_errors_exit2(self):
        for a in [[], ["bogus"], ["init"], ["record", "--snapshot", str(self.snap)]]:
            self.assertEqual(self.run_cli(*a).returncode, 2)

if __name__ == "__main__":
    unittest.main()
