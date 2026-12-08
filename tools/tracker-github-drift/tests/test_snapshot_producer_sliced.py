"""Tests for sliced assembly in snapshot_producer (stdlib only).

Added 2026-12-08 (TRK-0864).  The bridge is faked through the same
run_bridge(tool, args) seam as test_snapshot_producer.py — no test
touches the network.  A MappingBridge serves exact per-slice lists
keyed by (status, kind), so each test controls precisely what every
slice returns, including cap-sized slices (tests use --cap 3 /
cap=3 instead of manufacturing 200 records).
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import snapshot_producer as sp  # noqa: E402

CAP = 3


def rec(rid, status, kind="task", title=None):
    return {"id": rid, "status": status, "kind": kind,
            "title": title if title is not None else f"Title {rid}"}


class MappingBridge:
    """run_bridge fake serving slices[(status, kind)] verbatim."""

    def __init__(self, slices=None, fail_slices=()):
        self.slices = dict(slices or {})
        self.fail_slices = set(fail_slices)
        self.calls = []

    def __call__(self, tool, args):
        if tool == "quantum_tracker_list":
            key = (args.get("status"), args.get("kind"))
            self.calls.append(dict(args))
            if key in self.fail_slices:
                raise sp.ProducerError("bridge invocation failed for "
                                       "quantum_tracker_list (fake)")
            return {"ok": True,
                    "items": [dict(r) for r in self.slices.get(key, [])]}
        if tool == "quantum_github_list_issues":
            return {"ok": True, "issues": []}
        if tool == "quantum_github_list_pull_requests":
            return {"ok": True, "pull_requests": []}
        raise AssertionError(tool)


def run_main(tmp, bridge, argv=()):
    t_out = Path(tmp) / "tracker.json"
    g_out = Path(tmp) / "github.json"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sp.main(["--tracker-out", str(t_out),
                      "--github-out", str(g_out),
                      "--cap", str(CAP)] + list(argv),
                     run_bridge=bridge)
    return rc, t_out, g_out, buf.getvalue()


class SlicedAssemblyTests(unittest.TestCase):
    def test_multi_status_union(self):
        bridge = MappingBridge({
            ("open", None): [rec("TRK-0001", "open"),
                             rec("TRK-0002", "open")],
            ("done", None): [rec("TRK-0003", "done")],
            ("planned", None): [rec("TRK-0004", "planned")],
        })
        records, assembly = sp.fetch_tracker_sliced(bridge, cap=CAP)
        self.assertEqual({r["id"] for r in records},
                         {"TRK-0001", "TRK-0002", "TRK-0003", "TRK-0004"})
        self.assertEqual(assembly["total_records"], 4)
        self.assertEqual(assembly["duplicates_deduped"], 0)
        self.assertFalse(assembly["any_slice_hit_cap"])
        # one call per known status, each requesting exactly the cap
        self.assertEqual(len(bridge.calls), len(sp.SLICED_STATUSES))
        self.assertTrue(all(c["limit"] == CAP for c in bridge.calls))
        self.assertTrue(all("kind" not in c for c in bridge.calls))
        by_status = {s["status"]: s["count"]
                     for s in assembly["slices"]}
        self.assertEqual(by_status["open"], 2)
        self.assertEqual(by_status["done"], 1)
        self.assertEqual(by_status["planned"], 1)

    def test_dedupe_same_record_in_two_slices(self):
        shared = rec("TRK-0010", "open")
        bridge = MappingBridge({
            ("open", None): [shared, rec("TRK-0011", "open")],
            ("done", None): [dict(shared)],
        })
        records, assembly = sp.fetch_tracker_sliced(bridge, cap=CAP)
        self.assertEqual(len(records), 2)
        self.assertEqual({r["id"] for r in records},
                         {"TRK-0010", "TRK-0011"})
        self.assertEqual(assembly["total_records"], 2)
        self.assertEqual(assembly["duplicates_deduped"], 1)

    def test_cap_hit_status_falls_back_to_kind_slices(self):
        r1 = rec("TRK-0021", "open", kind="task")
        r2 = rec("TRK-0022", "open", kind="goal")
        r3 = rec("TRK-0023", "open", kind="bug")
        bridge = MappingBridge({
            ("open", None): [r1, r2, r3],          # exactly cap
            ("open", "task"): [r1],
            ("open", "goal"): [r2],
            ("open", "bug"): [r3],
        })
        records, assembly = sp.fetch_tracker_sliced(bridge, cap=CAP)
        self.assertEqual({r["id"] for r in records},
                         {"TRK-0021", "TRK-0022", "TRK-0023"})
        self.assertTrue(assembly["any_slice_hit_cap"])
        kind_slices = [s for s in assembly["slices"]
                       if s["kind"] is not None]
        self.assertEqual(len(kind_slices), len(sp.SLICED_KINDS))
        self.assertTrue(all(not s["hit_cap"] for s in kind_slices))
        kind_calls = [c for c in bridge.calls if "kind" in c]
        self.assertEqual({c["kind"] for c in kind_calls},
                         set(sp.SLICED_KINDS))
        self.assertTrue(all(c["status"] == "open" for c in kind_calls))

    def test_cap_hit_leaf_slice_is_incomplete_and_writes_nothing(self):
        rs = [rec(f"TRK-003{i}", "open", kind="task") for i in range(3)]
        bridge = MappingBridge({
            ("open", None): rs,                     # cap -> fall back
            ("open", "task"): rs,                   # leaf also cap
        })
        with self.assertRaises(sp.ProducerError) as ctx:
            sp.fetch_tracker_sliced(bridge, cap=CAP)
        self.assertIn("status=open kind=task", str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out, out = run_main(tmp, bridge)
            self.assertEqual(rc, 2)
            self.assertIn("INCOMPLETE", out)
            self.assertIn("status=open kind=task", out)
            self.assertFalse(t_out.exists())
            self.assertFalse(g_out.exists())

    def test_slice_bridge_failure_is_incomplete_and_writes_nothing(self):
        bridge = MappingBridge(
            {("open", None): [rec("TRK-0041", "open")]},
            fail_slices={("done", None)})
        with self.assertRaises(sp.ProducerError) as ctx:
            sp.fetch_tracker_sliced(bridge, cap=CAP)
        self.assertIn("status=done", str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out, out = run_main(tmp, bridge)
            self.assertEqual(rc, 2)
            self.assertIn("status=done", out)
            self.assertFalse(t_out.exists())
            self.assertFalse(g_out.exists())

    def test_conflicting_duplicate_is_incomplete_and_writes_nothing(self):
        bridge = MappingBridge({
            ("open", None): [rec("TRK-0051", "open", title="Original")],
            ("done", None): [rec("TRK-0051", "done", title="Changed")],
        })
        with self.assertRaises(sp.ProducerError) as ctx:
            sp.fetch_tracker_sliced(bridge, cap=CAP)
        self.assertIn("TRK-0051", str(ctx.exception))
        self.assertIn("conflicting", str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out, _ = run_main(tmp, bridge)
            self.assertEqual(rc, 2)
            self.assertFalse(t_out.exists())
            self.assertFalse(g_out.exists())

    def test_empty_sliced_assembly_is_incomplete(self):
        with self.assertRaises(sp.ProducerError):
            sp.fetch_tracker_sliced(MappingBridge({}), cap=CAP)

    def test_sliced_main_reports_assembly_and_writes_snapshot(self):
        bridge = MappingBridge({
            ("open", None): [rec("TRK-0061", "open")],
            ("done", None): [rec("TRK-0062", "done")],
        })
        with tempfile.TemporaryDirectory() as tmp:
            rc, t_out, g_out, out = run_main(tmp, bridge)
            self.assertEqual(rc, 0)
            self.assertIn("assembly: sliced (cap 3,", out)
            self.assertIn("assembly slice: status=open count=1", out)
            self.assertIn("assembly total: 2 records after dedupe", out)
            written = json.loads(t_out.read_text())
            self.assertEqual({r["id"] for r in written},
                             {"TRK-0061", "TRK-0062"})
            self.assertEqual(json.loads(g_out.read_text()), [])

    def test_default_cap_is_the_bridge_cap_constant(self):
        self.assertEqual(sp.BRIDGE_CAP, 200)
        self.assertIn("planned", sp.SLICED_STATUSES)
        self.assertIn("backlog", sp.SLICED_STATUSES)
        self.assertIn("in_review", sp.SLICED_STATUSES)


class ExplicitStatusUnchangedTests(unittest.TestCase):
    def test_explicit_status_single_call_exactly_as_before(self):
        items = [rec("TRK-0071", "done"), rec("TRK-0072", "done")]
        calls = []

        def run_bridge(tool, args):
            if tool == "quantum_tracker_list":
                calls.append(dict(args))
                return {"ok": True, "items": [dict(r) for r in items]}
            if tool == "quantum_github_list_issues":
                return {"ok": True, "issues": []}
            if tool == "quantum_github_list_pull_requests":
                return {"ok": True, "pull_requests": []}
            raise AssertionError(tool)

        records, github, repos, refs = sp.produce(
            run_bridge, status="done")
        self.assertEqual(records, items)
        # exactly one tracker call: the pre-sliced shape, verbatim
        self.assertEqual(calls, [{"agent": sp.AGENT, "limit": 1000,
                                  "status": "done"}])

    def test_explicit_status_main_prints_no_assembly_note(self):
        items = [rec("TRK-0081", "done")]
        bridge = MappingBridge({("done", None): items})
        # MappingBridge keys on (status, kind); the single-call path
        # passes status="done" and no kind, so it hits the same key.
        with tempfile.TemporaryDirectory() as tmp:
            t_out = Path(tmp) / "tracker.json"
            g_out = Path(tmp) / "github.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sp.main(["--tracker-out", str(t_out),
                              "--github-out", str(g_out),
                              "--status", "done"], run_bridge=bridge)
            self.assertEqual(rc, 0)
            self.assertNotIn("assembly:", buf.getvalue())
            self.assertEqual(json.loads(t_out.read_text()), items)
            tracker_calls = bridge.calls
            self.assertEqual(len(tracker_calls), 1)
            self.assertEqual(tracker_calls[0]["limit"], 1000)
            self.assertNotIn("kind", tracker_calls[0])


if __name__ == "__main__":
    unittest.main()
