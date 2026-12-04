import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src", "swap_census.py")

def run(*a):
    return subprocess.run([sys.executable, SRC, *a], capture_output=True, text=True)

def snap(tmp, obj, name="s.json"):
    p = os.path.join(tmp, name)
    with open(p, "w") as f:
        f.write(obj if isinstance(obj, str) else json.dumps(obj))
    return p

PROCS = [
    {"pid": 30, "name": "python3", "swap_kib": 2048},
    {"pid": 10, "name": "node", "swap_kib": 4096},
    {"pid": 20, "name": "cloudflared", "swap_kib": 1024},
]
PASS_GATE = {"mem_available_mib": 8192, "swap_total_mib": 8192,
             "swap_used_mib": 512, "load1": 1.25}
REFUSE_GATE = {"mem_available_mib": 8192, "swap_total_mib": 8192,
               "swap_used_mib": 8110, "load1": 1.0}

def embedded(gate, procs=None):
    obj = dict(gate)
    obj["processes"] = [dict(r) for r in (PROCS if procs is None else procs)]
    return obj

class GateModeTests(unittest.TestCase):
    def test_embedded_gate_pass_exit0(self):
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(PASS_GATE)), "--gate")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("VERDICT: PASS"), r.stdout)
            self.assertIn("swap_used_pct=6.25", r.stdout)
            self.assertIn("Top swap residents:", r.stdout)
            self.assertNotIn("VERDICT: CENSUS", r.stdout)

    def test_embedded_gate_refuse_exit1_with_picklist(self):
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(REFUSE_GATE)), "--gate")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("VERDICT: REFUSE"), r.stdout)
            self.assertIn("REFUSE: swap 99.0% used >= 90%", r.stdout)
            # census pick-list is attached to the refusal
            self.assertIn("Pick-list order:", r.stdout)
            self.assertIn("node (pid 10)", r.stdout)
            self.assertIn("PROTECTED", r.stdout)

    def test_gate_file_refuse_with_proc_root_census(self):
        with tempfile.TemporaryDirectory() as t:
            proot = os.path.join(t, "proc"); os.makedirs(proot)
            d = os.path.join(proot, "101"); os.makedirs(d)
            with open(os.path.join(d, "status"), "w") as f:
                f.write("Name:\tpython3\nVmSwap:\t  2048 kB\n")
            gf = snap(t, REFUSE_GATE, "gate.json")
            r = run("--proc-root", proot, "--gate", "--gate-file", gf)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("VERDICT: REFUSE"), r.stdout)
            self.assertIn("python3 (pid 101)", r.stdout)

    def test_gate_data_missing_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            # list-form snapshot carries no embedded gate fields
            p = snap(t, [dict(r) for r in PROCS])
            r = run("--snapshot", p, "--gate")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_gate_file_missing_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, [dict(r) for r in PROCS])
            r = run("--snapshot", p, "--gate", "--gate-file", os.path.join(t, "nope.json"))
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_both_embedded_and_gate_file_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, embedded(PASS_GATE))
            gf = snap(t, PASS_GATE, "gate.json")
            r = run("--snapshot", p, "--gate", "--gate-file", gf)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("VERDICT: INCOMPLETE", r.stdout)
            self.assertIn("ambiguous", r.stdout)

    def test_threshold_override_key_ignored(self):
        gate = dict(REFUSE_GATE)
        gate["swap_max_pct"] = 100.0  # would pass at 99% if honoured; it is not
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, embedded(gate))
            r = run("--snapshot", p, "--gate")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("VERDICT: REFUSE"), r.stdout)
            self.assertIn("ignored threshold-override keys: swap_max_pct", r.stdout)
            d = json.loads(run("--snapshot", p, "--gate", "--json").stdout)
            self.assertEqual(d["gate"]["ignored_keys"], ["swap_max_pct"])
            self.assertEqual(d["gate"]["thresholds"]["swap_max_pct"], 90.0)

    def test_job_mib_refusal_via_snapshot(self):
        gate = dict(PASS_GATE); gate["job_mib"] = 16384
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(gate)), "--gate")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("REFUSE: job estimate 16384 MiB > MemAvailable 8192 MiB", r.stdout)

    def test_job_mib_refusal_via_flag(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, embedded(PASS_GATE))
            r = run("--snapshot", p, "--gate", "--job-mib", "16384")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("job estimate 16384 MiB", r.stdout)
            # the flag also overrides a smaller embedded estimate
            gate = dict(PASS_GATE); gate["job_mib"] = 1024
            p2 = snap(t, embedded(gate), "s2.json")
            r2 = run("--snapshot", p2, "--gate", "--job-mib", "16384")
            self.assertEqual(r2.returncode, 1, r2.stdout + r2.stderr)

    def test_negative_job_mib_incomplete(self):
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(PASS_GATE)), "--gate", "--job-mib", "-5")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("VERDICT: INCOMPLETE", r.stdout)

    def test_census_invalid_gate_refuse_still_incomplete(self):
        # incompleteness dominates even over a REFUSE: duplicate pid makes
        # the census invalid while the embedded gate data would refuse
        dup = [{"pid": 1, "name": "a", "swap_kib": 1}, {"pid": 1, "name": "b", "swap_kib": 2}]
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(REFUSE_GATE, dup)), "--gate")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("VERDICT: INCOMPLETE", r.stdout)
            self.assertNotIn("VERDICT: REFUSE", r.stdout)

    def test_json_shape_gate_mode(self):
        with tempfile.TemporaryDirectory() as t:
            p = snap(t, embedded(PASS_GATE))
            r = run("--snapshot", p, "--gate", "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            d = json.loads(r.stdout)
            self.assertEqual(set(d), {"verdict", "gate", "census"})
            self.assertEqual(d["verdict"], "PASS")
            self.assertEqual(d["gate"]["verdict"], "PASS")
            self.assertEqual(d["census"]["verdict"], "CENSUS")
            self.assertEqual(d["census"]["processes_seen"], 3)

    def test_zero_swap_census_pass_gate_exit0(self):
        procs = [{"pid": 1, "name": "a", "swap_kib": 0}, {"pid": 2, "name": "b", "swap_kib": 0}]
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(PASS_GATE, procs)), "--gate")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("VERDICT: PASS"), r.stdout)
            self.assertIn("(none — no swap is resident)", r.stdout)

    def test_embedded_fields_do_not_disturb_normal_mode(self):
        with tempfile.TemporaryDirectory() as t:
            r = run("--snapshot", snap(t, embedded(REFUSE_GATE)))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(r.stdout.startswith("VERDICT: CENSUS"), r.stdout)

if __name__ == "__main__":
    unittest.main()
