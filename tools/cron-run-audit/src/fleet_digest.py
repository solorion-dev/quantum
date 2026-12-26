#!/usr/bin/env python3
"""fleet_digest: turn a cron fleet audit into a morning-note-ready digest.

Companion to cron_run_audit.py and cron_snapshot_producer.py. Until now a
field run meant hand-assembling producer -> auditor and eyeballing the
auditor's JSON; this tool does the whole chain in ONE command and renders
the result as a short Markdown digest a morning note can carry verbatim.

Inputs (exactly one):
  * a positional snapshot.json in auditor shape, judged in-process with
    cron_run_audit.audit, or
  * --from-muse-db EXPORT.json in Muse scheduler DB export shape,
    converted in-process with cron_snapshot_producer.produce_from_muse_db
    (the mapping is NOT reimplemented here) and then audited.

Discipline (same as the rest of the family):
  * stdlib only, no network, read-only except --out
  * --now / --stale-factor / --grace-seconds pass through to the auditor
    unchanged
  * NEVER invent data: a field the auditor/producer does not supply is
    omitted, not guessed. Ages, staleness limits and never-ran deadlines
    shown here are derived only from fields the input itself carries
    (last_run.started_at, created_at, interval/schedule) plus the
    pass-through auditor parameters, exactly as the auditor derives them.
  * INCOMPLETE dominates: input missing/unparseable/empty, or any
    producer/auditor incompleteness, exits 2 and produces NO digest
    (no --out file is written).

Output: a Markdown digest -- header line (verdict + timestamp), summary
counts, then a section per non-empty finding group. A job that earned
both FAILED_LAST and STALE appears in both sections, mirroring auditor
semantics. A clean fleet renders the summary plus "No findings."
--json emits the machine form (verdict, counts, findings grouped) to
stdout; with --out, the Markdown still goes to the file and JSON to
stdout.

Exits: 0 = HEALTHY (digest produced) / 1 = FINDINGS (digest produced) /
2 = INCOMPLETE (no digest produced). Usage errors exit 2 with no
verdict/digest (argparse).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cron_run_audit as cra  # noqa: E402  (auditor is the format owner)
import cron_snapshot_producer as prod  # noqa: E402  (producer owns the muse-db mapping)


def format_age(seconds):
    """Deterministic short age: '45s', '30m 0s', '6h 30m', '4d 6h 30m'."""
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60}s"
    if s < 86400:
        return f"{s // 3600}h {(s % 3600) // 60}m"
    return f"{s // 86400}d {(s % 86400) // 3600}h {((s % 3600) // 60)}m"


def build_digest_data(jobs, report, now, stale_factor=2.0, grace_seconds=3600.0,
                      skipped_runonce=None):
    """Group a (non-INCOMPLETE) audit report into digest-ready data.

    Returns a dict with verdict, counts and the three finding groups.
    Structured fields come from the job records themselves (last_run,
    created_at) joined to findings by job id; findings supply their own
    schedule fields when the auditor set them.
    """
    jobs_by_id = {}
    for job in jobs:
        if isinstance(job, dict) and isinstance(job.get("id"), str):
            jobs_by_id[job["id"].strip()] = job

    failed, stale, never = [], [], []
    for finding in report["findings"]:
        job = jobs_by_id.get(finding["job"], {})
        ftype = finding["type"]
        if ftype in ("FAILED_LAST", "CANCELLED_LAST"):
            entry = {"job": finding["job"]}
            last = job.get("last_run")
            if isinstance(last, dict):
                if isinstance(last.get("status"), str):
                    entry["status"] = last["status"]
                started = cra.parse_ts(last.get("started_at"))
                if started is not None:
                    entry["last_run_at"] = last["started_at"]
                    entry["age_seconds"] = now.timestamp() - started.timestamp()
            failed.append(entry)
        elif ftype == "STALE":
            entry = {"job": finding["job"]}
            last = job.get("last_run")
            if isinstance(last, dict):
                started = cra.parse_ts(last.get("started_at"))
                if started is not None:
                    entry["age_seconds"] = now.timestamp() - started.timestamp()
            if finding.get("effective_limit_seconds") is not None:
                entry["limit_seconds"] = finding["effective_limit_seconds"]
            elif isinstance(job.get("interval_seconds"), (int, float)) and not isinstance(
                job.get("interval_seconds"), bool
            ):
                entry["limit_seconds"] = (
                    float(job["interval_seconds"]) * stale_factor + grace_seconds
                )
            if finding.get("schedule_basis"):
                entry["basis"] = finding["schedule_basis"]
            elif "limit_seconds" in entry and isinstance(
                job.get("interval_seconds"), (int, float)
            ) and not isinstance(job.get("interval_seconds"), bool):
                entry["basis"] = (
                    f"interval {float(job['interval_seconds']):.0f}s "
                    f"x {stale_factor} + grace {grace_seconds:.0f}s"
                )
            if finding.get("schedule_kind"):
                entry["schedule_kind"] = finding["schedule_kind"]
            stale.append(entry)
        elif ftype == "NEVER_RAN":
            entry = {"job": finding["job"]}
            created = cra.parse_ts(job.get("created_at")) if job.get("created_at") else None
            if job.get("created_at") is not None:
                entry["created_at"] = job["created_at"]
            if created is not None:
                gap = finding.get("effective_gap_seconds")
                if gap is None and isinstance(job.get("interval_seconds"), (int, float)) \
                        and not isinstance(job.get("interval_seconds"), bool):
                    gap = float(job["interval_seconds"])
                if gap is not None:
                    expected_by = created.timestamp() + float(gap) + grace_seconds
                    entry["deadline"] = datetime.fromtimestamp(
                        expected_by, tz=timezone.utc
                    ).isoformat()
            if finding.get("schedule_kind"):
                entry["schedule_kind"] = finding["schedule_kind"]
            never.append(entry)

    # Stale section is oldest first: largest age (oldest last run) first.
    stale.sort(key=lambda e: e.get("age_seconds", -1), reverse=True)

    counts = {
        "jobs": report["counts"]["jobs"],
        "enabled": report["counts"]["enabled"],
        "disabled": report["counts"]["disabled"],
        "findings": len(report["findings"]),
    }
    if skipped_runonce is not None:
        counts["skipped_runonce"] = skipped_runonce
    return {
        "verdict": report["verdict"],
        "now": now.isoformat(),
        "counts": counts,
        "findings": {
            "failed_or_cancelled": failed,
            "stale": stale,
            "never_ran": never,
        },
    }


def render_markdown(data):
    lines = [f"# Fleet digest — {data['verdict']} — {data['now']}", ""]
    c = data["counts"]
    lines.append(f"- Enabled judged: {c['enabled']}")
    lines.append(f"- Disabled: {c['disabled']}")
    if "skipped_runonce" in c:
        lines.append(f"- Runonce skipped: {c['skipped_runonce']}")
    lines.append(f"- Findings: {c['findings']}")
    lines.append("")

    groups = data["findings"]
    if not any(groups.values()):
        lines.append("No findings.")
        return "\n".join(lines) + "\n"

    if groups["failed_or_cancelled"]:
        lines.append("## Failed / cancelled last run")
        lines.append("")
        for e in groups["failed_or_cancelled"]:
            parts = [f"- `{e['job']}`"]
            if "status" in e:
                parts.append(f"status `{e['status']}`")
            if "last_run_at" in e:
                parts.append(f"last run {e['last_run_at']}")
            if "age_seconds" in e:
                parts.append(f"age {format_age(e['age_seconds'])}")
            lines.append(", ".join(parts))
        lines.append("")

    if groups["stale"]:
        lines.append("## Stale")
        lines.append("")
        for e in groups["stale"]:
            parts = [f"- `{e['job']}`"]
            if "age_seconds" in e:
                parts.append(f"age {format_age(e['age_seconds'])}")
            if "basis" in e:
                parts.append(f"limit basis: {e['basis']}")
            elif "limit_seconds" in e:
                parts.append(f"limit {e['limit_seconds']:.0f}s")
            if "schedule_kind" in e and "basis" not in e:
                parts.append(f"schedule_kind {e['schedule_kind']}")
            lines.append(", ".join(parts))
        lines.append("")

    if groups["never_ran"]:
        lines.append("## Never ran")
        lines.append("")
        for e in groups["never_ran"]:
            parts = [f"- `{e['job']}`"]
            if "created_at" in e:
                parts.append(f"created {e['created_at']}")
            if "deadline" in e:
                parts.append(f"deadline {e['deadline']}")
            lines.append(", ".join(parts))
        lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _incomplete(reason, as_json):
    if as_json:
        print(json.dumps({"verdict": "INCOMPLETE", "reason": reason}, indent=2))
    else:
        print(f"INCOMPLETE: {reason}")
    return 2


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Render a morning-note-ready fleet digest from a cron snapshot "
                    "or a Muse scheduler DB export."
    )
    parser.add_argument("snapshot", nargs="?", default=None,
                        help="Path to a snapshot JSON file (auditor shape).")
    parser.add_argument("--from-muse-db", dest="from_muse_db", default=None, metavar="PATH",
                        help="Path to a Muse scheduler DB (scheduler.jobs) JSON export; "
                             "alternative to the snapshot positional.")
    parser.add_argument("--now", default=None, help="ISO-8601 'now' (default: current UTC).")
    parser.add_argument("--stale-factor", type=float, default=2.0,
                        help="Passed through to the auditor (default 2.0).")
    parser.add_argument("--grace-seconds", type=float, default=3600.0,
                        help="Passed through to the auditor (default 3600).")
    parser.add_argument("--json", action="store_true",
                        help="Emit the machine form (verdict, counts, grouped findings) as JSON to stdout.")
    parser.add_argument("--out", default=None, metavar="PATH",
                        help="Write the Markdown digest to PATH (atomic temp+rename).")
    args = parser.parse_args(argv)

    if (args.snapshot is None) == (args.from_muse_db is None):
        parser.error("exactly one input is required: the snapshot positional or --from-muse-db")
    if args.stale_factor <= 0 or args.grace_seconds < 0:
        parser.error("--stale-factor must be > 0 and --grace-seconds must be >= 0")

    if args.now is not None:
        now = cra.parse_ts(args.now)
        if now is None:
            parser.error("--now must be a timezone-aware ISO-8601 timestamp")
    else:
        now = datetime.now(timezone.utc)

    skipped_runonce = None
    if args.from_muse_db is not None:
        try:
            snapshot, skipped_runonce = prod.produce_from_muse_db(args.from_muse_db)
        except prod.Incomplete as exc:
            return _incomplete(str(exc), args.json)
        jobs = snapshot["jobs"]
    else:
        jobs, error = cra.load_snapshot(args.snapshot)
        if error is not None:
            return _incomplete(error, args.json)

    report = cra.audit(jobs, now, args.stale_factor, args.grace_seconds)
    if report["verdict"] == "INCOMPLETE":
        reasons = "; ".join(
            f"{inc['job']}: {inc['reason']}" for inc in report["incomplete"]
        ) or "audit incomplete"
        return _incomplete(reasons, args.json)

    data = build_digest_data(
        jobs, report, now, args.stale_factor, args.grace_seconds, skipped_runonce
    )
    markdown = render_markdown(data)

    if args.out is not None:
        out_path = Path(args.out)
        try:
            fd, tmp = tempfile.mkstemp(
                dir=str(out_path.parent), prefix=".fleet-digest-", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(markdown)
                os.replace(tmp, out_path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as exc:
            return _incomplete(f"cannot write digest: {exc}", args.json)

    if args.json:
        print(json.dumps(data, indent=2))
    elif args.out is not None:
        print(f"{data['verdict']}: {data['counts']['findings']} findings -> {args.out}")
    else:
        sys.stdout.write(markdown)

    return {"HEALTHY": 0, "FINDINGS": 1}[data["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
