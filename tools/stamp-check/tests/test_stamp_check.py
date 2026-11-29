import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parents[1] / "src" / "stamp_check.py"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args],
                   check=True, capture_output=True, text=True)


def make_repo(root: Path, stamp_text: str, name: str = "version.json") -> Path:
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Stamp Check Test")
    (repo / name).write_text(stamp_text, encoding="utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", "stamp")
    return repo


def stamp(version: str) -> str:
    return json.dumps({"version": version}) + "\n"


class StampCheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(SRC), *map(str, args)],
            capture_output=True, text=True)

    def test_verified_basic(self):
        repo = make_repo(self.root, stamp("1.2.3"))
        r = self.run_tool("--repo", repo)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("VERDICT: VERIFIED", r.stdout)

    def test_verified_with_matching_expect(self):
        repo = make_repo(self.root, stamp("v2026.11.29.1-stable"))
        r = self.run_tool("--repo", repo, "--expect", "v2026.11.29.1-stable")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("VERDICT: VERIFIED", r.stdout)

    def test_verified_with_matching_source(self):
        repo = make_repo(self.root, stamp("2.0.0"))
        source = self.root / "source-version.json"
        source.write_text(stamp("2.0.0"), encoding="utf-8")
        r = self.run_tool("--repo", repo, "--source", source)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("VERDICT: VERIFIED", r.stdout)

    def test_worktree_newer_than_head_is_stale(self):
        # The Nov 28 shape: .3 committed, .6 on disk but never committed.
        repo = make_repo(self.root, stamp("v2026.11.28.3-stable"))
        (repo / "version.json").write_text(
            stamp("v2026.11.28.6-stable"), encoding="utf-8")
        r = self.run_tool("--repo", repo)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("VERDICT: STALE", r.stdout)
        self.assertIn("v2026.11.28.3-stable", r.stdout)
        self.assertIn("v2026.11.28.6-stable", r.stdout)

    def test_head_differs_from_expect_is_stale(self):
        repo = make_repo(self.root, stamp("v2026.11.28.3-stable"))
        r = self.run_tool("--repo", repo, "--expect", "v2026.11.28.6-stable")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("VERDICT: STALE", r.stdout)

    def test_source_differs_from_head_is_stale(self):
        repo = make_repo(self.root, stamp("1.0.0"))
        source = self.root / "source-version.json"
        source.write_text(stamp("1.0.1"), encoding="utf-8")
        r = self.run_tool("--repo", repo, "--source", source)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("VERDICT: STALE", r.stdout)

    def test_missing_repo_is_incomplete(self):
        r = self.run_tool("--repo", self.root / "does-not-exist")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_non_git_dir_is_incomplete(self):
        plain = self.root / "plain"
        plain.mkdir()
        (plain / "version.json").write_text(stamp("1.0.0"), encoding="utf-8")
        r = self.run_tool("--repo", plain)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_file_absent_at_head_is_incomplete(self):
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "test@example.invalid")
        git(repo, "config", "user.name", "Stamp Check Test")
        (repo / "README.txt").write_text("no stamp here\n", encoding="utf-8")
        git(repo, "add", "README.txt")
        git(repo, "commit", "-q", "-m", "no stamp")
        # version.json exists on disk but was never committed.
        (repo / "version.json").write_text(stamp("1.0.0"), encoding="utf-8")
        r = self.run_tool("--repo", repo)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_json_without_version_key_is_incomplete(self):
        repo = make_repo(self.root, json.dumps({"name": "quantum-ui"}) + "\n")
        r = self.run_tool("--repo", repo)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_plain_text_stamp_works(self):
        repo = make_repo(self.root, "v2026.11.28.6-stable\n",
                         name=".version-state")
        r = self.run_tool("--repo", repo, "--file", ".version-state",
                          "--expect", "v2026.11.28.6-stable")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("VERDICT: VERIFIED", r.stdout)

    def test_missing_source_file_is_incomplete(self):
        repo = make_repo(self.root, stamp("1.0.0"))
        r = self.run_tool("--repo", repo, "--source", self.root / "nope.json")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_json_output_shape(self):
        repo = make_repo(self.root, stamp("3.1.4"))
        r = self.run_tool("--repo", repo, "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["verdict"], "VERIFIED")
        self.assertEqual(data["versions"]["head"], "3.1.4")
        self.assertEqual(data["versions"]["worktree"], "3.1.4")
        self.assertTrue(data["checks"])

    def test_usage_error_exit2_no_verdict(self):
        r = self.run_tool()  # missing required --repo
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("VERDICT:", r.stdout)


if __name__ == "__main__":
    unittest.main()
