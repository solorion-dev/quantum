#!/usr/bin/env python3
"""stamp-check — verify the version stamp committed at HEAD is not stale.

Read-only, stdlib-only checker. It compares the version stamp in three
places that must agree before a publish is trusted:

  1. HEAD      — `git show HEAD:<file>` (what will actually be pushed /
                 what a Release workflow will read),
  2. worktree  — <repo>/<file> on disk (what was meant to be committed),
  3. optionally an expected version (--expect) and/or an independent
     source file (--source, e.g. the extracted release zip's copy).

Origin: on 2026-11-28 the Quantum UI publish pipeline silently shipped
nothing for three releases. Kit zips extract with 1980 mtimes, and the
publish rsync into the Tritium build clone used its default size+mtime
quick-check. version.json has the same byte size at every version, so
rsync SKIPPED it on every publish since .3: the committed tree stamp
stayed v2026.11.28.3-stable through .4/.5/.6. The .6 Release workflow
then read the stale stamp, saw that release already existed, and
exited green without publishing. Every surface looked healthy; only
the committed stamp was wrong, and nothing ever read it back.

The standing fix (AGENTS.md) is rsync --checksum plus a post-commit
`git show HEAD:version.json` check before pushing. stamp-check IS
that check, as a tool with verdicts instead of a manual eyeball.

Stamp extraction: the stamp file is parsed as JSON and the version is
the first present of the top-level keys "version", "Version",
"VERSION" with a string value. A file that is not JSON is treated as
plain text whose entire trimmed content is the version string (for
.version-state style files). JSON that parses but has no version key
is INCOMPLETE — a stamp we cannot read is never a pass.

Verdicts / exit codes:
  * 0 VERIFIED   — HEAD stamp exists and parses, worktree == HEAD, and
                   every requested comparison (--expect, --source)
                   matches HEAD.
  * 1 STALE      — any comparison mismatches. Worktree != HEAD is the
                   exact Nov 28 shape: the fix existed on disk but was
                   never committed.
  * 2 INCOMPLETE — repo missing / not a git tree, git fails, stamp
                   absent at HEAD or on disk, unparseable, no version
                   key, or --source missing/unparseable. Argparse
                   usage errors also exit 2 but print no verdict line.

Read-only: the only git commands run are `git rev-parse` and
`git show`. Nothing is written, nothing is fetched, no network.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

VERSION_KEYS = ("version", "Version", "VERSION")


def extract_version(text: str) -> tuple[str | None, str | None]:
    """Return (version, error). Exactly one of the two is None."""
    stripped = text.strip()
    if not stripped:
        return None, "stamp is empty"
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        # Plain-text stamp: the whole trimmed content is the version.
        # A multi-line non-JSON file is not a plausible stamp.
        if "\n" in stripped:
            return None, "stamp is neither JSON nor a single-line plain-text version"
        return stripped, None
    if not isinstance(data, dict):
        return None, "stamp JSON is not an object; no version key"
    for key in VERSION_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value, None
    return None, "stamp JSON has no version key (version/Version/VERSION)"


def git_show_head(repo: Path, rel_file: str) -> tuple[str | None, str | None]:
    """Return (file text at HEAD, error) using git show only."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "show", f"HEAD:{rel_file}"],
            capture_output=True, text=True,
        )
    except OSError as exc:
        return None, f"git unavailable: {exc}"
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()
        tail = detail[-1] if detail else "git show failed"
        return None, f"cannot read HEAD:{rel_file}: {tail}"
    return proc.stdout, None


def is_git_tree(repo: Path) -> str | None:
    """Return an error string if repo is not a git working tree, else None."""
    if not repo.exists():
        return f"repo does not exist: {repo}"
    if not repo.is_dir():
        return f"repo is not a directory: {repo}"
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True,
        )
    except OSError as exc:
        return f"git unavailable: {exc}"
    if proc.returncode != 0 or proc.stdout.strip() != "true":
        return f"not a git working tree: {repo}"
    return None


def read_stamp_file(path: Path) -> tuple[str | None, str | None]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"unreadable: {exc}"
    return extract_version(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify the version stamp committed at HEAD matches "
                    "the worktree (and optionally --expect / --source).")
    ap.add_argument("--repo", required=True, type=Path,
                    help="Path to a git working tree.")
    ap.add_argument("--file", default="version.json",
                    help="Repo-relative stamp file (default: version.json).")
    ap.add_argument("--expect", default=None,
                    help="Version HEAD must equal, e.g. the new release version.")
    ap.add_argument("--source", type=Path, default=None,
                    help="Independent stamp file whose version must equal HEAD's.")
    ap.add_argument("--json", action="store_true", help="Emit JSON.")
    args = ap.parse_args(argv)

    repo: Path = args.repo
    rel_file: str = args.file
    checks: list[dict] = []
    errors: list[str] = []

    def check(name: str, ok: bool | None, detail: str) -> None:
        status = "error" if ok is None else ("pass" if ok else "fail")
        checks.append({"name": name, "status": status, "detail": detail})

    head_version: str | None = None
    worktree_version: str | None = None
    source_version: str | None = None

    # --- gather inputs; any missing/unproven input is INCOMPLETE ---
    tree_err = is_git_tree(repo)
    if tree_err:
        errors.append(tree_err)
        check("repo_is_git_tree", None, tree_err)
    else:
        check("repo_is_git_tree", True, f"{repo} is a git working tree")

        head_text, head_err = git_show_head(repo, rel_file)
        if head_err:
            errors.append(head_err)
            check("head_stamp_readable", None, head_err)
        else:
            head_version, parse_err = extract_version(head_text or "")
            if parse_err:
                errors.append(f"HEAD:{rel_file}: {parse_err}")
                check("head_stamp_readable", None, f"HEAD:{rel_file}: {parse_err}")
            else:
                check("head_stamp_readable", True,
                      f"HEAD:{rel_file} version = {head_version}")

        worktree_path = repo / rel_file
        if not worktree_path.is_file():
            err = f"worktree stamp missing: {worktree_path}"
            errors.append(err)
            check("worktree_stamp_readable", None, err)
        else:
            worktree_version, wt_err = read_stamp_file(worktree_path)
            if wt_err:
                errors.append(f"worktree {rel_file}: {wt_err}")
                check("worktree_stamp_readable", None, f"worktree {rel_file}: {wt_err}")
            else:
                check("worktree_stamp_readable", True,
                      f"worktree {rel_file} version = {worktree_version}")

    if args.source is not None:
        if not args.source.is_file():
            err = f"source stamp missing: {args.source}"
            errors.append(err)
            check("source_stamp_readable", None, err)
        else:
            source_version, src_err = read_stamp_file(args.source)
            if src_err:
                errors.append(f"source {args.source}: {src_err}")
                check("source_stamp_readable", None, f"source {args.source}: {src_err}")
            else:
                check("source_stamp_readable", True,
                      f"source {args.source} version = {source_version}")

    # --- comparisons; only run when both sides were proven readable ---
    stale = False
    if head_version is not None and worktree_version is not None:
        ok = worktree_version == head_version
        stale = stale or not ok
        check("worktree_matches_head", ok,
              f"worktree {worktree_version!r} vs HEAD {head_version!r}"
              + ("" if ok else " — fix present on disk but not committed"))
    if args.expect is not None and head_version is not None:
        ok = head_version == args.expect
        stale = stale or not ok
        check("head_matches_expect", ok,
              f"HEAD {head_version!r} vs expected {args.expect!r}")
    if args.source is not None and head_version is not None and source_version is not None:
        ok = source_version == head_version
        stale = stale or not ok
        check("source_matches_head", ok,
              f"source {source_version!r} vs HEAD {head_version!r}")

    if errors:
        verdict, code = "INCOMPLETE", 2
    elif stale:
        verdict, code = "STALE", 1
    else:
        verdict, code = "VERIFIED", 0

    versions = {
        "head": head_version,
        "worktree": worktree_version,
        "expect": args.expect,
        "source": source_version,
    }

    if args.json:
        print(json.dumps({
            "verdict": verdict,
            "repo": str(repo),
            "file": rel_file,
            "versions": versions,
            "checks": checks,
            "errors": errors,
        }, indent=2))
    else:
        print(f"repo: {repo}")
        print(f"file: {rel_file}")
        print(f"HEAD version: {head_version if head_version is not None else '(unreadable)'}")
        print(f"worktree version: "
              f"{worktree_version if worktree_version is not None else '(unreadable)'}")
        if args.expect is not None:
            print(f"expected version: {args.expect}")
        if args.source is not None:
            print(f"source: {args.source} "
                  f"(version: {source_version if source_version is not None else '(unreadable)'})")
        for c in checks:
            print(f"CHECK {c['name']}: {c['status'].upper()} — {c['detail']}")
        for e in errors:
            print(f"ERROR {e}")
        print(f"VERDICT: {verdict}")
    return code


if __name__ == "__main__":
    sys.exit(main())
