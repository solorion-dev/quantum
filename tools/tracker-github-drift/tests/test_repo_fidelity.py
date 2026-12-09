"""Repo-fidelity tests for tracker-github-drift (stdlib unittest).

Regression coverage for the bug where a full-repo ref carrying a
``gh:`` / ``github:`` prefix (the form real Tracker ``external_ref``
values use, e.g. ``gh:dsect-net/quantum#59``) was parsed as a bare
``#N`` ref: the repo was lost in matching, so the ref could match a
same-number GitHub entry from a DIFFERENT repo and report a false
IN_SYNC (or miss a MISSING / STATE_DRIFT).

Like the main drift tests, every test drives the real CLI in a
subprocess against temp snapshot files.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parent.parent / "src"
       / "tracker_github_drift.py")

ALICE = "alice/proj"
BOB = "bob/other"


def trec(rid, status="open", **kw):
    r = {"id": rid, "status": status, "title": f"Title for {rid}"}
    r.update(kw)
    return r


def gh(number, kind="issue", state="open", **kw):
    e = {"number": number, "kind": kind, "state": state,
         "title": f"GitHub {number}"}
    e.update(kw)
    return e


class RepoFidelityCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def pair(self, tracker, github):
        t = self.dir / "tracker.json"
        g = self.dir / "github.json"
        t.write_text(json.dumps(tracker), encoding="utf-8")
        g.write_text(json.dumps(github), encoding="utf-8")
        return t, g

    def run_json(self, tracker, github):
        t, g = self.pair(tracker, github)
        proc = subprocess.run(
            [sys.executable, str(SRC), "--tracker", str(t),
             "--github", str(g), "--json"],
            capture_output=True, text=True, timeout=60)
        return proc, json.loads(proc.stdout)


class TestRepoFidelity(RepoFidelityCase):
    # 1 — full-repo gh: ref, snapshot holds only a DIFFERENT repo's
    # same-number entry: the ref is MISSING, never matched.
    def test_gh_ref_missing_when_only_other_repo_has_number(self):
        proc, payload = self.run_json(
            [trec("TRK-1001", external_ref=f"gh:{ALICE}#7")],
            [gh(7, repo=BOB)])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["verdict"], "DRIFT")
        self.assertEqual(len(payload["findings"]), 1)
        self.assertEqual(payload["findings"][0]["class"], "MISSING")
        self.assertEqual(payload["findings"][0]["tracker_id"],
                         "TRK-1001")
        self.assertEqual(payload["findings"][0]["github_number"], 7)

    # 2 — full-repo gh: ref matching its OWN repo's #7: matched, and
    # the state comparison proceeds (done tracker vs open github is
    # STATE_DRIFT, not MISSING and not IN_SYNC).
    def test_gh_ref_matches_own_repo_and_state_is_compared(self):
        proc, payload = self.run_json(
            [trec("TRK-1002", status="done",
                  external_ref=f"gh:{ALICE}#7")],
            [gh(7, repo=ALICE, state="open")])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["verdict"], "DRIFT")
        self.assertEqual(len(payload["findings"]), 1)
        self.assertEqual(payload["findings"][0]["class"],
                         "STATE_DRIFT")

    # 2b — same pairing with agreeing states is IN_SYNC.
    def test_gh_ref_own_repo_in_sync(self):
        proc, payload = self.run_json(
            [trec("TRK-1003", external_ref=f"gh:{ALICE}#7")],
            [gh(7, repo=ALICE, state="open")])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["verdict"], "IN_SYNC")

    # 3 — genuinely bare #7 keeps the preserved behaviour: it
    # matches a same-number entry in ANY repo.
    def test_bare_ref_still_matches_any_repo(self):
        proc, payload = self.run_json(
            [trec("TRK-1004", external_ref="#7")],
            [gh(7, repo=BOB, state="open")])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["verdict"], "IN_SYNC")

    # 4 — the github: prefix form behaves exactly like gh:, both
    # for the MISSING (wrong repo only) and the matched case.
    def test_github_prefix_behaves_like_gh(self):
        proc, payload = self.run_json(
            [trec("TRK-1005", external_ref=f"github:{ALICE}#7")],
            [gh(7, repo=BOB)])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "MISSING")

        proc, payload = self.run_json(
            [trec("TRK-1005", external_ref=f"github:{ALICE}#7")],
            [gh(7, repo=ALICE)])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["verdict"], "IN_SYNC")

    # 5 — mixed snapshot: BOTH repos have #7 (same kind) with
    # differing states. The full-repo ref must bind to its own
    # repo's entry: verdict follows alice/proj's state, and the
    # two-repo snapshot is NOT a duplicate INCOMPLETE.
    def test_mixed_snapshot_binds_to_own_repo(self):
        # alice/proj#7 closed agrees with a done tracker record;
        # bob/other#7 open would be STATE_DRIFT if wrongly matched.
        proc, payload = self.run_json(
            [trec("TRK-1006", status="done",
                  external_ref=f"gh:{ALICE}#7")],
            [gh(7, repo=ALICE, state="closed"),
             gh(7, repo=BOB, state="open")])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["verdict"], "IN_SYNC")

        # States swapped: now the own-repo entry drifts.
        proc, payload = self.run_json(
            [trec("TRK-1006", status="done",
                  external_ref=f"gh:{ALICE}#7")],
            [gh(7, repo=ALICE, state="open"),
             gh(7, repo=BOB, state="closed")])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["verdict"], "DRIFT")
        self.assertEqual(len(payload["findings"]), 1)
        self.assertEqual(payload["findings"][0]["class"],
                         "STATE_DRIFT")

    # 6 — prefix is case-insensitive and the repo compare is
    # case-insensitive, as with unprefixed refs.
    def test_gh_prefix_and_repo_case_insensitive(self):
        proc, payload = self.run_json(
            [trec("TRK-1007", external_ref="GH:Alice/Proj#7")],
            [gh(7, repo="alice/proj")])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["verdict"], "IN_SYNC")

    # 7 — repo-aware duplicate check still fires for two entries
    # that are the same (repo, number, kind).
    def test_same_repo_duplicate_still_incomplete(self):
        proc, payload = self.run_json(
            [trec("TRK-1008", external_ref=f"gh:{ALICE}#7")],
            [gh(7, repo=ALICE), gh(7, repo=ALICE)])
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")

    # 8 — the prefixed form inside a links list entry (not just
    # external_ref) carries its repo too.
    def test_gh_ref_in_links_list(self):
        proc, payload = self.run_json(
            [trec("TRK-1009", links=[f"gh:{ALICE}#7"])],
            [gh(7, repo=BOB)])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["findings"][0]["class"], "MISSING")


if __name__ == "__main__":
    unittest.main()
