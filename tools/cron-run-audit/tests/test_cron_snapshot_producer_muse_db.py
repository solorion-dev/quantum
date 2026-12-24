import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cron_snapshot_producer as prod

# 2026-12-20T00:00:00Z in epoch seconds
EPOCH_S = 1797724800
EPOCH_MS = EPOCH_S * 1000


def rec(**kw):
    base = {
        "job_id": "j1",
        "schedule_kind": "daily",
        "schedule_expr": "daily@08:38:00",
        "enabled": True,
        "created_at": "2026-12-01T00:00:00+00:00",
        "last_run_at_utc": EPOCH_S,
        "last_status": "succeeded",
    }
    base.update(kw)
    return base


def produce(records):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "export.json"
        p.write_text(json.dumps(records))
        return prod.produce_from_muse_db(str(p))


class MappingTests(unittest.TestCase):
    def test_daily(self):
        snap, skipped = produce([rec()])
        j = snap["jobs"][0]
        self.assertEqual(j["interval_seconds"], 86400)
        self.assertEqual(j["schedule"], {"kind": "daily"})
        self.assertEqual(j["id"], "j1")
        self.assertEqual(skipped, 0)

    def test_weekly_single_day(self):
        snap, _ = produce([rec(schedule_kind="weekly", schedule_expr="weekly@Mon-09:38:00")])
        self.assertEqual(snap["jobs"][0]["schedule"], {"kind": "weekdays", "days": ["mon"]})
        self.assertEqual(snap["jobs"][0]["interval_seconds"], 86400)

    def test_weekly_mon_fri(self):
        snap, _ = produce([rec(schedule_kind="weekly", schedule_expr="weekly@Mon,Tue,Wed,Thu,Fri-09:30:16")])
        self.assertEqual(snap["jobs"][0]["schedule"], {"kind": "weekdays", "days": ["mon", "tue", "wed", "thu", "fri"]})

    def test_weekly_all_seven_is_daily(self):
        snap, _ = produce([rec(schedule_kind="weekly", schedule_expr="weekly@Mon,Tue,Wed,Thu,Fri,Sat,Sun-09:00:00")])
        self.assertEqual(snap["jobs"][0]["schedule"], {"kind": "daily"})

    def test_weekly_duplicate_days_deduped_week_order(self):
        snap, _ = produce([rec(schedule_kind="weekly", schedule_expr="weekly@Fri,Mon,Mon-09:00:00")])
        self.assertEqual(snap["jobs"][0]["schedule"]["days"], ["mon", "fri"])

    def test_monthly(self):
        snap, _ = produce([rec(schedule_kind="monthly", schedule_expr="monthly@1-09:38:00")])
        self.assertEqual(snap["jobs"][0]["interval_seconds"], 2592000)
        self.assertEqual(snap["jobs"][0]["schedule"], {"kind": "monthly", "day_of_month": 1})

    def test_interval_minutes(self):
        snap, _ = produce([rec(schedule_kind="interval", schedule_expr="interval@30m")])
        self.assertEqual(snap["jobs"][0]["interval_seconds"], 1800)
        self.assertEqual(snap["jobs"][0]["schedule"], {"kind": "interval"})

    def test_interval_hours(self):
        snap, _ = produce([rec(schedule_kind="interval", schedule_expr="interval@12h")])
        self.assertEqual(snap["jobs"][0]["interval_seconds"], 43200)

    def test_epoch_seconds_conversion(self):
        snap, _ = produce([rec()])
        self.assertEqual(snap["jobs"][0]["last_run"]["started_at"], "2026-12-20T00:00:00+00:00")
        self.assertEqual(snap["jobs"][0]["last_run"]["status"], "succeeded")

    def test_epoch_milliseconds_conversion(self):
        snap, _ = produce([rec(last_run_at_utc=EPOCH_MS)])
        self.assertEqual(snap["jobs"][0]["last_run"]["started_at"], "2026-12-20T00:00:00+00:00")

    def test_epoch_too_small_incomplete(self):
        with self.assertRaises(prod.Incomplete):
            produce([rec(last_run_at_utc=12345)])

    def test_never_ran_both_null(self):
        snap, _ = produce([rec(last_run_at_utc=None, last_status=None)])
        self.assertIsNone(snap["jobs"][0]["last_run"])


class IncompleteTests(unittest.TestCase):
    def assertInc(self, records):
        with self.assertRaises(prod.Incomplete):
            produce(records if isinstance(records, list) else [records])

    def test_runonce_skip_and_count(self):
        snap, skipped = produce([rec(), rec(job_id="once", schedule_kind="runonce", schedule_expr="runonce@2026-09-21T20:00:00")])
        self.assertEqual(len(snap["jobs"]), 1)
        self.assertEqual(skipped, 1)

    def test_all_runonce_incomplete(self):
        self.assertInc([rec(schedule_kind="runonce", schedule_expr="runonce@2026-09-21T20:00:00")])

    def test_kind_expr_mismatch(self):
        self.assertInc(rec(schedule_kind="daily", schedule_expr="weekly@Mon-09:00:00"))

    def test_half_last_run_time_only(self):
        self.assertInc(rec(last_status=None))

    def test_half_last_run_status_only(self):
        self.assertInc(rec(last_run_at_utc=None))

    def test_duplicate_id(self):
        with self.assertRaises(prod.Incomplete):
            produce([rec(), rec()])

    def test_unknown_schedule_kind(self):
        self.assertInc(rec(schedule_kind="yearly", schedule_expr="yearly@1-09:00:00"))

    def test_bad_time(self):
        self.assertInc(rec(schedule_expr="daily@25:00:00"))
        self.assertInc(rec(schedule_expr="daily@08:60:00"))

    def test_bad_day(self):
        self.assertInc(rec(schedule_kind="weekly", schedule_expr="weekly@Xyz-09:00:00"))

    def test_monthly_day_0_and_32(self):
        self.assertInc(rec(schedule_kind="monthly", schedule_expr="monthly@0-09:00:00"))
        self.assertInc(rec(schedule_kind="monthly", schedule_expr="monthly@32-09:00:00"))

    def test_non_bool_enabled(self):
        self.assertInc(rec(enabled="true"))
        self.assertInc(rec(enabled=1))

    def test_empty_incomplete(self):
        with self.assertRaises(prod.Incomplete):
            produce([])


class CliTests(unittest.TestCase):
    def run_cli(self, tmp, raw_obj, *extra, use_muse=True):
        raw = Path(tmp) / "export.json"
        raw.write_text(json.dumps(raw_obj))
        out = Path(tmp) / "snap.json"
        script = Path(__file__).resolve().parents[1] / "src" / "cron_snapshot_producer.py"
        args = [sys.executable, str(script)]
        if use_muse:
            args += ["--from-muse-db", str(raw)]
        else:
            args += [str(raw)]
        args += ["--out", str(out), "--json", *extra]
        r = subprocess.run(args, capture_output=True, text=True)
        return r, out

    def test_check_weekday_not_stale_on_sunday(self):
        # Friday 2026-12-18 is a Friday; Sunday 2026-12-20 check: Mon-Fri job not stale
        # last run Friday 2026-12-18T09:30:16Z
        import datetime
        fri = int(datetime.datetime(2026, 12, 18, 9, 30, 16, tzinfo=datetime.timezone.utc).timestamp())
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, {"jobs": [rec(schedule_kind="weekly", schedule_expr="weekly@Mon,Tue,Wed,Thu,Fri-09:30:16", last_run_at_utc=fri)]}, "--check", "--now", "2026-12-20T12:00:00+00:00")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["audit"]["verdict"], "HEALTHY")
            snap = json.loads(out.read_text())
            self.assertEqual(snap["jobs"][0]["schedule"], {"kind": "weekdays", "days": ["mon", "tue", "wed", "thu", "fri"]})

    def test_summary_has_skipped_runonce(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [rec(), rec(job_id="once", schedule_kind="runonce", schedule_expr="runonce@2026-09-21T20:00:00")])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["skipped_runonce"], 1)
            self.assertEqual(data["jobs"], 1)

    def test_both_inputs_usage_error_no_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "export.json"; raw.write_text(json.dumps([rec()]))
            out = Path(tmp) / "snap.json"
            script = Path(__file__).resolve().parents[1] / "src" / "cron_snapshot_producer.py"
            r = subprocess.run([sys.executable, str(script), str(raw), "--from-muse-db", str(raw), "--out", str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertFalse(out.exists())
            self.assertNotIn("PRODUCED", r.stdout)
            self.assertNotIn("INCOMPLETE:", r.stdout)

    def test_neither_input_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "snap.json"
            script = Path(__file__).resolve().parents[1] / "src" / "cron_snapshot_producer.py"
            r = subprocess.run([sys.executable, str(script), "--out", str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertFalse(out.exists())

    def test_incomplete_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [rec(schedule_expr="daily@99:00:00")])
            self.assertEqual(r.returncode, 2)
            self.assertFalse(out.exists())

    def test_generic_mode_regression_no_skipped_field(self):
        # generic raw shape still works and summary has no skipped_runonce
        generic = {"id": "g1", "created_at": "2026-12-01T00:00:00+00:00", "interval_seconds": 86400, "last_run_at": "2026-12-20T00:00:00+00:00", "last_status": "success"}
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [generic], use_muse=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(r.stdout)
            self.assertNotIn("skipped_runonce", data)


if __name__ == "__main__":
    unittest.main()
