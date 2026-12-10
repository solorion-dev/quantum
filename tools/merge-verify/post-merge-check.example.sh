#!/bin/sh
# Post-merge verification, both halves. Usage:
#   sh post-merge-check.example.sh /path/to/checkout [merged-tip-sha] [pre-merge-ref]
# With a pre-merge ref, blob-guard scans only that merge's changed files;
# without one it scans the whole tree. Exit 0 VERIFIED / 1 FAILED / 2 INCOMPLETE.
set -eu
REPO="${1:?checkout path}"; TIP="${2:-}"; FROM="${3:-}"
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
set -- --repo "$REPO"
[ -n "$TIP" ] && set -- "$@" --expect-head "$TIP"
[ -n "$FROM" ] && set -- "$@" --changed-from "$FROM"
exec python3 "$HERE/src/post_merge_check.py" "$@"
