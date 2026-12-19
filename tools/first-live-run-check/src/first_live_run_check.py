#!/usr/bin/env python3
"""first-live-run-check — verify a scheduled job's FIRST live run actually happened
and its artifacts survived.

Origin (2026-12-19): a repaired backup script's first live run had to be
re-verified by hand twice because the old bug deleted the fresh snapshot in
the same run that created it. A job that merely *starts* is not verified;
a job whose output is gone an hour later was never fixed.

Operator-snapshot style (like settle-check): this tool makes NO network or
service calls. The operator produces a JSON snapshot from the authoritative
surface (systemd journal, cron log, scheduler history) plus a fresh artifact
listing taken at survival-check time, and this tool judges it.

Verdicts:
  VERIFIED   0  run in window, success, every artifact present and big
                enough, and (if a survival block is present) the survival
                window had fully elapsed at check time with artifacts
                still present.
  FAILED     1  an observed failure: run failed / outside window, an
                artifact missing or too small.
  INCOMPLETE 2  anything missing, unparseable, empty, or self-contradictory,
                or the survival window has not elapsed yet. Never a verdict
                on an unproven run. INCOMPLETE dominates both other verdicts
                (settle-check discipline); observed failures are still listed.

Timestamps must be ISO-8601 with a timezone. Naive timestamps are
INCOMPLETE, never guessed.
"""
import argparse
import json
import sys
from datetime import datetime, timezone


def parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def evaluate(snapshot):
    """Return (verdict, exit_code, report_dict)."""
    failures = []
    incomplete = []
    if not isinstance(snapshot, dict):
        return "INCOMPLETE", 2, {"failures": [], "incomplete": ["snapshot is not a JSON object"]}
    job = snapshot.get("job")
    if not isinstance(job, str) or not job.strip():
        incomplete.append("missing/empty 'job' name")

    window = snapshot.get("expected_window")
    not_before = not_after = None
    if not isinstance(window, dict):
        incomplete.append("missing 'expected_window' object")
    else:
        not_before = parse_ts(window.get("not_before"))
        not_after = parse_ts(window.get("not_after"))
        if not_before is None:
            incomplete.append("expected_window.not_before missing/unparseable/naive")
        if not_after is None:
            incomplete.append("expected_window.not_after missing/unparseable/naive")
        if not_before and not_after and not_after < not_before:
            incomplete.append("expected_window is inverted (not_after < not_before)")

    run = snapshot.get("run")
    started = finished = None
    if not isinstance(run, dict):
        incomplete.append("missing 'run' object — no run was observed")
    else:
        started = parse_ts(run.get("started_at"))
        finished = parse_ts(run.get("finished_at"))
        if started is None:
            incomplete.append("run.started_at missing/unparseable/naive")
        if finished is None:
            incomplete.append("run.finished_at missing/unparseable/naive")
        if started and finished and finished < started:
            incomplete.append("run.finished_at is before run.started_at (self-contradictory)")
        result = run.get("result")
        exit_code = run.get("exit_code")
        if result is None and exit_code is None:
            incomplete.append("run carries neither 'result' nor 'exit_code'")
        if result is not None and str(result).lower() not in ("success", "ok", "succeeded"):
            failures.append(f"run result is {result!r}, not success")
        if exit_code is not None:
            if not isinstance(exit_code, int) or isinstance(exit_code, bool):
                incomplete.append("run.exit_code is not an integer")
            elif exit_code != 0:
                failures.append(f"run exit_code is {exit_code}, not 0")
        if started and not_before and started < not_before:
            failures.append("run started before the expected window")
        if started and not_after and started > not_after:
            failures.append("run started after the expected window")

    artifacts = snapshot.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        incomplete.append("missing/empty 'artifacts' list — nothing proves the run produced output")
        artifacts = []
    seen_paths = set()
    for i, art in enumerate(artifacts):
        if not isinstance(art, dict):
            incomplete.append(f"artifacts[{i}] is not an object")
            continue
        path = art.get("path")
        if not isinstance(path, str) or not path.strip():
            incomplete.append(f"artifacts[{i}] missing 'path'")
            continue
        if path in seen_paths:
            incomplete.append(f"duplicate artifact path {path!r}")
        seen_paths.add(path)
        exists = art.get("exists")
        if not isinstance(exists, bool):
            incomplete.append(f"artifact {path!r}: 'exists' missing/not boolean")
            continue
        if not exists:
            failures.append(f"artifact {path!r} does not exist at check time")
            continue
        size = art.get("size_bytes")
        min_size = art.get("min_size_bytes", 1)
        if not isinstance(min_size, int) or isinstance(min_size, bool) or min_size < 0:
            incomplete.append(f"artifact {path!r}: min_size_bytes invalid")
            continue
        if size is None:
            incomplete.append(f"artifact {path!r}: size_bytes missing for a present artifact")
        elif not isinstance(size, int) or isinstance(size, bool) or size < 0:
            incomplete.append(f"artifact {path!r}: size_bytes invalid")
        elif size < min_size:
            failures.append(f"artifact {path!r} is {size} bytes, below minimum {min_size}")

    survival = snapshot.get("survival")
    if survival is not None:
        if not isinstance(survival, dict):
            incomplete.append("'survival' is not an object")
        else:
            checked_at = parse_ts(survival.get("checked_at"))
            min_secs = survival.get("min_survival_seconds")
            if checked_at is None:
                incomplete.append("survival.checked_at missing/unparseable/naive")
            if not isinstance(min_secs, (int, float)) or isinstance(min_secs, bool) or min_secs < 0:
                incomplete.append("survival.min_survival_seconds missing/invalid")
                min_secs = None
            if checked_at and finished and min_secs is not None:
                elapsed = (checked_at - finished).total_seconds()
                if elapsed < 0:
                    incomplete.append("survival.checked_at is before run.finished_at (self-contradictory)")
                elif elapsed < min_secs:
                    incomplete.append(
                        f"survival window not yet elapsed: {elapsed:.0f}s of {min_secs}s at check time")

    report = {"job": job, "failures": failures, "incomplete": incomplete,
              "artifacts_checked": len(seen_paths)}
    # INCOMPLETE dominates: incomplete/contradictory input never yields a
    # verdict, even when a failure was also observed (settle-check discipline).
    # Observed failures are still listed in the report.
    if incomplete:
        return "INCOMPLETE", 2, report
    if failures:
        return "FAILED", 1, report
    return "VERIFIED", 0, report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Verify a scheduled job's first live run + artifact survival.")
    ap.add_argument("snapshot", help="path to the operator-produced snapshot JSON")
    ap.add_argument("--json", action="store_true", help="emit JSON report")
    args = ap.parse_args(argv)
    try:
        with open(args.snapshot, encoding="utf-8") as fh:
            snapshot = json.load(fh)
    except (OSError, ValueError) as exc:
        verdict, code = "INCOMPLETE", 2
        report = {"failures": [], "incomplete": [f"cannot read/parse snapshot: {exc}"]}
        if args.json:
            print(json.dumps({"verdict": verdict, **report}, indent=2))
        else:
            print(f"VERDICT: {verdict}")
            print(f"  incomplete: {report['incomplete'][0]}")
        return code
    verdict, code, report = evaluate(snapshot)
    if args.json:
        print(json.dumps({"verdict": verdict, "exit_code": code, **report}, indent=2))
    else:
        print(f"VERDICT: {verdict}")
        if report.get("job"):
            print(f"  job: {report['job']}")
        print(f"  artifacts_checked: {report['artifacts_checked']}")
        for f in report["failures"]:
            print(f"  FAILED: {f}")
        for f in report["incomplete"]:
            print(f"  INCOMPLETE: {f}")
    return code


if __name__ == "__main__":
    sys.exit(main())
