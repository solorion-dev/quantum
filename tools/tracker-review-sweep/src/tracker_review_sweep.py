#!/usr/bin/env python3
"""tracker-review-sweep — surface stale in-review Tracker records.

Read-only, stdlib-only auditor for an OPERATOR-PRODUCED snapshot of
Tracker records (JSON exported via the hub bridge
``quantum_tracker_list`` / ``quantum_tracker_get`` tools).  This tool
makes NO network calls; the snapshot is a file an operator hands it.

Origin: on 2026-11-25 the Tracker board held 737 records with 75 in
review.  The scarce resource is not work — it is deciding.  Records
sit ``in_review`` waiting for a decision, and the longer they sit
without even a linked PR or issue, the more likely the decision has
been forgotten rather than merely delayed.  This tool names them.

What counts as STALE:

* ``status`` is in-review (``in_review``, ``review`` or ``in-review``,
  case-insensitive), AND
* age — ``now`` minus ``updated_at`` (falling back to ``created_at``)
  — is strictly greater than the threshold (default 14 days,
  ``--days N``), AND
* the record carries no linked PR/issue (see link fields below).

v2 (2026-11-28, TRK-0814) adds a stale-``blocked`` sibling sweep via
``--status``: ``in_review`` (default — v1 behaviour unchanged),
``blocked``, or ``all``.  A blocked record is STALE when its age is
strictly greater than the threshold; links do not exempt it (a blocked
record is not waiting on a decision, it is waiting on a blocker).
Each stale blocked record is classified by whether a blocker is
NAMED in its title/body — a heuristic phrase/reference scan (see
``find_blocker``), not a structured field.  A stale blocked record
with no blocker named is the worst class: nobody can act on it, and
the human output flags it ``NO BLOCKER NAMED``.

v3 (2026-11-30, TRK-0826) adds links enrichment via ``--details``:
``quantum_tracker_list`` snapshots carry ``external_ref`` but no
``links`` field, so a record linked only via the get-shape ``links``
reads as unlinked and is over-flagged STALE.  The operator may pass
one or more ``--details PATH`` sources (files or directories of
``*.json``) holding operator-produced ``quantum_tracker_get`` output;
link-bearing fields (``links``, ``external_ref``, ``github_pr``,
``github_issue``, ``pr_url``, ``issue_url``) are merged — union,
never overwriting a non-empty snapshot value with an empty detail
value — into the snapshot record with the same ``id`` before the
audit.  Enrichment affects only the in-review link test; blocked
verdicts are unchanged.  A missing details path, unparseable details
JSON, a detail record with no usable ``id``, or the same detail id
supplied twice is INCOMPLETE (exit 2).  Detail ids matching no
snapshot record are counted as unmatched, not an error.  When
``--details`` is absent, v1/v2 behaviour is unchanged.

An in-review record WITH a link, or younger than the threshold, is
not flagged.  An in-review record with NO parseable timestamp is an
INCOMPLETE finding for that record: it is never silently passed and
never counted stale, because its age cannot be proven.

Record fields read (liberal — extra fields are ignored):

* ``id`` — e.g. ``TRK-0123`` (required; missing/duplicate ids make the
  snapshot INCOMPLETE).
* ``status``, ``title``.
* ``updated_at`` / ``created_at`` — ISO 8601.
* Link fields — any of: ``github_pr``, ``github_issue``, ``pr_url``,
  ``issue_url``, ``external_ref`` (non-empty string/number), or
  ``links`` (non-empty list/dict, or non-empty string).  These cover
  the real bridge shapes: ``quantum_tracker_list`` items carry
  ``external_ref``; ``quantum_tracker_get`` items additionally carry a
  ``links`` list.

Snapshot shapes accepted: a bare JSON list of records, or a JSON
object with an ``items``, ``records`` or ``results`` list (the bridge
list response is ``{"ok": true, "items": [...]}``).

Verdicts / exit codes:

* 0 CLEAN — snapshot read, no stale records, no incomplete findings.
* 1 STALE — at least one stale record; each is named with id, age in
  days, and title.
* 2 INCOMPLETE — snapshot missing/unreadable/unparseable, empty (zero
  records), duplicate ids, or at least one in-review record whose age
  cannot be determined.  No trustworthy verdict exists.
  Argparse usage errors also exit 2 but print NO verdict line
  (sibling discipline, shared with settle-check / hub-catalogue-guard).

The input file is never modified.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REVIEW_STATUSES = {"in-review", "review"}
BLOCKED_STATUSES = {"blocked"}

# Blocker-named heuristic for stale blocked records: phrases searched
# (case-insensitively) over title + body, plus reference shapes
# searched over the body only.  This is a heuristic over prose, NOT a
# structured field — a record can name a blocker in words this scan
# misses, and a phrase can appear without naming a real blocker.
BLOCKER_PHRASES = ("blocked by", "blocker:", "waiting on",
                   "waiting for", "depends on", "dependency:",
                   "needs ", "awaiting")
BLOCKER_REF_RE = re.compile(
    r"\bTRK-\d+\b|\bPR\s*#\d+|\bissue\s*#?\d+\b|#\d+",
    re.IGNORECASE)
LINK_SCALAR_FIELDS = ("github_pr", "github_issue", "pr_url", "issue_url",
                      "external_ref")
LIST_KEYS = ("items", "records", "results")
ENRICH_SCALAR_FIELDS = LINK_SCALAR_FIELDS
DETAIL_WRAPPER_KEYS = ("item", "record")


class SnapshotError(Exception):
    """Raised when a snapshot cannot be read or parsed."""


def parse_timestamp(value) -> datetime | None:
    """Parse an ISO 8601 timestamp; return an aware datetime or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def is_review_status(status) -> bool:
    if not isinstance(status, str):
        return False
    normalized = status.strip().lower().replace("_", "-").replace(" ", "-")
    return normalized in REVIEW_STATUSES


def _normalized_status(status) -> str | None:
    if not isinstance(status, str):
        return None
    return status.strip().lower().replace("_", "-").replace(" ", "-")


def is_blocked_status(status) -> bool:
    return _normalized_status(status) in BLOCKED_STATUSES


def status_class(status, mode: str) -> str | None:
    """Return 'in_review' / 'blocked' when the record is selected by
    the --status mode, else None."""
    if mode in ("in_review", "all") and is_review_status(status):
        return "in_review"
    if mode in ("blocked", "all") and is_blocked_status(status):
        return "blocked"
    return None


def _snippet(text: str, start: int, end: int) -> str:
    lo = max(0, start - 30)
    hi = min(len(text), end + 30)
    out = " ".join(text[lo:hi].split())
    if lo > 0:
        out = "…" + out
    if hi < len(text):
        out += "…"
    return out[:90]


def find_blocker(record: dict):
    """Heuristic: does title/body name a blocker?

    Returns (named: bool, snippet: str | None).  Phrase patterns are
    searched over title + body; TRK-#### / PR # / issue references
    are searched over the body only.
    """
    title = record.get("title") if isinstance(record.get("title"), str) else ""
    body = record.get("body") if isinstance(record.get("body"), str) else ""
    text = title + "\n" + body
    lowered = text.lower()
    for phrase in BLOCKER_PHRASES:
        idx = lowered.find(phrase)
        if idx >= 0:
            return True, _snippet(text, idx, idx + len(phrase))
    m = BLOCKER_REF_RE.search(body)
    if m:
        base = len(title) + 1
        return True, _snippet(text, base + m.start(), base + m.end())
    return False, None


def has_link(record: dict) -> bool:
    """True when the record carries any linked PR/issue reference."""
    for field in LINK_SCALAR_FIELDS:
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, (int, float)) and value:
            return True
        if isinstance(value, dict) and value:
            return True
    links = record.get("links")
    if isinstance(links, str) and links.strip():
        return True
    if isinstance(links, (list, tuple, dict)) and len(links) > 0:
        # A list of only empty placeholders is not a link.
        if isinstance(links, dict):
            return True
        return any(bool(entry) for entry in links)
    return False



def _is_nonempty(value) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0 and (not isinstance(value, (list, tuple)) or any(bool(e) for e in value))
    return bool(value)

def _unwrap_detail(obj):
    """Yield detail record dicts from one parsed JSON value."""
    if isinstance(obj, list):
        for entry in obj:
            yield from _unwrap_detail(entry)
        return
    if isinstance(obj, dict):
        for key in LIST_KEYS:
            if isinstance(obj.get(key), list):
                for entry in obj[key]:
                    yield from _unwrap_detail(entry)
                return
        for key in DETAIL_WRAPPER_KEYS:
            if isinstance(obj.get(key), dict):
                yield from _unwrap_detail(obj[key])
                return
        yield obj
        return
    yield obj

def load_details(paths):
    """Load --details sources. Returns (by_id, stats, errors).

    stats: {details_records, matched, enriched, unmatched} — matched/
    enriched/unmatched filled in by enrich_records; here details_records
    is set and the rest default 0.
    """
    by_id: dict = {}
    errors: list[str] = []
    total = 0
    for raw_path in paths:
        path = Path(raw_path)
        if not path.exists():
            errors.append(f"{path}: details path missing")
            continue
        files: list[Path] = []
        if path.is_dir():
            files = sorted(path.glob("*.json"))
        elif path.is_file():
            files = [path]
        else:
            errors.append(f"{path}: details path is not a file or directory")
            continue
        for f in files:
            try:
                text = f.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                errors.append(f"{f}: unreadable details ({exc})")
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                errors.append(f"{f}: unparseable JSON ({exc})")
                continue
            for cand in _unwrap_detail(data):
                total += 1
                if not isinstance(cand, dict):
                    errors.append(f"{f}: detail record without a usable id: {cand!r:.120}")
                    continue
                rid = cand.get("id")
                if not isinstance(rid, str) or not rid.strip():
                    errors.append(f"{f}: detail record without a usable id: {cand!r:.120}")
                    continue
                if rid in by_id:
                    errors.append(f"duplicate detail id: {rid}")
                    continue
                by_id[rid] = cand
    stats = {"details_records": total, "matched": 0, "enriched": 0, "unmatched": 0}
    return by_id, stats, errors

def enrich_records(records, by_id, stats):
    """Merge link fields from by_id into records (copies). Updates stats."""
    import copy as _copy
    out = []
    snapshot_ids = set()
    enriched_ids = set()
    matched = 0
    for record in records:
        rid = record.get("id") if isinstance(record, dict) else None
        if isinstance(rid, str):
            snapshot_ids.add(rid)
        new = _copy.deepcopy(record)
        if isinstance(rid, str) and rid in by_id:
            matched += 1
            detail = by_id[rid]
            changed = False
            for field in ENRICH_SCALAR_FIELDS:
                if not _is_nonempty(new.get(field)) and _is_nonempty(detail.get(field)):
                    new[field] = _copy.deepcopy(detail.get(field))
                    changed = True
            # links: union
            snap_links = new.get("links")
            det_links = detail.get("links")
            if _is_nonempty(det_links):
                if not _is_nonempty(snap_links):
                    new["links"] = _copy.deepcopy(det_links)
                    changed = True
                elif isinstance(snap_links, list) and isinstance(det_links, list):
                    seen = {json.dumps(e, sort_keys=True, default=str) for e in snap_links}
                    added = [e for e in det_links if json.dumps(e, sort_keys=True, default=str) not in seen]
                    if added:
                        new["links"] = snap_links + _copy.deepcopy(added)
                        changed = True
                elif isinstance(snap_links, list) and not isinstance(det_links, list):
                    marker = json.dumps(det_links, sort_keys=True, default=str)
                    existing = {json.dumps(e, sort_keys=True, default=str) for e in snap_links}
                    if marker not in existing:
                        new["links"] = snap_links + [_copy.deepcopy(det_links)]
                        changed = True
                # if snapshot links is a non-empty str/dict, it already counts as linked; leave it
            if changed:
                enriched_ids.add(rid)
        out.append(new)
    stats["matched"] = matched
    stats["enriched"] = len(enriched_ids)
    # unmatched counts supplied detail ids with no snapshot record
    stats["unmatched"] = len([k for k in by_id if k not in snapshot_ids])
    return out

def load_snapshot(path: Path) -> list[dict]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SnapshotError(f"{path}: unreadable ({exc})") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SnapshotError(f"{path}: not valid UTF-8 ({exc})") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SnapshotError(f"{path}: unparseable JSON ({exc})") from exc
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        records = None
        for key in LIST_KEYS:
            if isinstance(data.get(key), list):
                records = data[key]
                break
        if records is None:
            raise SnapshotError(
                f"{path}: unparseable snapshot shape "
                f"(no list under any of {', '.join(LIST_KEYS)})"
            )
    else:
        raise SnapshotError(f"{path}: unparseable snapshot shape")
    for entry in records:
        if not isinstance(entry, dict):
            raise SnapshotError(
                f"{path}: unparseable record entry: {entry!r}"
            )
    return records


def audit(records: list[dict], now: datetime, threshold_days: float,
          mode: str = "in_review"):
    """Return (stale, incomplete, errors).

    stale: list of dicts {id, title, age_days, stamp_field, stamp,
    status_class} — blocked findings additionally carry
    blocker_named / blocker_snippet.
    incomplete: list of strings (per-record findings)
    errors: list of strings (snapshot-level problems)
    """
    errors: list[str] = []
    incomplete: list[str] = []
    stale: list[dict] = []

    seen: set[str] = set()
    dupes: set[str] = set()
    for record in records:
        rid = record.get("id")
        if not isinstance(rid, str) or not rid.strip():
            errors.append(f"record without a usable id: {record!r:.120}")
            continue
        if rid in seen:
            dupes.add(rid)
        seen.add(rid)
    if dupes:
        errors.append(f"duplicate record ids: {', '.join(sorted(dupes))}")
    if errors:
        return stale, incomplete, errors

    for record in records:
        cls = status_class(record.get("status"), mode)
        if cls is None:
            continue
        rid = record["id"]
        title = record.get("title") if isinstance(record.get("title"), str) else ""
        stamp = parse_timestamp(record.get("updated_at"))
        stamp_field = "updated_at"
        if stamp is None:
            stamp = parse_timestamp(record.get("created_at"))
            stamp_field = "created_at"
        if stamp is None:
            label = "in-review" if cls == "in_review" else "blocked"
            incomplete.append(
                f"{rid}: {label} but no parseable timestamp "
                f"(updated_at/created_at) — age cannot be determined"
            )
            continue
        if cls == "in_review" and has_link(record):
            continue
        age_days = (now - stamp).total_seconds() / 86400.0
        if age_days > threshold_days:
            entry = {
                "id": rid,
                "title": title,
                "age_days": round(age_days, 1),
                "stamp_field": stamp_field,
                "stamp": record.get(stamp_field),
                "status_class": cls,
            }
            if cls == "blocked":
                named, snippet = find_blocker(record)
                entry["blocker_named"] = named
                entry["blocker_snippet"] = snippet
            stale.append(entry)
    stale.sort(key=lambda s: (-s["age_days"], s["id"]))
    return stale, incomplete, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tracker_review_sweep.py",
        description="Audit a Tracker snapshot for stale in-review records.",
    )
    parser.add_argument("snapshot", help="Snapshot JSON file (operator-produced)")
    parser.add_argument("--days", type=float, default=14.0,
                        help="Staleness threshold in days (default 14)")
    parser.add_argument("--now", default=None,
                        help="ISO 8601 'now' override (deterministic runs/tests)")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--details", action="append", default=None, metavar="PATH",
                        help="Operator-produced quantum_tracker_get output "
                             "(file or directory of *.json); repeatable. "
                             "Enriches snapshot records with link fields "
                             "from the detail record with the same id (v3)")
    parser.add_argument("--status", default="in_review",
                        choices=("in_review", "blocked", "all"),
                        help="Which status class to sweep: in_review "
                             "(default, v1 behaviour), blocked, or all")
    args = parser.parse_args(argv)

    if args.days < 0:
        parser.error("--days must be >= 0")
    if args.now is not None:
        now = parse_timestamp(args.now)
        if now is None:
            parser.error(f"--now is not a parseable ISO 8601 timestamp: {args.now}")
    else:
        now = datetime.now(timezone.utc)

    errors: list[str] = []
    records: list[dict] = []
    try:
        records = load_snapshot(Path(args.snapshot))
    except SnapshotError as exc:
        errors.append(str(exc))

    stale: list[dict] = []
    incomplete: list[str] = []
    in_review = 0
    blocked = 0
    enrichment = None
    if getattr(args, "details", None):
        by_id, enrichment, detail_errors = load_details(args.details)
        errors.extend(detail_errors)
        if not detail_errors and records:
            records = enrich_records(records, by_id, enrichment)
    if not errors:
        if not records:
            errors.append(f"{args.snapshot}: empty snapshot (zero records)")
        else:
            in_review = sum(1 for r in records if is_review_status(r.get("status")))
            blocked = sum(1 for r in records if is_blocked_status(r.get("status")))
            stale, incomplete, audit_errors = audit(
                records, now, args.days, args.status)
            errors.extend(audit_errors)

    if errors or incomplete:
        verdict, exit_code = "INCOMPLETE", 2
    elif stale:
        verdict, exit_code = "STALE", 1
    else:
        verdict, exit_code = "CLEAN", 0

    counts = {
        "records": len(records),
        "in_review": in_review,
        "stale": len(stale),
        "incomplete": len(incomplete),
    }
    if args.status != "in_review":
        counts["blocked"] = blocked
    if args.json:
        payload = {
            "verdict": verdict,
            "counts": counts,
            "threshold_days": args.days,
            "status_filter": args.status,
            "now": now.isoformat(),
            "stale": stale,
            "incomplete": incomplete,
            "errors": errors,
        }
        if enrichment is not None:
            payload["enrichment"] = enrichment
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(verdict)
        if args.status == "in_review":
            print(
                "records {records}, in_review {in_review}, stale {stale}, "
                "incomplete {incomplete} (threshold {threshold} days)".format(
                    threshold=args.days, **counts)
            )
        else:
            print(
                "records {records}, in_review {in_review}, "
                "blocked {blocked}, stale {stale}, "
                "incomplete {incomplete} (threshold {threshold} days)".format(
                    threshold=args.days, **counts)
            )
        if enrichment is not None:
            print(
                "enrichment: details {details_records}, matched {matched}, "
                "enriched {enriched}, unmatched {unmatched}".format(**enrichment)
            )
        for entry in stale:
            line = (f"STALE: {entry['id']} — {entry['age_days']} days — "
                    f"{entry['title']}")
            if entry.get("status_class") == "blocked":
                if entry.get("blocker_named"):
                    line += f" — blocker named: {entry.get('blocker_snippet')}"
                else:
                    line += " — NO BLOCKER NAMED"
            print(line)
        for finding in incomplete:
            print(f"INCOMPLETE: {finding}")
        for err in errors:
            print(f"ERROR: {err}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
