#!/usr/bin/env python3
"""Tests for disk-write-guard. Stdlib unittest; run from the tool folder:

    python3 -m unittest discover -s tests
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src", "disk_write_guard.py")
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import disk_write_guard as g  # noqa: E402


def fs(mount="/mnt/fast", total=1000, used=500, free="omit", **extra):
    entry = {"mount": mount, "total_bytes": total, "used_bytes": used}
    if free != "omit":
        entry["free_bytes"] = free
    entry.update(extra)
    return entry


def ev(entries, target="/mnt/fast", **kw):
    return g.evaluate(g.validate_filesystems(entries), target, **kw)


class Boundaries(unittest.TestCase):
    def test_exactly_95_refuses(self):
        r = ev([fs(used=950)])
        self.assertEqual((r["verdict"], r["exit_code"]), ("REFUSE", 1))
        self.assertEqual(r["headroom_to_95_bytes"], 0)

    def test_just_under_95_allows_with_urgent(self):
        r = ev([fs(used=949)])
        self.assertEqual(r["verdict"], "ALLOW")
        self.assertTrue(any(w.startswith("urgent") for w in r["warnings"]))
        self.assertEqual(r["headroom_to_95_bytes"], 1)

    def test_exactly_85_warns(self):
        r = ev([fs(used=850)])
        self.assertEqual(r["verdict"], "ALLOW")
        self.assertTrue(any(w.startswith("warning") for w in r["warnings"]))

    def test_under_85_no_warning(self):
        self.assertEqual(ev([fs(used=849)])["warnings"], [])

    def test_exactly_90_urgent_but_allowed(self):
        r = ev([fs(used=900)])
        self.assertEqual(r["verdict"], "ALLOW")
        self.assertTrue(any(w.startswith("urgent") for w in r["warnings"]))

    def test_strict_refuses_exactly_90(self):
        self.assertEqual(ev([fs(used=900)], strict=True)["verdict"], "REFUSE")

    def test_strict_allows_just_under_90(self):
        self.assertEqual(ev([fs(used=899)], strict=True)["verdict"], "ALLOW")

    def test_root_exactly_70_allowed(self):
        r = ev([fs(mount="/", used=700)], target="/")
        self.assertEqual(r["verdict"], "ALLOW")

    def test_root_over_70_refused(self):
        r = ev([fs(mount="/", used=701)], target="/")
        self.assertEqual(r["verdict"], "REFUSE")
        self.assertTrue(any("root/boot" in x for x in r["reasons"]))

    def test_root_necessary_waives_only_root_leg(self):
        r = ev([fs(mount="/", used=800)], target="/", root_necessary=True)
        self.assertEqual(r["verdict"], "ALLOW")

    def test_root_necessary_never_bypasses_95(self):
        r = ev([fs(mount="/", used=950)], target="/", root_necessary=True)
        self.assertEqual(r["verdict"], "REFUSE")
        self.assertTrue(any("hard stop" in x for x in r["reasons"]))

    def test_root_necessary_never_bypasses_free(self):
        r = ev([fs(mount="/", used=800, free=10)], target="/",
               planned_bytes=11, root_necessary=True)
        self.assertEqual(r["verdict"], "REFUSE")

    def test_nonroot_over_70_fine(self):
        self.assertEqual(ev([fs(used=800)])["verdict"], "ALLOW")

    def test_custom_root_mount(self):
        entries = [fs(mount="/bootdrive", used=800), fs(mount="/", used=800)]
        self.assertEqual(ev(entries, target="/bootdrive",
                            root_mount="/bootdrive")["verdict"], "REFUSE")
        self.assertEqual(ev(entries, target="/",
                            root_mount="/bootdrive")["verdict"], "ALLOW")

    def test_exact_integer_boundary_odd_total(self):
        # 95% of 101 = 95.95, so 95 used is under and 96 trips.
        self.assertEqual(ev([fs(total=101, used=95)])["verdict"], "ALLOW")
        self.assertEqual(ev([fs(total=101, used=96)])["verdict"], "REFUSE")


class Projected(unittest.TestCase):
    def test_planned_crossing_95_refuses(self):
        r = ev([fs(used=900)], planned_bytes=50)
        self.assertEqual(r["verdict"], "REFUSE")
        self.assertEqual((r["current_percent"], r["projected_percent"]), (90.0, 95.0))

    def test_planned_crossing_root_70_refuses(self):
        r = ev([fs(mount="/", used=700)], target="/", planned_bytes=1)
        self.assertEqual(r["verdict"], "REFUSE")

    def test_planned_exceeds_free_refuses(self):
        r = ev([fs(used=500, free=100)], planned_bytes=101)
        self.assertEqual(r["verdict"], "REFUSE")
        self.assertTrue(any("exceeds free" in x for x in r["reasons"]))

    def test_planned_equal_free_ok_if_under_lines(self):
        self.assertEqual(ev([fs(used=500, free=100)],
                            planned_bytes=100)["verdict"], "ALLOW")

    def test_percent_fields_never_trusted(self):
        r = ev([fs(used=500, percent=99, used_percent=99, pct=99)])
        self.assertEqual((r["verdict"], r["current_percent"]), ("ALLOW", 50.0))

    def test_headroom_accounts_for_planned(self):
        self.assertEqual(ev([fs(used=500)], planned_bytes=100)
                         ["headroom_to_95_bytes"], 350)

    def test_multiple_reasons_all_named(self):
        r = ev([fs(mount="/", used=960, free=10)], target="/",
               planned_bytes=20, strict=True)
        self.assertEqual(r["verdict"], "REFUSE")
        self.assertGreaterEqual(len(r["reasons"]), 4)


class TargetResolution(unittest.TestCase):
    def test_exact_match(self):
        self.assertEqual(ev([fs(), fs(mount="/", used=100)])["mount"], "/mnt/fast")

    def test_longest_prefix_wins(self):
        entries = [fs(mount="/", used=100), fs(mount="/mnt", used=100),
                   fs(mount="/mnt/fast", used=100)]
        self.assertEqual(ev(entries, target="/mnt/fast/models/x")["mount"],
                         "/mnt/fast")

    def test_prefix_boundary_fastx_is_not_fast(self):
        entries = [fs(mount="/mnt/fast", used=100)]
        with self.assertRaises(g.Incomplete):
            ev(entries, target="/mnt/fastx/file")

    def test_fastx_falls_back_to_root(self):
        entries = [fs(mount="/", used=100), fs(mount="/mnt/fast", used=100)]
        self.assertEqual(ev(entries, target="/mnt/fastx/file")["mount"], "/")

    def test_root_matches_all_absolute(self):
        self.assertEqual(ev([fs(mount="/", used=100)],
                            target="/anywhere/deep")["mount"], "/")

    def test_no_match_incomplete(self):
        with self.assertRaises(g.Incomplete):
            ev([fs()], target="/elsewhere")

    def test_trailing_slashes_normalized(self):
        self.assertEqual(ev([fs(mount="/mnt/fast/")],
                            target="/mnt/fast/")["mount"], "/mnt/fast")


class IncompleteInput(unittest.TestCase):
    def assertIncomplete(self, entries, **kw):
        with self.assertRaises(g.Incomplete):
            ev(entries, **kw)

    def test_empty(self):
        self.assertIncomplete([])

    def test_duplicate_mounts(self):
        self.assertIncomplete([fs(), fs(mount="/mnt/fast/")])

    def test_zero_and_negative_total(self):
        self.assertIncomplete([fs(total=0, used=0)])
        self.assertIncomplete([fs(total=-5, used=0)])

    def test_negative_used(self):
        self.assertIncomplete([fs(used=-1)])

    def test_used_over_total(self):
        self.assertIncomplete([fs(used=1001)])

    def test_missing_fields(self):
        self.assertIncomplete([{"mount": "/mnt/fast", "total_bytes": 1000}])
        self.assertIncomplete([{"total_bytes": 1000, "used_bytes": 1}])

    def test_non_integer_bytes(self):
        self.assertIncomplete([fs(used=500.5)])
        self.assertIncomplete([fs(used=True)])
        self.assertIncomplete([fs(used="500")])

    def test_free_out_of_range(self):
        self.assertIncomplete([fs(free=-1)])
        self.assertIncomplete([fs(free=1001)])

    def test_bad_planned(self):
        for bad in (-1, 1.5, True, "10"):
            with self.assertRaises(g.Incomplete):
                ev([fs()], planned_bytes=bad)

    def test_incomplete_dominates_refuse(self):
        # A refusing target plus a broken sibling entry is INCOMPLETE.
        self.assertIncomplete([fs(used=990), fs(mount="/bad", total=0, used=0)])


class Cli(unittest.TestCase):
    def run_cli(self, *argv):
        return subprocess.run([sys.executable, SRC, *argv],
                              capture_output=True, text=True)

    def snapshot(self, data):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        f.write(data if isinstance(data, str) else json.dumps(data))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_list_and_object_snapshot_forms(self):
        for data in ([fs()], {"filesystems": [fs()]}):
            p = self.run_cli("--snapshot", self.snapshot(data),
                             "--target", "/mnt/fast/x")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("VERDICT: ALLOW", p.stdout)

    def test_json_output_shape(self):
        p = self.run_cli("--snapshot", self.snapshot([fs(used=860)]),
                         "--target", "/mnt/fast", "--planned-bytes", "10",
                         "--json")
        self.assertEqual(p.returncode, 0)
        r = json.loads(p.stdout)
        for key in ("verdict", "exit_code", "mount", "current_percent",
                    "projected_percent", "planned_bytes",
                    "headroom_to_95_bytes", "warnings", "reasons"):
            self.assertIn(key, r)
        self.assertEqual((r["current_percent"], r["projected_percent"]),
                         (86.0, 87.0))

    def test_refuse_exit_1(self):
        p = self.run_cli("--snapshot", self.snapshot([fs(used=950)]),
                         "--target", "/mnt/fast")
        self.assertEqual(p.returncode, 1)
        self.assertIn("VERDICT: REFUSE", p.stdout)

    def test_missing_and_unparseable_snapshot(self):
        self.assertEqual(self.run_cli("--snapshot", "/no/such/file.json",
                                      "--target", "/").returncode, 2)
        p = self.run_cli("--snapshot", self.snapshot("{not json"),
                         "--target", "/", "--json")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["verdict"], "INCOMPLETE")

    def test_both_and_neither_source(self):
        snap = self.snapshot([fs()])
        self.assertEqual(self.run_cli("--snapshot", snap, "--live", "/tmp",
                                      "--target", "/tmp").returncode, 2)
        self.assertEqual(self.run_cli("--target", "/").returncode, 2)

    def test_missing_target_and_bad_planned(self):
        snap = self.snapshot([fs()])
        self.assertEqual(self.run_cli("--snapshot", snap).returncode, 2)
        for bad in ("-5", "1.5", "lots"):
            self.assertEqual(self.run_cli("--snapshot", snap, "--target",
                                          "/mnt/fast", "--planned-bytes",
                                          bad).returncode, 2, bad)

    def test_live_on_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.run_cli("--live", d, "--target", d, "--json")
            self.assertIn(p.returncode, (0, 1), p.stdout + p.stderr)
            r = json.loads(p.stdout)
            self.assertEqual(r["mount"], d)
            self.assertGreater(r["total_bytes"], 0)
            self.assertIsNotNone(r["free_bytes"])

    def test_live_missing_path_incomplete(self):
        p = self.run_cli("--live", "/no/such/path/here",
                         "--target", "/no/such/path/here")
        self.assertEqual(p.returncode, 2)

    def test_examples_ship_and_behave(self):
        examples = os.path.join(HERE, "..", "examples")
        ok = self.run_cli("--snapshot", os.path.join(examples, "snapshot.json"),
                          "--target", "/mnt/fast/models")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        bad = self.run_cli("--snapshot",
                           os.path.join(examples, "refuse-95.json"),
                           "--target", "/mnt/fast/models")
        self.assertEqual(bad.returncode, 1, bad.stdout)


if __name__ == "__main__":
    unittest.main()
