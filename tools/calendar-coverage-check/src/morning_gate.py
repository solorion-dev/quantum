#!/usr/bin/env python3
"""morning-gate -- refuse a rundown draft whose calendar claims outrun coverage.

Read-only, stdlib-only, no network. Companion to calendar-coverage-check:
that tool judges a scan snapshot (COVERED / GAPS / INCOMPLETE). This gate
judges the *draft text* about to ship (a morning note, rundown, or week
card) against that same snapshot:

- A clear claim ("the day is clear", "nothing scheduled", "no events",
  "free day", ...) is ALLOWED only when coverage is COVERED and the
  snapshot's total_events is 0 -- exactly the checker's
  clear_claim_supported condition.
- A numeric event claim ("3 events today") is ALLOWED only when coverage
  is COVERED and the number equals total_events. Under GAPS the count is
  a partial-scan count and carries no claim at all.
- A draft with no calendar claims is ALLOWED regardless of coverage; the
  gate judges claims, not drafts in general. The coverage verdict is
  still reported so the operator sees it.

Exit codes: 0 ALLOWED, 1 BLOCKED, 2 INCOMPLETE. Incompleteness dominates:
an unparseable snapshot, an unreadable/empty draft, or a bad CLI value
means no verdict exists -- never a pass, never a block.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from calendar_coverage_check import (  # noqa: E402
    DEFAULT_MAX_AGE_MINUTES,
    Incomplete,
    _parse_dt,
    evaluate,
)

ALLOWED, BLOCKED, INCOMPLETE = "ALLOWED", "BLOCKED", "INCOMPLETE"
EXIT = {ALLOWED: 0, BLOCKED: 1, INCOMPLETE: 2}

# Clear-claim phrases, matched case-insensitively on word boundaries.
# This list is deliberately explicit and finite: a phrase not on the list
# is not a detected clear claim (the gate reports what it looked for).
CLEAR_PATTERNS = [
    r"day is clear",
    r"calendar is clear",
    r"schedule is clear",
    r"clear day",
    r"free day",
    r"all clear",
    r"day is open",
    r"open day",
    r"nothing (?:is )?(?:on|scheduled)",
    r"nothing on (?:the|your|his|her) calendar",
    r"nothing planned",
    r"nothing scheduled",
    r"no events",
    r"no appointments",
    r"no meetings",
]
_CLEAR_RES = [re.compile(r"\b" + p + r"\b", re.IGNORECASE) for p in CLEAR_PATTERNS]
_COUNT_RE = re.compile(r"\b(\d+)\s+events?\b", re.IGNORECASE)


def find_claims(draft_text):
    """Return (clear_claims, count_claims): matched phrases / numbers."""
    clear = []
    seen = set()
    for rx in _CLEAR_RES:
        for m in rx.finditer(draft_text):
            phrase = m.group(0)
            key = m.start()
            if key not in seen:
                seen.add(key)
                clear.append(phrase)
    # Overlapping patterns can match the same span (e.g. two patterns both
    # matching "nothing scheduled"); dedupe by start offset = one claim.
    counts = [int(m.group(1)) for m in _COUNT_RE.finditer(draft_text)]
    return clear, counts


def evaluate_gate(coverage, draft_text):
    """Judge draft claims against an evaluated coverage result dict."""
    if coverage["verdict"] == "INCOMPLETE":
        return {
            "verdict": INCOMPLETE, "exit_code": EXIT[INCOMPLETE],
            "coverage_verdict": "INCOMPLETE",
            "total_events": None, "clear_claims": [], "count_claims": [],
            "findings": [],
            "errors": ["coverage snapshot is INCOMPLETE: "
                       + "; ".join(coverage.get("errors") or ["no verdict"])],
        }
    clear, counts = find_claims(draft_text)
    findings = []
    covered = coverage["verdict"] == "COVERED"
    total = coverage["total_events"]
    for phrase in clear:
        if not covered:
            findings.append({
                "claim": phrase, "kind": "clear",
                "reason": "coverage_not_covered",
                "detail": f"clear claim {phrase!r} but coverage is "
                          f"{coverage['verdict']}; a clear claim requires "
                          "COVERED coverage",
            })
        elif total != 0:
            findings.append({
                "claim": phrase, "kind": "clear",
                "reason": "events_exist",
                "detail": f"clear claim {phrase!r} but the covered snapshot "
                          f"has {total} event(s)",
            })
    for n in counts:
        if not covered:
            findings.append({
                "claim": f"{n} event(s)", "kind": "count",
                "reason": "coverage_not_covered",
                "detail": f"event-count claim {n} but coverage is "
                          f"{coverage['verdict']}; a count from a partial "
                          "scan carries no claim",
            })
        elif n != total:
            findings.append({
                "claim": f"{n} event(s)", "kind": "count",
                "reason": "count_mismatch",
                "detail": f"event-count claim {n} but the covered snapshot "
                          f"has {total} event(s)",
            })
    verdict = BLOCKED if findings else ALLOWED
    return {
        "verdict": verdict, "exit_code": EXIT[verdict],
        "coverage_verdict": coverage["verdict"],
        "total_events": total,
        "clear_claims": clear, "count_claims": counts,
        "findings": findings, "errors": [],
    }


def _incomplete(message, coverage_verdict=None):
    return {
        "verdict": INCOMPLETE, "exit_code": EXIT[INCOMPLETE],
        "coverage_verdict": coverage_verdict, "total_events": None,
        "clear_claims": [], "count_claims": [], "findings": [],
        "errors": [message],
    }


def _human(result):
    lines = [f"VERDICT: {result['verdict']}"]
    if result["verdict"] == INCOMPLETE:
        lines.extend(f"ERROR: {e}" for e in result["errors"])
        lines.append("No verdict on the draft exists; do not ship a "
                     "calendar claim from this run.")
        return "\n".join(lines)
    lines.append(
        f"Coverage: {result['coverage_verdict']}; total events in "
        f"snapshot: {result['total_events']}; clear claims found: "
        f"{len(result['clear_claims'])}; count claims found: "
        f"{result['count_claims']}")
    for f in result["findings"]:
        lines.append(f"BLOCKED {f['kind']} claim {f['claim']!r}: "
                     f"{f['reason']} -- {f['detail']}")
    if result["verdict"] == ALLOWED:
        lines.append("Every calendar claim in the draft is supported by "
                     "the coverage snapshot (or the draft makes none).")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="morning-gate",
        description="Judge a rundown draft's calendar claims against a "
                    "calendar-coverage snapshot.")
    ap.add_argument("--snapshot", metavar="FILE", help="snapshot JSON")
    ap.add_argument("--draft", metavar="FILE", help="draft text file")
    ap.add_argument("--now", metavar="ISO",
                    help="timezone-aware ISO-8601 'now' (default: UTC now)")
    ap.add_argument("--max-age-minutes", metavar="N", default=None,
                    help=f"positive integer (default {DEFAULT_MAX_AGE_MINUTES})")
    ap.add_argument("--json", action="store_true", help="machine output")
    args = ap.parse_args(argv)

    now, max_age = None, DEFAULT_MAX_AGE_MINUTES
    try:
        if args.max_age_minutes is not None:
            text_age = str(args.max_age_minutes).strip()
            if not text_age.lstrip("+").isdigit():
                raise Incomplete("--max-age-minutes must be a positive integer")
            max_age = int(text_age, 10)
            if max_age <= 0:
                raise Incomplete("--max-age-minutes must be a positive integer")
        now = _parse_dt(args.now, "--now") if args.now else datetime.now(timezone.utc)
        if not args.snapshot:
            raise Incomplete("--snapshot FILE is required")
        if not args.draft:
            raise Incomplete("--draft FILE is required")
        try:
            snap_text = Path(args.snapshot).read_text(encoding="utf-8")
        except OSError as exc:
            raise Incomplete(f"snapshot unreadable: {exc}")
        try:
            data = json.loads(snap_text)
        except json.JSONDecodeError as exc:
            raise Incomplete(f"snapshot is not valid JSON: {exc}")
        coverage = evaluate(data, now, max_age)
        if coverage["verdict"] == "INCOMPLETE":
            result = evaluate_gate(coverage, "")
        else:
            try:
                draft_text = Path(args.draft).read_text(encoding="utf-8")
            except OSError as exc:
                raise Incomplete(f"draft unreadable: {exc}")
            if not draft_text.strip():
                raise Incomplete("draft is empty; nothing to gate is not a pass")
            result = evaluate_gate(coverage, draft_text)
    except Incomplete as exc:
        result = _incomplete(str(exc))

    print(json.dumps(result, indent=2) if args.json else _human(result))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
