#!/usr/bin/env python3
"""cron-run-audit: audit a fleet of scheduled jobs from an operator snapshot.

Read-only, stdlib-only. The operator produces a JSON snapshot of scheduled
jobs (from whatever scheduler the fleet uses); this tool judges whether the
fleet's run history is healthy. It makes NO network calls and reads nothing
but the snapshot file it is given.

Snapshot shape (top-level list, or an object with a "jobs" list):

    {
      "jobs": [
        {
          "id": "morning-note",                  // required, unique
          "name": "Morning note",                // optional
          "enabled": true,                       // optional, default true
          "interval_seconds": 86400,             // expected period
          "created_at": "2026-12-01T08:00:00-05:00",
          "last_run": {                          // or null if it never ran
            "started_at": "2026-12-20T08:00:00-05:00",
            "status": "success"                  // success|succeeded|ok|
                                                 // completed|failed|error|
                                                 // failure|cancelled|
                                                 // canceled|running
          }
        }
      ]
    }

Findings (enabled jobs only; disabled jobs are counted, never flagged):
  FAILED_LAST   last run's status is failed/error/failure
  CANCELLED_LAST last run's status is cancelled/canceled
  NEVER_RAN     no last run, and now > created_at + interval + grace
                (with a schedule: created_at + longest legitimate gap + grace)
  STALE         last run started more than
                interval * stale_factor + grace seconds ago
                (with a schedule: longest legitimate gap * stale_factor
                + grace, where the gap is calendar-derived — see below)

Optional v2 "schedule" object per job (absent = v1 behaviour, unchanged):
  {"kind": "weekdays", "days": ["mon", ..., "fri"]}  only runs on those days
  {"kind": "monthly", "day_of_month": N}            runs on day N (1..31),
                                                    clamped to the month's
                                                    last day in short months
  {"kind": "daily"} / {"kind": "interval"}          explicit v1 no-ops
The longest legitimate gap is the maximum span between consecutive expected
run instants: for weekdays, gap_days * 86400 (Mon-Fri: Fri->Mon = 3 days);
for monthly, the maximum clamped month-to-month span in days * 86400,
computed over a leap-inclusive 4-year cycle. A malformed schedule is a
per-record problem (INCOMPLETE), never a silent fall back to flat.

Incomplete (never a verdict): missing/unparseable/empty snapshot, duplicate
job ids, or a per-record problem (missing id, naive/unparseable timestamps,
timestamps in the future, unknown last-run status, missing interval or
created_at where a judgement needs one, malformed schedule). Any
incompleteness makes the whole run INCOMPLETE, dominating FINDINGS: a fleet
you cannot fully see is not "healthy with findings", it is unaudited.

Verdicts: HEALTHY exit 0 / FINDINGS exit 1 / INCOMPLETE exit 2.
Usage errors exit 2 with no verdict line (argparse).
"""

from __future__ import annotations

import argparse
import calendar
import json
import sys
from datetime import date, datetime, timezone

SUCCESS_STATUSES = {"success", "succeeded", "ok", "completed", "complete"}
FAILURE_STATUSES = {"failed", "error", "failure"}
CANCELLED_STATUSES = {"cancelled", "canceled"}
RUNNING_STATUSES = {"running", "in_progress", "in-progress"}
KNOWN_STATUSES = SUCCESS_STATUSES | FAILURE_STATUSES | CANCELLED_STATUSES | RUNNING_STATUSES

DAY_INDEX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
SECONDS_PER_DAY = 86400.0


def validate_schedule(job):
    """Validate the optional 'schedule' field.

    Returns (info, error). If the field is absent, returns (None, None)
    meaning v1 flat behaviour. If present and valid, info is a dict with
    at least 'kind'; for weekdays/monthly it also carries
    'longest_gap_seconds' (calendar-derived). If present and malformed,
    error is a human-readable reason (per-record INCOMPLETE).
    daily/interval are explicit no-ops: info has no longest_gap_seconds,
    so callers fall back to the flat interval exactly as in v1.
    """
    if "schedule" not in job:
        return None, None
    sched = job.get("schedule")
    if not isinstance(sched, dict):
        return None, "schedule is not an object"
    kind = sched.get("kind")
    if not isinstance(kind, str) or kind not in ("weekdays", "monthly", "daily", "interval"):
        return None, f"schedule.kind is unknown or missing: {kind!r}"
    if kind in ("daily", "interval"):
        return {"kind": kind}, None
    if kind == "weekdays":
        days = sched.get("days")
        if not isinstance(days, list) or not days:
            return None, "schedule.days must be a non-empty list"
        if any(not isinstance(d, str) or d not in DAY_INDEX for d in days):
            return None, f"schedule.days contains an invalid day: {days!r}"
        if len(set(days)) != len(days):
            return None, f"schedule.days contains duplicates: {days!r}"
        nums = sorted(DAY_INDEX[d] for d in days)
        gaps = [b - a for a, b in zip(nums, nums[1:])]
        gaps.append(nums[0] + 7 - nums[-1])  # wrap around the week
        longest_days = max(gaps)
        return {
            "kind": kind,
            "days": list(days),
            "longest_gap_seconds": longest_days * SECONDS_PER_DAY,
            "longest_gap_days": longest_days,
        }, None
    # monthly
    dom = sched.get("day_of_month")
    if isinstance(dom, bool) or not isinstance(dom, int) or not (1 <= dom <= 31):
        return None, f"schedule.day_of_month must be an integer in 1..31: {dom!r}"
    # Clamped run dates over a leap-inclusive cycle (2024-2027).
    dates = []
    for year in (2024, 2025, 2026, 2027):
        for month in range(1, 13):
            last_day = calendar.monthrange(year, month)[1]
            dates.append(date(year, month, min(dom, last_day)))
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    longest_days = max(gaps)
    return {
        "kind": kind,
        "day_of_month": dom,
        "longest_gap_seconds": longest_days * SECONDS_PER_DAY,
        "longest_gap_days": longest_days,
    }, None


def parse_ts(value):
    """Parse an ISO-8601 timestamp; return an aware datetime or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return None  # naive timestamps are never guessed at
    return dt


def load_snapshot(path):
    """Return (jobs, error). Exactly one of the two is not None."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, f"cannot read snapshot: {exc}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"snapshot is not valid JSON: {exc}"
    if isinstance(data, dict):
        jobs = data.get("jobs")
        if not isinstance(jobs, list):
            return None, "snapshot object has no 'jobs' list"
    elif isinstance(data, list):
        jobs = data
    else:
        return None, "snapshot must be a list or an object with a 'jobs' list"
    if not jobs:
        return None, "snapshot contains zero jobs"
    return jobs, None


def audit(jobs, now, stale_factor=2.0, grace_seconds=3600.0):
    """Audit parsed job dicts. Returns a report dict."""
    findings = []
    incomplete = []
    seen_ids = set()
    counts = {"jobs": 0, "enabled": 0, "disabled": 0}

    for idx, job in enumerate(jobs):
        where = f"jobs[{idx}]"
        if not isinstance(job, dict):
            incomplete.append({"job": where, "reason": "record is not an object"})
            continue
        job_id = job.get("id")
        if not isinstance(job_id, str) or not job_id.strip():
            incomplete.append({"job": where, "reason": "missing or empty 'id'"})
            continue
        job_id = job_id.strip()
        if job_id in seen_ids:
            return {
                "verdict": "INCOMPLETE",
                "counts": counts,
                "findings": findings,
                "incomplete": incomplete
                + [{"job": job_id, "reason": "duplicate job id in snapshot"}],
            }
        seen_ids.add(job_id)
        counts["jobs"] += 1

        enabled = job.get("enabled", True)
        if not isinstance(enabled, bool):
            incomplete.append({"job": job_id, "reason": "'enabled' is not a boolean"})
            continue
        if not enabled:
            counts["disabled"] += 1
            continue
        counts["enabled"] += 1

        schedule_info, schedule_error = validate_schedule(job)
        if schedule_error is not None:
            incomplete.append({"job": job_id, "reason": f"malformed schedule: {schedule_error}"})
            continue
        # Calendar-derived longest gap, or None for v1 / daily / interval.
        sched_gap = schedule_info.get("longest_gap_seconds") if schedule_info else None

        interval = job.get("interval_seconds")
        interval_ok = (
            isinstance(interval, (int, float))
            and not isinstance(interval, bool)
            and interval > 0
        )

        created_raw = job.get("created_at")
        created = parse_ts(created_raw) if created_raw is not None else None
        if created_raw is not None and created is None:
            incomplete.append(
                {"job": job_id, "reason": "created_at is unparseable or timezone-naive"}
            )
            continue
        if created is not None and created > now:
            incomplete.append({"job": job_id, "reason": "created_at is in the future"})
            continue

        last = job.get("last_run", None)
        if last is None:
            # NEVER_RAN judgement needs created_at and a period: the
            # schedule's longest legitimate gap when schedule-aware,
            # otherwise the flat interval (v1).
            if created is None:
                incomplete.append(
                    {"job": job_id, "reason": "never ran and no created_at to judge from"}
                )
                continue
            if sched_gap is not None:
                expected_by = created.timestamp() + sched_gap + grace_seconds
            elif not interval_ok:
                incomplete.append(
                    {"job": job_id, "reason": "never ran and no valid interval_seconds"}
                )
                continue
            else:
                expected_by = created.timestamp() + float(interval) + grace_seconds
            if now.timestamp() > expected_by:
                finding = {
                    "job": job_id,
                    "name": job.get("name"),
                    "type": "NEVER_RAN",
                    "detail": (
                        f"created {created.isoformat()}, no run recorded; "
                        f"first run was due by "
                        f"{datetime.fromtimestamp(expected_by, tz=timezone.utc).isoformat()}"
                    ),
                }
                if sched_gap is not None:
                    finding["schedule_kind"] = schedule_info["kind"]
                    finding["schedule_basis"] = (
                        f"schedule {schedule_info['kind']}: longest legitimate gap "
                        f"{sched_gap:.0f}s + grace {grace_seconds:.0f}s"
                    )
                    finding["effective_gap_seconds"] = sched_gap
                    finding["detail"] += f" ({finding['schedule_basis']})"
                findings.append(finding)
            continue

        if not isinstance(last, dict):
            incomplete.append({"job": job_id, "reason": "last_run is not an object or null"})
            continue
        started = parse_ts(last.get("started_at"))
        if started is None:
            incomplete.append(
                {"job": job_id, "reason": "last_run.started_at is unparseable or timezone-naive"}
            )
            continue
        if started > now:
            incomplete.append({"job": job_id, "reason": "last_run.started_at is in the future"})
            continue
        status = last.get("status")
        if not isinstance(status, str) or status.strip().lower() not in KNOWN_STATUSES:
            incomplete.append(
                {"job": job_id, "reason": f"last_run.status is unknown: {status!r}"}
            )
            continue
        status = status.strip().lower()

        if status in FAILURE_STATUSES:
            findings.append(
                {
                    "job": job_id,
                    "name": job.get("name"),
                    "type": "FAILED_LAST",
                    "detail": f"last run at {started.isoformat()} ended with status {status!r}",
                }
            )
        elif status in CANCELLED_STATUSES:
            findings.append(
                {
                    "job": job_id,
                    "name": job.get("name"),
                    "type": "CANCELLED_LAST",
                    "detail": f"last run at {started.isoformat()} ended with status {status!r}",
                }
            )

        if status not in RUNNING_STATUSES:
            if sched_gap is None and not interval_ok:
                incomplete.append(
                    {"job": job_id, "reason": "no valid interval_seconds to judge staleness"}
                )
                continue
            age = now.timestamp() - started.timestamp()
            if sched_gap is not None:
                limit = sched_gap * stale_factor + grace_seconds
            else:
                limit = float(interval) * stale_factor + grace_seconds
            if age > limit:
                if sched_gap is not None:
                    detail = (
                        f"last run {age:.0f}s ago exceeds limit {limit:.0f}s "
                        f"(schedule {schedule_info['kind']}: longest legitimate gap "
                        f"{sched_gap:.0f}s x {stale_factor} + grace "
                        f"{grace_seconds:.0f}s)"
                    )
                    findings.append(
                        {
                            "job": job_id,
                            "name": job.get("name"),
                            "type": "STALE",
                            "detail": detail,
                            "schedule_kind": schedule_info["kind"],
                            "schedule_basis": (
                                f"schedule {schedule_info['kind']}: longest legitimate gap "
                                f"{sched_gap:.0f}s x {stale_factor} + grace {grace_seconds:.0f}s"
                            ),
                            "effective_gap_seconds": sched_gap,
                            "effective_limit_seconds": limit,
                        }
                    )
                else:
                    findings.append(
                        {
                            "job": job_id,
                            "name": job.get("name"),
                            "type": "STALE",
                            "detail": (
                                f"last run {age:.0f}s ago exceeds limit {limit:.0f}s "
                                f"(interval {float(interval):.0f}s x {stale_factor} + grace "
                                f"{grace_seconds:.0f}s)"
                            ),
                        }
                    )

    if incomplete:
        verdict = "INCOMPLETE"
    elif findings:
        verdict = "FINDINGS"
    else:
        verdict = "HEALTHY"
    return {
        "verdict": verdict,
        "counts": counts,
        "findings": findings,
        "incomplete": incomplete,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Audit scheduled-job run history from an operator snapshot."
    )
    parser.add_argument("snapshot", help="Path to the snapshot JSON file.")
    parser.add_argument("--now", default=None, help="ISO-8601 'now' (default: current UTC).")
    parser.add_argument(
        "--stale-factor",
        type=float,
        default=2.0,
        help="A job is STALE after interval * factor + grace without a run (default 2.0).",
    )
    parser.add_argument(
        "--grace-seconds",
        type=float,
        default=3600.0,
        help="Grace seconds added to every deadline (default 3600).",
    )
    parser.add_argument("--json", action="store_true", help="Emit the report as JSON.")
    args = parser.parse_args(argv)

    if args.stale_factor <= 0 or args.grace_seconds < 0:
        parser.error("--stale-factor must be > 0 and --grace-seconds must be >= 0")

    if args.now is not None:
        now = parse_ts(args.now)
        if now is None:
            parser.error("--now must be a timezone-aware ISO-8601 timestamp")
    else:
        now = datetime.now(timezone.utc)

    jobs, error = load_snapshot(args.snapshot)
    if error is not None:
        report = {
            "verdict": "INCOMPLETE",
            "counts": {"jobs": 0, "enabled": 0, "disabled": 0},
            "findings": [],
            "incomplete": [{"job": None, "reason": error}],
        }
    else:
        report = audit(jobs, now, args.stale_factor, args.grace_seconds)
    report["now"] = now.isoformat()
    report["stale_factor"] = args.stale_factor
    report["grace_seconds"] = args.grace_seconds

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        c = report["counts"]
        print(
            f"{report['verdict']}: {c['jobs']} jobs "
            f"({c['enabled']} enabled, {c['disabled']} disabled), "
            f"{len(report['findings'])} findings, "
            f"{len(report['incomplete'])} incomplete"
        )
        for f in report["findings"]:
            print(f"  FINDING {f['type']} {f['job']}: {f['detail']}")
        for inc in report["incomplete"]:
            print(f"  INCOMPLETE {inc['job']}: {inc['reason']}")

    return {"HEALTHY": 0, "FINDINGS": 1, "INCOMPLETE": 2}[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
