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


WEEKDAYS = {"kind": "weekdays", "days": ["mon", "tue", "wed", "thu", "fri"]}
SUNDAY = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)  # a Sunday


class ScheduleV2Tests(unittest.TestCase):
    def test_weekday_friday_to_sunday_not_stale_with_schedule(self):
        # Dec 20 field shape: Mon-Fri job last ran Fri 2026-12-18,
        # now Sun 2026-12-20 -> schedule-aware NOT stale.
        j = job(
            schedule=WEEKDAYS,
            last_run={"started_at": "2026-12-18T00:00:00+00:00", "status": "success"},
        )
        r = cra.audit([j], SUNDAY)
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_weekday_friday_to_sunday_stale_without_schedule(self):
        # Same record without schedule -> v1 flat logic flags STALE.
        j = job(last_run={"started_at": "2026-12-18T00:00:00+00:00", "status": "success"})
        r = cra.audit([j], SUNDAY)
        self.assertEqual([f["type"] for f in r["findings"]], ["STALE"])

    def test_weekday_stale_even_with_schedule(self):
        # Last ran Fri 2026-12-11, now Tue 2026-12-22: age 11.5d exceeds
        # longest gap (3d) x 2 + grace.
        tue = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
        j = job(
            schedule=WEEKDAYS,
            last_run={"started_at": "2026-12-11T00:00:00+00:00", "status": "success"},
        )
        r = cra.audit([j], tue)
        self.assertEqual([f["type"] for f in r["findings"]], ["STALE"])
        self.assertEqual(r["findings"][0]["schedule_kind"], "weekdays")
        self.assertEqual(r["findings"][0]["effective_gap_seconds"], 259200.0)
        self.assertIn("weekdays", r["findings"][0]["detail"])

    def test_monthly_first_not_stale_mid_month(self):
        j = job(
            interval_seconds=2592000,
            schedule={"kind": "monthly", "day_of_month": 1},
            last_run={"started_at": "2026-12-01T00:00:00+00:00", "status": "success"},
        )
        r = cra.audit([j], SUNDAY)
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_monthly_stale_two_months_ago(self):
        # Last ran 2026-10-01, now 2026-12-20: age ~80d > 31d x 2 + grace.
        j = job(
            interval_seconds=2592000,
            schedule={"kind": "monthly", "day_of_month": 1},
            last_run={"started_at": "2026-10-01T00:00:00+00:00", "status": "success"},
        )
        r = cra.audit([j], SUNDAY)
        self.assertEqual([f["type"] for f in r["findings"]], ["STALE"])
        self.assertEqual(r["findings"][0]["effective_gap_seconds"], 2678400.0)

    def test_monthly_clamp_day31(self):
        # Day 31 clamps to Apr 30 in a 30-day month; longest gap stays 31d.
        info, err = cra.validate_schedule({"schedule": {"kind": "monthly", "day_of_month": 31}})
        self.assertIsNone(err)
        self.assertEqual(info["longest_gap_seconds"], 31 * 86400.0)
        # Last ran on the clamped day (Apr 30), now mid-May -> not stale.
        may = datetime(2026, 5, 15, 12, 0, 0, tzinfo=timezone.utc)
        j = job(
            interval_seconds=2592000,
            created_at="2026-01-01T00:00:00+00:00",
            schedule={"kind": "monthly", "day_of_month": 31},
            last_run={"started_at": "2026-04-30T00:00:00+00:00", "status": "success"},
        )
        r = cra.audit([j], may)
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_malformed_schedules_incomplete(self):
        bad_schedules = [
            {"kind": "fortnightly"},
            {"kind": "weekdays", "days": []},
            {"kind": "weekdays", "days": ["mon", "funday"]},
            {"kind": "weekdays", "days": ["mon", "mon"]},
            {"kind": "monthly", "day_of_month": 0},
            {"kind": "monthly", "day_of_month": 32},
            "weekdays",
        ]
        for sched in bad_schedules:
            with self.subTest(schedule=sched):
                r = cra.audit([job(schedule=sched)], SUNDAY)
                self.assertEqual(r["verdict"], "INCOMPLETE")

    def test_malformed_schedule_cli_exit_2(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as fh:
            json.dump({"jobs": [job(schedule={"kind": "nope"})]}, fh)
        try:
            p = subprocess.run(
                [sys.executable, str(CliTests.SRC), path, "--now", "2026-12-20T12:00:00+00:00"],
                capture_output=True, text=True,
            )
        finally:
            os.unlink(path)
        self.assertEqual(p.returncode, 2)
        self.assertIn("INCOMPLETE", p.stdout)

    def test_never_ran_weekdays_created_before_weekend(self):
        # Created Fri evening 2026-12-18, Mon-Fri job: deadline is
        # created + 3d gap + grace -> not flagged on Sunday.
        j = job(schedule=WEEKDAYS, last_run=None, created_at="2026-12-18T20:00:00+00:00")
        r = cra.audit([j], SUNDAY)
        self.assertEqual(r["verdict"], "HEALTHY")

    def test_never_ran_weekdays_flagged_after_deadline(self):
        # Created Fri 2026-12-11 evening: by Sun 2026-12-20 the
        # created + 3d + grace deadline has long passed.
        j = job(schedule=WEEKDAYS, last_run=None, created_at="2026-12-11T20:00:00+00:00")
        r = cra.audit([j], SUNDAY)
        self.assertEqual([f["type"] for f in r["findings"]], ["NEVER_RAN"])
        self.assertEqual(r["findings"][0]["schedule_kind"], "weekdays")

    def test_daily_and_interval_schedules_match_v1(self):
        for kind in ("daily", "interval"):
            with self.subTest(kind=kind):
                stale_job = job(
                    schedule={"kind": kind},
                    last_run={"started_at": "2026-12-16T00:00:00+00:00", "status": "success"},
                )
                plain = job(last_run={"started_at": "2026-12-16T00:00:00+00:00", "status": "success"})
                self.assertEqual(cra.audit([stale_job], SUNDAY)["verdict"], cra.audit([plain], SUNDAY)["verdict"])
                self.assertEqual(
                    [f["type"] for f in cra.audit([stale_job], SUNDAY)["findings"]],
                    ["STALE"],
                )
                healthy_job = job(schedule={"kind": kind})
                self.assertEqual(cra.audit([healthy_job], SUNDAY)["verdict"], "HEALTHY")
                # v1 detail shape preserved (no schedule fields on no-op kinds)
                self.assertNotIn("schedule_kind", cra.audit([stale_job], SUNDAY)["findings"][0])


if __name__ == "__main__":
    unittest.main()
