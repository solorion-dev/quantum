"""Tests for snapshot_producer (stdlib unittest only, no network).

The bridge is faked through the run_bridge(tool, args) seam, so no
test touches the network or the real bridge.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import snapshot_producer as sp  # noqa: E402
import tracker_github_drift as drift  # noqa: E402


def envelope(payload, structured=True):
    if structured:
        return {"content": [{"type": "text", "text": json.dumps(payload)}],
                "structuredContent": payload, "isError": False}
    return {"content": [{"type": "text", "text": json.dumps(payload)}],
            "isError": False}


class EnvelopeParsingTests(unittest.TestCase):
    def test_structured_content_preferred(self):
        payload = {"ok": True, "items": [{"id": "TRK-1"}]}
        raw = json.dumps(envelope(payload))
        self.assertEqual(sp.parse_bridge_envelope(raw), payload)

    def test_content_text_fallback(self):
        payload = {"ok": True, "items": [{"id": "TRK-2"}]}
        raw = json.dumps(envelope(payload, structured=False))
        self.assertEqual(sp.parse_bridge_envelope(raw), payload)

    def test_structured_wins_over_divergent_text(self):
        env = envelope({"ok": True, "marker": "text"})
        env["structuredContent"] = {"ok": True, "marker": "structured"}
        self.assertEqual(
            sp.parse_bridge_envelope(json.dumps(env))["marker"],
            "structured")

    def test_malformed_json(self):
        with self.assertRaises(sp.ProducerError):
            sp.parse_bridge_envelope("{not json")

    def test_malformed_content_text(self):
        raw = json.dumps({"content": [{"type": "text", "text": "{nope"}]})
        with self.assertRaises(sp.ProducerError):
            sp.parse_bridge_envelope(raw)

    def test_envelope_without_payload(self):
        with self.assertRaises(sp.ProducerError):
            sp.parse_bridge_envelope(json.dumps({"content": []}))

    def test_bare_list_and_payload(self):
        self.assertEqual(sp.parse_bridge_envelope('[{"id": "TRK-1"}]'),
                         {"items": [{"id": "TRK-1"}]})
        self.assertEqual(sp.parse_bridge_envelope('{"ok": true}'),
                         {"ok": True})


class RefDiscoveryTests(unittest.TestCase):
    def repos(self, record):
        repos, refs = sp.discover_repos([record])
        return repos, refs

    def test_gh_prefix(self):
        repos, refs = self.repos(
            {"id": "TRK-1", "external_ref": "gh:owner/repo#7"})
        self.assertEqual(repos, ["owner/repo"])
        self.assertEqual(refs, 1)

    def test_github_prefix(self):
        repos, _ = self.repos(
            {"id": "TRK-1", "external_ref": "github:owner/repo#8"})
        self.assertEqual(repos, ["owner/repo"])

    def test_full_url(self):
        repos, _ = self.repos(
            {"id": "TRK-1",
             "links": ["https://github.com/owner/repo/issues/9"]})
        self.assertEqual(repos, ["owner/repo"])

    def test_plain_owner_repo_ref(self):
        repos, _ = self.repos(
            {"id": "TRK-1", "external_ref": "owner/repo#3"})
        self.assertEqual(repos, ["owner/repo"])

    def test_bare_ref_ignored_for_discovery(self):
        repos, refs = self.repos({"id": "TRK-1", "external_ref": "#42"})
        self.assertEqual(repos, [])
        self.assertEqual(refs, 1)  # a ref, but no repo is known

    def test_short_repo_ref_ignored_for_discovery(self):
        repos, _ = self.repos({"id": "TRK-1", "external_ref": "repo#5"})
        self.assertEqual(repos, [])

    def test_goal_ref_ignored(self):
        repos, refs = self.repos(
            {"id": "TRK-1", "external_ref": "goal_abc123"})
        self.assertEqual((repos, refs), ([], 0))

    def test_parity_with_drift_parser(self):
        # For unprefixed shapes the producer's discovery parse must
        # agree with the drift auditor's own extract_links.
        record = {"id": "TRK-1",
                  "links": ["https://github.com/o/r/pull/4", "o/r#5"],
                  "external_ref": "o/r#6"}
        self.assertEqual(sp.record_links_for_discovery(record),
                         drift.extract_links(record))

    def test_extra_repo_and_bad_extra_repo(self):
        repos, _ = sp.discover_repos([], ["extra/repo"])
        self.assertEqual(repos, ["extra/repo"])
        with self.assertRaises(sp.ProducerError):
            sp.discover_repos([], ["not-a-repo"])


class NormalizationTests(unittest.TestCase):
    def test_issue_and_pr_shapes(self):
        issue = sp.normalize_github_entry(
            {"number": 5, "state": "open", "title": "T"}, "o/r", "issue")
        self.assertEqual(issue, {"number": 5, "kind": "issue",
                                 "state": "open", "merged": False,
                                 "title": "T", "body": "", "repo": "o/r"})
        pr = sp.normalize_github_entry(
            {"number": "6", "state": "closed", "merged_at": "2026-01-01",
             "body": "B"}, "o/r", "pr")
        self.assertEqual(pr["number"], 6)
        self.assertEqual(pr["kind"], "pr")
        self.assertTrue(pr["merged"])

    def test_numberless_entry_is_incomplete(self):
        with self.assertRaises(sp.ProducerError):
            sp.normalize_github_entry({"title": "x"}, "o/r", "issue")


def fake_bridge_factory(tracker_items, github_by_repo, fail_tools=()):
    def run_bridge(tool, args):
        if tool in fail_tools:
            raise sp.ProducerError(f"bridge invocation failed for {tool}")
        if tool == "quantum_tracker_list":
            return {"ok": True, "items": tracker_items}
        repo = args["repo"]
        if tool == "quantum_github_list_issues":
            data = github_by_repo[repo]
            if isinstance(data, dict) and data.get("ok") is False:
                return data
            return {"ok": True, "repo": repo, "issues": data["issues"]}
        if tool == "quantum_github_list_pull_requests":
            data = github_by_repo[repo]
            if isinstance(data, dict) and data.get("ok") is False:
                return data
            return {"ok": True, "repo": repo,
                    "pull_requests": data["prs"]}
        raise AssertionError(tool)
    return run_bridge


TRACKER = [
    {"id": "TRK-0001", "status": "open",
     "links": ["https://github.com/o/r/issues/101"]},
    {"id": "TRK-0002", "status": "done", "github_pr": 102},
]
GITHUB = {"o/r": {
    "issues": [{"number": 101, "state": "open", "title": "Mirror",
                "body": "<!-- tracker:TRK-0001 -->"}],
    "prs": [{"number": 102, "state": "closed", "merged": True,
             "title": "Done PR"}],
}}


class EndToEndTests(unittest.TestCase):
    def run_main(self, tmp, **kw):
        tracker_out = str(Path(tmp) / "tracker.json")
        github_out = str(Path(tmp) / "github.json")
        rc = sp.main(["--tracker-out", tracker_out,
                      "--github-out", github_out] + kw.pop("argv", []),
                     run_bridge=kw["run_bridge"])
        return rc, Path(tracker_out), Path(github_out)

    def test_live_assembly_accepted_by_real_drift_auditor(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out = self.run_main(
                tmp, run_bridge=fake_bridge_factory(TRACKER, GITHUB))
            self.assertEqual(rc, 0)
            self.assertEqual(drift.main(["--tracker", str(t_out),
                                         "--github", str(g_out)]), 0)

    def test_check_mode_mirrors_drift_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, _, _ = self.run_main(
                tmp, argv=["--check"],
                run_bridge=fake_bridge_factory(TRACKER, GITHUB))
            self.assertEqual(rc, 0)  # IN_SYNC

    def test_offline_assembly_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw"
            raw.mkdir()
            (raw / "tracker.json").write_text(json.dumps(
                envelope({"ok": True, "items": TRACKER})))
            (raw / "o__r__issues.json").write_text(json.dumps(envelope(
                {"ok": True, "issues": GITHUB["o/r"]["issues"]})))
            (raw / "o__r__prs.json").write_text(json.dumps(envelope(
                {"ok": True, "pull_requests": GITHUB["o/r"]["prs"]})))
            t_out, g_out = Path(tmp) / "t.json", Path(tmp) / "g.json"
            rc = sp.main(["--tracker-raw", str(raw / "tracker.json"),
                          "--github-raw-dir", str(raw),
                          "--tracker-out", str(t_out),
                          "--github-out", str(g_out),
                          "--check"])
            self.assertEqual(rc, 0)
            self.assertEqual(drift.main(["--tracker", str(t_out),
                                         "--github", str(g_out)]), 0)

    def test_bridge_failure_exit2_no_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out = self.run_main(
                tmp, run_bridge=fake_bridge_factory(
                    TRACKER, GITHUB, fail_tools=("quantum_tracker_list",)))
            self.assertEqual(rc, 2)
            self.assertFalse(t_out.exists())
            self.assertFalse(g_out.exists())

    def test_no_installation_repo_exit2_named_no_files(self):
        bad = {"ok": False, "error": "no_installation_for_owner",
               "detail": "No Quantum AI App installation is registered "
                         "for owner \"dsect-net\"."}
        tracker = [{"id": "TRK-0009", "status": "done",
                    "external_ref": "gh:dsect-net/quantum#59"}]
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out = self.run_main(
                tmp, run_bridge=fake_bridge_factory(
                    tracker, {"dsect-net/quantum": bad}))
            self.assertEqual(rc, 2)
            self.assertFalse(t_out.exists())
            self.assertFalse(g_out.exists())
        # and the error names the repo + the known error code
        with self.assertRaises(sp.ProducerError) as ctx:
            sp.produce(fake_bridge_factory(tracker,
                                           {"dsect-net/quantum": bad}))
        self.assertIn("dsect-net/quantum", str(ctx.exception))
        self.assertIn("no_installation_for_owner", str(ctx.exception))

    def test_empty_tracker_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, _ = self.run_main(
                tmp, run_bridge=fake_bridge_factory([], {}))
            self.assertEqual(rc, 2)
            self.assertFalse(t_out.exists())

    def test_extra_repo_covers_orphan_discovery(self):
        # --repo includes a repo no tracker record references, so a
        # tracker: marker there can surface as an ORPHAN under --check.
        tracker = [{"id": "TRK-0001", "status": "open",
                    "external_ref": "gh:o/r#101"}]
        github = {
            "o/r": {"issues": [{"number": 101, "state": "open",
                                "title": "x"}], "prs": []},
            "x/y": {"issues": [{"number": 1, "state": "open",
                                "title": "tracker:TRK-9999"}], "prs": []},
        }
        with tempfile.TemporaryDirectory() as tmp:
            rc, _, _ = self.run_main(
                tmp, argv=["--repo", "x/y", "--check"],
                run_bridge=fake_bridge_factory(tracker, github))
            self.assertEqual(rc, 1)  # DRIFT (ORPHAN)


if __name__ == "__main__":
    unittest.main()
