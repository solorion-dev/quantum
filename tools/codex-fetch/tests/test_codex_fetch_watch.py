#!/usr/bin/env python3
"""Tests for codex_fetch_watch.py — stdlib unittest, fake transports only."""
import hashlib, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import codex_fetch as cf
import codex_fetch_watch as watch

def sha(b): return hashlib.sha256(b).hexdigest()
TEXT = "line one\nline two\nline three\n"
DATA = TEXT.encode()

class FakePaged(cf.PagedTransport):
    name = "paged"
    def __init__(self, text=TEXT, fail=False):
        self.text, self.fail = text, fail
    def fetch_chunk(self, path, offset, limit):
        if self.fail: raise cf.FetchError("paged down")
        lines = self.text.split("\n")
        part = lines[offset:offset+limit]
        return cf.Chunk(content="\n".join(part), offset=offset+1, lines=len(part),
                        truncated=offset+len(part) < len(lines),
                        sha256=sha(self.text.encode()), total_bytes=len(self.text.encode()),
                        total_lines=len(lines))

class FakeBytes(cf.BytesTransport):
    name = "base64"
    def __init__(self, data=DATA, oracle=TEXT, fail=False):
        self._d, self._o, self.fail = data, oracle, fail
    def probe_oracle(self, path):
        if self.fail: raise cf.FetchError("base64 down")
        b = self._o.encode(); return sha(b), len(b), b.count(b"\n")
    def fetch_bytes(self, path):
        if self.fail: raise cf.FetchError("base64 down")
        return self._d

def entry(text=TEXT, path="some/file.md"):
    b = text.encode(); return {"path": path, "sha256": sha(b), "bytes": len(b)}

def manifest(tmp, obj):
    p = os.path.join(tmp, "m.json")
    with open(p, "w") as fh:
        fh.write(obj if isinstance(obj, str) else json.dumps(obj))
    return p

class WatchTests(unittest.TestCase):
    def test_all_match_exit_0(self):
        code, rep = watch.run_watch([entry()], [FakePaged(), FakeBytes()])
        self.assertEqual(code, 0); self.assertEqual(rep["files"][0]["status"], "match")
        self.assertEqual(rep["files"][0]["observed_sha256"], sha(DATA))
    def test_sha_change_alert_exit_1(self):
        other = "changed content\n"
        code, rep = watch.run_watch([entry()], [FakePaged(other)])
        self.assertEqual(code, 1); self.assertEqual(rep["files"][0]["status"], "changed")
    def test_both_transports_fail_alert_exit_1(self):
        code, rep = watch.run_watch([entry()], [FakePaged(fail=True), FakeBytes(fail=True)])
        self.assertEqual(code, 1); self.assertEqual(rep["files"][0]["status"], "both_failed")
    def test_single_transport_recovery_not_alert(self):
        code, rep = watch.run_watch([entry()], [FakePaged(fail=True), FakeBytes()])
        self.assertEqual(code, 0); self.assertEqual(rep["files"][0]["status"], "match")
        self.assertTrue(rep["files"][0]["recovered"])
    def test_missing_manifest_exit_2(self):
        self.assertEqual(watch.main(["--manifest", "/nonexistent/m.json"]), 2)
    def test_unparseable_manifest_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(watch.main(["--manifest", manifest(d, "{not json")]), 2)
    def test_empty_manifest_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(watch.main(["--manifest", manifest(d, {"files": []})]), 2)
    def test_main_all_match_exit_0_with_injected_transports(self):
        with tempfile.TemporaryDirectory() as d:
            p = manifest(d, {"files": [entry()]})
            self.assertEqual(watch.main(["--manifest", p, "--json"], transports=[FakePaged()]), 0)

if __name__ == "__main__":
    unittest.main()
