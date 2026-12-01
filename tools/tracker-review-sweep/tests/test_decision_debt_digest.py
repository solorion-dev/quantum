"""Tests for decision-debt-digest (v4; stdlib unittest only).

Every test drives the real CLI in a subprocess so exit codes,
Markdown output, and JSON output are exercised exactly as a run
would use them.  Fixtures are written to a temp dir; the tool is
read-only.  The v1–v3 sweep suite lives in
test_tracker_review_sweep.py and is untouched by this file.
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

SRC = Path(__file__).resolve().parent.parent / "src" / "decision_debt_digest.py"
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

NOW = "2026-12-01T12:00:00+00:00"
OLD = "2026-10-05T12:00:00+00:00"      # 57 days before NOW
MID = "2026-10-20T12:00:00+00:00"      # 42 days before NOW
YOUNG = "2026-11-29T12:00:00+00:00"    # 2 days before NOW


def rec(rid, status="in_review", updated=OLD, title=None, **kw):
    r = {
        "id": rid,
        "status": status,
        "title": title if title is not None else f"Title for {rid}",
        "updated_at": updated,
        "created_at": updated,
    }
    r.update(kw)
    return r


class DigestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        p = self.dir / name
        p.write_text(content, encoding="utf-8")
        return p

    def snap(self, records, name="snap.json"):
        return self.write(name, json.dumps(records))

    def run_cli(self, snapshot, *extra):
        return subprocess.run(
            [sys.executable, str(SRC), str(snapshot), "--now", NOW, *extra],
            capture_output=True, text=True, timeout=60,
        )

    def run_json(self, snapshot, *extra):
        proc = self.run_cli(snapshot, "--json", *extra)
        return proc, json.loads(proc.stdout)


class TestDigestContent(DigestCase):
    # 1 — summary counts on the shipped digest example: examined 5,
    # 2 stale in-review, 1 stale blocked, 3 total, oldest 57.0
    def test_summary_counts_on_example(self):
        proc, payload = self.run_json(EXAMPLES / "digest.json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload["verdict"], "STALE")
        summary = payload["summary"]
        self.assertEqual(summary["examined"], 5)
        self.assertEqual(summary["stale_in_review"], 2)
        self.assertEqual(summary["stale_blocked"], 1)
        self.assertEqual(summary["total_stale"], 3)
        self.assertEqual(summary["oldest_age_days"], 57.0)

    # 2 — Markdown summary line + title carry the same numbers and date
    def test_markdown_summary_line(self):
        proc = self.run_cli(EXAMPLES / "digest.json")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("# Decision debt digest — 2026-12-01", proc.stdout)
        self.assertIn("Examined 5 records: 2 stale in review, "
                      "1 stale blocked, 3 total stale", proc.stdout)
        self.assertIn("Oldest stale: 57.0 days.", proc.stdout)

    # 3 — top-N limit: --limit 2 trims the top list but the
    # by-assignee section still lists every stale record
    def test_top_limit(self):
        proc, payload = self.run_json(EXAMPLES / "digest.json",
                                      "--limit", "2")
        self.assertEqual([e["id"] for e in payload["top"]],
                         ["TRK-0931", "TRK-0933"])
        all_ids = [i for g in payload["by_assignee"].values()
                   for i in g["ids"]]
        self.assertEqual(sorted(all_ids),
                         ["TRK-0931", "TRK-0932", "TRK-0933"])
        md = self.run_cli(EXAMPLES / "digest.json", "--limit", "2")
        top_section = md.stdout.split("## By assignee")[0]
        self.assertNotIn("TRK-0932", top_section)
        self.assertIn("TRK-0932", md.stdout)

    # 4 — ordering: age descending; equal ages tie-break by id ascending
    def test_ordering_and_tiebreak(self):
        s = self.snap([
            rec("TRK-0103", updated=MID),
            rec("TRK-0101", updated=MID),
            rec("TRK-0102", updated=OLD),
        ])
        proc, payload = self.run_json(s)
        self.assertEqual([e["id"] for e in payload["top"]],
                         ["TRK-0102", "TRK-0101", "TRK-0103"])

    # 5 — by-assignee grouping: counts + ids oldest-first per group,
    # and the 'unassigned' group is LAST even when its record is the
    # oldest overall and another assignee sorts after it alphabetically
    def test_by_assignee_grouping_unassigned_last(self):
        s = self.snap([
            rec("TRK-0201", updated=OLD),  # unassigned, oldest
            rec("TRK-0202", updated=MID, assignee="zoe"),
            rec("TRK-0203", updated="2026-10-25T12:00:00+00:00",
                assignee="zoe"),  # 37 days — zoe's second, younger stale
            rec("TRK-0204", updated=OLD, assignee="amy"),
        ])
        proc, payload = self.run_json(s)
        groups = payload["by_assignee"]
        self.assertEqual(list(groups)[-1], "unassigned")
        self.assertEqual(groups["unassigned"]["ids"], ["TRK-0201"])
        self.assertEqual(groups["zoe"]["count"], 2)
        self.assertEqual(groups["zoe"]["ids"], ["TRK-0202", "TRK-0203"])
        md = self.run_cli(s)
        self.assertGreater(md.stdout.rindex("### unassigned"),
                           md.stdout.rindex("### zoe"))

    # 6 — stale blocked with no blocker named is flagged
    # NO BLOCKER NAMED in both the top list and the by-assignee section
    def test_blocked_no_blocker_named_flag(self):
        proc = self.run_cli(EXAMPLES / "digest.json")
        self.assertEqual(proc.stdout.count("NO BLOCKER NAMED"), 2)
        proc2, payload = self.run_json(EXAMPLES / "digest.json")
        blocked = [e for e in payload["top"]
                   if e["status_class"] == "blocked"][0]
        self.assertFalse(blocked["blocker_named"])

    # 7 — a stale-but-linked in-review record is excluded everywhere
    def test_linked_record_excluded(self):
        proc = self.run_cli(EXAMPLES / "digest.json")
        self.assertNotIn("TRK-0935", proc.stdout)
        proc2, payload = self.run_json(EXAMPLES / "digest.json")
        self.assertEqual(payload["summary"]["total_stale"], 3)

    # 8 — shipped example: exact Markdown output matches
    # examples/digest-expected.md byte for byte
    def test_shipped_example_exact_output(self):
        expected = (EXAMPLES / "digest-expected.md").read_text(
            encoding="utf-8")
        proc = self.run_cli(EXAMPLES / "digest.json")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, expected)


class TestDigestDiscipline(DigestCase):
    # 9 — clean snapshot: exit 0, digest still produced and says so
    def test_clean_snapshot_exit0_digest_produced(self):
        s = self.snap([rec("TRK-0301", updated=YOUNG)])
        proc = self.run_cli(s)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("# Decision debt digest", proc.stdout)
        self.assertIn("no stale records", proc.stdout)
        proc2, payload = self.run_json(s)
        self.assertEqual(payload["verdict"], "CLEAN")
        self.assertEqual(payload["summary"]["total_stale"], 0)
        self.assertIsNone(payload["summary"]["oldest_age_days"])

    # 10 — missing snapshot: exit 2, NO digest produced
    def test_missing_snapshot_exit2_no_digest(self):
        proc = self.run_cli(self.dir / "nope.json")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("# Decision debt digest", proc.stdout)
        self.assertIn("INCOMPLETE", proc.stdout)

    # 11 — duplicate ids: exit 2, no digest verdict claimed in JSON
    def test_duplicate_ids_exit2(self):
        s = self.snap([rec("TRK-0302"), rec("TRK-0302")])
        proc, payload = self.run_json(s)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(payload["verdict"], "INCOMPLETE")
        self.assertNotIn("summary", payload)

    # 12 — --json shape: summary / top / by_assignee all present with
    # the documented fields
    def test_json_shape(self):
        proc, payload = self.run_json(EXAMPLES / "digest.json")
        for key in ("verdict", "as_of", "threshold_days", "summary",
                    "top", "by_assignee"):
            self.assertIn(key, payload)
        entry = payload["top"][0]
        for key in ("id", "age_days", "status_class", "assignee", "title"):
            self.assertIn(key, entry)
        group = payload["by_assignee"]["alice"]
        self.assertEqual(group["count"], 1)
        self.assertEqual(group["ids"], ["TRK-0931"])

    # 13 — --out writes the Markdown to the file; stdout carries only
    # the note; with --json the JSON still goes to stdout
    def test_out_behavior(self):
        s = self.snap([rec("TRK-0303")])
        out = self.dir / "digest.md"
        proc = self.run_cli(s, "--out", str(out))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(out.exists())
        file_text = out.read_text(encoding="utf-8")
        self.assertIn("# Decision debt digest", file_text)
        self.assertIn("TRK-0303", file_text)
        self.assertNotIn("# Decision debt digest", proc.stdout)
        self.assertIn("Wrote digest to", proc.stdout)
        # the file content equals what stdout would have carried
        plain = self.run_cli(s)
        self.assertEqual(file_text, plain.stdout)
        # --json + --out: JSON to stdout, Markdown still to the file
        out2 = self.dir / "digest2.md"
        proc2 = self.run_cli(s, "--json", "--out", str(out2))
        payload = json.loads(proc2.stdout)
        self.assertEqual(payload["summary"]["total_stale"], 1)
        self.assertIn("# Decision debt digest",
                      out2.read_text(encoding="utf-8"))

    # 14 — v3 --details enrichment rescues a record in digest mode
    def test_details_enrichment_rescues(self):
        s = self.snap([rec("TRK-0304")])
        self.assertEqual(self.run_cli(s).returncode, 1)
        d = self.write("details.json", json.dumps(
            {"ok": True, "item": {"id": "TRK-0304",
                                  "links": [{"kind": "pr", "url": "x"}]}}))
        proc, payload = self.run_json(s, "--details", str(d))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload["summary"]["total_stale"], 0)
        self.assertEqual(payload["enrichment"]["enriched"], 1)

    # 15 — --status blocked restricts the digest to blocked debt
    def test_status_blocked_restricts(self):
        proc, payload = self.run_json(EXAMPLES / "digest.json",
                                      "--status", "blocked")
        self.assertEqual(payload["summary"]["stale_in_review"], 0)
        self.assertEqual(payload["summary"]["stale_blocked"], 1)
        self.assertEqual(payload["summary"]["total_stale"], 1)

    # 16 — read-only: snapshot and details bytes + mtime unchanged
    def test_inputs_not_modified(self):
        s = self.snap([rec("TRK-0305")])
        d = self.write("details.json", json.dumps(
            {"id": "TRK-0305", "links": ["x"]}))
        watched = []
        for p in (s, d):
            watched.append((p, hashlib.sha256(p.read_bytes()).hexdigest(),
                            os.stat(p).st_mtime_ns))
        self.run_cli(s, "--details", str(d))
        for p, digest, mtime in watched:
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),
                             digest)
            self.assertEqual(os.stat(p).st_mtime_ns, mtime)

    # 17 — usage error (bad --limit): exit 2, no digest
    def test_bad_limit_is_usage_error(self):
        s = self.snap([rec("TRK-0306")])
        proc = self.run_cli(s, "--limit", "0")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("# Decision debt digest", proc.stdout)


if __name__ == "__main__":
    unittest.main()
