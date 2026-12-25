import io
import json
import os
import sys
import tarfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import backup_verify as bv


def make_tar(path, n=3):
    with tarfile.open(path, "w:gz") as tf:
        for i in range(n):
            data = f"payload-{i}\n".encode()
            info = tarfile.TarInfo(f"file{i}.txt")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class BackupVerifyTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.root = os.path.join(self.dir, "backup-1")
        os.makedirs(self.root)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def manifest(self, arts, **kw):
        m = {"artifacts": arts}
        m.update(kw)
        return m

    def test_good_backup_verified(self):
        make_tar(os.path.join(self.root, "cooper.tar.gz"))
        with open(os.path.join(self.root, "state.json"), "w") as f:
            json.dump({"ok": True}, f)
        v, r = bv.audit(self.root, self.manifest(
            [{"path": "cooper.tar.gz", "min_size": 10, "min_entries": 3},
             {"path": "state.json", "kind": "json"}]))
        self.assertEqual(v, "VERIFIED")
        self.assertEqual(r["artifacts"][0]["entries"], 3)

    def test_dec25_shape_log_error_but_archive_intact(self):
        # The origin incident: log says ERROR, archive is fine -> VERIFIED + warning.
        make_tar(os.path.join(self.root, "cooper.tar.gz"))
        with open(os.path.join(self.root, "backup.log"), "w") as f:
            f.write("dumps ok\ntar: ERROR - backup completed WITH 1 ERROR(S)\n")
        v, r = bv.audit(self.root, self.manifest(
            [{"path": "cooper.tar.gz"}], run_log="backup.log"))
        self.assertEqual(v, "VERIFIED")
        self.assertEqual(r["warnings"][0]["type"], "log_errors_unexplained")

    def test_clean_log_does_not_rescue_corrupt_archive(self):
        p = os.path.join(self.root, "cooper.tar.gz")
        make_tar(p)
        with open(p, "r+b") as f:
            data = f.read()
            f.seek(0)
            f.write(data[: len(data) // 2])  # truncate the gzip stream
            f.truncate()
        with open(os.path.join(self.root, "backup.log"), "w") as f:
            f.write("all good\n")
        v, r = bv.audit(self.root, self.manifest(
            [{"path": "cooper.tar.gz"}], run_log="backup.log"))
        self.assertEqual(v, "FAILED")
        self.assertEqual(r["failures"][0]["status"], "corrupt")

    def test_missing_artifact_failed(self):
        v, r = bv.audit(self.root, self.manifest([{"path": "nope.tar.gz"}]))
        self.assertEqual(v, "FAILED")
        self.assertEqual(r["failures"][0]["status"], "missing")

    def test_too_small_failed(self):
        with open(os.path.join(self.root, "a.txt"), "w") as f:
            f.write("x")
        v, _ = bv.audit(self.root, self.manifest([{"path": "a.txt", "min_size": 100}]))
        self.assertEqual(v, "FAILED")

    def test_min_entries_failed(self):
        make_tar(os.path.join(self.root, "cooper.tar.gz"), n=1)
        v, r = bv.audit(self.root, self.manifest(
            [{"path": "cooper.tar.gz", "min_entries": 5}]))
        self.assertEqual(v, "FAILED")
        self.assertEqual(r["failures"][0]["status"], "corrupt")

    def test_bad_json_failed(self):
        with open(os.path.join(self.root, "s.json"), "w") as f:
            f.write("{not json")
        v, _ = bv.audit(self.root, self.manifest([{"path": "s.json", "kind": "json"}]))
        self.assertEqual(v, "FAILED")

    def test_missing_dir_incomplete(self):
        v, _ = bv.audit(os.path.join(self.dir, "ghost"), None)
        self.assertEqual(v, "INCOMPLETE")

    def test_empty_dir_no_manifest_incomplete(self):
        v, _ = bv.audit(self.root, None)
        self.assertEqual(v, "INCOMPLETE")

    def test_empty_manifest_incomplete(self):
        v, _ = bv.audit(self.root, {"artifacts": []})
        self.assertEqual(v, "INCOMPLETE")

    def test_unknown_kind_incomplete(self):
        with open(os.path.join(self.root, "a.bin"), "wb") as f:
            f.write(b"1234")
        v, _ = bv.audit(self.root, self.manifest([{"path": "a.bin", "kind": "weird"}]))
        self.assertEqual(v, "INCOMPLETE")

    def test_failure_wins_over_incomplete(self):
        v, _ = bv.audit(self.root, self.manifest(
            [{"path": "gone.tar.gz"}, {"path": "x", "kind": "weird"}]))
        self.assertEqual(v, "FAILED")

    def test_auto_discovery(self):
        make_tar(os.path.join(self.root, "a.tar.gz"))
        with open(os.path.join(self.root, "b.json"), "w") as f:
            json.dump([1], f)
        v, r = bv.audit(self.root, None)
        self.assertEqual(v, "VERIFIED")
        self.assertEqual(len(r["artifacts"]), 2)

    def test_missing_run_log_incomplete(self):
        make_tar(os.path.join(self.root, "a.tar.gz"))
        v, _ = bv.audit(self.root, self.manifest(
            [{"path": "a.tar.gz"}], run_log="nope.log"))
        self.assertEqual(v, "INCOMPLETE")

    def test_full_read_good_archive(self):
        make_tar(os.path.join(self.root, "a.tar.gz"))
        v, _ = bv.audit(self.root, self.manifest([{"path": "a.tar.gz"}]), full_read=True)
        self.assertEqual(v, "VERIFIED")

    def test_exit_codes(self):
        make_tar(os.path.join(self.root, "a.tar.gz"))
        mp = os.path.join(self.dir, "m.json")
        with open(mp, "w") as f:
            json.dump({"artifacts": [{"path": "a.tar.gz"}]}, f)
        self.assertEqual(bv.main([self.root, "--manifest", mp]), 0)
        self.assertEqual(bv.main([os.path.join(self.dir, "ghost")]), 2)


if __name__ == "__main__":
    unittest.main()
