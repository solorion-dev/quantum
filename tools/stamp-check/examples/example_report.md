# stamp-check — example runs

Both outputs below were captured verbatim by actually running the tool
against a throwaway git repo during the build (the `/tmp/...` repo path
is that temp repo). The STALE run reproduces the Nov 28, 2026 incident
shape exactly: `.3` committed, `.6` written to disk but never committed.

## VERIFIED run

Setup: repo with `{"version": "v2026.11.28.3-stable"}` committed as
`version.json`, worktree identical.

```bash
python3 src/stamp_check.py --repo <repo> --expect v2026.11.28.3-stable
# exit 0
```

```
repo: /tmp/tmp.eoKGFGW1nr/repo
file: version.json
HEAD version: v2026.11.28.3-stable
worktree version: v2026.11.28.3-stable
expected version: v2026.11.28.3-stable
CHECK repo_is_git_tree: PASS — /tmp/tmp.eoKGFGW1nr/repo is a git working tree
CHECK head_stamp_readable: PASS — HEAD:version.json version = v2026.11.28.3-stable
CHECK worktree_stamp_readable: PASS — worktree version.json version = v2026.11.28.3-stable
CHECK worktree_matches_head: PASS — worktree 'v2026.11.28.3-stable' vs HEAD 'v2026.11.28.3-stable'
CHECK head_matches_expect: PASS — HEAD 'v2026.11.28.3-stable' vs expected 'v2026.11.28.3-stable'
VERDICT: VERIFIED
```

## STALE run — the Nov 28 shape

Same repo, then `version.json` on disk edited to `.6` **without
committing** (what the rsync quick-check skip produced in the build
clone), and the publish expects `.6`:

```bash
python3 src/stamp_check.py --repo <repo> --expect v2026.11.28.6-stable
# exit 1
```

```
repo: /tmp/tmp.eoKGFGW1nr/repo
file: version.json
HEAD version: v2026.11.28.3-stable
worktree version: v2026.11.28.6-stable
expected version: v2026.11.28.6-stable
CHECK repo_is_git_tree: PASS — /tmp/tmp.eoKGFGW1nr/repo is a git working tree
CHECK head_stamp_readable: PASS — HEAD:version.json version = v2026.11.28.3-stable
CHECK worktree_stamp_readable: PASS — worktree version.json version = v2026.11.28.6-stable
CHECK worktree_matches_head: FAIL — worktree 'v2026.11.28.6-stable' vs HEAD 'v2026.11.28.3-stable' — fix present on disk but not committed
CHECK head_matches_expect: FAIL — HEAD 'v2026.11.28.3-stable' vs expected 'v2026.11.28.6-stable'
VERDICT: STALE
```

On Nov 28 this is the run that would have stopped the publish: HEAD
still carried `.3`, so the Release workflow would have read the stale
stamp and exited green. stamp-check exits 1 and names both values.
