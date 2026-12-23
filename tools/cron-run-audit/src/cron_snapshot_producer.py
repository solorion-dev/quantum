#!/usr/bin/env python3
"""cron_snapshot_producer: turn a raw scheduler export into an audit snapshot.

Companion to cron_run_audit.py. The auditor deliberately consumes only an
operator-produced snapshot in its own format; until now that snapshot was
assembled by hand (the 2026-12-20 field run parsed intervals manually, and
the 2026-12-21 v2 field run had to hand-add schedule objects). This producer
does the assembly mechanically from the shapes real scheduler exports use:

  * flat last-run fields (last_run_at + last_status) -> last_run object
  * interval under interval_seconds / intervalSeconds / period_seconds
  * a 5-field cron expression (cron / cron_expression / expression /
    schedule-as-string) -> interval_seconds + a v2 schedule object where
    the auditor can use one (weekdays / monthly / daily / interval)
  * @daily / @midnight / @hourly / @weekly / @monthly aliases
  * "every 15m" / "every 6h" / "every 2d" strings
  * an already-auditor-shaped schedule object passes through, validated
    by the auditor's own validate_schedule (never reimplemented here)

Discipline (same as the rest of the family):
  * stdlib only, no network, reads only the raw file it is given
  * anything it cannot derive exactly is INCOMPLETE (exit 2) and NOTHING
    is written -- a guessed interval is a false HEALTHY waiting to happen
  * the snapshot is written atomically (temp file + rename) only on full
    success; duplicate ids, empty exports, unparseable records all fail
  * --check runs the auditor in-process over the produced snapshot and
    mirrors its exit code (0 HEALTHY / 1 FINDINGS / 2 INCOMPLETE)

Raw input: a JSON list, or an object with a jobs / items / records list.
Per record, recognised fields (first present wins):
  id:           id | job_id
  name:         name | title | label
  enabled:      enabled | active (inverted) | disabled (inverted)
  created_at:   created_at | created | createdAt
  interval:     interval_seconds | intervalSeconds | period_seconds
  expression:   cron | cron_expression | expression | schedule (string)
  schedule obj: schedule (object, auditor format)
  last run:     last_run (object) | last_run_at/last_started_at/
                last_started/lastRunAt + last_status | status_of_last_run

Exit codes: 0 PRODUCED (and, with --check, the auditor's verdict)
            1 only via --check when the auditor reports FINDINGS
            2 INCOMPLETE -- nothing written, no snapshot produced
Usage errors exit 2 with no verdict line (argparse).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cron_run_audit as cra  # noqa: E402  (auditor is the format owner)

DAY_NAMES = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]  # cron dow index
CRON_DOW = {0: "sun", 1: "mon", 2: "tue", 3: "wed", 4: "thu", 5: "fri", 6: "sat", 7: "sun"}

ALIASES = {
    "@daily": ("daily", 86400, None),
    "@midnight": ("daily", 86400, None),
    "@hourly": ("interval", 3600, None),
    "@weekly": ("weekdays", 86400, {"kind": "weekdays", "days": ["sun"]}),
    "@monthly": ("monthly", 2592000, {"kind": "monthly", "day_of_month": 1}),
}

EVERY_RE = re.compile(r"^every\s+(\d+)\s*([smhd])$", re.IGNORECASE)
UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class Incomplete(Exception):
    pass


def _first(rec, *keys):
    for k in keys:
        if k in rec and rec[k] is not None:
            return rec[k]
    return None


def _parse_dow(field):
    """Return a sorted list of auditor day names, or raise Incomplete."""
    days = []
    for part in field.split(","):
        part = part.strip()
        m = re.fullmatch(r"(\d)-(\d)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if not (0 <= a <= 7 and 0 <= b <= 7) or b < a:
                raise Incomplete(f"cron day-of-week range not supported exactly: {field!r}")
            days.extend(CRON_DOW[i] for i in range(a, b + 1))
        elif re.fullmatch(r"\d", part):
            v = int(part)
            if v > 7:
                raise Incomplete(f"cron day-of-week out of range: {field!r}")
            days.append(CRON_DOW[v])
        elif part.lower() in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
            days.append(part.lower())
        else:
            raise Incomplete(f"cron day-of-week field not supported exactly: {field!r}")
    out = []
    for d in days:
        if d not in out:
            out.append(d)
    return out


def derive_from_cron(expr):
    """Return (interval_seconds, schedule_or_None) or raise Incomplete."""
    expr = expr.strip()
    low = expr.lower()
    if low in ALIASES:
        _, interval, sched = ALIASES[low]
        return interval, (dict(sched) if sched else None)
    m = EVERY_RE.match(expr)
    if m:
        n = int(m.group(1))
        if n <= 0:
            raise Incomplete(f"'every' interval must be positive: {expr!r}")
        return n * UNIT_SECONDS[m.group(2).lower()], {"kind": "interval"}
    fields = expr.split()
    if len(fields) != 5:
        raise Incomplete(f"cron expression must have 5 fields (or a known alias): {expr!r}")
    minute, hour, dom, month, dow = fields
    # Step expressions on minute/hour are the only wildcard-with-step forms
    # whose period is exact.
    step_min = re.fullmatch(r"\*/(\d+)", minute)
    step_hour = re.fullmatch(r"\*/(\d+)", hour)
    if step_min and hour == "*" and dom == "*" and month == "*" and dow == "*":
        n = int(step_min.group(1))
        if n <= 0 or 60 % n:
            raise Incomplete(f"minute step does not divide the hour exactly: {expr!r}")
        return n * 60, {"kind": "interval"}
    if step_hour and re.fullmatch(r"\d+", minute) and dom == "*" and month == "*" and dow == "*":
        n = int(step_hour.group(1))
        if n <= 0 or 24 % n:
            raise Incomplete(f"hour step does not divide the day exactly: {expr!r}")
        return n * 3600, {"kind": "interval"}
    if not (re.fullmatch(r"\d+", minute) and re.fullmatch(r"\d+", hour)):
        raise Incomplete(f"cron minute/hour fields not supported exactly: {expr!r}")
    if month != "*":
        raise Incomplete(f"cron month restrictions are not supported exactly: {expr!r}")
    if dom != "*" and dow != "*":
        raise Incomplete(f"cron with both day-of-month and day-of-week set is ambiguous: {expr!r}")
    if dom != "*":
        if not re.fullmatch(r"\d+", dom):
            raise Incomplete(f"cron day-of-month field not supported exactly: {expr!r}")
        dom_v = int(dom)
        if not (1 <= dom_v <= 31):
            raise Incomplete(f"cron day-of-month out of range: {expr!r}")
        return 2592000, {"kind": "monthly", "day_of_month": dom_v}
    if dow != "*":
        days = _parse_dow(dow)
        if len(days) == 7:
            return 86400, {"kind": "daily"}
        return 86400, {"kind": "weekdays", "days": days}
    return 86400, {"kind": "daily"}


def normalize_record(rec, idx):
    where = f"records[{idx}]"
    if not isinstance(rec, dict):
        raise Incomplete(f"{where}: record is not an object")
    job_id = _first(rec, "id", "job_id")
    if not isinstance(job_id, str) or not job_id.strip():
        raise Incomplete(f"{where}: missing or empty id/job_id")
    job_id = job_id.strip()
    out = {"id": job_id}
    name = _first(rec, "name", "title", "label")
    if isinstance(name, str) and name.strip():
        out["name"] = name
    # enabled tri-state
    if "enabled" in rec and rec["enabled"] is not None:
        if not isinstance(rec["enabled"], bool):
            raise Incomplete(f"{job_id}: 'enabled' is not a boolean")
        out["enabled"] = rec["enabled"]
    elif "disabled" in rec and rec["disabled"] is not None:
        if not isinstance(rec["disabled"], bool):
            raise Incomplete(f"{job_id}: 'disabled' is not a boolean")
        out["enabled"] = not rec["disabled"]
    elif "active" in rec and rec["active"] is not None:
        if not isinstance(rec["active"], bool):
            raise Incomplete(f"{job_id}: 'active' is not a boolean")
        out["enabled"] = rec["active"]
    created = _first(rec, "created_at", "created", "createdAt")
    if created is not None:
        if cra.parse_ts(created) is None:
            raise Incomplete(f"{job_id}: created_at is unparseable or timezone-naive")
        out["created_at"] = created
    # schedule / interval derivation
    sched_obj = rec.get("schedule") if isinstance(rec.get("schedule"), dict) else None
    expr = None
    for k in ("cron", "cron_expression", "expression"):
        if isinstance(rec.get(k), str):
            expr = rec[k]
            break
    if expr is None and isinstance(rec.get("schedule"), str):
        expr = rec["schedule"]
    interval = _first(rec, "interval_seconds", "intervalSeconds", "period_seconds")
    derived_interval = derived_sched = None
    if expr is not None:
        derived_interval, derived_sched = derive_from_cron(expr)
    if sched_obj is not None:
        info, err = cra.validate_schedule({"schedule": sched_obj})
        if err is not None:
            raise Incomplete(f"{job_id}: malformed schedule object: {err}")
        out["schedule"] = sched_obj
    elif derived_sched is not None:
        out["schedule"] = derived_sched
    if interval is not None:
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval <= 0:
            raise Incomplete(f"{job_id}: interval value is not a positive number")
        out["interval_seconds"] = interval
        if derived_interval is not None and int(interval) != int(derived_interval):
            raise Incomplete(
                f"{job_id}: explicit interval {interval} contradicts expression-derived {derived_interval}"
            )
    elif derived_interval is not None:
        out["interval_seconds"] = derived_interval
    # If neither interval nor expression exists, leave it absent: the
    # auditor will judge what it can and mark the rest INCOMPLETE --
    # but a record with no period at all can never be judged, so fail here.
    if "interval_seconds" not in out and "schedule" not in out:
        raise Incomplete(f"{job_id}: no interval and no derivable schedule expression")
    if "schedule" in out and out["schedule"].get("kind") in ("weekdays", "monthly") and "interval_seconds" not in out:
        raise Incomplete(f"{job_id}: schedule without an interval cannot be produced exactly")
    # last run
    last = rec.get("last_run")
    if isinstance(last, dict):
        started = last.get("started_at")
        status = last.get("status")
        if cra.parse_ts(started) is None or not isinstance(status, str):
            raise Incomplete(f"{job_id}: last_run object is malformed")
        out["last_run"] = {"started_at": started, "status": status}
    elif last is not None:
        raise Incomplete(f"{job_id}: last_run is not an object or null")
    else:
        started = _first(rec, "last_run_at", "last_started_at", "last_started", "lastRunAt")
        status = _first(rec, "last_status", "status_of_last_run")
        if started is None and status is None:
            out["last_run"] = None
        elif started is None or status is None:
            raise Incomplete(f"{job_id}: only one of last-run time/status is present")
        else:
            if cra.parse_ts(started) is None:
                raise Incomplete(f"{job_id}: last-run time is unparseable or timezone-naive")
            if not isinstance(status, str):
                raise Incomplete(f"{job_id}: last-run status is not a string")
            out["last_run"] = {"started_at": started, "status": status}
    return out


def load_raw(path):
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise Incomplete(f"cannot read raw export: {exc}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise Incomplete(f"raw export is not valid JSON: {exc}")
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        records = None
        for k in ("jobs", "items", "records"):
            if isinstance(data.get(k), list):
                records = data[k]
                break
        if records is None:
            raise Incomplete("raw object has no jobs/items/records list")
    else:
        raise Incomplete("raw export must be a list or an object with a jobs list")
    if not records:
        raise Incomplete("raw export contains zero records")
    return records


def produce(path):
    records = load_raw(path)
    jobs, seen = [], set()
    for i, rec in enumerate(records):
        job = normalize_record(rec, i)
        if job["id"] in seen:
            raise Incomplete(f"duplicate job id in raw export: {job['id']}")
        seen.add(job["id"])
        jobs.append(job)
    return {"jobs": jobs}


def main(argv=None):
    p = argparse.ArgumentParser(description="Produce a cron-run-audit snapshot from a raw scheduler export.")
    p.add_argument("raw", help="Path to the raw scheduler export JSON.")
    p.add_argument("--out", required=True, help="Snapshot path to write (atomic, only on full success).")
    p.add_argument("--check", action="store_true", help="Run the auditor in-process and mirror its exit code.")
    p.add_argument("--now", default=None, help="ISO-8601 'now' for --check (default: current UTC).")
    p.add_argument("--json", action="store_true", help="Emit the producer summary as JSON.")
    args = p.parse_args(argv)

    try:
        snapshot = produce(args.raw)
    except Incomplete as exc:
        summary = {"verdict": "INCOMPLETE", "reason": str(exc), "written": None}
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"INCOMPLETE: {exc}")
        return 2

    out_path = Path(args.out)
    fd, tmp = tempfile.mkstemp(dir=str(out_path.parent), prefix=".cron-snapshot-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(snapshot, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, out_path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        print(f"INCOMPLETE: cannot write snapshot: {exc}")
        return 2

    summary = {"verdict": "PRODUCED", "jobs": len(snapshot["jobs"]), "written": str(out_path)}
    exit_code = 0
    if args.check:
        from datetime import datetime, timezone

        now = cra.parse_ts(args.now) if args.now else datetime.now(timezone.utc)
        if now is None:
            p.error("--now must be a timezone-aware ISO-8601 timestamp")
        report = cra.audit(snapshot["jobs"], now)
        summary["audit"] = report
        exit_code = {"HEALTHY": 0, "FINDINGS": 1, "INCOMPLETE": 2}[report["verdict"]]
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"PRODUCED: {summary['jobs']} jobs -> {out_path}")
        if args.check:
            print(f"AUDIT {summary['audit']['verdict']}: {len(summary['audit']['findings'])} findings, "
                  f"{len(summary['audit']['incomplete'])} incomplete")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
