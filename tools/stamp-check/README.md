# stamp-check

A **read-only, stdlib-only checker** that verifies the version stamp
**committed at HEAD** of a git repo is the stamp it should be — so a
stale, same-size stamp file can never again pass a publish silently.

## Why it exists (Nov 28, 2026)

The Quantum UI publish pipeline silently shipped nothing for three
releases. Kit zips extract with 1980 mtimes; the publish rsync into
the Tritium build clone used its default size+mtime quick-check.
`version.json` has the same byte size at every version, so rsync
**skipped it on every publish since .3** — the committed tree stamp
stayed `v2026.11.28.3-stable` through .4/.5/.6. The .6 Release
workflow read the stale stamp, saw that release already existed, and
exited green without publishing. Every surface looked healthy; only
the committed stamp was wrong, and nothing ever read it back.

The standing fix (AGENTS.md) is `rsync --checksum` **plus** a
post-commit `git show HEAD:version.json` check before pushing.
stamp-check is that check as a tool, with verdicts instead of a
manual eyeball.

## What it compares

1. **HEAD** — `git show HEAD:<file>` (what will be pushed; what a
   Release workflow will read)
2. **Worktree** — `<repo>/<file>` on disk (what was meant to be committed)
3. **`--expect VERSION`** (optional) — the version this publish claims to be
4. **`--source PATH`** (optional) — an independent stamp file (e.g. the
   extracted release source's `version.json`) that must equal HEAD's

Stamp extraction: JSON files use the first present of the top-level
keys `version` / `Version` / `VERSION` (string values). Non-JSON files
are treated as plain text whose entire trimmed content is the version
(for `.version-state` style files). JSON with no version key is
INCOMPLETE — an unreadable stamp is never a pass.

## Verdicts

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | VERIFIED | HEAD stamp parses; worktree == HEAD; every requested comparison (`--expect`, `--source`) matches HEAD |
| 1 | STALE | Any comparison mismatches — each reported with both values. Worktree != HEAD is the exact Nov 28 shape: the fix was on disk but never committed |
| 2 | INCOMPLETE | Repo missing / not a git tree, git fails, stamp absent at HEAD or on disk, unparseable, no version key, or `--source` missing/unparseable. Usage errors also exit 2 with **no** verdict line |

## Run it

```bash
python3 src/stamp_check.py --repo /path/to/repo
python3 src/stamp_check.py --repo /path/to/repo --expect v2026.11.29.1-stable
python3 src/stamp_check.py --repo /path/to/repo --source /path/to/extracted/version.json
python3 src/stamp_check.py --repo /path/to/repo --file .version-state
python3 src/stamp_check.py --repo /path/to/repo --json
python3 -m unittest discover -s tests -v   # 14 tests
```

## Where it slots in — the publish-pipeline checklist

After commit, **before push**:

1. Publish rsync uses `--checksum` (never bare size+mtime quick-check
   for stamp files).
2. Commit the publish tree.
3. `python3 src/stamp_check.py --repo <build-clone> --expect <new version>`
   — **VERIFIED (exit 0) is required to proceed.** STALE means the new
   stamp never landed in the commit; INCOMPLETE means the check itself
   could not prove anything. Both stop the push.
4. Push, then let the Release workflow read the stamp from HEAD —
   the same bytes stamp-check just verified.

## Pairs with

- `merge-verify` — merge-verify proves the merged tree runs;
  stamp-check proves the version it claims to be is the version
  actually committed.
- `blob-guard` — blob-guard proves files are plain source, not
  transport-wrapped; stamp-check proves the stamp's *value* survived
  the trip into HEAD. Same discipline: a missing or unproven input is
  never a pass.

## Layout

```
README.md
src/stamp_check.py
tests/test_stamp_check.py
examples/example_report.md   (real captured VERIFIED + Nov 28 STALE runs)
```

Intended repo home: `tools/stamp-check/` in the quantum monorepo
(solorion-dev/quantum), alongside `tools/blob-guard/`.
