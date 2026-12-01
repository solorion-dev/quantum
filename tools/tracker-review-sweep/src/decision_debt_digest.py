#!/usr/bin/env python3
"""decision-debt-digest — weekly decision-debt digest over the sweep.

v4 addition to tracker-review-sweep (2026-12-01).  Turns the sweep's
audit into a Markdown digest suitable for pasting into a morning
note: a one-line summary, the top-N oldest stale records, and a
by-assignee grouping of ALL stale records.

The digest runs the sweep in ``--status all`` mode semantics by
default — both stale ``in_review`` records (decision debt proper)
and stale ``blocked`` records are decision debt — and ``--status``
may restrict it to one class.  All audit logic (the STALE rule, the
blocker-named heuristic, the v3 ``--details`` links enrichment) is
REUSED from ``tracker_review_sweep`` in this same directory; this
module adds no second copy of the rule.  The only parsing done here
is reading the ``assignee`` field off the (possibly enriched)
snapshot records, which the sweep's audit entries do not carry.

Read-only, stdlib-only, no network calls: the snapshot (and any
``--details`` sources) are operator-produced files, exactly as with
the sweep.  Input files are never modified.

Output discipline:

* Default: the Markdown digest goes to stdout.
* ``--out FILE``: the Markdown digest is written to FILE instead;
  stdout then carries only a one-line ``Wrote digest to ...`` note.
* ``--json``: a machine form with the same data (summary counts,
  top list, by-assignee mapping) goes to stdout.  ``--json`` and
  ``--out`` combine: JSON to stdout, Markdown to the file.

Verdicts / exit codes (matching the family):

* 0 — no stale records; the digest is still produced and says so.
* 1 — stale records present; the digest names them.
* 2 — INCOMPLETE: snapshot/details missing, unparseable, empty, or
  duplicated, or a selected record whose age cannot be determined.
  NO digest is produced and no digest verdict is claimed (with
  ``--json``, a small ``{"verdict": "INCOMPLETE", ...}`` object is
  emitted instead).  Argparse usage errors also exit 2 and produce
  no digest at all.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tracker_review_sweep as sweep  # noqa: E402

UNASSIGNED = "unassigned"
ASSIGNEE_FIELDS = ("assignee", "assigned_to", "assignee_name",
                   "assignee_handle", "owner")


def record_assignee(record: dict) -> str:
    """Best-effort assignee for a snapshot record ('unassigned')."""
    for field in ASSIGNEE_FIELDS:
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            for key in ("handle", "name", "id"):
                inner = value.get(key)
                if isinstance(inner, str) and inner.strip():
                    return inner.strip()
        if isinstance(value, (list, tuple)):
            for entry in value:
                if isinstance(entry, str) and entry.strip():
                    return entry.strip()
    return UNASSIGNED


def build_digest_data(records, stale, limit, now, threshold_days, mode,
                      enrichment=None):
    """Assemble the digest data structure from audit output.

    ``stale`` entries come from ``sweep.audit``; assignees are joined
    back from the snapshot records by id.  Sorting is deterministic:
    age descending, tie-break id ascending.
    """
    by_id = {r.get("id"): r for r in records if isinstance(r, dict)}
    entries = []
    for entry in stale:
        record = by_id.get(entry["id"], {})
        full = {
            "id": entry["id"],
            "title": entry.get("title", ""),
            "age_days": entry["age_days"],
            "status_class": entry["status_class"],
            "assignee": record_assignee(record),
        }
        if entry["status_class"] == "blocked":
            full["blocker_named"] = bool(entry.get("blocker_named"))
            full["blocker_snippet"] = entry.get("blocker_snippet")
        entries.append(full)
    entries.sort(key=lambda e: (-e["age_days"], e["id"]))

    stale_in_review = sum(1 for e in entries if e["status_class"] == "in_review")
    stale_blocked = sum(1 for e in entries if e["status_class"] == "blocked")
    summary = {
        "examined": len(records),
        "stale_in_review": stale_in_review,
        "stale_blocked": stale_blocked,
        "total_stale": len(entries),
        "oldest_age_days": entries[0]["age_days"] if entries else None,
    }

    groups: dict[str, list[dict]] = {}
    for entry in entries:  # already oldest-first
        groups.setdefault(entry["assignee"], []).append(entry)

    def group_key(item):
        name, members = item
        return (name == UNASSIGNED, -members[0]["age_days"], name)

    by_assignee = {}
    for name, members in sorted(groups.items(), key=group_key):
        by_assignee[name] = {
            "count": len(members),
            "ids": [m["id"] for m in members],
            "entries": members,
        }

    data = {
        "as_of": now.date().isoformat(),
        "now": now.isoformat(),
        "threshold_days": threshold_days,
        "status_filter": mode,
        "limit": limit,
        "summary": summary,
        "top": entries[:limit],
        "by_assignee": by_assignee,
    }
    if enrichment is not None:
        data["enrichment"] = enrichment
    return data


def _fmt_age(age) -> str:
    return f"{age:.1f}"


def _top_line(entry) -> str:
    line = (f"- {entry['id']} — {_fmt_age(entry['age_days'])} days — "
            f"{entry['status_class']} — {entry['assignee']} — "
            f"{entry['title']}")
    if entry["status_class"] == "blocked" and not entry.get("blocker_named"):
        line += " — NO BLOCKER NAMED"
    return line


def render_markdown(data) -> str:
    summary = data["summary"]
    lines = [f"# Decision debt digest — {data['as_of']}", ""]
    if summary["total_stale"]:
        lines.append(
            f"Examined {summary['examined']} records: "
            f"{summary['stale_in_review']} stale in review, "
            f"{summary['stale_blocked']} stale blocked, "
            f"{summary['total_stale']} total stale "
            f"(threshold {data['threshold_days']:g} days). "
            f"Oldest stale: {_fmt_age(summary['oldest_age_days'])} days."
        )
    else:
        lines.append(
            f"Examined {summary['examined']} records: no stale records — "
            f"no decision debt at the {data['threshold_days']:g}-day threshold."
        )
    if "enrichment" in data:
        enr = data["enrichment"]
        lines.append(
            f"Enrichment: details {enr['details_records']}, "
            f"matched {enr['matched']}, enriched {enr['enriched']}, "
            f"unmatched {enr['unmatched']}."
        )
    lines += ["", f"## Oldest stale (top {len(data['top'])})", ""]
    if data["top"]:
        lines.extend(_top_line(e) for e in data["top"])
    else:
        lines.append("_None._")
    lines += ["", "## By assignee", ""]
    if data["by_assignee"]:
        for name, group in data["by_assignee"].items():
            lines.append(f"### {name} ({group['count']})")
            lines.append("")
            for entry in group["entries"]:
                line = (f"- {entry['id']} — {_fmt_age(entry['age_days'])} days"
                        f" — {entry['status_class']} — {entry['title']}")
                if (entry["status_class"] == "blocked"
                        and not entry.get("blocker_named")):
                    line += " — NO BLOCKER NAMED"
                lines.append(line)
            lines.append("")
        lines.pop()  # no trailing blank line; print()/write adds newline
    else:
        lines.append("_None._")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="decision_debt_digest.py",
        description="Build a weekly decision-debt digest (Markdown) "
                    "from a Tracker snapshot, reusing the "
                    "tracker-review-sweep audit.",
    )
    parser.add_argument("snapshot", help="Snapshot JSON file (operator-produced)")
    parser.add_argument("--days", type=float, default=14.0,
                        help="Staleness threshold in days (default 14)")
    parser.add_argument("--now", default=None,
                        help="ISO 8601 'now' override (deterministic runs/tests)")
    parser.add_argument("--limit", type=int, default=10,
                        help="How many oldest stale records the top list "
                             "shows (default 10; the by-assignee section "
                             "always lists every stale record)")
    parser.add_argument("--details", action="append", default=None,
                        metavar="PATH",
                        help="Operator-produced quantum_tracker_get output "
                             "(file or directory of *.json); repeatable. "
                             "Same v3 enrichment as the sweep.")
    parser.add_argument("--status", default="all",
                        choices=("in_review", "blocked", "all"),
                        help="Restrict to one status class (default all: "
                             "both in-review and blocked stale count as "
                             "decision debt)")
    parser.add_argument("--json", action="store_true",
                        help="Emit the machine form (JSON) to stdout")
    parser.add_argument("--out", default=None, metavar="FILE",
                        help="Write the Markdown digest to FILE instead "
                             "of stdout (JSON still goes to stdout when "
                             "--json is given)")
    args = parser.parse_args(argv)

    if args.days < 0:
        parser.error("--days must be >= 0")
    if args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.now is not None:
        now = sweep.parse_timestamp(args.now)
        if now is None:
            parser.error(f"--now is not a parseable ISO 8601 timestamp: {args.now}")
    else:
        now = datetime.now(timezone.utc)

    errors: list[str] = []
    records: list[dict] = []
    try:
        records = sweep.load_snapshot(Path(args.snapshot))
    except sweep.SnapshotError as exc:
        errors.append(str(exc))

    stale: list[dict] = []
    incomplete: list[str] = []
    enrichment = None
    if args.details:
        by_id, enrichment, detail_errors = sweep.load_details(args.details)
        errors.extend(detail_errors)
        if not detail_errors and records:
            records = sweep.enrich_records(records, by_id, enrichment)
    if not errors:
        if not records:
            errors.append(f"{args.snapshot}: empty snapshot (zero records)")
        else:
            stale, incomplete, audit_errors = sweep.audit(
                records, now, args.days, args.status)
            errors.extend(audit_errors)

    if errors or incomplete:
        # INCOMPLETE: no digest, no digest verdict claimed.
        if args.json:
            payload = {
                "verdict": "INCOMPLETE",
                "errors": errors,
                "incomplete": incomplete,
            }
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print("INCOMPLETE — no digest produced")
            for finding in incomplete:
                print(f"INCOMPLETE: {finding}")
            for err in errors:
                print(f"ERROR: {err}")
        return 2

    data = build_digest_data(records, stale, args.limit, now, args.days,
                             args.status, enrichment)
    data["verdict"] = "STALE" if stale else "CLEAN"
    markdown = render_markdown(data)

    if args.out:
        try:
            Path(args.out).write_text(markdown + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"ERROR: cannot write --out file: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(data, indent=2))  # insertion order: by_assignee keeps unassigned last
        else:
            print(f"Wrote digest to {args.out}")
    elif args.json:
        print(json.dumps(data, indent=2))  # insertion order: by_assignee keeps unassigned last
    else:
        print(markdown)
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
