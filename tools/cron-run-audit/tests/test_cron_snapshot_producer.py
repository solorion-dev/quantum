import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cron_snapshot_producer as prod

NOW = "2026-12-20T12:00:00+00:00"


def rec(**kw):
    base = {
        "id": "j1",
        "created_at": "2026-12-01T00:00:00+00:00",
        "interval_seconds": 86400,
        "last_run_at": "2026-12-20T00:00:00+00:00",
        "last_status": "success",
    }
    base.update(kw)
    return base


class DeriveTests(unittest.TestCase):
    def test_daily_cron(self):
        self.assertEqual(prod.derive_from_cron("0 8 * * *"), (86400, {"kind": "daily"}))

    def test_weekday_range(self):
        iv, s = prod.derive_from_cron("0 8 * * 1-5")
        self.assertEqual(iv, 86400)
        self.assertEqual(s, {"kind": "weekdays", "days": ["mon", "tue", "wed", "thu", "fri"]})

    def test_weekday_list_and_sunday7(self):
        _, s = prod.derive_from_cron("30 9 * * 7,1")
        self.assertEqual(s["days"], ["sun", "mon"])

    def test_monthly(self):
        iv, s = prod.derive_from_cron("0 8 15 * *")
        self.assertEqual(s, {"kind": "monthly", "day_of_month": 15})

    def test_step_minutes(self):
        self.assertEqual(prod.derive_from_cron("*/15 * * * *"), (900, {"kind": "interval"}))

    def test_step_hours(self):
        self.assertEqual(prod.derive_from_cron("5 */6 * * *"), (21600, {"kind": "interval"}))

    def test_aliases(self):
        self.assertEqual(prod.derive_from_cron("@hourly"), (3600, None))
        self.assertEqual(prod.derive_from_cron("@weekly")[1], {"kind": "weekdays", "days": ["sun"]})

    def test_every(self):
        self.assertEqual(prod.derive_from_cron("every 2h"), (7200, {"kind": "interval"}))

    def test_ambiguous_dom_and_dow(self):
        with self.assertRaises(prod.Incomplete):
            prod.derive_from_cron("0 8 15 * 1")

    def test_month_restriction_incomplete(self):
        with self.assertRaises(prod.Incomplete):
            prod.derive_from_cron("0 8 * 6 *")

    def test_bad_step_incomplete(self):
        with self.assertRaises(prod.Incomplete):
            prod.derive_from_cron("*/7 * * * *")

    def test_garbage_incomplete(self):
        with self.assertRaises(prod.Incomplete):
            prod.derive_from_cron("whenever it feels like it")


class NormalizeTests(unittest.TestCase):
    def test_flat_fields(self):
        j = prod.normalize_record(rec(), 0)
        self.assertEqual(j["last_run"], {"started_at": "2026-12-20T00:00:00+00:00", "status": "success"})
        self.assertEqual(j["interval_seconds"], 86400)

    def test_cron_derives_schedule_and_interval(self):
        r = rec()
        del r["interval_seconds"]
        r["cron"] = "0 8 * * 1-5"
        j = prod.normalize_record(r, 0)
        self.assertEqual(j["schedule"]["kind"], "weekdays")
        self.assertEqual(j["interval_seconds"], 86400)

    def test_contradicting_interval_incomplete(self):
        # matching interval + expression is fine
        prod.normalize_record(rec(cron="0 8 * * *"), 0)
        with self.assertRaises(prod.Incomplete):
            prod.normalize_record(rec(interval_seconds=3600, cron="0 8 * * *"), 0)

    def test_disabled_inverts(self):
        r = rec()
        del r["interval_seconds"]
        j = prod.normalize_record(rec(disabled=True), 0)
        self.assertFalse(j["enabled"])

    def test_half_last_run_incomplete(self):
        r = rec()
        del r["last_status"]
        with self.assertRaises(prod.Incomplete):
            prod.normalize_record(r, 0)

    def test_never_ran(self):
        r = rec()
        del r["last_run_at"], r["last_status"]
        j = prod.normalize_record(r, 0)
        self.assertIsNone(j["last_run"])

    def test_no_period_incomplete(self):
        r = rec()
        del r["interval_seconds"]
        with self.assertRaises(prod.Incomplete):
            prod.normalize_record(r, 0)

    def test_schedule_object_validated_by_auditor(self):
        r = rec(schedule={"kind": "monthly", "day_of_month": 31})
        j = prod.normalize_record(r, 0)
        self.assertEqual(j["schedule"]["day_of_month"], 31)
        with self.assertRaises(prod.Incomplete):
            prod.normalize_record(rec(schedule={"kind": "monthly", "day_of_month": 99}), 0)


class CliTests(unittest.TestCase):
    def run_cli(self, tmp, raw_obj, *extra):
        raw = Path(tmp) / "raw.json"
        raw.write_text(json.dumps(raw_obj))
        out = Path(tmp) / "snap.json"
        script = Path(__file__).resolve().parents[1] / "src" / "cron_snapshot_producer.py"
        r = subprocess.run([sys.executable, str(script), str(raw), "--out", str(out), "--json", *extra],
                           capture_output=True, text=True)
        return r, out

    def test_produce_and_check_healthy(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, {"jobs": [rec()]}, "--check", "--now", NOW)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            snap = json.loads(out.read_text())
            self.assertEqual(snap["jobs"][0]["id"], "j1")

    def test_check_findings_exit1(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [rec(last_status="failed")], "--check", "--now", NOW)
            self.assertEqual(r.returncode, 1)

    def test_incomplete_writes_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [rec(cron="0 8 * 6 *")])
            self.assertEqual(r.returncode, 2)
            self.assertFalse(out.exists())

    def test_duplicate_ids_incomplete(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [rec(), rec()])
            self.assertEqual(r.returncode, 2)
            self.assertFalse(out.exists())

    def test_empty_incomplete(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r, out = self.run_cli(tmp, [])
            self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
