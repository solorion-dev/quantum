import io, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import codex_watch_canary as c

def fake(d, body):
    p = Path(d) / "fake_watch.py"; p.write_text(body); return p
def report_script(report, code):
    return f"import json,sys\nprint(json.dumps({report!r}))\nsys.exit({code})\n"
MATCH = {"ok": True, "verdict": "ALL MATCH", "exit_code": 0,
         "files": [{"path": "a.py", "status": "match"}], "counts": {"total": 1, "match": 1}}
ALERT = {"ok": False, "verdict": "ALERT", "exit_code": 1,
         "files": [{"path": "a.py", "status": "changed", "error": None}], "counts": {"total": 1, "match": 0}}

class CanaryTests(unittest.TestCase):
    def run_case(self, script_body, **kw):
        d = tempfile.mkdtemp(); log = Path(d) / "sub" / "canary.jsonl"
        out = io.StringIO()
        code = c.run_canary("m.json", log, watch_script=fake(d, script_body),
                            now="2026-12-13T00:00:00+00:00", out=out, **kw)
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return code, out.getvalue(), rows, log
    def test_green_quiet_and_logged(self):
        code, out, rows, _ = self.run_case(report_script(MATCH, 0), quiet_green=True)
        self.assertEqual((code, out), (0, "")); self.assertEqual(rows[0]["verdict"], "ALL MATCH")
        self.assertEqual(rows[0]["timestamp"], "2026-12-13T00:00:00+00:00")
    def test_green_loud_by_default(self):
        code, out, _, _ = self.run_case(report_script(MATCH, 0))
        self.assertEqual(code, 0); self.assertIn("ALL MATCH", out)
    def test_alert_surfaced_even_quiet(self):
        code, out, rows, _ = self.run_case(report_script(ALERT, 1), quiet_green=True)
        self.assertEqual(code, 1); self.assertIn("ALERT", out); self.assertIn("a.py", out)
        self.assertEqual(rows[0]["exit_code"], 1)
    def test_incomplete_surfaced(self):
        r = {"ok": False, "verdict": "INCOMPLETE", "exit_code": 2, "error": "manifest empty", "files": []}
        code, out, rows, _ = self.run_case(report_script(r, 2), quiet_green=True)
        self.assertEqual(code, 2); self.assertIn("manifest empty", out)
    def test_corrupt_output_incomplete(self):
        code, out, rows, _ = self.run_case("print('not json')\n")
        self.assertEqual(code, 2); self.assertIn("unparseable", rows[0]["error"])
    def test_contradictory_exit_incomplete(self):
        code, out, rows, _ = self.run_case(report_script(MATCH, 1))
        self.assertEqual(code, 2); self.assertIn("contradicts", rows[0]["error"])
    def test_fake_green_rejected(self):
        bad = dict(MATCH, files=[{"path": "a.py", "status": "changed"}])
        code, _, rows, _ = self.run_case(report_script(bad, 0))
        self.assertEqual(code, 2)
    def test_empty_green_rejected(self):
        code, _, _, _ = self.run_case(report_script(dict(MATCH, files=[]), 0))
        self.assertEqual(code, 2)
    def test_unknown_verdict_incomplete(self):
        code, _, _, _ = self.run_case(report_script({"verdict": "FINE", "exit_code": 0, "files": []}, 0))
        self.assertEqual(code, 2)
    def test_appends_not_overwrites(self):
        code, _, rows, log = self.run_case(report_script(MATCH, 0), quiet_green=True)
        d = log.parent.parent
        c.run_canary("m.json", log, quiet_green=True,
                     watch_script=fake(d, report_script(ALERT, 1)), out=io.StringIO())
        self.assertEqual(len(log.read_text().splitlines()), 2)
    def test_missing_watch_script_incomplete(self):
        d = tempfile.mkdtemp(); out = io.StringIO()
        code = c.run_canary("m.json", Path(d)/"l.jsonl", watch_script=Path(d)/"nope.py", out=out)
        self.assertEqual(code, 2)

if __name__ == "__main__":
    unittest.main()
