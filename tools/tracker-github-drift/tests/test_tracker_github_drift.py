"""Tests for tracker-github-drift (stdlib unittest only).

Every test drives the real CLI in a subprocess so exit codes, human
output, and JSON output are exercised exactly as a run would use
them.  Fixtures are written to a temp dir; the tool is read-only.
The shipped examples are combined {"tracker": [...], "github": [...]}
objects; the tests split them into two temp files themselves.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parent.parent / "src"
       / "tracker_github_drift.py")
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
REPO = "solorion-dev/quantum"


def trec(rid, status="open", **kw):
    r = {"id": rid, "status": status, "title": f"Title for {rid}"}
    r.update(kw)
    return r


def gh(number, kind="issue", state="open", **kw):
    e = {"number": number, "kind": kind, "state": state,
         "title": f"GitHub {number}"}
    e.update(kw)
    return e


class DriftCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        p = self.dir / name
        p.write_text(content, encoding="utf-8")
        return p

    def pair(self, tracker, github, tname="tracker.json", gname="github.json",
             twrap=None, gwrap=None):
        tdata = {twrap: tracker} if twrap else tracker
        gdata = {gwrap: github} if gwrap else github
        t = self.write(tname, json.dumps(tdata))
        g = self.write(gname, json.dumps(gdata))
        return t, g

    def run_cli(self, tracker, github, *extra):
        return subprocess.run(
            [sys.executable, str(SRC), "--tracker", str(tracker),
             "--github", str(github), *extra],
            capture_output=True, text=True, timeout=60)

    def run_json(self, tracker, github, *extra):
        proc = self.run_cli(tracker, github, "--json", *extra)
        return proc, json.loads(proc.stdout)

    def split_example(self, name):
        data = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
        return self.pair(data["tracker"], data["github"],
                         tname=f"{name}.tracker", gname=f"{name}.github")


class TestInSync(DriftCase):
    # 1 — matching open issue: IN_SYNC, exit 0, verdict first line
    def test_in_sync_exit_0(self):
        t, g = self.pair(
            [trec("TRK-0001", links=[f"https://github.com/{REPO}/issues/1"])],
            [gh(1, repo=REPO)])
        proc = self.run_cli(t, g)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.splitlines()[0], "VERDICT: IN_SYNC")

    # 2 — done tracker + closed merged PR is in sync
    def test_done_closed_merged_pr_in_sync(self):
        t, g = self.pair([trec("TRK-0002", status="done", github_pr=2)],
                         [gh(2, kind="pr", state="closed", merged=True)])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 3 — wrapped shapes: tracker object items, github object issues
    def test_wrapped_shapes(self):
        t, g = self.pair([trec("TRK-0003", external_ref="#3")], [gh(3)],
                         twrap="items", gwrap="issues")
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 4 — links entry as object with kind/url fields
    def test_object_link_entry(self):
        t, g = self.pair(
            [trec("TRK-0004", links=[{"kind": "pr",
                                      "url": f"https://github.com/{REPO}/pull/4"}])],
            [gh(4, kind="pr")])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 5 — github_issue as int
    def test_github_issue_int(self):
        t, g = self.pair([trec("TRK-0005", github_issue=5)], [gh(5)])
        self.assertEqual(self.run_cli(t, g).returncode, 0)


class TestFindings(DriftCase):
    # 6 — MISSING: linked item absent from the github snapshot
    def test_missing(self):
        t, g = self.pair([trec("TRK-0010", external_ref=f"{REPO}#10")],
                         [gh(11)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["verdict"], "DRIFT")
        self.assertEqual(payload["findings"][0]["class"], "MISSING")
        self.assertEqual(payload["findings"][0]["tracker_id"], "TRK-0010")
        self.assertEqual(payload["findings"][0]["github_number"], 10)

    # 7 — STATE_DRIFT: done in tracker, open on github (the close gap)
    def test_state_drift_done_vs_open(self):
        t, g = self.pair([trec("TRK-0011", status="done", github_issue=11)],
                         [gh(11, state="open")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "STATE_DRIFT")

    # 8 — STATE_DRIFT: open in tracker, closed on github
    def test_state_drift_open_vs_closed(self):
        t, g = self.pair(
            [trec("TRK-0012", status="in_progress", github_issue=12)],
            [gh(12, state="closed")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "STATE_DRIFT")

    # 9 — STATE_DRIFT: open tracker status + merged PR (even if the
    # PR snapshot still says open)
    def test_state_drift_open_vs_merged_pr(self):
        t, g = self.pair([trec("TRK-0013", status="todo", github_pr=13)],
                         [gh(13, kind="pr", state="open", merged=True)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "STATE_DRIFT")

    # 10 — done-set spellings: completed / cancelled also drift vs open
    def test_done_set_spellings(self):
        for status in ("completed", "cancelled", "Closed"):
            t, g = self.pair([trec("TRK-0014", status=status,
                                   github_issue=14)], [gh(14)])
            proc, payload = self.run_json(t, g)
            self.assertEqual(proc.returncode, 1, status)
            self.assertEqual(payload["findings"][0]["class"],
                             "STATE_DRIFT", status)

    # 11 — ORPHAN via HTML-comment marker in the body
    def test_orphan_html_marker(self):
        t, g = self.pair(
            [trec("TRK-0015", github_issue=15)],
            [gh(15, body="Mirror of <!-- tracker:TRK-9998 --> thanks")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        orphans = [f for f in payload["findings"] if f["class"] == "ORPHAN"]
        self.assertEqual(len(orphans), 1)
        self.assertEqual(orphans[0]["tracker_id"], "TRK-9998")
        self.assertEqual(orphans[0]["github_number"], 15)

    # 12 — ORPHAN via plain "tracker:TRK-####" text in the title
    def test_orphan_plain_text_marker(self):
        t, g = self.pair([trec("TRK-0016")],
                         [gh(16, title="tracker:TRK-9997 mirror")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "ORPHAN")

    # 13 — marker naming a PRESENT tracker id is not an orphan
    def test_marker_for_present_id_not_orphan(self):
        t, g = self.pair(
            [trec("TRK-0017", github_issue=17)],
            [gh(17, body="<!-- tracker:TRK-0017 -->")])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 14 — DUPLICATE_LINK: two records, one github item, reported once
    def test_duplicate_link(self):
        t, g = self.pair(
            [trec("TRK-0018", external_ref=f"{REPO}#18"),
             trec("TRK-0019",
                  links=[f"https://github.com/{REPO}/issues/18"])],
            [gh(18, repo=REPO)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        dups = [f for f in payload["findings"]
                if f["class"] == "DUPLICATE_LINK"]
        self.assertEqual(len(dups), 1)
        self.assertIn("TRK-0018", dups[0]["detail"])
        self.assertIn("TRK-0019", dups[0]["detail"])
        self.assertEqual(dups[0]["github_number"], 18)

    # 15 — the same record linking an item twice is NOT a duplicate
    def test_same_record_twice_not_duplicate(self):
        t, g = self.pair(
            [trec("TRK-0020", external_ref="#20",
                  links=[f"https://github.com/{REPO}/issues/20"])],
            [gh(20, repo=REPO)])
        proc, payload = self.run_json(t, g)
        classes = [f["class"] for f in payload["findings"]]
        self.assertNotIn("DUPLICATE_LINK", classes)


class TestLinkParsing(DriftCase):
    # 16 — bare #N ref is kind-agnostic: matches a PR
    def test_bare_ref_matches_pr(self):
        t, g = self.pair([trec("TRK-0030", external_ref="#30")],
                         [gh(30, kind="pr")])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 17 — bare #N ref is kind-agnostic: matches an issue
    def test_bare_ref_matches_issue(self):
        t, g = self.pair([trec("TRK-0031", external_ref="#31")], [gh(31)])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 18 — kind-specific ref does NOT match the other kind -> MISSING
    def test_kind_mismatch_is_missing(self):
        t, g = self.pair([trec("TRK-0032", github_issue=32)],
                         [gh(32, kind="pr")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "MISSING")

    # 19 — repo mismatch -> MISSING (full owner/repo must agree)
    def test_repo_mismatch_is_missing(self):
        t, g = self.pair(
            [trec("TRK-0033",
                  links=[f"https://github.com/{REPO}/issues/33"])],
            [gh(33, repo="someone-else/other")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "MISSING")

    # 20 — short repo name agrees with a full github repo name
    def test_short_repo_matches_full(self):
        t, g = self.pair([trec("TRK-0034", external_ref="quantum#34")],
                         [gh(34, repo=REPO)])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 21 — full link repo accepted when the github entry has no repo
    def test_full_ref_matches_repoless_entry(self):
        t, g = self.pair(
            [trec("TRK-0035",
                  links=[f"https://github.com/{REPO}/issues/35"])],
            [gh(35)])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 22 — unknown tracker status: state check skipped, no drift
    def test_unknown_status_skipped(self):
        t, g = self.pair(
            [trec("TRK-0036", status="limbo", github_issue=36)],
            [gh(36, state="closed")])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["verdict"], "IN_SYNC")


class TestIncomplete(DriftCase):
    # 23 — missing tracker file: INCOMPLETE exit 2
    def test_missing_file(self):
        _, g = self.pair([trec("TRK-0040")], [gh(40)])
        proc = self.run_cli(self.dir / "nope.json", g)
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(proc.stdout.startswith("VERDICT: INCOMPLETE"))

    # 24 — unparseable JSON: INCOMPLETE exit 2
    def test_unparseable_json(self):
        t = self.write("bad.json", "{not json")
        _, g = self.pair([trec("TRK-0041")], [gh(41)])
        proc = self.run_cli(t, g)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("INCOMPLETE", proc.stdout)

    # 25 — empty tracker snapshot: INCOMPLETE (never IN_SYNC)
    def test_empty_tracker_incomplete(self):
        t, g = self.pair([], [gh(42)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")

    # 26 — empty github snapshot: INCOMPLETE
    def test_empty_github_incomplete(self):
        t, g = self.pair([trec("TRK-0043")], [])
        self.assertEqual(self.run_cli(t, g).returncode, 2)

    # 27 — duplicate tracker ids: INCOMPLETE, id named
    def test_duplicate_tracker_ids_incomplete(self):
        t, g = self.pair([trec("TRK-0044"), trec("TRK-0044")], [gh(44)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")
        self.assertIn("TRK-0044", proc.stdout)

    # 28 — duplicate (number, kind) in github snapshot: INCOMPLETE
    def test_duplicate_github_entries_incomplete(self):
        t, g = self.pair([trec("TRK-0045")], [gh(45), gh(45)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")

    # 29 — same number, different kind is NOT a duplicate
    def test_same_number_different_kind_ok(self):
        t, g = self.pair([trec("TRK-0046", github_issue=46)],
                         [gh(46), gh(46, kind="pr", state="closed")])
        self.assertEqual(self.run_cli(t, g).returncode, 0)

    # 30 — tracker record without an id: INCOMPLETE
    def test_tracker_record_without_id_incomplete(self):
        t, g = self.pair([{"status": "open", "title": "no id"}], [gh(47)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")

    # 31 — github entry without a number: INCOMPLETE
    def test_github_entry_without_number_incomplete(self):
        t, g = self.pair([trec("TRK-0048")],
                         [{"kind": "issue", "state": "open"}])
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")

    # 32 — wrong snapshot shape: INCOMPLETE
    def test_wrong_shape_incomplete(self):
        t = self.write("obj.json", json.dumps({"hello": "world"}))
        _, g = self.pair([trec("TRK-0049")], [gh(49)])
        self.assertEqual(self.run_cli(t, g).returncode, 2)

    # 33 — usage error (missing CLI args): exit 2, NO verdict line
    def test_usage_error_no_verdict(self):
        proc = subprocess.run([sys.executable, str(SRC)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("VERDICT", proc.stdout + proc.stderr)


class TestOutputAndSafety(DriftCase):
    # 34 — JSON shape on DRIFT: verdict, findings fields, counts keys
    def test_json_shape(self):
        t, g = self.pair([trec("TRK-0050", status="done", github_issue=50)],
                         [gh(50)])
        proc, payload = self.run_json(t, g)
        self.assertEqual(payload["verdict"], "DRIFT")
        self.assertEqual(payload["counts"],
                         {"tracker_records": 1, "github_items": 1,
                          "linked": 1, "findings": 1})
        finding = payload["findings"][0]
        self.assertEqual(set(finding),
                         {"class", "tracker_id", "github_number", "detail"})

    # 35 — human output: verdict line, finding lines, counts line last
    def test_human_output_shape(self):
        t, g = self.pair([trec("TRK-0051", status="done", github_issue=51)],
                         [gh(51)])
        proc = self.run_cli(t, g)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(lines[0], "VERDICT: DRIFT")
        self.assertIn("STATE_DRIFT", lines[1])
        self.assertTrue(lines[-1].startswith("counts:"))

    # 36 — read-only: both input files' bytes and mtimes unchanged
    def test_inputs_not_modified(self):
        t, g = self.pair([trec("TRK-0052", status="done", github_issue=52)],
                         [gh(52)])
        before = {}
        for p in (t, g):
            before[p] = (hashlib.sha256(p.read_bytes()).hexdigest(),
                         os.stat(p).st_mtime_ns)
        self.run_cli(t, g)
        self.run_cli(t, g, "--json")
        for p, (digest, mtime) in before.items():
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),
                             digest)
            self.assertEqual(os.stat(p).st_mtime_ns, mtime)

    # 37 — shipped in-sync example: IN_SYNC exit 0
    def test_example_in_sync(self):
        t, g = self.split_example("in-sync.json")
        proc = self.run_cli(t, g)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.startswith("VERDICT: IN_SYNC"))

    # 38 — shipped drift example: DRIFT exit 1 with exactly the four
    # finding classes, at least once each
    def test_example_drift_all_four_classes(self):
        t, g = self.split_example("drift.json")
        proc, payload = self.run_json(t, g)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["verdict"], "DRIFT")
        classes = {f["class"] for f in payload["findings"]}
        self.assertEqual(classes, {"MISSING", "STATE_DRIFT", "ORPHAN",
                                   "DUPLICATE_LINK"})


if __name__ == "__main__":
    unittest.main()
