import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src", "swap_census.py")
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import swap_census as c

def run(*a):
    return subprocess.run([sys.executable, SRC, *a], capture_output=True, text=True)

def snap(tmp, obj, name="s.json"):
    p = os.path.join(tmp, name)
    with open(p, "w") as f:
        f.write(obj if isinstance(obj, str) else json.dumps(obj))
    return p

BASE = [
    {"pid": 30, "name": "python3", "swap_kib": 2048},
    {"pid": 10, "name": "node", "swap_kib": 4096},
    {"pid": 20, "name": "python3", "swap_kib": 4096},
]

class CensusTests(unittest.TestCase):
    def test_ordering_and_tiebreak(self):
        cen = c.build_census([dict(r) for r in BASE])
        # swap DESC; the two 4096-KiB residents tie-break by pid ASC (10 before 20)
        self.assertEqual([r["pid"] for r in cen["residents"]], [10, 20, 30])
        self.assertEqual(cen["total_swap_kib"], 10240)
        self.assertEqual(cen["total_swap_mib"], 10.0)

    def test_grouping_aggregation(self):
        cen = c.build_census([dict(r) for r in BASE])
        groups = {g["name"]: g for g in cen["groups"]}
        self.assertEqual(groups["python3"]["swap_kib"], 6144)
        self.assertEqual(groups["python3"]["processes"], 2)
        self.assertEqual(groups["node"]["swap_kib"], 4096)
        self.assertEqual(cen["groups"][0]["name"], "python3")  # largest group first

    def test_protected_labelling_process_and_group(self):
        recs = [{"pid": 1, "name": "cloudflared", "swap_kib": 100},
                {"pid": 2, "name": "tailscaled", "swap_kib": 90},
                {"pid": 3, "name": "dsect-hub-api", "swap_kib": 80},
                {"pid": 4, "name": "python3", "swap_kib": 70}]
        cen = c.build_census(recs)
        prot = {r["name"]: r["protected"] for r in cen["residents"]}
        self.assertTrue(prot["cloudflared"]); self.assertTrue(prot["tailscaled"])
        self.assertTrue(prot["dsect-hub-api"]); self.assertFalse(prot["python3"])
        gprot = {g["name"]: g["protected"] for g in cen["groups"]}
        self.assertTrue(gprot["cloudflared"]); self.assertFalse(gprot["python3"])

    def test_zero_swap_excluded_but_seen(self):
        recs = [{"pid": 1, "name": "a", "swap_kib": 100}, {"pid": 2, "name": "b", "swap_kib": 0}]
        cen = c.build_census(recs)
        self.assertEqual(cen["processes_seen"], 2)
        self.assertEqual(cen["processes_resident"], 1)
        self.assertEqual([r["pid"] for r in cen["residents"]], [1])
        self.assertEqual(cen["total_swap_kib"], 100)

class CliTests(unittest.TestCase):
    def test_all_zero_swap_census_exit0(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [{"pid": 1, "name": "a", "swap_kib": 0}, {"pid": 2, "name": "b", "swap_kib": 0}])
            r = run("--snapshot", p)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("VERDICT: CENSUS", r.stdout)
            rj = run("--snapshot", p, "--json")
            d = json.loads(rj.stdout)
            self.assertEqual(d["total_swap_kib"], 0); self.assertEqual(d["residents"], [])

    def test_empty_list_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, []))
            self.assertEqual(r.returncode, 2); self.assertNotIn("CENSUS", r.stdout)

    def test_malformed_json_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, "{not json"))
            self.assertEqual(r.returncode, 2); self.assertIn("INCOMPLETE", r.stdout)

    def test_duplicate_pid_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [{"pid": 1, "name": "a", "swap_kib": 1}, {"pid": 1, "name": "b", "swap_kib": 2}])
            r = run("--snapshot", p); self.assertEqual(r.returncode, 2)

    def test_negative_swap_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [{"pid": 1, "name": "a", "swap_kib": -5}])
            r = run("--snapshot", p); self.assertEqual(r.returncode, 2)

    def test_missing_name_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [{"pid": 1, "swap_kib": 5}])
            r = run("--snapshot", p); self.assertEqual(r.returncode, 2)

    def test_limit_validation(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [{"pid": 1, "name": "a", "swap_kib": 5}])
            r = run("--snapshot", p, "--limit", "0")
            self.assertEqual(r.returncode, 2); self.assertNotIn("VERDICT", r.stdout)

    def test_json_full_list_vs_human_topn(self):
        recs = [{"pid": i, "name": f"p{i}", "swap_kib": 100 * (20 - i)} for i in range(1, 16)]
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, recs)
            d = json.loads(run("--snapshot", p, "--json", "--limit", "3").stdout)
            self.assertEqual(len(d["residents"]), 15)  # JSON always carries the full list
            self.assertEqual(set(d), {"verdict", "total_swap_kib", "total_swap_mib",
                                        "processes_seen", "processes_resident", "skipped",
                                        "residents", "groups"})
            h = run("--snapshot", p, "--limit", "3")
            self.assertEqual(h.returncode, 0)
            top_section = h.stdout.split("By process name:")[0]
            ranked = [ln for ln in top_section.splitlines() if ln.startswith("  ") and ". p" in ln]
            self.assertEqual(len(ranked), 3)  # human output honours --limit

    def test_usage_no_source_exit2_no_verdict(self):
        r = run()
        self.assertEqual(r.returncode, 2); self.assertNotIn("VERDICT", r.stdout)

    def test_usage_two_sources_exit2_no_verdict(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [{"pid": 1, "name": "a", "swap_kib": 5}])
            r = run("--snapshot", p, "--live")
            self.assertEqual(r.returncode, 2); self.assertNotIn("VERDICT", r.stdout)

    def test_snapshot_object_form_and_human_marks_protected(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, {"processes": [{"pid": 7, "name": "cloudflared", "swap_kib": 1024}]})
            r = run("--snapshot", p)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("PROTECTED", r.stdout)
            self.assertIn("no non-protected swap residents", r.stdout)

class ProcRootTests(unittest.TestCase):
    def _tree(self, t):
        def proc(pid, status=None, cmdline=None):
            d = os.path.join(t, str(pid)); os.makedirs(d)
            if status is not None:
                with open(os.path.join(d, "status"), "w") as f: f.write(status)
            if cmdline is not None:
                with open(os.path.join(d, "cmdline"), "wb") as f: f.write(cmdline)
        proc(101, "Name:\tpython3\nVmSwap:\t  2048 kB\n", b"python3\x00server.py\x00")
        proc(102, "Name:\tnode\nVmSwap:\t  1024 kB\n")
        proc(103, None)  # numeric but no status file -> skipped, counted
        os.makedirs(os.path.join(t, "self"))  # non-numeric -> ignored entirely
        return t

    def test_proc_root_parsing(self):
        with tempfile.TemporaryDirectory() as t:
            self._tree(t)
            records, skipped = c.read_proc_root(t)
            self.assertEqual(skipped, 1)
            self.assertEqual(len(records), 2)
            by_pid = {r["pid"]: r for r in records}
            self.assertEqual(by_pid[101]["name"], "python3")
            self.assertEqual(by_pid[101]["swap_kib"], 2048)
            self.assertIn("server.py", by_pid[101]["cmdline"])
            r = run("--proc-root", t, "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            d = json.loads(r.stdout)
            self.assertEqual(d["skipped"], 1); self.assertEqual(d["processes_seen"], 2)

    def test_proc_root_zero_readable_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "55"))  # numeric, no status -> skipped only
            r = run("--proc-root", t)
            self.assertEqual(r.returncode, 2); self.assertIn("INCOMPLETE", r.stdout)

if __name__ == "__main__":
    unittest.main()
