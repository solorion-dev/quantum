import base64
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from post_merge_check import combine  # noqa: E402

SRC = Path(__file__).resolve().parents[1] / "src" / "post_merge_check.py"
PLAIN = "# a real source file with spaces and lines\n" * 6 + "print('done')\n"
WRAPPED = base64.b64encode(PLAIN.encode()).decode() + "\n"


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True,
                   capture_output=True, text=True)


def make_repo(tmp_path, check_code="pass", files=None, config=True):
    repo = tmp_path / "repo"; repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@t.t"); git(repo, "config", "user.name", "T")
    if config:
        (repo / "merge-verify.json").write_text(json.dumps({"checks": [
            {"name": "smoke", "command": [sys.executable, "-c", check_code]}]}))
    for name, content in (files or {"app.py": PLAIN}).items():
        (repo / name).write_text(content)
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "base")
    return repo


def commit(repo, name, content, msg="change"):
    (repo / name).write_text(content)
    git(repo, "add", "-A"); git(repo, "commit", "-qm", msg)


def head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


def run(repo, *extra):
    p = subprocess.run([sys.executable, str(SRC), "--repo", str(repo), "--json", *extra],
                       capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


# --- combine(): the precedence table -------------------------------------
def test_both_pass_verified():
    assert combine({"verdict": "VERIFIED"}, {"verdict": "CLEAN", "wrapped": []}, [])[0] == "VERIFIED"

def test_wrapped_blocks_verified():
    v, f, _ = combine({"verdict": "VERIFIED"},
                      {"verdict": "WRAPPED", "wrapped": [{"path": "x.py"}]}, [])
    assert v == "FAILED" and "x.py" in f[0]

def test_merge_failed_blocks_clean():
    assert combine({"verdict": "FAILED"}, {"verdict": "CLEAN", "wrapped": []}, [])[0] == "FAILED"

def test_incomplete_dominates_pass():
    assert combine({"verdict": "VERIFIED"}, {"verdict": "INCOMPLETE", "wrapped": []}, [])[0] == "INCOMPLETE"
    assert combine({"verdict": "INCOMPLETE"}, {"verdict": "CLEAN", "wrapped": []}, [])[0] == "INCOMPLETE"
    assert combine({"verdict": "VERIFIED"}, None, ["tool missing"])[0] == "INCOMPLETE"

def test_definite_failure_wins_over_incomplete_but_lists_it():
    v, f, i = combine({"verdict": "FAILED"}, None, ["blob-guard tool missing"])
    assert v == "FAILED" and f and any("missing" in r for r in i)

def test_wrapped_named_inside_blob_incomplete_is_failure():
    # blob-guard says INCOMPLETE when errors coexist, but a named
    # wrapped file is proven, not missing.
    v, f, i = combine({"verdict": "VERIFIED"},
                      {"verdict": "INCOMPLETE", "wrapped": [{"path": "y.py"}]}, [])
    assert v == "FAILED" and "y.py" in f[0] and i


# --- integration: real git repos, real tools ------------------------------
def test_clean_repo_verified(tmp_path):
    code, r = run(make_repo(tmp_path))
    assert code == 0 and r["verdict"] == "VERIFIED" and r["scope"] == "whole-tree"
    assert r["blob_guard"]["verdict"] == "CLEAN" and r["merge_verify"]["verdict"] == "VERIFIED"

def test_planted_wrapped_file_blocks_even_when_checks_pass(tmp_path):
    repo = make_repo(tmp_path, files={"app.py": PLAIN, "unimported.py": WRAPPED})
    code, r = run(repo)
    assert r["merge_verify"]["verdict"] == "VERIFIED"  # the Nov 25 shape
    assert code == 1 and r["verdict"] == "FAILED"
    assert any("unimported.py" in f for f in r["failures"])

def test_failing_check_fails(tmp_path):
    code, r = run(make_repo(tmp_path, check_code="raise SystemExit(3)"))
    assert code == 1 and r["verdict"] == "FAILED" and r["blob_guard"]["verdict"] == "CLEAN"

def test_no_config_is_incomplete_never_verified(tmp_path):
    code, r = run(make_repo(tmp_path, config=False))
    assert code == 2 and r["verdict"] == "INCOMPLETE"

def test_expect_head_passthrough(tmp_path):
    repo = make_repo(tmp_path)
    assert run(repo, "--expect-head", head(repo))[0] == 0
    code, r = run(repo, "--expect-head", "0" * 40)
    assert code == 1 and r["verdict"] == "FAILED"

def test_changed_mode_scans_only_the_diff(tmp_path):
    repo = make_repo(tmp_path, files={"app.py": PLAIN, "old.py": WRAPPED})
    base = head(repo)
    commit(repo, "new.py", PLAIN)
    code, r = run(repo, "--changed-from", base)
    assert code == 0 and r["changed_files"] == ["new.py"] and r["scope"].startswith("changed:")
    assert run(repo)[0] == 1  # whole tree still catches the old blob

def test_changed_mode_wrapped_change_fails(tmp_path):
    repo = make_repo(tmp_path); base = head(repo)
    commit(repo, "sneaky.py", WRAPPED)
    code, r = run(repo, "--changed-from", base)
    assert code == 1 and any("sneaky.py" in f for f in r["failures"])

def test_changed_mode_no_changes_incomplete(tmp_path):
    repo = make_repo(tmp_path)
    code, r = run(repo, "--changed-from", head(repo))
    assert code == 2 and r["verdict"] == "INCOMPLETE"

def test_changed_mode_bad_ref_incomplete_merge_still_runs(tmp_path):
    code, r = run(make_repo(tmp_path), "--changed-from", "no-such-ref")
    assert code == 2 and r["merge_verify"]["verdict"] == "VERIFIED"

def test_missing_blob_tool_incomplete(tmp_path):
    code, r = run(make_repo(tmp_path), "--blob-guard-tool", "/nonexistent/blob_guard.py")
    assert code == 2 and any("missing" in x for x in r["incomplete_reasons"])

def test_missing_blob_tool_plus_failing_check_is_failed(tmp_path):
    repo = make_repo(tmp_path, check_code="raise SystemExit(1)")
    code, r = run(repo, "--blob-guard-tool", "/nonexistent/blob_guard.py")
    assert code == 1 and r["incomplete_reasons"]

def test_unparseable_and_contradictory_tool_output(tmp_path):
    repo = make_repo(tmp_path)
    fake = tmp_path / "fake.py"; fake.write_text("print('not json')\n")
    code, r = run(repo, "--blob-guard-tool", str(fake))
    assert code == 2 and any("unparseable" in x for x in r["incomplete_reasons"])
    fake.write_text("import json,sys\nprint(json.dumps({'verdict':'CLEAN','wrapped':[]}))\nsys.exit(1)\n")
    code, r = run(repo, "--blob-guard-tool", str(fake))
    assert code == 2 and any("contradicts" in x for x in r["incomplete_reasons"])

def test_allow_file_passthrough(tmp_path):
    repo = make_repo(tmp_path, files={"app.py": PLAIN, "fixture.py": WRAPPED})
    allow = tmp_path / "allow.txt"; allow.write_text("fixture.py\n")
    assert run(repo, "--allow", str(allow))[0] == 0

def test_human_output(tmp_path):
    repo = make_repo(tmp_path, files={"app.py": PLAIN, "x.py": WRAPPED})
    p = subprocess.run([sys.executable, str(SRC), "--repo", str(repo)],
                       capture_output=True, text=True)
    assert p.returncode == 1 and "post-merge-check: FAILED" in p.stdout and "x.py" in p.stdout
