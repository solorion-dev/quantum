import json, subprocess, sys, tempfile, unittest
from pathlib import Path
SRC = Path(__file__).resolve().parents[1] / "src" / "tool_discoverability_audit.py"

class AuditTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.r = Path(self.d.name)
        (self.r/"tools").mkdir(); (self.r/"skills").mkdir()
    def tearDown(self): self.d.cleanup()
    def tool(self, name, readme=True):
        p=self.r/"tools"/name; p.mkdir()
        if readme: (p/"README.md").write_text(name)
    def skill(self, name, text):
        p=self.r/"skills"/name; p.mkdir(); (p/"SKILL.md").write_text(text)
    def run_cli(self, *extra, snapshot=None):
        a=[sys.executable,str(SRC),"--skills-root",str(self.r/"skills"),"--json"]
        a += ["--tools-snapshot",str(snapshot)] if snapshot else ["--tools-root",str(self.r/"tools")]
        r=subprocess.run(a+list(extra),capture_output=True,text=True)
        return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}
    def test_skill_mention_covers(self):
        self.tool("alpha-check"); self.skill("local-alpha-check","Use alpha-check when...")
        c,d=self.run_cli(); self.assertEqual((c,d["verdict"]),(0,"DISCOVERABLE"))
    def test_undiscoverable(self):
        self.tool("hidden-tool"); c,d=self.run_cli()
        self.assertEqual(c,1); self.assertEqual(d["findings"][0]["kind"],"undiscoverable")
    def test_silent_skill_is_gap(self):
        self.tool("alpha"); self.skill("local-alpha","nothing relevant")
        c,d=self.run_cli(); self.assertEqual(d["findings"][0]["kind"],"skill_silent")
    def test_routing_covers(self):
        self.tool("alpha"); (self.r/"r.md").write_text("| check alpha | x |")
        c,d=self.run_cli("--routing",str(self.r/"r.md")); self.assertEqual(c,0)
    def test_substring_does_not_cover(self):
        self.tool("alpha"); (self.r/"r.md").write_text("alpha-check only")
        c,d=self.run_cli("--routing",str(self.r/"r.md")); self.assertEqual(c,1)
    def test_missing_readme_gap_even_if_covered(self):
        self.tool("alpha",readme=False); self.skill("local-alpha","alpha")
        c,d=self.run_cli(); self.assertEqual([f["kind"] for f in d["findings"]],["missing_readme"])
    def test_alias(self):
        self.tool("vram-broker"); self.skill("local-gpu","vram-broker leases")
        c,d=self.run_cli("--alias","vram-broker=local-gpu"); self.assertEqual(c,0)
    def test_exclude_reported(self):
        self.tool("internal"); c,d=self.run_cli("--exclude","internal")
        self.assertEqual(c,0); self.assertEqual(d["covered"][0]["via"],"excluded")
    def test_unknown_exclude_incomplete(self):
        self.tool("alpha"); c,d=self.run_cli("--exclude","ghost"); self.assertEqual(c,2)
    def test_empty_inventory_incomplete(self):
        c,d=self.run_cli(); self.assertEqual((c,d["verdict"]),(2,"INCOMPLETE"))
    def test_snapshot_strings_warn_readme_unknown(self):
        s=self.r/"s.json"; s.write_text(json.dumps({"tools":["alpha"]})); self.skill("local-alpha","alpha")
        c,d=self.run_cli(snapshot=s); self.assertEqual(c,0); self.assertEqual(d["warnings"][0]["kind"],"readme_unknown")
    def test_snapshot_duplicate_incomplete(self):
        s=self.r/"s.json"; s.write_text(json.dumps(["alpha","alpha"]))
        c,d=self.run_cli(snapshot=s); self.assertEqual(c,2)
    def test_snapshot_malformed_incomplete(self):
        s=self.r/"s.json"; s.write_text("{nope"); c,d=self.run_cli(snapshot=s); self.assertEqual(c,2)
    def test_missing_skills_root_incomplete(self):
        self.tool("alpha")
        r=subprocess.run([sys.executable,str(SRC),"--tools-root",str(self.r/"tools"),"--skills-root",str(self.r/"no"),"--json"],capture_output=True,text=True)
        self.assertEqual(r.returncode,2)
    def test_read_only(self):
        self.tool("alpha"); self.skill("local-alpha","alpha")
        before={str(p):p.read_bytes() for p in self.r.rglob("*") if p.is_file()}
        self.run_cli(); after={str(p):p.read_bytes() for p in self.r.rglob("*") if p.is_file()}
        self.assertEqual(before,after)
if __name__=="__main__": unittest.main()
