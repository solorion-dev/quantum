import json
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cron_run_audit as cra

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def job(**kw):
    base = {
        "id": "j1",
        "enabled": True,
        "interval_seconds": 86400,
        "created_at": "2026-12-01T00:00:00+00:00",
        "last_run": {"started_at": "2026-12-20T00:00:00+00:00", "status": "success"},
    }
    base.update(kw)
    return base


class AuditTests(unittest.TestCase):
    def verdict(self, jobs, **kw):
        return cra.audit(jobs, NOW, **kw)

    def test_healthy(self):
        r = self.verdict([job()])
        self.assertEqual(r["verdict"], "HEALTHY")
        self.assertEqual(r["findings"], [])

    def test_failed_last(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-20T00:00:00+00:00", "status": "failed"})])
        self.assertEqual(r["verdict"], "FINDINGS")
        self.assertEqual([f["type"] for f in r["findings"]], ["FAILED_LAST"])

    def test_error_status_is_failure(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-20T00:00:00+00:00", "status": "Error"})])
        self.assertEqual([f["type"] for f in r["findings"]], ["FAILED_LAST"])

    def test_cancelled_last(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-20T00:00:00+00:00", "status": "cancelled"})])
        self.assertEqual([f["type"] for f in r["findings"]], ["CANCELLED_LAST"])

    def test_never_ran_past_due(self):
        r = self.verdict([job(last_run=None)])
        self.assertEqual([f["type"] for f in r["findings"]], ["NEVER_RAN"])

    def test_never_ran_within_first_interval(self):
        r = self.verdict([job(last_run=None, created_at="2026-12-20T06:00:00+00:00")])
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_stale(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-16T00:00:00+00:00", "status": "success"})])
        self.assertEqual([f["type"] for f in r["findings"]], ["STALE"])

    def test_stale_boundary_not_flagged(self):
        # age exactly = interval*2 + grace -> not strictly greater
        started = datetime.fromtimestamp(
            NOW.timestamp() - (86400 * 2 + 3600), tz=timezone.utc
        ).isoformat()
        r = self.verdict([job(last_run={"started_at": started, "status": "success"})])
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_failed_and_stale_both_reported(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-10T00:00:00+00:00", "status": "failed"})])
        self.assertEqual([f["type"] for f in r["findings"]], ["FAILED_LAST", "STALE"])

    def test_running_not_stale_judged(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-01T00:00:00+00:00", "status": "running"})])
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_disabled_never_flagged(self):
        r = self.verdict([job(enabled=False, last_run={"started_at": "2026-12-01T00:00:00+00:00", "status": "failed"})])
        self.assertEqual(r["verdict"], "HEALTHY")
        self.assertEqual(r["counts"]["disabled"], 1)

    def test_missing_id_incomplete(self):
        bad = job()
        del bad["id"]
        r = self.verdict([bad])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_duplicate_id_incomplete(self):
        r = self.verdict([job(), job()])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_naive_timestamp_incomplete(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-20T00:00:00", "status": "success"})])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_future_last_run_incomplete(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-21T00:00:00+00:00", "status": "success"})])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_unknown_status_incomplete(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-20T00:00:00+00:00", "status": "exploded"})])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_missing_interval_with_last_run_incomplete(self):
        j = job()
        del j["interval_seconds"]
        r = self.verdict([j])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_never_ran_no_created_incomplete(self):
        j = job(last_run=None)
        del j["created_at"]
        r = self.verdict([j])
        self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_incomplete_dominates_findings(self):
        bad = job(id="j2")
        del bad["id"]
        bad["id"] = None
        r = self.verdict([
            job(last_run={"started_at": "2026-12-20T00:00:00+00:00", "status": "failed"}),
            job(id="j2", last_run={"started_at": "2026-12-20T00:00:00", "status": "success"}),
        ])
        self.assertEqual(r["verdict"], "INCOMPLETE")
        self.assertEqual(len(r["findings"]), 1)

    def test_z_suffix_timestamp(self):
        r = self.verdict([job(last_run={"started_at": "2026-12-20T00:00:00Z", "status": "success"})])
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_custom_stale_factor(self):
        r = self.verdict(
            [job(last_run={"started_at": "2026-12-18T00:00:00+00:00", "status": "success"})],
            stale_factor=3.0,
        )
        self.assertEqual(r["verdict"], "HEALTHY")


class CliTests(unittest.TestCase):
    SRC = Path(__file__).resolve().parents[1] / "src" / "cron_run_audit.py"

    def run_cli(self, payload, *extra):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as fh:
            if isinstance(payload, str):
                fh.write(payload)
            else:
                json.dump(payload, fh)
        try:
            return subprocess.run(
                [sys.executable, str(self.SRC), path, "--now", "2026-12-20T12:00:00+00:00", *extra],
                capture_output=True, text=True,
            )
        finally:
            os.unlink(path)

    def test_cli_healthy_exit_0(self):
        p = self.run_cli({"jobs": [job()]})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("HEALTHY", p.stdout)

    def test_cli_findings_exit_1_json(self):
        p = self.run_cli([job(last_run=None)], "--json")
        self.assertEqual(p.returncode, 1)
        report = json.loads(p.stdout)
        self.assertEqual(report["verdict"], "FINDINGS")
        self.assertEqual(report["findings"][0]["type"], "NEVER_RAN")

    def test_cli_missing_file_exit_2(self):
        p = subprocess.run(
            [sys.executable, str(self.SRC), "/nonexistent/snap.json"],
            capture_output=True, text=True,
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn("INCOMPLETE", p.stdout)

    def test_cli_malformed_exit_2(self):
        p = self.run_cli("{not json")
        self.assertEqual(p.returncode, 2)
        self.assertIn("INCOMPLETE", p.stdout)

    def test_cli_empty_jobs_exit_2(self):
        p = self.run_cli({"jobs": []})
        self.assertEqual(p.returncode, 2)

    def test_cli_usage_error_no_verdict(self):
        p = subprocess.run(
            [sys.executable, str(self.SRC)], capture_output=True, text=True
        )
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("HEALTHY", p.stdout)
        self.assertNotIn("INCOMPLETE:", p.stdout)


if __name__ == "__main__":
    unittest.main()
