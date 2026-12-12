#!/usr/bin/env python3
"""disk-write-guard — pre-write refusal gate for Tritium disk rules.

Codifies Scotty's Tritium storage rules (set Oct 7-10, 2026):

  * Once any filesystem hits 95% full it is BARRED from new additions —
    a 5% buffer is mandatory. No flag bypasses this hard stop.
  * 85% is a warning, 90% is urgent.
  * Do not save to the boot/root drive if it is over 70% full, unless
    necessary (`--root-necessary` says so explicitly, and waives only
    that leg — never the 95% stop or insufficient free space).

The gate judges the PROJECTED state (current used + `--planned-bytes`),
not just the current one: a write that would carry a filesystem across
a line is judged as if it already had. Percentages are always computed
from bytes with exact integer arithmetic; percent fields in a snapshot
are never trusted.

Read-only, stdlib-only, no network. It never writes or deletes
anything. Input is exactly one of:

  * `--snapshot FILE` — operator-produced JSON: a list of filesystems,
    or an object with a "filesystems" list. Each entry carries `mount`,
    `total_bytes`, `used_bytes`, and optionally `free_bytes`.
  * `--live PATH [PATH...]` — `shutil.disk_usage` on the given paths
    (mount label = the path as given). Only valid on the target host.

`--target PATH_OR_MOUNT` is required. Resolution is an exact mount
match first, else the longest mount-prefix match on path boundaries
(so /mnt/fastx does not match /mnt/fast; root "/" matches every
absolute path). No match is INCOMPLETE, never a guess.

Verdicts: ALLOW exit 0 / REFUSE exit 1 / INCOMPLETE exit 2.
Missing, unparseable, duplicate, or inconsistent input is INCOMPLETE —
never an ALLOW — and incompleteness dominates any refusal leg.
`--strict` additionally refuses a projected >=90%.

The discipline that makes it a gate (Nov 27, 2026 corollary): the gate
and the write are separate steps. Run the gate, READ the verdict, and
only then compose the write. Never `gate; write`.
"""
import argparse
import json
import re
import shutil
import sys

HARD_STOP_PCT = 95
URGENT_PCT = 90
WARNING_PCT = 85
ROOT_MAX_PCT = 70


class Incomplete(Exception):
    pass


def _normalize(path):
    """Strip trailing slashes (root stays '/'); reject empty/non-string."""
    if not isinstance(path, str) or not path.strip():
        raise Incomplete("mount/target must be a non-empty string")
    p = path.rstrip("/")
    return p if p else "/"


def _bytes(entry, key, mount, required=True):
    if key not in entry or entry[key] is None:
        if required:
            raise Incomplete(f"filesystem {mount}: missing {key}")
        return None
    v = entry[key]
    if isinstance(v, bool) or not isinstance(v, int):
        raise Incomplete(f"filesystem {mount}: {key} must be an integer")
    return v


def validate_filesystems(raw):
    """Validate a list of filesystem dicts; return normalized entries."""
    if not isinstance(raw, list) or not raw:
        raise Incomplete("no filesystems in input")
    seen = {}
    out = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise Incomplete("filesystem entry must be an object")
        mount = _normalize(entry.get("mount"))
        if mount in seen:
            raise Incomplete(f"duplicate mount: {mount}")
        seen[mount] = True
        total = _bytes(entry, "total_bytes", mount)
        used = _bytes(entry, "used_bytes", mount)
        free = _bytes(entry, "free_bytes", mount, required=False)
        if total <= 0:
            raise Incomplete(f"filesystem {mount}: total_bytes is not positive")
        if used < 0:
            raise Incomplete(f"filesystem {mount}: used_bytes is negative")
        if used > total:
            raise Incomplete(f"filesystem {mount}: used_bytes exceeds total_bytes")
        if free is not None and (free < 0 or free > total):
            raise Incomplete(f"filesystem {mount}: free_bytes out of range")
        out.append({"mount": mount, "total_bytes": total,
                    "used_bytes": used, "free_bytes": free})
    return out


def load_snapshot(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except OSError as e:
        raise Incomplete(f"snapshot unreadable: {e}")
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise Incomplete(f"snapshot unparseable: {e}")
    if isinstance(data, dict):
        if "filesystems" not in data:
            raise Incomplete('snapshot object has no "filesystems" list')
        data = data["filesystems"]
    return validate_filesystems(data)


def load_live(paths):
    raw = []
    for p in paths:
        try:
            usage = shutil.disk_usage(p)
        except OSError as e:
            raise Incomplete(f"live path {p}: {e}")
        raw.append({"mount": p, "total_bytes": usage.total,
                    "used_bytes": usage.used, "free_bytes": usage.free})
    return validate_filesystems(raw)


def resolve_target(filesystems, target):
    target = _normalize(target)
    for fs in filesystems:
        if fs["mount"] == target:
            return fs
    best = None
    for fs in filesystems:
        mount = fs["mount"]
        if mount == "/":
            matched = target.startswith("/")
        else:
            matched = target.startswith(mount + "/")
        if matched and (best is None or len(mount) > len(best["mount"])):
            best = fs
    if best is None:
        raise Incomplete(f"no filesystem matches target {target}")
    return best


def _at_least(used, total, pct):
    return used * 100 >= pct * total


def _over(used, total, pct):
    return used * 100 > pct * total


def evaluate(filesystems, target, planned_bytes=0, root_mount="/",
             root_necessary=False, strict=False):
    if isinstance(planned_bytes, bool) or not isinstance(planned_bytes, int) \
            or planned_bytes < 0:
        raise Incomplete("planned-bytes must be an integer >= 0")
    fs = resolve_target(filesystems, target)
    root_mount = _normalize(root_mount)
    total, used, free = fs["total_bytes"], fs["used_bytes"], fs["free_bytes"]
    projected = used + planned_bytes
    current_pct = round(100.0 * used / total, 2)
    projected_pct = round(100.0 * projected / total, 2)
    # Bytes from projected to the first byte count that trips >=95%.
    first_refusing = -(-HARD_STOP_PCT * total // 100)
    headroom = first_refusing - projected

    reasons = []
    if _at_least(projected, total, HARD_STOP_PCT):
        reasons.append(
            f"projected {projected_pct}% >= {HARD_STOP_PCT}% hard stop "
            f"on {fs['mount']} — barred from new additions (5% buffer mandatory)")
    if free is not None and planned_bytes > free:
        reasons.append(
            f"planned {planned_bytes} bytes exceeds free {free} bytes on {fs['mount']}")
    if fs["mount"] == root_mount and _over(projected, total, ROOT_MAX_PCT) \
            and not root_necessary:
        reasons.append(
            f"root/boot mount {fs['mount']} projected {projected_pct}% "
            f"> {ROOT_MAX_PCT}% — use another drive, or pass --root-necessary "
            f"only if this write truly must land there")
    if strict and _at_least(projected, total, URGENT_PCT):
        reasons.append(
            f"strict: projected {projected_pct}% >= {URGENT_PCT}% on {fs['mount']}")

    warnings = []
    if _at_least(projected, total, URGENT_PCT):
        warnings.append(f"urgent: projected {projected_pct}% >= {URGENT_PCT}% on {fs['mount']}")
    elif _at_least(projected, total, WARNING_PCT):
        warnings.append(f"warning: projected {projected_pct}% >= {WARNING_PCT}% on {fs['mount']}")

    verdict = "REFUSE" if reasons else "ALLOW"
    return {
        "verdict": verdict,
        "exit_code": 1 if reasons else 0,
        "target": _normalize(target),
        "mount": fs["mount"],
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "planned_bytes": planned_bytes,
        "projected_used_bytes": projected,
        "current_percent": current_pct,
        "projected_percent": projected_pct,
        "headroom_to_95_bytes": headroom,
        "root_mount": root_mount,
        "root_necessary": bool(root_necessary),
        "strict": bool(strict),
        "thresholds": {"warning_percent": WARNING_PCT,
                       "urgent_percent": URGENT_PCT,
                       "hard_stop_percent": HARD_STOP_PCT,
                       "root_max_percent": ROOT_MAX_PCT},
        "warnings": warnings,
        "reasons": reasons,
    }


def _parse_planned(text):
    if text is None:
        return 0
    if not re.fullmatch(r"[0-9]+", text):
        raise Incomplete("--planned-bytes must be an integer >= 0")
    return int(text)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="disk-write-guard")
    ap.add_argument("--snapshot", metavar="FILE",
                    help="operator-produced filesystem snapshot JSON")
    ap.add_argument("--live", nargs="+", metavar="PATH",
                    help="shutil.disk_usage on these paths (target host only)")
    ap.add_argument("--target", metavar="PATH_OR_MOUNT",
                    help="where the write would land (required)")
    ap.add_argument("--planned-bytes", metavar="N", default=None,
                    help="bytes the write would add (default 0)")
    ap.add_argument("--root-mount", default="/",
                    help="which mount is the boot/root drive (default /)")
    ap.add_argument("--root-necessary", action="store_true",
                    help="the write truly must land on root (waives only the >70%% root leg)")
    ap.add_argument("--strict", action="store_true",
                    help="also refuse a projected >=90%%")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if bool(args.snapshot) == bool(args.live):
            raise Incomplete("exactly one source is required: --snapshot FILE or --live PATH [PATH...]")
        if not args.target:
            raise Incomplete("--target is required")
        planned = _parse_planned(args.planned_bytes)
        filesystems = load_snapshot(args.snapshot) if args.snapshot else load_live(args.live)
        result = evaluate(filesystems, args.target, planned,
                          root_mount=args.root_mount,
                          root_necessary=args.root_necessary,
                          strict=args.strict)
    except Incomplete as e:
        if args.json:
            print(json.dumps({"verdict": "INCOMPLETE", "exit_code": 2,
                              "error": str(e)}, indent=2))
        else:
            print(f"VERDICT: INCOMPLETE — {e}")
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"VERDICT: {result['verdict']}")
        print(f"target={result['target']} mount={result['mount']} "
              f"current={result['current_percent']}% "
              f"projected={result['projected_percent']}% "
              f"planned_bytes={result['planned_bytes']} "
              f"headroom_to_95_bytes={result['headroom_to_95_bytes']}")
        for w in result["warnings"]:
            print(f"WARNING: {w}")
        for r in result["reasons"]:
            print(f"REFUSE: {r}")
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
