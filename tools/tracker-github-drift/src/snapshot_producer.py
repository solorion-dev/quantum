#!/usr/bin/env python3
"""snapshot_producer — assemble the snapshots tracker-github-drift audits.

Companion producer for ``tracker_github_drift.py`` (the drift
auditor).  The auditor is stdlib-only / no-network BY DESIGN and
consumes two operator-produced JSON snapshots.  This producer is the
operator step, automated — the same relationship vram_snapshot has
to the Nebula VRAM guard: the helper runs the external command and
emits the snapshot the guard consumes.

Two modes:

* LIVE (default): call the Tritium bridge CLI as a subprocess
  (``mcp.py call <tool> '<json>'``) — ``quantum_tracker_list`` for
  the Tracker snapshot, then ``quantum_github_list_issues`` +
  ``quantum_github_list_pull_requests`` (state "all") for every
  repo referenced by a tracker record, plus any ``--repo`` extras.
  Without an explicit ``--status`` filter the Tracker snapshot is
  assembled by SLICED ASSEMBLY (see ``fetch_tracker_sliced``): the
  bridge caps ``quantum_tracker_list`` at ``BRIDGE_CAP`` records
  per call and ignores offset/page/cursor, so one unfiltered call
  would silently truncate a larger Tracker.  The producer instead
  queries one slice per known status, falls back to per-kind
  slices for a status slice that returns exactly the cap, unions
  the slices and dedupes by tracker id.  An explicit ``--status``
  keeps the original single-call behaviour exactly.
* OFFLINE (``--tracker-raw FILE --github-raw-dir DIR``): read saved
  bridge output files and assemble identical snapshots.  The tracker
  file is one saved ``quantum_tracker_list`` bridge envelope (or a
  bare payload / bare list).  The github dir holds one file per
  repo named ``<owner>__<repo>__issues.json`` and
  ``<owner>__<repo>__prs.json``, each a saved bridge envelope (or
  bare payload / bare list).  This mode is what makes the producer
  unit-testable and any live run replayable.

Outputs: ``tracker.json`` / ``github.json`` in exactly the shapes
the drift auditor accepts, written atomically (temp file + rename,
only after every fetch succeeded).  ``--check`` then runs the drift
auditor in-process on the produced snapshots and mirrors its exit
code (0 IN_SYNC / 1 DRIFT).

Exit contract:

* 0 — snapshots written (and, with ``--check``, IN_SYNC).
* 1 — only with ``--check``: the auditor found DRIFT.
* 2 — INCOMPLETE: any bridge failure, unparseable bridge output,
  empty tracker result, a referenced repo whose GitHub listing
  failed (including the known ``no_installation_for_owner`` for
  owners the Quantum AI App is not installed on), a sliced assembly
  that cannot prove completeness (a leaf slice returning exactly
  the bridge cap, a failed slice, or two slices disagreeing on the
  content of the same tracker id), or a usage error.
  On INCOMPLETE nothing is written — no partial snapshots.

Repo discovery reuses the drift auditor's own link parsing
(``extract_links`` / ``parse_link_text`` imported from the sibling
``tracker_github_drift.py``).  Real Tracker ``external_ref``
values carry a ``gh:`` / ``github:`` prefix (e.g.
``gh:dsect-net/quantum#59``).  The drift parser now strips that
prefix itself and carries the repo through matching; the producer
still strips it before its discovery parse as well — redundant
but harmless, and it keeps discovery behaviour identical for
snapshots produced before the parser fix.  Snapshots themselves
are passed through unchanged.
Bare ``#N`` refs and short ``repo#N`` refs name no callable
owner/repo and never trigger discovery on their own.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tracker_github_drift as drift  # noqa: E402

DEFAULT_BRIDGE = (
    "~/workspace/custom-connectors/custom.legacy-tritium-mcp/bin/mcp.py")
AGENT = "cooper"
DEFAULT_LIMIT = 1000

# The bridge's quantum_tracker_list hard cap per call (observed live
# 2026-12-06: it returns at most 200 records and ignores the limit /
# offset / page / cursor arguments beyond that).  Sliced assembly
# requests exactly this many per slice and treats a slice returning
# exactly the cap as possibly truncated.  Override with --cap if the
# bridge cap ever changes.
BRIDGE_CAP = 200

# Status vocabulary for sliced assembly: ONLY the Tracker's
# canonical statuses (tracker.py STATUSES).  The drift auditor
# also encodes legacy spellings (open, todo, review, pending,
# closed, completed, canceled in DONE_STATUSES / OPEN_STATUSES),
# but those exist only in offline snapshots: the live bridge
# REJECTS them — verified 2026-12-08, the first live sliced run
# failed at slice status=canceled with "bad_status — status must
# be one of: backlog, planned, in_progress, blocked, in_review,
# done, cancelled".  Tracker records are stored under canonical
# statuses, so the canonical seven cover the whole live Tracker;
# querying an alias would make every live sliced run INCOMPLETE.
SLICED_STATUSES = ("backlog", "planned", "in_progress", "blocked",
                   "in_review", "done", "cancelled")

# Kind vocabulary for the per-kind fallback slices: the Tracker's
# canonical kinds (tracker.py KINDS).
SLICED_KINDS = ("goal", "issue", "task", "decision", "milestone",
                "bug", "note")


class ProducerError(Exception):
    """Any condition that makes the run INCOMPLETE (exit 2)."""


# ---------------------------------------------------------------- envelope

def parse_bridge_envelope(raw) -> dict:
    """Parse one bridge CLI output into its payload dict.

    Accepts the raw stdout text (or an already-decoded object) of an
    ``mcp.py call`` result: a JSON envelope with
    ``structuredContent`` (preferred) or ``content[0].text`` holding
    a JSON string.  A bare payload dict / bare list (offline saves
    made after unwrapping) is also accepted.  Raises ProducerError
    on anything unparseable.
    """
    data = raw
    if isinstance(raw, (str, bytes)):
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProducerError(
                f"unparseable bridge output ({exc})") from exc
    if isinstance(data, list):
        return {"items": data}
    if not isinstance(data, dict):
        raise ProducerError(f"unparseable bridge output: {data!r:.120}")
    if isinstance(data.get("structuredContent"), dict):
        return data["structuredContent"]
    content = data.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                try:
                    payload = json.loads(part["text"])
                except json.JSONDecodeError as exc:
                    raise ProducerError(
                        f"unparseable bridge content text ({exc})") from exc
                if isinstance(payload, dict):
                    return payload
                if isinstance(payload, list):
                    return {"items": payload}
                raise ProducerError(
                    f"unparseable bridge content payload: {payload!r:.120}")
    if "structuredContent" in data or "content" in data:
        raise ProducerError(
            "bridge envelope carries no usable structuredContent "
            "or content text")
    return data  # bare payload dict


def check_payload(payload: dict, tool: str, context: str = "") -> dict:
    """Raise ProducerError if a payload reports failure."""
    if payload.get("ok") is False:
        err = payload.get("error") or "unknown_error"
        detail = payload.get("detail") or ""
        where = f" for {context}" if context else ""
        raise ProducerError(
            f"{tool} failed{where}: {err}"
            + (f" — {detail}" if detail else ""))
    return payload


def payload_list(payload: dict, keys, tool: str) -> list:
    for key in keys:
        if isinstance(payload.get(key), list):
            return payload[key]
    if isinstance(payload.get("items"), list):
        return payload["items"]
    raise ProducerError(
        f"{tool}: payload has no list under any of "
        f"{', '.join(keys)} (keys: {', '.join(sorted(payload))})")


# ---------------------------------------------------------------- bridge

def make_bridge_runner(bridge_cmd: str):
    """Return run_bridge(tool, args) -> payload dict via subprocess.

    bridge_cmd is a command prefix; the producer appends
    ``call <tool> '<json-args>'``.  A leading ``~`` is expanded and a
    bare ``.py`` path is run with python3.
    """
    import shlex
    parts = shlex.split(os.path.expanduser(bridge_cmd))
    if parts and parts[0].endswith(".py"):
        parts = [sys.executable] + parts

    def run_bridge(tool: str, args: dict) -> dict:
        cmd = parts + ["call", tool, json.dumps(args)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=180)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProducerError(
                f"bridge invocation failed for {tool}: {exc}") from exc
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            raise ProducerError(
                f"bridge invocation failed for {tool} "
                f"(exit {proc.returncode})" + (f": {tail}" if tail else ""))
        return parse_bridge_envelope(proc.stdout)

    return run_bridge


# ---------------------------------------------------------------- fetch

def fetch_tracker(run_bridge, status=None, limit=DEFAULT_LIMIT) -> list:
    args = {"agent": AGENT, "limit": limit}
    if status:
        args["status"] = status
    payload = check_payload(run_bridge("quantum_tracker_list", args),
                            "quantum_tracker_list")
    items = payload_list(payload, ("items", "records", "results"),
                         "quantum_tracker_list")
    if len(items) >= limit:
        # Possibly truncated: one escalation attempt with a bigger cap.
        bigger = dict(args, limit=limit * 10)
        payload = check_payload(run_bridge("quantum_tracker_list", bigger),
                                "quantum_tracker_list")
        items = payload_list(payload, ("items", "records", "results"),
                             "quantum_tracker_list")
        if len(items) >= limit * 10:
            raise ProducerError(
                f"quantum_tracker_list still returns {len(items)} records "
                f"at limit {limit * 10}; snapshot may be truncated")
    if not items:
        raise ProducerError("quantum_tracker_list returned zero records "
                            "(empty tracker result)")
    return items


# ------------------------------------------------------- sliced assembly

def _slice_label(status, kind=None) -> str:
    if kind is None:
        return f"status={status}"
    return f"status={status} kind={kind}"


def _fetch_slice(run_bridge, status, kind, cap, label) -> list:
    """One quantum_tracker_list slice; any failure names the slice."""
    args = {"agent": AGENT, "limit": cap, "status": status}
    if kind is not None:
        args["kind"] = kind
    try:
        payload = check_payload(run_bridge("quantum_tracker_list", args),
                                "quantum_tracker_list")
        return payload_list(payload, ("items", "records", "results"),
                            "quantum_tracker_list")
    except ProducerError as exc:
        raise ProducerError(
            f"sliced assembly failed at slice {label}: {exc}") from exc


def fetch_tracker_sliced(run_bridge, cap=BRIDGE_CAP,
                         statuses=SLICED_STATUSES, kinds=SLICED_KINDS):
    """Assemble the full Tracker by sliced assembly.

    Returns (records, assembly) where assembly is a report dict:
    {mode, cap, slices: [{label, status, kind, count, hit_cap}],
    total_records, duplicates_deduped, any_slice_hit_cap}.

    One slice per status; a status slice returning >= cap records
    is discarded and re-queried as one slice per kind; a kind
    (leaf) slice returning >= cap, any slice failure, a record
    without a usable id, or the same id with conflicting content
    in two slices all raise ProducerError (INCOMPLETE) — the
    assembly never returns a snapshot it cannot prove complete.
    Identical duplicates across slices are deduped (first wins).
    """
    if cap < 1:
        raise ProducerError(f"sliced assembly cap must be >= 1 ({cap})")
    slices: list[dict] = []
    by_id: dict[str, dict] = {}
    origin: dict[str, str] = {}
    order: list[str] = []
    duplicates = 0

    def add(items, label):
        nonlocal duplicates
        for record in items:
            rid = record.get("id") if isinstance(record, dict) else None
            if not isinstance(rid, str) or not rid.strip():
                raise ProducerError(
                    f"sliced assembly cannot dedupe a record without "
                    f"an id in slice {label}: {record!r:.120}")
            if rid not in by_id:
                by_id[rid] = record
                origin[rid] = label
                order.append(rid)
                continue
            if json.dumps(by_id[rid], sort_keys=True) != json.dumps(
                    record, sort_keys=True):
                raise ProducerError(
                    f"sliced assembly found conflicting content for "
                    f"{rid}: slice {origin[rid]} disagrees with "
                    f"slice {label}")
            duplicates += 1

    for status in statuses:
        label = _slice_label(status)
        items = _fetch_slice(run_bridge, status, None, cap, label)
        hit_cap = len(items) >= cap
        slices.append({"label": label, "status": status, "kind": None,
                       "count": len(items), "hit_cap": hit_cap})
        if not hit_cap:
            add(items, label)
            continue
        # Status slice may be truncated: re-slice it by kind.  The
        # capped parent slice itself is NOT trusted into the union.
        for kind in kinds:
            klabel = _slice_label(status, kind)
            kitems = _fetch_slice(run_bridge, status, kind, cap, klabel)
            khit = len(kitems) >= cap
            slices.append({"label": klabel, "status": status,
                           "kind": kind, "count": len(kitems),
                           "hit_cap": khit})
            if khit:
                raise ProducerError(
                    f"sliced assembly incomplete: leaf slice {klabel} "
                    f"returned {len(kitems)} records at cap {cap}; "
                    f"the slice may be truncated and cannot be "
                    f"sliced further")
            add(kitems, klabel)

    records = [by_id[rid] for rid in order]
    if not records:
        raise ProducerError(
            "sliced assembly returned zero records (empty tracker "
            "result)")
    assembly = {
        "mode": "sliced",
        "cap": cap,
        "slices": slices,
        "total_records": len(records),
        "duplicates_deduped": duplicates,
        "any_slice_hit_cap": any(s["hit_cap"] for s in slices),
    }
    return records, assembly


_PREFIXES = ("gh:", "github:")


def _strip_ref_prefix(text):
    if isinstance(text, str):
        low = text.strip().lower()
        for prefix in _PREFIXES:
            if low.startswith(prefix):
                return text.strip()[len(prefix):]
    return text


def record_links_for_discovery(record: dict) -> list:
    """Drift-parsed links of a record, gh:/github: prefix stripped."""
    probe = dict(record)
    if probe.get("external_ref") is not None:
        probe["external_ref"] = _strip_ref_prefix(probe["external_ref"])
    raw = probe.get("links")
    if isinstance(raw, list):
        probe["links"] = [
            _strip_ref_prefix(e) if isinstance(e, str) else e for e in raw]
    elif isinstance(raw, str):
        probe["links"] = _strip_ref_prefix(raw)
    return drift.extract_links(probe)


def discover_repos(tracker_records, extra_repos=()) -> tuple[list, int]:
    """Return (sorted distinct owner/repo list, total refs found)."""
    repos: set[str] = set()
    refs = 0
    for record in tracker_records:
        for repo, _number, _kind in record_links_for_discovery(record):
            refs += 1
            if repo and "/" in repo:
                repos.add(repo)
    for repo in extra_repos:
        if "/" not in repo:
            raise ProducerError(
                f"--repo value {repo!r} is not in owner/name form")
        repos.add(repo)
    return sorted(repos), refs


def normalize_github_entry(entry: dict, repo: str, kind: str) -> dict:
    num = entry.get("number")
    if isinstance(num, str) and num.strip().isdigit():
        num = int(num.strip())
    if not isinstance(num, int) or isinstance(num, bool):
        raise ProducerError(
            f"github entry without a number in {repo}: {entry!r:.120}")
    merged = entry.get("merged")
    if not isinstance(merged, bool):
        merged = bool(entry.get("merged_at"))
    return {
        "number": num,
        "kind": kind,
        "state": entry.get("state") if isinstance(entry.get("state"), str)
                 else None,
        "merged": merged,
        "title": entry.get("title") or "",
        "body": entry.get("body") or "",
        "repo": repo,
    }


def fetch_github(run_bridge, repos) -> list:
    entries: list[dict] = []
    for repo in repos:
        issues_payload = check_payload(
            run_bridge("quantum_github_list_issues",
                       {"agent": AGENT, "repo": repo, "state": "all",
                        "limit": DEFAULT_LIMIT}),
            "quantum_github_list_issues", context=repo)
        for entry in payload_list(issues_payload, ("issues",),
                                  "quantum_github_list_issues"):
            entries.append(normalize_github_entry(entry, repo, "issue"))
        prs_payload = check_payload(
            run_bridge("quantum_github_list_pull_requests",
                       {"agent": AGENT, "repo": repo, "state": "all",
                        "limit": DEFAULT_LIMIT}),
            "quantum_github_list_pull_requests", context=repo)
        for entry in payload_list(prs_payload, ("pull_requests", "pulls"),
                                  "quantum_github_list_pull_requests"):
            entries.append(normalize_github_entry(entry, repo, "pr"))
    return entries


# ---------------------------------------------------------------- offline

def _load_raw_file(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProducerError(f"{path}: unreadable ({exc})") from exc
    return parse_bridge_envelope(text)


def assemble_offline(tracker_raw: Path, github_raw_dir: Path,
                     extra_repos=()) -> tuple[list, list, list, int]:
    payload = check_payload(_load_raw_file(tracker_raw),
                            "quantum_tracker_list (offline)")
    tracker_records = payload_list(payload, ("items", "records", "results"),
                                   "quantum_tracker_list (offline)")
    if not tracker_records:
        raise ProducerError("offline tracker raw file holds zero records "
                            "(empty tracker result)")
    repos, refs = discover_repos(tracker_records, extra_repos)
    entries: list[dict] = []
    for repo in repos:
        owner, name = repo.split("/", 1)
        for suffix, tool, keys, kind in (
                ("issues", "quantum_github_list_issues", ("issues",),
                 "issue"),
                ("prs", "quantum_github_list_pull_requests",
                 ("pull_requests", "pulls"), "pr")):
            path = github_raw_dir / f"{owner}__{name}__{suffix}.json"
            if not path.exists():
                raise ProducerError(
                    f"offline github raw file missing for repo {repo}: "
                    f"{path}")
            payload = check_payload(_load_raw_file(path),
                                    f"{tool} (offline)", context=repo)
            for entry in payload_list(payload, keys, f"{tool} (offline)"):
                entries.append(normalize_github_entry(entry, repo, kind))
    return tracker_records, entries, repos, refs


# ---------------------------------------------------------------- output

def write_atomic(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _produce_full(run_bridge=None, *, status=None, limit=DEFAULT_LIMIT,
                  cap=BRIDGE_CAP, extra_repos=(), tracker_raw=None,
                  github_raw_dir=None):
    """Assemble (tracker, github, repos, refs, assembly|None).

    Live mode with an explicit status uses the original single-call
    fetch_tracker exactly; live mode without one uses sliced
    assembly and returns its assembly report.  Offline mode never
    slices (assembly is None).
    """
    if tracker_raw is not None:
        tracker_records, github_entries, repos, refs = assemble_offline(
            Path(tracker_raw), Path(github_raw_dir), extra_repos)
        return tracker_records, github_entries, repos, refs, None
    if run_bridge is None:
        raise ProducerError("live mode requires a bridge runner")
    assembly = None
    if status:
        tracker_records = fetch_tracker(run_bridge, status=status,
                                        limit=limit)
    else:
        tracker_records, assembly = fetch_tracker_sliced(
            run_bridge, cap=cap)
    repos, refs = discover_repos(tracker_records, extra_repos)
    github_entries = fetch_github(run_bridge, repos)
    return tracker_records, github_entries, repos, refs, assembly


def produce(run_bridge=None, *, status=None, limit=DEFAULT_LIMIT,
            cap=BRIDGE_CAP, extra_repos=(), tracker_raw=None,
            github_raw_dir=None):
    """Assemble (tracker_records, github_entries, repos, refs)."""
    tracker_records, github_entries, repos, refs, _assembly = \
        _produce_full(run_bridge, status=status, limit=limit, cap=cap,
                      extra_repos=extra_repos, tracker_raw=tracker_raw,
                      github_raw_dir=github_raw_dir)
    return tracker_records, github_entries, repos, refs


def main(argv=None, run_bridge=None) -> int:
    parser = argparse.ArgumentParser(
        prog="snapshot_producer.py",
        description="Assemble the tracker + github snapshots the "
                    "tracker-github-drift auditor consumes, via the "
                    "Tritium bridge (live) or saved bridge output "
                    "(offline).")
    parser.add_argument("--bridge-cmd",
                        default=os.environ.get("TRACKER_GITHUB_BRIDGE",
                                               DEFAULT_BRIDGE),
                        help="bridge CLI command prefix (live mode)")
    parser.add_argument("--status", default=None,
                        help="tracker status filter passthrough")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help="tracker list limit (default 1000; "
                             "explicit --status mode only)")
    parser.add_argument("--cap", type=int, default=BRIDGE_CAP,
                        help="bridge per-call record cap used by "
                             "sliced assembly (default 200)")
    parser.add_argument("--repo", action="append", default=[],
                        metavar="OWNER/NAME",
                        help="extra repo to include even if no tracker "
                             "record references it (repeatable)")
    parser.add_argument("--tracker-out", default="tracker.json")
    parser.add_argument("--github-out", default="github.json")
    parser.add_argument("--tracker-raw", default=None,
                        help="OFFLINE: saved quantum_tracker_list output")
    parser.add_argument("--github-raw-dir", default=None,
                        help="OFFLINE: dir of saved github list outputs")
    parser.add_argument("--check", action="store_true",
                        help="run the drift auditor on the produced "
                             "snapshots and mirror its exit code")
    args = parser.parse_args(argv)

    offline = args.tracker_raw is not None or args.github_raw_dir is not None
    if offline and (args.tracker_raw is None or args.github_raw_dir is None):
        parser.error("--tracker-raw and --github-raw-dir must be given "
                     "together")
    if args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.cap < 1:
        parser.error("--cap must be >= 1")

    if run_bridge is None and not offline:
        run_bridge = make_bridge_runner(args.bridge_cmd)

    try:
        tracker_records, github_entries, repos, refs, assembly = \
            _produce_full(
                run_bridge, status=args.status, limit=args.limit,
                cap=args.cap, extra_repos=args.repo,
                tracker_raw=args.tracker_raw,
                github_raw_dir=args.github_raw_dir)
    except ProducerError as exc:
        print(f"INCOMPLETE: {exc}")
        print("no snapshots written")
        return 2

    write_atomic(Path(args.tracker_out), tracker_records)
    write_atomic(Path(args.github_out), github_entries)
    print(f"tracker records: {len(tracker_records)}")
    if assembly is not None:
        print(f"assembly: sliced (cap {assembly['cap']}, "
              f"{len(assembly['slices'])} slices)")
        for sl in assembly["slices"]:
            print(f"assembly slice: {sl['label']} count={sl['count']}"
                  + (" (hit cap)" if sl["hit_cap"] else ""))
        print(f"assembly total: {assembly['total_records']} records "
              f"after dedupe "
              f"({assembly['duplicates_deduped']} duplicates deduped, "
              f"any slice hit cap: "
              f"{'yes' if assembly['any_slice_hit_cap'] else 'no'})")
    print(f"github entries: {len(github_entries)}")
    print(f"repos covered: {len(repos)}"
          + (f" ({', '.join(repos)})" if repos else ""))
    print(f"refs found: {refs}")
    print(f"wrote {args.tracker_out} and {args.github_out}")

    if args.check:
        rc = drift.main(["--tracker", args.tracker_out,
                         "--github", args.github_out])
        return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
