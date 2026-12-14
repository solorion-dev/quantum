#!/usr/bin/env python3
"""calendar-coverage-check -- refuse a calendar claim built on a partial scan.

Read-only, stdlib-only, no network. The operator (or agent) first scans
calendars through whatever calendar tool it has, then writes a small
snapshot JSON describing *what was actually scanned*: which calendars were
required, the window the claim is about, and one record per scan (when it
was fetched, what window it covered, how many events it returned). This
tool judges only that snapshot.

COVERED means every required calendar has exactly one ok scan, fetched
recently enough, whose window fully covers the requested window. A COVERED
verdict with zero total events is the only state that supports a "the day
is clear" claim -- and even then the tool itself claims nothing beyond the
snapshot it was given. If the snapshot lies, the verdict lies with it; what
this gate removes is the quiet failure where a rundown called a day clear
after scanning only part of the required calendar set, or a stale or
truncated slice of it.

Exit codes: 0 COVERED, 1 GAPS, 2 INCOMPLETE. Incompleteness dominates:
a snapshot that cannot be trusted cannot ground a verdict either way.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

COVERED, GAPS, INCOMPLETE = "COVERED", "GAPS", "INCOMPLETE"
EXIT = {COVERED: 0, GAPS: 1, INCOMPLETE: 2}
DEFAULT_MAX_AGE_MINUTES = 60


class Incomplete(Exception):
    """The snapshot or the CLI values cannot ground any verdict."""


def _parse_dt(value, where):
    """ISO-8601 with a timezone, or INCOMPLETE. Naive datetimes are refused:
    a window without an offset cannot be compared to one with it."""
    if not isinstance(value, str) or not value.strip():
        raise Incomplete(f"{where} must be a non-empty ISO-8601 string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise Incomplete(f"{where} is not parseable ISO-8601: {value!r}")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise Incomplete(f"{where} is naive (no timezone): {value!r}")
    return dt


def _name(value, where):
    if not isinstance(value, str) or not value.strip():
        raise Incomplete(f"{where} must be a non-empty string")
    return value


def _validate(data):
    """Return (required, start, end, scans) or raise Incomplete.

    Every scan is validated, required or extra: a malformed extra scan is
    still INCOMPLETE, because a snapshot with a broken record in it is not
    a snapshot whose other records can be trusted silently.
    """
    if not isinstance(data, dict):
        raise Incomplete("snapshot must be a JSON object")

    required = data.get("required_calendars")
    if not isinstance(required, list) or not required:
        raise Incomplete("required_calendars must be a non-empty list")
    required = [_name(c, "required_calendars entry") for c in required]
    if len(set(required)) != len(required):
        raise Incomplete("required_calendars contains duplicates")

    window = data.get("window")
    if not isinstance(window, dict):
        raise Incomplete("window must be an object with start and end")
    start = _parse_dt(window.get("start"), "window.start")
    end = _parse_dt(window.get("end"), "window.end")
    if end <= start:
        raise Incomplete("window end must be after window start")

    scans_raw = data.get("scans")
    if not isinstance(scans_raw, list):
        raise Incomplete("scans must be a list (possibly empty)")
    scans = []
    for i, raw in enumerate(scans_raw):
        where = f"scans[{i}]"
        if not isinstance(raw, dict):
            raise Incomplete(f"{where} must be an object")
        calendar = _name(raw.get("calendar"), f"{where}.calendar")
        fetched = _parse_dt(raw.get("fetched_at"), f"{where}.fetched_at")
        w_start = _parse_dt(raw.get("window_start"), f"{where}.window_start")
        w_end = _parse_dt(raw.get("window_end"), f"{where}.window_end")
        if w_end <= w_start:
            raise Incomplete(f"{where} window_end must be after window_start")
        count = raw.get("event_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise Incomplete(f"{where}.event_count must be an integer >= 0")
        status = raw.get("status", "ok")
        if status not in ("ok", "error"):
            raise Incomplete(f"{where}.status must be 'ok' or 'error'")
        scans.append({
            "calendar": calendar, "fetched_at": fetched,
            "window_start": w_start, "window_end": w_end,
            "event_count": count, "status": status,
        })
    return required, start, end, scans


def evaluate(data, now, max_age_minutes):
    required, start, end, scans = _validate(data)
    required_set = set(required)
    by_calendar = {}
    extra = []
    for scan in scans:
        if scan["calendar"] in required_set:
            by_calendar.setdefault(scan["calendar"], []).append(scan)
        else:
            extra.append(scan)

    findings = []
    covered = 0
    # Total across required ok scans, literally: stale or truncated ok
    # scans still count their events here, and duplicates count each scan.
    # The number only carries a "clear" claim under COVERED, where there is
    # exactly one fresh, fully-covering ok scan per required calendar.
    total_events = sum(
        s["event_count"]
        for group in by_calendar.values() for s in group
        if s["status"] == "ok"
    )
    max_age = timedelta(minutes=max_age_minutes)

    for calendar in required:
        group = by_calendar.get(calendar, [])
        if not group:
            findings.append({"calendar": calendar, "reason": "missing",
                             "detail": "required calendar was not scanned"})
            continue
        if len(group) > 1:
            findings.append({"calendar": calendar, "reason": "duplicate",
                             "detail": f"{len(group)} scans for one required "
                                       "calendar; which one grounds the claim "
                                       "is ambiguous"})
            continue
        scan = group[0]
        problems = []
        if scan["status"] == "error":
            problems.append(("error_status", "scan reported status 'error'"))
        age = now - scan["fetched_at"]
        if age < timedelta(0):
            # No clock-skew allowance: a future fetched_at means the
            # snapshot's clock or record is wrong, and freshness is exactly
            # what is being judged.
            problems.append(("future",
                             f"fetched_at {scan['fetched_at'].isoformat()} is "
                             f"after now {now.isoformat()}"))
        elif age > max_age:
            problems.append(("stale",
                             f"fetched {age.total_seconds() / 60:.1f} minutes "
                             f"before now; max age is {max_age_minutes} minutes"))
        if scan["window_start"] > start or scan["window_end"] < end:
            ends = []
            if scan["window_start"] > start:
                ends.append("starts after the requested start")
            if scan["window_end"] < end:
                ends.append("ends before the requested end")
            problems.append(("window_not_covered",
                             "scan window " + " and ".join(ends)))
        if problems:
            findings.extend({"calendar": calendar, "reason": r, "detail": d}
                            for r, d in problems)
        else:
            covered += 1

    verdict = COVERED if not findings else GAPS
    return {
        "verdict": verdict,
        "exit_code": EXIT[verdict],
        "required_count": len(required),
        "covered_count": covered,
        "total_events": total_events,
        "clear_claim_supported": verdict == COVERED and total_events == 0,
        "required_calendars": required,
        "extra_calendars": sorted({s["calendar"] for s in extra}),
        "extra_scan_count": len(extra),
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "now": now.isoformat(),
        "max_age_minutes": max_age_minutes,
        "findings": findings,
        "errors": [],
    }


def _incomplete(message, now=None, max_age_minutes=None):
    return {
        "verdict": INCOMPLETE, "exit_code": EXIT[INCOMPLETE],
        "required_count": None, "covered_count": None, "total_events": None,
        "clear_claim_supported": False,
        "required_calendars": [], "extra_calendars": [], "extra_scan_count": 0,
        "window": None,
        "now": now.isoformat() if now else None,
        "max_age_minutes": max_age_minutes,
        "findings": [], "errors": [message],
    }


def _human(result):
    lines = [f"VERDICT: {result['verdict']}"]
    if result["verdict"] == INCOMPLETE:
        lines.extend(f"ERROR: {e}" for e in result["errors"])
        lines.append("No verdict on coverage exists; do not claim the "
                     "calendar is clear or covered from this run.")
        return "\n".join(lines)
    lines.append(
        f"Scope: {result['covered_count']}/{result['required_count']} "
        f"required calendars covered; {result['total_events']} events across "
        f"required ok scans; window {result['window']['start']} to "
        f"{result['window']['end']}; now {result['now']}; "
        f"max age {result['max_age_minutes']} minutes")
    if result["extra_scan_count"]:
        lines.append(
            f"Extra scans (non-required, never blocking, not counted): "
            f"{result['extra_scan_count']} for "
            f"{', '.join(result['extra_calendars'])}")
    for f in result["findings"]:
        lines.append(f"FINDING {f['calendar']}: {f['reason']} -- {f['detail']}")
    if result["clear_claim_supported"]:
        lines.append("Clear claim supported by this snapshot: yes "
                     "(COVERED with 0 events; the snapshot is the evidence, "
                     "nothing beyond it is claimed)")
    elif result["verdict"] == COVERED:
        lines.append("Clear claim supported: no (covered, but events exist)")
    else:
        lines.append("Clear claim supported: no (coverage gaps above)")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="calendar-coverage-check",
        description="Judge an operator-produced calendar-scan snapshot: "
                    "was every required calendar scanned, recently, over "
                    "the full requested window?")
    ap.add_argument("--snapshot", metavar="FILE",
                    help="snapshot JSON (required)")
    ap.add_argument("--now", metavar="ISO",
                    help="timezone-aware ISO-8601 'now' (default: current UTC)")
    ap.add_argument("--max-age-minutes", metavar="N", default=None,
                    help=f"positive integer (default {DEFAULT_MAX_AGE_MINUTES})")
    ap.add_argument("--json", action="store_true", help="machine output")
    args = ap.parse_args(argv)

    now, max_age = None, None
    try:
        if args.max_age_minutes is None:
            max_age = DEFAULT_MAX_AGE_MINUTES
        else:
            text_age = str(args.max_age_minutes).strip()
            if not text_age.lstrip("+").isdigit():
                raise Incomplete("--max-age-minutes must be a positive integer")
            max_age = int(text_age, 10)
            if max_age <= 0:
                raise Incomplete("--max-age-minutes must be a positive integer")
        now = _parse_dt(args.now, "--now") if args.now \
            else datetime.now(timezone.utc)
        if not args.snapshot:
            raise Incomplete("--snapshot FILE is required")
        try:
            text = Path(args.snapshot).read_text(encoding="utf-8")
        except OSError as exc:
            raise Incomplete(f"snapshot unreadable: {exc}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise Incomplete(f"snapshot is not valid JSON: {exc}")
        result = evaluate(data, now, max_age)
    except Incomplete as exc:
        result = _incomplete(str(exc), now=now, max_age_minutes=max_age)

    print(json.dumps(result, indent=2) if args.json else _human(result))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
