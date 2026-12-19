import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from first_live_run_check import evaluate  # noqa: E402

SRC = Path(__file__).resolve().parent.parent / "src" / "first_live_run_check.py"

BASE = {
    "job": "example-backup",
    "expected_window": {"not_before": "2026-12-19T03:00:00-05:00",
                        "not_after": "2026-12-19T04:00:00-05:00"},
    "run": {"started_at": "2026-12-19T03:31:57-05:00",
            "finished_at": "2026-12-19T03:34:27-05:00",
            "result": "success", "exit_code": 0},
    "artifacts": [{"path": "/srv/backup-20261219", "exists": True,
                   "size_bytes": 2800000000, "min_size_bytes": 1000000}],
    "survival": {"checked_at": "2026-12-19T09:39:00-05:00",
                 "min_survival_seconds": 3600},
}


def ev(snap):
    return evaluate(copy.deepcopy(snap))


class VerdictTests(unittest.TestCase):
    def test_verified(self):
        v, c, _ = ev(BASE)
        self.assertEqual((v, c), ("VERIFIED", 0))

    def test_failed_result(self):
        s = copy.deepcopy(BASE); s["run"]["result"] = "failure"
        v, c, r = ev(s); self.assertEqual((v, c), ("FAILED", 1)); self.assertTrue(r["failures"])

    def test_failed_exit_code(self):
        s = copy.deepcopy(BASE); s["run"]["exit_code"] = 1
        self.assertEqual(ev(s)[:2], ("FAILED", 1))

    def test_started_outside_window(self):
        s = copy.deepcopy(BASE); s["run"]["started_at"] = "2026-12-19T05:00:00-05:00"
        s["run"]["finished_at"] = "2026-12-19T05:02:00-05:00"
        self.assertEqual(ev(s)[:2], ("FAILED", 1))

    def test_missing_artifact_is_failed(self):
        s = copy.deepcopy(BASE); s["artifacts"][0]["exists"] = False
        self.assertEqual(ev(s)[:2], ("FAILED", 1))

    def test_undersized_artifact_is_failed(self):
        s = copy.deepcopy(BASE); s["artifacts"][0]["size_bytes"] = 10
        self.assertEqual(ev(s)[:2], ("FAILED", 1))

    def test_missing_run_is_incomplete(self):
        s = copy.deepcopy(BASE); del s["run"]
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_empty_artifacts_is_incomplete(self):
        s = copy.deepcopy(BASE); s["artifacts"] = []
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_naive_timestamp_is_incomplete(self):
        s = copy.deepcopy(BASE); s["run"]["started_at"] = "2026-12-19T03:31:57"
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_finished_before_started_is_incomplete(self):
        s = copy.deepcopy(BASE); s["run"]["finished_at"] = "2026-12-19T03:00:00-05:00"
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_survival_not_elapsed_is_incomplete_not_verified(self):
        s = copy.deepcopy(BASE); s["survival"]["checked_at"] = "2026-12-19T03:40:00-05:00"
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_no_survival_block_still_verifiable(self):
        s = copy.deepcopy(BASE); del s["survival"]
        self.assertEqual(ev(s)[:2], ("VERIFIED", 0))

    def test_no_result_and_no_exit_is_incomplete(self):
        s = copy.deepcopy(BASE); del s["run"]["result"]; del s["run"]["exit_code"]
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_exit_only_run_verifies(self):
        s = copy.deepcopy(BASE); del s["run"]["result"]
        self.assertEqual(ev(s)[:2], ("VERIFIED", 0))

    def test_duplicate_artifact_paths_incomplete(self):
        s = copy.deepcopy(BASE); s["artifacts"].append(dict(s["artifacts"][0]))
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_missing_size_for_present_artifact_incomplete(self):
        s = copy.deepcopy(BASE); del s["artifacts"][0]["size_bytes"]
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_inverted_window_incomplete(self):
        s = copy.deepcopy(BASE)
        s["expected_window"] = {"not_before": "2026-12-19T04:00:00-05:00",
                                "not_after": "2026-12-19T03:00:00-05:00"}
        self.assertEqual(ev(s)[:2], ("INCOMPLETE", 2))

    def test_zulu_timestamps_parse(self):
        s = copy.deepcopy(BASE)
        s["run"]["started_at"] = "2026-12-19T08:31:57Z"
        s["run"]["finished_at"] = "2026-12-19T08:34:27Z"
        s["survival"]["checked_at"] = "2026-12-19T14:39:00Z"
        self.assertEqual(ev(s)[:2], ("VERIFIED", 0))

    def test_incomplete_dominates_observed_failure(self):
        # Inverted window (contradictory) + a missing artifact (failure):
        # no verdict may be recorded — INCOMPLETE, failures still listed.
        s = copy.deepcopy(BASE)
        s["expected_window"] = {"not_before": "2026-12-19T04:00:00-05:00",
                                "not_after": "2026-12-19T03:00:00-05:00"}
        s["artifacts"][0]["exists"] = False
        v, c, r = ev(s)
        self.assertEqual((v, c), ("INCOMPLETE", 2))
        self.assertTrue(r["failures"])

    def test_non_object_snapshot_incomplete(self):
        self.assertEqual(evaluate([1, 2])[:2], ("INCOMPLETE", 2))


class CliTests(unittest.TestCase):
    def _run(self, snap_obj, tmp):
        p = Path(tmp) / "snap.json"
        p.write_text(json.dumps(snap_obj) if not isinstance(snap_obj, str) else snap_obj)
        return subprocess.run([sys.executable, str(SRC), str(p), "--json"],
                              capture_output=True, text=True)

    def test_cli_verified(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            r = self._run(BASE, t)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(json.loads(r.stdout)["verdict"], "VERIFIED")

    def test_cli_unparseable_file_incomplete(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            r = self._run("{not json", t)
            self.assertEqual(r.returncode, 2)

    def test_cli_missing_file_incomplete(self):
        r = subprocess.run([sys.executable, str(SRC), "/nonexistent.json"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
