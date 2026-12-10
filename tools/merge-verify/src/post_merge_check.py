#!/usr/bin/env python3
"""post-merge-check -- one honest verdict for a merged tree.

Runs the two existing, independent checks over the same checkout and
combines their verdicts without reimplementing either tool:

* merge-verify (``merge_verify.py`` next to this file) proves the
  merged tree *runs*: identity, clean tree, configured/discovered
  checks. Verdicts VERIFIED / FAILED / INCOMPLETE (exit 0/1/2).
* blob-guard (``../../blob-guard/src/blob_guard.py``) proves the
  files in it are *plain source*, not whole-file base64 transport
  blobs. Verdicts CLEAN / WRAPPED / INCOMPLETE (exit 0/1/2).

Why both: on 2026-11-25 four files merged to quantum ``main`` as
base64 blobs (PR #380) while hash comparisons matched the same
encoded payload; a tree can also pass its test suite while a file
no test imports sits wrapped. Neither check alone earns "verified".

Scope: by default blob-guard scans the whole checkout (it decides
which extensions are text-expected and which directories to skip).
``--changed-from REF`` instead scans only files changed between REF
and HEAD (``git diff --diff-filter=ACMRT``), read from the working
tree -- e.g. ``--changed-from origin/main`` on a PR branch, or the
pre-merge tip on a merged tree. Changed-files mode deliberately
does not vouch for pre-existing files; the report says which scope
ran. Zero changed files, or none blob-guard will scan, is
INCOMPLETE, never a pass.

Combined verdict and precedence:

* FAILED (1) -- a definite failure was *observed*: merge-verify
  FAILED, blob-guard WRAPPED, or blob-guard named wrapped files
  even inside an INCOMPLETE result (it reports INCOMPLETE when
  errors coexist, but a named wrapped file is still proven).
  A definite failure wins over any INCOMPLETE alongside it; the
  incomplete reasons are still listed.
* INCOMPLETE (2) -- no definite failure, but a verdict is not
  possible: either tool INCOMPLETE, a tool missing/unrunnable,
  unparseable or self-contradictory tool output (verdict/exit-code
  mismatch), or the changed-files diff could not be taken.
  INCOMPLETE dominates a pass: one green check never upgrades a
  missing one.
* VERIFIED (0) -- only merge-verify VERIFIED *and* blob-guard CLEAN.

Stdlib only. Read-only with respect to the target, with merge-verify's
own caveat: the checks it is configured to run may execute tests or
builds (and it fails the run if they dirty a clean tree). Blob-guard
runs first, on the tree as checked out, before any check can touch it.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MERGE_VERDICTS = {"VERIFIED": 0, "FAILED": 1, "INCOMPLETE": 2}
BLOB_VERDICTS = {"CLEAN": 0, "WRAPPED": 1, "INCOMPLETE": 2}
EXIT = {"VERIFIED": 0, "FAILED": 1, "INCOMPLETE": 2}


def default_blob_guard() -> Path:
    """Repo layout first, then a sibling copy, then the skill layout."""
    candidates = [
        HERE / ".." / ".." / "blob-guard" / "src" / "blob_guard.py",
        HERE / "blob_guard.py",
        HERE / ".." / ".." / ".." / "local-blob-guard" / "scripts" / "src" / "blob_guard.py",
    ]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return candidates[0].resolve()


def run_tool(name: str, tool: Path, args: list[str], verdicts: dict) -> tuple[dict | None, str | None]:
    """Run one tool with --json expected in args; validate what it says.

    Returns (result, None) only for parseable JSON whose verdict is
    known and whose process exit code matches that verdict.
    """
    if not tool.is_file():
        return None, f"{name} tool missing: {tool}"
    try:
        proc = subprocess.run([sys.executable, str(tool), *args],
                              capture_output=True, text=True, errors="replace")
    except OSError as exc:
        return None, f"{name} could not run: {exc}"
    try:
        data = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        tail = (proc.stdout + proc.stderr).strip()[-300:]
        return None, f"{name} output unparseable (exit {proc.returncode}): {tail!r}"
    if not isinstance(data, dict) or data.get("verdict") not in verdicts:
        return None, f"{name} output has no known verdict: {str(data)[:200]!r}"
    if proc.returncode != verdicts[data["verdict"]]:
        return None, (f"{name} verdict {data['verdict']} contradicts its "
                      f"exit code {proc.returncode}")
    return data, None


def changed_files(repo: Path, ref: str) -> tuple[list[str] | None, str | None]:
    proc = subprocess.run(
        ["git", "-C", str(repo), "diff", "--name-only", "-z",
         "--diff-filter=ACMRT", ref, "HEAD"],
        capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        return None, f"changed-files diff failed for {ref!r}: {proc.stderr.strip()[-300:]}"
    names = [n for n in proc.stdout.split("\0") if n]
    return [n for n in names if (repo / n).is_file()], None


def combine(merge: dict | None, blob: dict | None, errors: list[str]) -> tuple[str, list[str], list[str]]:
    """(verdict, definite failures, incomplete reasons). See module doc."""
    failures: list[str] = []
    incomplete: list[str] = list(errors)
    if merge is None:
        incomplete.append("merge-verify produced no verdict")
    elif merge["verdict"] == "FAILED":
        failures.append("merge-verify FAILED")
    elif merge["verdict"] == "INCOMPLETE":
        incomplete.append("merge-verify INCOMPLETE")
    if blob is None:
        incomplete.append("blob-guard produced no verdict")
    else:
        wrapped = blob.get("wrapped") or []
        if blob["verdict"] == "WRAPPED" or wrapped:
            paths = ", ".join(str(w.get("path", "?")) for w in wrapped) or "unnamed"
            failures.append(f"blob-guard found wrapped file(s): {paths}")
        if blob["verdict"] == "INCOMPLETE":
            incomplete.append("blob-guard INCOMPLETE")
    if failures:
        return "FAILED", failures, incomplete
    if incomplete or merge is None or blob is None:
        return "INCOMPLETE", failures, incomplete
    if merge["verdict"] == "VERIFIED" and blob["verdict"] == "CLEAN":
        return "VERIFIED", failures, incomplete
    return "INCOMPLETE", failures, incomplete + ["unrecognised verdict pair"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="post-merge-check",
        description="merge-verify + blob-guard over one checkout, one verdict.")
    ap.add_argument("--repo", required=True, help="Path to git work tree")
    ap.add_argument("--config", default=None, help="merge-verify config path")
    ap.add_argument("--expect-head", default=None)
    ap.add_argument("--expect-ancestor", default=None)
    ap.add_argument("--no-auto-discover", action="store_true")
    ap.add_argument("--changed-from", default=None, metavar="REF",
                    help="Scan only files changed REF..HEAD instead of the whole tree")
    ap.add_argument("--allow", default=None, help="blob-guard allow file")
    ap.add_argument("--merge-verify-tool", type=Path, default=HERE / "merge_verify.py")
    ap.add_argument("--blob-guard-tool", type=Path, default=None)
    ap.add_argument("--json", action="store_true", help="Emit one JSON object")
    args = ap.parse_args(argv)

    repo = Path(args.repo)
    errors: list[str] = []
    blob_tool = args.blob_guard_tool or default_blob_guard()

    # 1. blob-guard first, on the tree as checked out.
    blob = None
    changed = None
    if args.changed_from:
        scope = f"changed:{args.changed_from}..HEAD"
        changed, err = changed_files(repo, args.changed_from)
        if err:
            errors.append(err)
        elif not changed:
            errors.append(f"no changed files between {args.changed_from!r} and HEAD")
    else:
        scope = "whole-tree"
    if not errors:
        targets = [str(repo / n) for n in changed] if changed is not None else [str(repo)]
        blob_args = (["--allow", args.allow] if args.allow else []) + ["--json", *targets]
        blob, err = run_tool("blob-guard", blob_tool, blob_args, BLOB_VERDICTS)
        if err:
            errors.append(err)

    # 2. merge-verify always runs, even if the blob half could not.
    mv_args = ["--repo", str(repo), "--json"]
    for flag, val in (("--config", args.config), ("--expect-head", args.expect_head),
                      ("--expect-ancestor", args.expect_ancestor)):
        if val:
            mv_args += [flag, val]
    if args.no_auto_discover:
        mv_args.append("--no-auto-discover")
    merge, err = run_tool("merge-verify", args.merge_verify_tool, mv_args, MERGE_VERDICTS)
    if err:
        errors.append(err)

    verdict, failures, incomplete = combine(merge, blob, errors)
    result = {
        "verdict": verdict, "exit_code": EXIT[verdict], "repo": str(repo),
        "scope": scope, "changed_files": changed,
        "failures": failures, "incomplete_reasons": incomplete,
        "merge_verify": merge, "blob_guard": blob,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"post-merge-check: {verdict}  (scope: {scope})")
        print(f"  merge-verify: {merge['verdict'] if merge else 'no verdict'}")
        if blob:
            print(f"  blob-guard:   {blob['verdict']} "
                  f"(scanned={blob.get('scanned')}, wrapped={len(blob.get('wrapped') or [])})")
        else:
            print("  blob-guard:   no verdict")
        for f in failures:
            print(f"  FAILED: {f}")
        for r in incomplete:
            print(f"  incomplete: {r}")
        print(f"  exit: {EXIT[verdict]}")
    return EXIT[verdict]


if __name__ == "__main__":
    sys.exit(main())
