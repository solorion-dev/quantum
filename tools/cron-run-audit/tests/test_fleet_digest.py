import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import fleet_digest as fd

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src" / "fleet_digest.py"
NOW = "2026-12-20T12:00:00Z"

DUAL_FIXTURE = {
    "jobs": [
        {
            "id": "dual-job",
            "created_at": "2026-12-01T12:00:00+00:00",
            "enabled": True,
            "interval_seconds": 86400,
            "last_run": {"started_at": "2026-12-15T12:00:00+00:00", "status": "failed"},
        },
        {
            "id": "cancelled-job",
            "created_at": "2026-12-01T12:00:00+00:00",
            "enabled": True,
            "interval_seconds": 86400,
            "last_run": {"started_at": "2026-12-20T11:00:00+00:00", "status": "cancelled"},
        },
        {
            "id": "stale-old-job",
            "created_at": "2026-12-01T12:00:00+00:00",
            "enabled": True,
            "interval_seconds": 86400,
            "last_run": {"started_at": "2026-12-11T12:00:00+00:00", "status": "success"},
        },
        {
            "id": "never-ran-job",
            "created_at": "2026-12-17T12:00:00+00:00",
            "enabled": True,
            "interval_seconds": 86400,
            "last_run": None,
        },
    ]
}


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True
    )


def write(tmp, obj, name="snapshot.json"):
    p = Path(tmp) / name
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj))
    return p


class SnapshotDigestTests(unittest.TestCase):
    def test_healthy_snapshot_exit0_no_findings(self):
        r = run_cli(str(ROOT / "examples" / "healthy.json"), "--now", NOW)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("HEALTHY", r.stdout)
        self.assertIn("No findings.", r.stdout)
        self.assertIn("- Enabled judged: 2", r.stdout)
        self.assertIn("- Disabled: 1", r.stdout)
        self.assertIn("- Findings: 0", r.stdout)
        self.assertNotIn("## Stale", r.stdout)
        self.assertNotIn("Runonce skipped", r.stdout)

    def test_findings_all_sections_and_dual_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = write(tmp, DUAL_FIXTURE)
            r = run_cli(str(snap), "--now", NOW)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("## Failed / cancelled last run", r.stdout)
        self.assertIn("## Stale", r.stdout)
        self.assertIn("## Never ran", r.stdout)
        self.assertIn("- Findings: 5", r.stdout)
        # dual-job appears in BOTH the failed and the stale sections
        failed_section = r.stdout.split("## Failed / cancelled last run")[1].split("## Stale")[0]
        stale_section = r.stdout.split("## Stale")[1].split("## Never ran")[0]
        self.assertIn("`dual-job`", failed_section)
        self.assertIn("status `failed`", failed_section)
        self.assertIn("`cancelled-job`", failed_section)
        self.assertIn("status `cancelled`", failed_section)
        self.assertIn("`dual-job`", stale_section)
        # stale section is oldest first: 9-day-old job before the 5-day one
        self.assertLess(stale_section.index("stale-old-job"), stale_section.index("dual-job"))
        never_section = r.stdout.split("## Never ran")[1]
        self.assertIn("`never-ran-job`", never_section)
        self.assertIn("created 2026-12-17T12:00:00+00:00", never_section)
        self.assertIn("deadline 2026-12-18T13:00:00+00:00", never_section)

    def test_example_digest_byte_compare(self):
        expected = (ROOT / "examples" / "fleet-digest.md").read_text(encoding="utf-8")
        r = run_cli(str(ROOT / "examples" / "findings.json"), "--now", NOW)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout, expected)


class MuseDbDigestTests(unittest.TestCase):
    def test_muse_db_export_end_to_end(self):
        r = run_cli("--from-muse-db", str(ROOT / "examples" / "muse-db-export.json"),
                    "--now", NOW)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("- Runonce skipped: 1", r.stdout)
        self.assertIn("- Enabled judged: 3", r.stdout)
        self.assertIn("## Stale", r.stdout)
        self.assertIn("`frequent-poll`", r.stdout)
        self.assertIn("- Findings: 1", r.stdout)

    def test_muse_db_incomplete_export_exit2_no_out(self):
        bad = [{"job_id": "x", "schedule_kind": "yearly",
                "schedule_expr": "yearly@1-09:00:00", "enabled": True,
                "created_at": "2026-12-01T00:00:00+00:00",
                "last_run_at_utc": None, "last_status": None}]
        with tempfile.TemporaryDirectory() as tmp:
            export = write(tmp, bad, "export.json")
            out = Path(tmp) / "digest.md"
            r = run_cli("--from-muse-db", str(export), "--now", NOW, "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertFalse(out.exists())


class IncompleteTests(unittest.TestCase):
    def test_missing_input_exit2_no_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "digest.md"
            r = run_cli(str(Path(tmp) / "nope.json"), "--now", NOW, "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertFalse(out.exists())
            self.assertNotIn("# Fleet digest", r.stdout)

    def test_unparseable_input_exit2_no_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = write(tmp, "{not json")
            out = Path(tmp) / "digest.md"
            r = run_cli(str(snap), "--now", NOW, "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertFalse(out.exists())

    def test_empty_snapshot_exit2_no_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = write(tmp, {"jobs": []})
            out = Path(tmp) / "digest.md"
            r = run_cli(str(snap), "--now", NOW, "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertFalse(out.exists())

    def test_auditor_incomplete_dominates_exit2_no_out(self):
        # Unknown last-run status: the auditor marks the record INCOMPLETE,
        # so no digest may be produced even though another job is healthy.
        fixture = {"jobs": [
            {"id": "ok-job", "created_at": "2026-12-01T12:00:00+00:00",
             "enabled": True, "interval_seconds": 86400,
             "last_run": {"started_at": "2026-12-20T11:00:00+00:00", "status": "success"}},
            {"id": "mystery-job", "created_at": "2026-12-01T12:00:00+00:00",
             "enabled": True, "interval_seconds": 86400,
             "last_run": {"started_at": "2026-12-20T11:00:00+00:00", "status": "exploded"}},
        ]}
        with tempfile.TemporaryDirectory() as tmp:
            snap = write(tmp, fixture)
            out = Path(tmp) / "digest.md"
            r = run_cli(str(snap), "--now", NOW, "--out", str(out))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("INCOMPLETE", r.stdout + r.stderr)
            self.assertFalse(out.exists())


class JsonAndOutTests(unittest.TestCase):
    def test_json_parseable_and_consistent_with_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "digest.md"
            r = run_cli(str(ROOT / "examples" / "findings.json"), "--now", NOW,
                        "--json", "--out", str(out))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            data = json.loads(r.stdout)  # stdout is pure JSON
            self.assertEqual(data["verdict"], "FINDINGS")
            self.assertEqual(data["counts"]["enabled"], 3)
            self.assertEqual(data["counts"]["disabled"], 0)
            self.assertEqual(data["counts"]["findings"], 3)
            groups = data["findings"]
            total = sum(len(v) for v in groups.values())
            self.assertEqual(total, data["counts"]["findings"])
            self.assertEqual(len(groups["failed_or_cancelled"]), 1)
            self.assertEqual(len(groups["stale"]), 1)
            self.assertEqual(len(groups["never_ran"]), 1)
            # Markdown still went to the file, and matches the JSON counts
            md = out.read_text(encoding="utf-8")
            self.assertIn("# Fleet digest — FINDINGS", md)
            self.assertIn(f"- Findings: {data['counts']['findings']}", md)
            self.assertIn("`failing-job`", md)

    def test_out_writes_markdown_atomically_no_temp_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "digest.md"
            r = run_cli(str(ROOT / "examples" / "healthy.json"), "--now", NOW,
                        "--out", str(out))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("No findings.", out.read_text(encoding="utf-8"))
            leftovers = [p for p in Path(tmp).iterdir() if p.name != "digest.md"]
            self.assertEqual(leftovers, [])


class UsageTests(unittest.TestCase):
    def test_both_inputs_usage_error_exit2(self):
        snap = ROOT / "examples" / "healthy.json"
        r = run_cli(str(snap), "--from-muse-db", str(snap), "--now", NOW)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("# Fleet digest", r.stdout)

    def test_neither_input_usage_error_exit2(self):
        r = run_cli("--now", NOW)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("# Fleet digest", r.stdout)

    def test_stale_factor_passthrough(self):
        # With a huge stale factor the stale-job in findings.json is no
        # longer stale; the failed and never-ran findings remain.
        r = run_cli(str(ROOT / "examples" / "findings.json"), "--now", NOW,
                    "--stale-factor", "100")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("## Stale", r.stdout)
        self.assertIn("- Findings: 2", r.stdout)


class UnitTests(unittest.TestCase):
    def test_format_age(self):
        self.assertEqual(fd.format_age(45), "45s")
        self.assertEqual(fd.format_age(1800), "30m 0s")
        self.assertEqual(fd.format_age(3600 * 6 + 1800), "6h 30m")
        self.assertEqual(fd.format_age(86400 * 4 + 1800), "4d 0h 30m")


if __name__ == "__main__":
    unittest.main()
