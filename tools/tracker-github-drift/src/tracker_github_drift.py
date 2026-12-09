#!/usr/bin/env python3
"""tracker-github-drift — audit Tracker <-> GitHub mirror drift.

Read-only, stdlib-only auditor for two OPERATOR-PRODUCED snapshot
files.  This tool makes NO network calls, ever; both snapshots are
files an operator hands it.

Origin: the Tracker (on Tritium) is the source of truth and GitHub
issues/PRs are a one-way mirror of it.  The sync has a known close
gap — the bridge has no issue-close tool — so items finished in the
Tracker stay open on GitHub silently, and other drift (missing
mirrors, orphan mirrors, two Tracker records pointing at the same
GitHub item) accumulates invisibly.  This tool names the drift.

Inputs
------

Tracker snapshot: a JSON list of records, or a JSON object with an
``items``, ``records`` or ``results`` list.  Each record:

* ``id`` — e.g. ``TRK-0123`` (required).
* ``status`` — string (optional for the state check; unknown
  statuses are skipped, never guessed at).
* ``title`` — optional.
* ``links`` — optional list; entries may be strings such as
  ``https://github.com/solorion-dev/quantum/issues/123``,
  ``solorion-dev/quantum#123`` or ``quantum#123``, or objects with
  ``kind`` / ``url`` / ``external_ref`` fields.
* ``external_ref`` — optional string, same shapes as a link string.
* ``github_issue`` / ``github_pr`` — optional int or string URL/ref.

GitHub snapshot: a JSON list, or a JSON object with an ``items``,
``issues``, ``pulls`` or ``results`` list.  Each entry:

* ``number`` — int (required).
* ``kind`` / ``type`` — optional: ``issue`` | ``pr`` |
  ``pull_request`` (default ``issue``).
* ``state`` — ``open`` | ``closed``.
* ``merged`` — optional bool (PRs).
* ``title`` / ``body`` — optional; the body (or title) may contain
  a ``<!-- tracker:TRK-#### -->`` marker.
* ``repo`` / ``full_name`` — optional repository identity.

Link parsing
------------

A tracker link yields ``(repo, number, kind_hint)``:

* a full ``owner/repo`` ref matches only GitHub entries whose repo
  field (``repo`` / ``full_name``), when present, agrees; a short
  repo name (``quantum#123``) agrees with a full name by its last
  segment.  When the GitHub entry carries no repo field, a
  number+kind match is accepted.  A leading ``gh:`` / ``github:``
  prefix (``gh:owner/repo#123``, ``github:owner/repo#123``) is a
  full-repo ref like any other: the prefix is stripped and the
  repo is carried through matching — it is NOT a bare ref.
* a bare ``#123`` ref (no repo) matches by number+kind regardless
  of repo.
* kind: ``github_issue`` -> issue, ``github_pr`` -> pr, a URL path
  ``/issues/N`` -> issue, ``/pull/N`` -> pr; plain ``#N`` refs are
  kind-agnostic and match either kind.

Checks (each finding carries class, tracker id, github number,
detail):

1. MISSING — a tracker record links a GitHub item that is absent
   from the GitHub snapshot provided.
2. STATE_DRIFT — tracker status in the done-set {done, closed,
   completed, cancelled, canceled} but the linked GitHub item is
   open; OR tracker status in the open-set {open, todo,
   in_progress, in_review, review, blocked, pending} but the
   linked GitHub item is closed; for a PR, ``merged=true`` with an
   open-set tracker status is also STATE_DRIFT.  Unknown tracker
   statuses skip the state check.
3. ORPHAN — a GitHub entry whose body/title contains a
   ``<!-- tracker:TRK-#### -->`` marker (or ``tracker:TRK-####``
   text) naming a tracker id absent from the tracker snapshot.
4. DUPLICATE_LINK — two different tracker records link the same
   GitHub (repo, number, kind-resolved) item; reported once per
   duplicated item, naming both ids.

Verdicts / exit codes:

* 0 IN_SYNC — both snapshots read, no findings.
* 1 DRIFT — at least one finding.
* 2 INCOMPLETE — a snapshot is missing/unreadable/unparseable,
  either snapshot is empty (zero records), duplicate tracker ids,
  duplicate (repo, number, kind) pairs in the GitHub snapshot (the
  same number+kind in different repos are different items), a
  tracker record without an id, or a GitHub entry without a
  number.
  INCOMPLETE dominates: it never reads as IN_SYNC.  Argparse usage
  errors also exit 2 but print NO verdict line.

Honesty rule: snapshot completeness is the operator's claim.
MISSING means "absent from the snapshot provided", not "proven
absent from GitHub".

The input files are never modified.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TRACKER_LIST_KEYS = ("items", "records", "results")
GITHUB_LIST_KEYS = ("items", "issues", "pulls", "results")

DONE_STATUSES = {"done", "closed", "completed", "cancelled", "canceled"}
OPEN_STATUSES = {"open", "todo", "in_progress", "in_review", "review",
                 "blocked", "pending"}

_URL_RE = re.compile(
    r"(?:https?://)?github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/"
    r"(issues|pull)/(\d+)", re.IGNORECASE)
_GENERIC_URL_RE = re.compile(
    r"/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(issues|pull)/(\d+)")
_REF_RE = re.compile(
    r"^([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)#(\d+)$")
_BARE_RE = re.compile(r"^#?(\d+)$")
_HASH_RE = re.compile(r"#(\d+)")
_MARKER_RE = re.compile(r"tracker\s*:\s*(TRK-\d+)", re.IGNORECASE)


class SnapshotError(Exception):
    """Raised when a snapshot cannot be read or parsed."""


def normalize_status(status) -> str | None:
    if not isinstance(status, str):
        return None
    return status.strip().lower().replace("-", "_").replace(" ", "_")


def normalize_kind(value) -> str | None:
    """Normalize a kind/type string to 'issue' / 'pr' / None."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if v in ("issue", "issues"):
        return "issue"
    if v in ("pr", "prs", "pull", "pulls", "pull_request",
             "pull-request", "pullrequest"):
        return "pr"
    return None


def parse_link_text(text, kind_hint=None):
    """Parse one link string -> (repo, number, kind) or None.

    repo is None for bare refs; kind is None when kind-agnostic.
    """
    if not isinstance(text, str):
        return None
    s = text.strip()
    if not s:
        return None
    # A leading ``gh:`` / ``github:`` scheme prefix (the form real
    # Tracker external_ref values carry, e.g. ``gh:owner/repo#59``)
    # names the same link as the unprefixed ref: strip it so the
    # repo survives parsing instead of the string falling through
    # to the bare ``#N`` hash search and losing its repo.
    low = s.lower()
    for prefix in ("gh:", "github:"):
        if low.startswith(prefix):
            s = s[len(prefix):].strip()
            break
    if not s:
        return None
    m = _URL_RE.search(s)
    if m:
        kind = "issue" if m.group(2).lower() == "issues" else "pr"
        return (m.group(1), int(m.group(3)), kind)
    m = _GENERIC_URL_RE.search(s)
    if m and "://" in s:
        kind = "issue" if m.group(3).lower() == "issues" else "pr"
        return (f"{m.group(1)}/{m.group(2)}", int(m.group(4)), kind)
    m = _REF_RE.match(s)
    if m:
        return (m.group(1), int(m.group(2)), kind_hint)
    m = _BARE_RE.match(s)
    if m:
        return (None, int(m.group(1)), kind_hint)
    m = _HASH_RE.search(s)
    if m:
        return (None, int(m.group(1)), kind_hint)
    return None


def _link_from_value(value, kind_hint=None):
    """Extract a (repo, number, kind) link from a scalar value."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return (None, value, kind_hint)
    if isinstance(value, str):
        return parse_link_text(value, kind_hint)
    return None


def extract_links(record: dict) -> list[tuple]:
    """All parsed GitHub links of a tracker record.

    Returns a de-duplicated list of (repo, number, kind) tuples in
    first-seen order.
    """
    links: list[tuple] = []
    seen: set = set()

    def add(link):
        if link is not None and link not in seen:
            seen.add(link)
            links.append(link)

    raw_links = record.get("links")
    entries: list = []
    if isinstance(raw_links, list):
        entries = list(raw_links)
    elif isinstance(raw_links, (str, dict)):
        entries = [raw_links]
    for entry in entries:
        if isinstance(entry, dict):
            hint = normalize_kind(entry.get("kind") or entry.get("type"))
            repo_field = entry.get("repo") or entry.get("full_name")
            parsed = None
            for key in ("url", "external_ref", "ref", "href", "link"):
                if entry.get(key) is not None:
                    parsed = _link_from_value(entry.get(key), hint)
                    if parsed is not None:
                        break
            if parsed is None and entry.get("number") is not None:
                num = entry.get("number")
                if isinstance(num, str) and num.strip().isdigit():
                    num = int(num.strip())
                if isinstance(num, int) and not isinstance(num, bool):
                    repo = repo_field if isinstance(repo_field, str) else None
                    parsed = (repo, num, hint)
            elif parsed is not None and parsed[0] is None \
                    and isinstance(repo_field, str):
                parsed = (repo_field, parsed[1], parsed[2])
            add(parsed)
        else:
            add(_link_from_value(entry))
    if record.get("external_ref") is not None:
        add(_link_from_value(record.get("external_ref")))
    if record.get("github_issue") is not None:
        add(_link_from_value(record.get("github_issue"), "issue"))
    if record.get("github_pr") is not None:
        add(_link_from_value(record.get("github_pr"), "pr"))
    return links


def entry_repo(entry: dict) -> str | None:
    """Repository identity of a GitHub entry, if it carries one."""
    for key in ("repo", "full_name"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    repo = entry.get("repository")
    if isinstance(repo, dict):
        for key in ("full_name", "name"):
            value = repo.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    if isinstance(repo, str) and repo.strip():
        return repo.strip()
    return None


def entry_kind(entry: dict) -> str:
    return normalize_kind(entry.get("kind") or entry.get("type")) or "issue"


def entry_number(entry: dict):
    num = entry.get("number")
    if isinstance(num, bool):
        return None
    if isinstance(num, int):
        return num
    if isinstance(num, str) and num.strip().isdigit():
        return int(num.strip())
    return None


def repos_agree(link_repo: str, gh_repo: str) -> bool:
    a = link_repo.strip().lower()
    b = gh_repo.strip().lower()
    if a == b:
        return True
    # A short repo name ("quantum") agrees with a full name
    # ("solorion-dev/quantum") by its last segment, and vice versa.
    return a.split("/")[-1] == b.split("/")[-1] and (
        "/" not in a or "/" not in b or a == b)


def find_match(link, github_entries):
    """Return the GitHub entry a link resolves to, or None."""
    repo, number, kind = link
    for entry in github_entries:
        if entry_number(entry) != number:
            continue
        if kind is not None and entry_kind(entry) != kind:
            continue
        if repo is not None:
            gh_repo = entry_repo(entry)
            if gh_repo is not None and not repos_agree(repo, gh_repo):
                continue
        return entry
    return None


def load_snapshot(path: Path, list_keys) -> list[dict]:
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
        for key in list_keys:
            if isinstance(data.get(key), list):
                records = data[key]
                break
        if records is None:
            raise SnapshotError(
                f"{path}: unparseable snapshot shape "
                f"(no list under any of {', '.join(list_keys)})")
    else:
        raise SnapshotError(f"{path}: unparseable snapshot shape")
    for entry in records:
        if not isinstance(entry, dict):
            raise SnapshotError(f"{path}: unparseable entry: {entry!r:.120}")
    return records


def audit(tracker_records, github_entries):
    """Return (findings, errors, linked_count).

    findings: list of dicts {class, tracker_id, github_number, detail}.
    errors: snapshot-level problems that make the run INCOMPLETE.
    """
    findings: list[dict] = []
    errors: list[str] = []

    tracker_ids: set[str] = set()
    dup_tracker: set[str] = set()
    for record in tracker_records:
        rid = record.get("id")
        if not isinstance(rid, str) or not rid.strip():
            errors.append(f"tracker record without an id: {record!r:.120}")
            continue
        if rid in tracker_ids:
            dup_tracker.add(rid)
        tracker_ids.add(rid)
    if dup_tracker:
        errors.append(
            f"duplicate tracker ids: {', '.join(sorted(dup_tracker))}")

    gh_keys: set = set()
    dup_gh: set = set()
    for entry in github_entries:
        num = entry_number(entry)
        if num is None:
            errors.append(f"github entry without a number: {entry!r:.120}")
            continue
        # Repo-aware: the same number+kind in two different repos
        # are two different items, not a duplicate; only entries
        # for the same repo (or both carrying no repo) collide.
        gh_repo = entry_repo(entry)
        key = (gh_repo.lower() if gh_repo else None, num,
               entry_kind(entry))
        if key in gh_keys:
            dup_gh.add(key)
        gh_keys.add(key)
    if dup_gh:
        named = ", ".join(
            f"#{n} ({k})" + (f" in {r}" if r else "")
            for r, n, k in sorted(dup_gh, key=lambda c: (c[1], c[2],
                                                         str(c[0]))))
        errors.append(f"duplicate github entries: {named}")

    if not tracker_records:
        errors.append("tracker snapshot is empty (zero records)")
    if not github_entries:
        errors.append("github snapshot is empty (zero items)")
    if errors:
        return findings, errors, 0

    linked = 0
    # canonical duplicated-item key -> {tracker ids, number}
    link_owners: dict = {}

    for record in tracker_records:
        rid = record["id"]
        status = normalize_status(record.get("status"))
        for link in extract_links(record):
            linked += 1
            repo, number, kind = link
            match = find_match(link, github_entries)
            if match is not None:
                canon = (entry_repo(match) or repo, entry_number(match),
                         entry_kind(match))
            else:
                canon = (repo, number, kind or "any")
            link_owners.setdefault(canon, {"ids": [], "number": number})
            if rid not in link_owners[canon]["ids"]:
                link_owners[canon]["ids"].append(rid)

            if match is None:
                findings.append({
                    "class": "MISSING",
                    "tracker_id": rid,
                    "github_number": number,
                    "detail": (
                        f"{rid} links github #{number}"
                        + (f" ({kind})" if kind else "")
                        + (f" in {repo}" if repo else "")
                        + " but it is absent from the github snapshot "
                          "provided"),
                })
                continue

            gh_state = match.get("state")
            gh_state = gh_state.strip().lower() \
                if isinstance(gh_state, str) else None
            gh_kind = entry_kind(match)
            merged = match.get("merged") is True
            if status in DONE_STATUSES and gh_state == "open":
                findings.append({
                    "class": "STATE_DRIFT",
                    "tracker_id": rid,
                    "github_number": number,
                    "detail": (
                        f"{rid} is {status} in the tracker but github "
                        f"#{number} ({gh_kind}) is open"),
                })
            elif status in OPEN_STATUSES and gh_state == "closed":
                findings.append({
                    "class": "STATE_DRIFT",
                    "tracker_id": rid,
                    "github_number": number,
                    "detail": (
                        f"{rid} is {status} in the tracker but github "
                        f"#{number} ({gh_kind}) is closed"),
                })
            elif status in OPEN_STATUSES and gh_kind == "pr" and merged:
                findings.append({
                    "class": "STATE_DRIFT",
                    "tracker_id": rid,
                    "github_number": number,
                    "detail": (
                        f"{rid} is {status} in the tracker but github "
                        f"#{number} (pr) is merged"),
                })

    for entry in github_entries:
        num = entry_number(entry)
        texts = [entry.get("title"), entry.get("body")]
        seen_markers: set[str] = set()
        for text in texts:
            if not isinstance(text, str):
                continue
            for m in _MARKER_RE.finditer(text):
                marker_id = m.group(1).upper()
                if marker_id in seen_markers:
                    continue
                seen_markers.add(marker_id)
                if marker_id not in tracker_ids:
                    findings.append({
                        "class": "ORPHAN",
                        "tracker_id": marker_id,
                        "github_number": num,
                        "detail": (
                            f"github #{num} ({entry_kind(entry)}) names "
                            f"tracker:{marker_id} but that id is absent "
                            f"from the tracker snapshot"),
                    })

    for canon in sorted(link_owners, key=lambda c: (c[1], str(c[0]), c[2])):
        owners = link_owners[canon]["ids"]
        if len(owners) >= 2:
            repo, number, kind = canon
            findings.append({
                "class": "DUPLICATE_LINK",
                "tracker_id": owners[0],
                "github_number": number,
                "detail": (
                    f"github #{number} ({kind})"
                    + (f" in {repo}" if repo else "")
                    + f" is linked by {len(owners)} tracker records: "
                    + ", ".join(owners)),
            })

    return findings, errors, linked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tracker_github_drift.py",
        description="Audit Tracker <-> GitHub mirror drift from two "
                    "operator-produced snapshot files (read-only, "
                    "no network).",
    )
    parser.add_argument("--tracker", required=True,
                        help="Tracker snapshot JSON file")
    parser.add_argument("--github", required=True,
                        help="GitHub snapshot JSON file")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    args = parser.parse_args(argv)

    errors: list[str] = []
    tracker_records: list[dict] = []
    github_entries: list[dict] = []
    try:
        tracker_records = load_snapshot(Path(args.tracker),
                                        TRACKER_LIST_KEYS)
    except SnapshotError as exc:
        errors.append(str(exc))
    try:
        github_entries = load_snapshot(Path(args.github), GITHUB_LIST_KEYS)
    except SnapshotError as exc:
        errors.append(str(exc))

    findings: list[dict] = []
    linked = 0
    if not errors:
        findings, audit_errors, linked = audit(tracker_records,
                                               github_entries)
        errors.extend(audit_errors)

    if errors:
        verdict, exit_code = "INCOMPLETE", 2
        findings = []
        linked = 0
    elif findings:
        verdict, exit_code = "DRIFT", 1
    else:
        verdict, exit_code = "IN_SYNC", 0

    counts = {
        "tracker_records": len(tracker_records),
        "github_items": len(github_entries),
        "linked": linked,
        "findings": len(findings),
    }

    if args.json:
        payload = {
            "verdict": verdict,
            "findings": findings,
            "counts": counts,
            "errors": errors,
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"VERDICT: {verdict}")
        for finding in findings:
            print(f"{finding['class']}: tracker={finding['tracker_id']} "
                  f"github=#{finding['github_number']} — "
                  f"{finding['detail']}")
        for err in errors:
            print(f"INCOMPLETE: {err}")
        print("counts: tracker_records={tracker_records} "
              "github_items={github_items} linked={linked} "
              "findings={findings}".format(**counts))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
