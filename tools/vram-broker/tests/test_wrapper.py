"""Offline tests for the vram-broker shell wrapper.

The sibling drivers in this folder (live_test_driver.py etc.) are LIVE
drivers against a real GPU/ComfyUI and must never run as unit tests.
This file is the opposite: it exercises only the wrapper's argument
routing, using a stub vram_broker.py in a temp dir that records the
argv it receives. No GPU, daemon, or network is touched.

Run:  python3 -m unittest tests.test_wrapper -v
  or: python3 -m pytest tests/test_wrapper.py -q
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / "vram-broker"
REAL_PY = Path(__file__).resolve().parent.parent / "vram_broker.py"

STUB = """\
import json, sys
print(json.dumps(sys.argv[1:]))
"""


def make_sandbox(tmp: Path, target_py: Path) -> Path:
    """Copy the wrapper into tmp, retargeting its absolute paths.

    The deployed wrapper hardcodes /usr/bin/python3, the deployed
    vram_broker.py path, and the live config path. Rewriting exactly
    those three tokens lets the real wrapper logic run against a stub
    (or the real script) offline, without touching the live paths.
    """
    config = tmp / "config.json"
    config.write_text("{}")
    text = WRAPPER.read_text()
    text = text.replace("/usr/bin/python3", sys.executable)
    text = text.replace("/home/scott/vram-broker/vram_broker.py",
                          str(target_py))
    text = text.replace("/home/scott/.cooper/vram-broker/config.json",
                          str(config))
    wrapper = tmp / "vram-broker"
    wrapper.write_text(text)
    wrapper.chmod(0o755)
    return wrapper


def run(wrapper: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(wrapper), *args], capture_output=True,
                          text=True, timeout=30)


class WrapperRoutingTests(unittest.TestCase):
    """Stub target: assert the exact argv the wrapper forwards."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vram-wrapper-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.stub = self.tmp / "vram_broker.py"
        self.stub.write_text(STUB)
        self.wrapper = make_sandbox(self.tmp, self.stub)
        self.config = str(self.tmp / "config.json")

    def argv(self, *args: str):
        proc = run(self.wrapper, *args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_bare_is_status_with_live_config(self):
        self.assertEqual(self.argv(),
                         ["status", "--config", self.config])

    def test_explicit_status_is_not_duplicated(self):
        # Regression for TRK-0889: the old wrapper hardcoded `status`
        # and appended "$@", so `vram-broker status` reached argparse
        # as `status status` and exited 2.
        self.assertEqual(self.argv("status"),
                         ["status", "--config", self.config])

    def test_status_extra_args_follow_wrapper_config(self):
        # A caller-supplied --config after the verb comes last, so it
        # wins over the wrapper's live config in argparse.
        self.assertEqual(
            self.argv("status", "--config", "other.json"),
            ["status", "--config", self.config, "--config", "other.json"])

    def test_restore_forwarded_unchanged(self):
        self.assertEqual(self.argv("restore"), ["restore"])

    def test_run_forwarded_unchanged(self):
        self.assertEqual(self.argv("run"), ["run"])

    def test_leading_flag_forwarded_unchanged(self):
        self.assertEqual(self.argv("--help"), ["--help"])

    def test_leading_config_and_verb_forwarded_unchanged(self):
        self.assertEqual(self.argv("--config", "x.json", "status"),
                         ["--config", "x.json", "status"])


@unittest.skipUnless(REAL_PY.exists(), "real vram_broker.py not present")
class WrapperAgainstRealScriptTests(unittest.TestCase):
    """The wrapper + the real argparse: `status` must not exit 2."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vram-wrapper-real-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.wrapper = make_sandbox(self.tmp, REAL_PY)

    def test_status_verb_accepted_by_real_argparse(self):
        proc = run(self.wrapper, "status")
        self.assertNotIn("unrecognized arguments", proc.stderr)
        self.assertNotEqual(proc.returncode, 2, proc.stderr)

    def test_bare_and_status_agree(self):
        bare = run(self.wrapper)
        explicit = run(self.wrapper, "status")
        self.assertEqual(bare.returncode, explicit.returncode)
        self.assertNotIn("unrecognized arguments", explicit.stderr)


if __name__ == "__main__":
    unittest.main()
