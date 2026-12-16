#!/usr/bin/env python3
"""calendar-snapshot-recorder -- build the coverage snapshot from the scans.

Sibling of calendar_coverage_check.py (TRK-0883), built 2026-12-16
(TRK-0887). The checker is only as honest as its snapshot, and a snapshot
hand-written after the rundown -- reconstructed from memory of what was
probably scanned -- checks nothing. This recorder removes the hand-writing:
``init`` once before the scan loop, one ``record`` call immediately after
each calendar call returns (``fetched_at`` defaults to that moment), then
``check`` before composing any claim.

Stdlib-only, no network, no calendar calls of its own. Validation is the
checker's own, imported in-process -- there is deliberately no second set
of rules here to drift from the gate. Every write is atomic (temp file in
the same directory + replace), and a refused or invalid operation leaves
the snapshot file byte-for-byte untouched.

Exit codes: init/record/status 0 on success, 2 on any error or bad usage.
check mirrors the checker exactly: 0 COVERED, 1 GAPS, 2 INCOMPLETE.
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calendar_coverage_check as checker  # noqa: E402


class RecorderError(Exception):
    """Refused operation; the snapshot file was not touched."""


def _atomic_write(path, data):
    text = json.dumps(data, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load(path):
    """Read + checker-validate an existing snapshot, or RecorderError."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RecorderError(f"snapshot unreadable: {exc}")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RecorderError(f"snapshot is not valid JSON: {exc}")
    try:
        checker._validate(data)
    except checker.Incomplete as exc:
        raise RecorderError(f"snapshot is invalid: {exc}")
    return data


def _validated(data):
    try:
        checker._validate(data)
    except checker.Incomplete as exc:
        raise RecorderError(str(exc))
    return data


def cmd_init(args):
    path = Path(args.snapshot)
    if path.exists() and path.stat().st_size > 0 and not args.force:
        raise RecorderError(
            f"{path} already exists and is non-empty; refusing to "
            "overwrite an in-progress snapshot without --force")
    data = _validated({
        "required_calendars": list(args.required or []),
        "window": {"start": args.window_start, "end": args.window_end},
        "scans": [],
    })
    _atomic_write(path, data)
    print(f"INITIALIZED {path}: {len(data['required_calendars'])} required "
          f"calendars ({', '.join(data['required_calendars'])}); window "
          f"{args.window_start} to {args.window_end}; 0 scans")
    return 0


def cmd_record(args):
    path = Path(args.snapshot)
    data = _load(path)
    existing = [s for s in data["scans"] if s.get("calendar") == args.calendar]
    if existing and not args.replace:
        raise RecorderError(
            f"calendar {args.calendar!r} already has {len(existing)} "
            "scan(s) recorded; the checker flags duplicates as ambiguous, "
            "so re-recording needs explicit --replace")
    scan = {
        "calendar": args.calendar,
        "fetched_at": args.fetched_at or datetime.now(timezone.utc).isoformat(),
        "window_start": args.window_start or data["window"]["start"],
        "window_end": args.window_end or data["window"]["end"],
        "event_count": args.event_count,
        "status": args.status,
    }
    scans = [s for s in data["scans"]
             if not (args.replace and s.get("calendar") == args.calendar)]
    scans.append(scan)
    # Validate the whole candidate with the checker's rules before writing:
    # naive datetimes, inverted windows, bad counts/status never land.
    _validated({**data, "scans": scans})
    data["scans"] = scans
    _atomic_write(path, data)
    scanned = {s["calendar"] for s in scans}
    missing = [c for c in data["required_calendars"] if c not in scanned]
    print(f"RECORDED {args.calendar}: status={args.status} "
          f"event_count={args.event_count} fetched_at={scan['fetched_at']}"
          f"{' (replaced prior scan)' if existing else ''}; "
          f"missing required: {', '.join(missing) if missing else 'none'}")
    return 0


def cmd_status(args):
    data = _load(Path(args.snapshot))
    scanned_names = [s["calendar"] for s in data["scans"]]
    scanned = set(scanned_names)
    result = {
        "required_calendars": data["required_calendars"],
        "window": data["window"],
        "scanned": [c for c in data["required_calendars"] if c in scanned],
        "missing": [c for c in data["required_calendars"] if c not in scanned],
        "extra_calendars": sorted(scanned - set(data["required_calendars"])),
        "scan_count": len(data["scans"]),
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Scanned: {', '.join(result['scanned']) or 'none'}")
        print(f"Missing: {', '.join(result['missing']) or 'none'}")
        if result["extra_calendars"]:
            print(f"Extra: {', '.join(result['extra_calendars'])}")
        print(f"Window: {data['window']['start']} to {data['window']['end']}; "
              f"{result['scan_count']} scan(s). Status is bookkeeping only; "
              "run check for a verdict.")
    return 0


def cmd_check(args):
    now, max_age = None, None
    try:
        if args.max_age_minutes is None:
            max_age = checker.DEFAULT_MAX_AGE_MINUTES
        else:
            text_age = str(args.max_age_minutes).strip()
            if not text_age.lstrip("+").isdigit() or int(text_age, 10) <= 0:
                raise checker.Incomplete(
                    "--max-age-minutes must be a positive integer")
            max_age = int(text_age, 10)
        now = checker._parse_dt(args.now, "--now") if args.now \
            else datetime.now(timezone.utc)
        try:
            text = Path(args.snapshot).read_text(encoding="utf-8")
        except OSError as exc:
            raise checker.Incomplete(f"snapshot unreadable: {exc}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise checker.Incomplete(f"snapshot is not valid JSON: {exc}")
        result = checker.evaluate(data, now, max_age)
    except checker.Incomplete as exc:
        result = checker._incomplete(str(exc), now=now,
                                     max_age_minutes=max_age)
    print(json.dumps(result, indent=2) if args.json else checker._human(result))
    return result["exit_code"]


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="calendar-snapshot-recorder",
        description="Build a calendar-coverage snapshot from the scan loop "
                    "(init, one record per calendar call, then check), "
                    "instead of reconstructing it afterwards.")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create an empty snapshot")
    p.add_argument("--snapshot", required=True, metavar="FILE")
    p.add_argument("--required", action="append", required=True, metavar="NAME",
                   help="a required calendar (repeatable)")
    p.add_argument("--window-start", required=True, metavar="ISO")
    p.add_argument("--window-end", required=True, metavar="ISO")
    p.add_argument("--force", action="store_true",
                   help="overwrite a non-empty existing snapshot")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("record", help="append one scan, right after its call")
    p.add_argument("--snapshot", required=True, metavar="FILE")
    p.add_argument("--calendar", required=True, metavar="NAME")
    p.add_argument("--event-count", required=True, type=int, metavar="N",
                   help="events the call returned (integer >= 0)")
    p.add_argument("--status", default="ok", choices=("ok", "error"))
    p.add_argument("--window-start", metavar="ISO",
                   help="window that call actually requested "
                        "(default: snapshot window)")
    p.add_argument("--window-end", metavar="ISO")
    p.add_argument("--fetched-at", metavar="ISO",
                   help="timezone-aware ISO-8601 (default: now, UTC)")
    p.add_argument("--replace", action="store_true",
                   help="explicitly replace this calendar's prior scan(s)")
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("status", help="scanned vs missing (no verdict)")
    p.add_argument("--snapshot", required=True, metavar="FILE")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("check", help="run the coverage checker in-process")
    p.add_argument("--snapshot", required=True, metavar="FILE")
    p.add_argument("--now", metavar="ISO")
    p.add_argument("--max-age-minutes", metavar="N", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_check)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except RecorderError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print("Snapshot untouched; no verdict exists from this run.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
