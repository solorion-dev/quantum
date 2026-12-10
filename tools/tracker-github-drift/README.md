# tracker-github-drift

A read-only, stdlib-only Python CLI that audits **drift between the
Tracker and its GitHub mirror** from two operator-produced snapshot
JSON files. It makes no network calls, ever, and never writes
anything.

## Purpose and origin

The Tracker (self-hosted on Tritium) is the source of truth for all
work; GitHub issues and PRs are a **one-way mirror** of it. The sync
has a known close gap: the bridge has no issue-close tool, so items
marked done in the Tracker stay open on GitHub silently. Mirrors can
also be missing entirely, outlive the Tracker record they point at,
or end up linked from two Tracker records at once. None of that is
visible until someone looks — this tool is the looking.

It compares the two snapshots an operator exports (Tracker records
on one side, GitHub issues/PRs on the other) and reports every place
they disagree, with a single verdict line an operator or a cron job
can act on.

## Input shapes

Both inputs are JSON files. Each may be a bare list, or an object
carrying the list under a wrapper key:

- **Tracker snapshot** (`--tracker`): list, or object with `items`,
  `records`, or `results`. Each record:

  ```json
  {
    "id": "TRK-0123",
    "status": "in_progress",
    "title": "Wire the widget",
    "links": ["https://github.com/solorion-dev/quantum/issues/123"],
    "external_ref": "solorion-dev/quantum#123",
    "github_issue": 123,
    "github_pr": "https://github.com/solorion-dev/quantum/pull/45"
  }
  ```

  Only `id` is required. Link sources are `links` (strings, or
  objects with `kind` / `url` / `external_ref` fields),
  `external_ref`, `github_issue`, and `github_pr`. Link strings may
  be full GitHub URLs, `gh:owner/repo#N` / `github:owner/repo#N`,
  `owner/repo#N`, `repo#N`, or bare `#N`.

- **GitHub snapshot** (`--github`): list, or object with `items`,
  `issues`, `pulls`, or `results`. Each entry:

  ```json
  {
    "number": 123,
    "kind": "issue",
    "state": "open",
    "repo": "solorion-dev/quantum",
    "title": "Wire the widget",
    "body": "Mirror of <!-- tracker:TRK-0123 -->"
  }
  ```

  Only `number` is required. `kind` / `type` is `issue`, `pr`, or
  `pull_request` (default `issue`); `merged` is an optional bool for
  PRs; `repo` / `full_name` is optional.

### Link matching

- A bare `#N` ref matches by number, kind-agnostic (issue or PR).
- `github_issue` pins kind to issue, `github_pr` to PR; a URL path
  `/issues/N` is an issue, `/pull/N` is a PR; plain `#N` refs match
  either kind.
- A full `owner/repo` ref matches only entries whose repo field, when
  present, agrees (a short repo name like `quantum#123` agrees with a
  full name by its last segment). If the GitHub entry carries no repo
  field, a number+kind match is accepted.

**Repo fidelity:** a ref that names a repo binds to that repo. This
includes the prefixed forms real Tracker records carry —
`gh:owner/repo#N` and `github:owner/repo#N` are full-repo refs, not
bare refs: the prefix is stripped, the repo is carried through
matching, and such a ref matches **only** a GitHub entry from that
same repo (a same-number entry from a different repo does not
satisfy it — the ref reports `MISSING`). A genuinely bare `#N` ref
(no repo anywhere in the ref) keeps the looser behaviour and
matches a same-number entry in any repo. Correspondingly, the
GitHub snapshot's duplicate check is repo-aware: the same
number+kind in two different repos are two different items, not a
duplicate.

## Checks

| Class | Meaning |
|---|---|
| `MISSING` | A tracker record links a GitHub item absent from the GitHub snapshot provided. |
| `STATE_DRIFT` | Tracker status is done-like (`done`, `closed`, `completed`, `cancelled`, `canceled`) but the linked item is open; or tracker status is open-like (`open`, `todo`, `in_progress`, `in_review`, `review`, `blocked`, `pending`) but the linked item is closed — or, for a PR, merged. Unknown tracker statuses skip the state check. |
| `ORPHAN` | A GitHub entry's body/title contains a `<!-- tracker:TRK-#### -->` marker (or `tracker:TRK-####` text) naming a tracker id absent from the tracker snapshot. |
| `DUPLICATE_LINK` | Two different tracker records link the same GitHub (repo, number, kind-resolved) item. Reported once per item, naming both ids. |

## Verdicts and exit codes

| Verdict | Exit | Meaning |
|---|---|---|
| `IN_SYNC` | 0 | Both snapshots read; no findings. |
| `DRIFT` | 1 | At least one finding. |
| `INCOMPLETE` | 2 | A snapshot is missing/unreadable/unparseable, either snapshot is empty (zero records), duplicate tracker ids, duplicate (repo, number, kind) pairs in the GitHub snapshot, a tracker record without an id, or a GitHub entry without a number. |

`INCOMPLETE` dominates: it is never reported as `IN_SYNC`. Usage
errors (missing CLI arguments) also exit 2, via argparse, but print
no verdict line.

## Honesty rules

- **Snapshot completeness is the operator's claim.** `MISSING` means
  "absent from the snapshot provided", not "proven absent from
  GitHub". Export complete snapshots or expect `MISSING` noise.
- `INCOMPLETE` never reads as `IN_SYNC` — a checker that read nothing
  trustworthy has no verdict to give.
- Unknown tracker statuses are skipped, not guessed at.
- The tool is read-only: input files are never modified, and nothing
  is written anywhere.

## Run examples

```sh
python3 src/tracker_github_drift.py \
    --tracker tracker-snapshot.json --github github-snapshot.json

python3 src/tracker_github_drift.py \
    --tracker tracker-snapshot.json --github github-snapshot.json --json
```

Human output:

```text
VERDICT: DRIFT
STATE_DRIFT: tracker=TRK-0102 github=#202 — TRK-0102 is done in the tracker but github #202 (issue) is open
counts: tracker_records=4 github_items=3 linked=4 findings=4
```

JSON output is an object with `verdict`, `findings` (each with
`class`, `tracker_id`, `github_number`, `detail`), `counts`
(`tracker_records`, `github_items`, `linked`, `findings`), and
`errors`. `linked` counts the parsed GitHub link references extracted
from tracker records.

The `examples/` directory holds combined snapshots
(`{"tracker": [...], "github": [...]}`) — split each into two files
to run the CLI against them:

- `examples/in-sync.json` — verdict `IN_SYNC`, exit 0.
- `examples/drift.json` — verdict `DRIFT`, exit 1, with exactly one
  finding of each of the four classes.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Stdlib `unittest` only; the tests drive the real CLI in subprocesses
against temp files and cover every check, the link-parsing rules,
every `INCOMPLETE` class, the JSON shape, read-only behaviour, and
the shipped examples.

## Layout

```text
tracker-github-drift/
├── README.md
├── src/
│   ├── tracker_github_drift.py
│   └── snapshot_producer.py
├── tests/
│   ├── test_tracker_github_drift.py
│   ├── test_repo_fidelity.py
│   ├── test_snapshot_producer.py
│   └── test_snapshot_producer_sliced.py
└── examples/
    ├── in-sync.json
    ├── drift.json
    └── offline-raw/
```

## Producing the snapshots: `snapshot_producer.py`

The auditor above consumes two operator-produced snapshots and —
by design — makes no network calls. `snapshot_producer.py` is the
operator step, automated: it calls the Tritium bridge, assembles
both snapshots in one pass, and (optionally) runs the auditor on
the result. It is the producer half of the pair, the way
`vram_snapshot` pairs with the Nebula VRAM guard: the helper runs
the external command and emits the snapshot the guard consumes.

### Live mode (default)

```sh
python3 src/snapshot_producer.py --status done --check
python3 src/snapshot_producer.py \
    --tracker-out tracker.json --github-out github.json \
    --repo solorion-dev/quantum --check
```

- Calls `quantum_tracker_list` (agent `cooper`). With an explicit
  `--status`, that is a single call exactly as before (`--limit`
  sets the list limit, default 1000, with one automatic escalation
  if the page comes back exactly full). Without `--status`, the
  Tracker snapshot is built by **sliced assembly** — see the next
  section.
- Discovers repos from tracker records using the auditor's own
  link parsing (`extract_links`). Only full `owner/repo` refs can
  be called, so bare `#N` and short `repo#N` refs count as refs
  found but never trigger a GitHub call. Real Tracker
  `external_ref` values carry a `gh:` / `github:` prefix
  (`gh:dsect-net/quantum#59`); the prefix is stripped for
  discovery only — snapshots pass through unchanged.
- For each distinct repo, calls `quantum_github_list_issues` and
  `quantum_github_list_pull_requests` with `state: "all"` and
  normalizes entries to the auditor's shape (`number`, `kind`
  issue|pr, `state`, `merged`, `title`, `body`, `repo`).
- `--repo owner/name` (repeatable) adds repos no tracker record
  references — required for ORPHAN detection, since an orphan's
  repo is by definition unreferenced.
- The bridge CLI path defaults to the fleet bridge
  (`~/workspace/custom-connectors/custom.legacy-tritium-mcp/bin/mcp.py`);
  override with `--bridge-cmd` or the `TRACKER_GITHUB_BRIDGE`
  environment variable. Bridge envelopes are parsed preferring
  `structuredContent`, falling back to the `content[0].text` JSON.
- Prints counts: tracker records, github entries, repos covered,
  refs found. `--check` runs the drift auditor in-process on the
  produced snapshots and mirrors its exit code (0 IN_SYNC /
  1 DRIFT).

### Sliced assembly (live mode, no `--status`)

The bridge's `quantum_tracker_list` returned at most 200 records
per call in the 2026-12-06 field check and ignored
`offset`/`page`/`cursor` arguments, so a single unfiltered call
silently truncates any Tracker larger than the cap. Sliced
assembly (added 2026-12-08, TRK-0864) works around that fleet-side,
with no hub changes:

- One `quantum_tracker_list` call per known status, requesting
  exactly `--cap` records (named constant `BRIDGE_CAP`, default
  200). The status vocabulary is the Tracker's canonical seven
  (`backlog`, `planned`, `in_progress`, `blocked`, `in_review`,
  `done`, `cancelled`) — only those: the live bridge rejects the
  auditor's legacy spellings (`open`, `todo`, `review`, `pending`,
  `closed`, `completed`, `canceled`) with `bad_status` (verified
  2026-12-08 on the first live sliced run), and Tracker records
  are stored under canonical statuses, so the seven cover the
  whole live Tracker. The legacy spellings remain auditor-side,
  for offline snapshots only.
- A status slice returning exactly the cap may be truncated, so it
  is discarded and re-queried as one slice per kind (the Tracker's
  canonical kinds: `goal`, `issue`, `task`, `decision`,
  `milestone`, `bug`, `note`).
- The slices are unioned and deduped by tracker id. An identical
  record appearing in two slices is deduped; the same id with
  conflicting content is INCOMPLETE.
- INCOMPLETE (exit 2, nothing written) if: a kind (leaf) slice
  also returns exactly the cap, any slice's bridge call fails
  (the error names the slice, e.g. `status=done kind=task`), a
  record carries no usable id, or a conflicting duplicate appears.
  A sliced assembly that cannot prove completeness never writes
  a silently truncated snapshot.
- The report gains additive assembly lines only in this mode:
  one `assembly slice: status=… count=…` line per slice queried,
  plus `assembly total: N records after dedupe (D duplicates
  deduped, any slice hit cap: yes|no)`. All pre-existing report
  lines and snapshot shapes are unchanged, and explicit
  `--status` runs print no assembly lines.

### Offline mode (replay / testing)

```sh
python3 src/snapshot_producer.py \
    --tracker-raw saved/tracker-list.json \
    --github-raw-dir saved/github/ --check
```

Reads saved bridge output instead of calling the bridge. The
tracker file is one saved `quantum_tracker_list` envelope (a bare
payload or bare list also works). The github dir holds one file
per repo and kind, named `<owner>__<repo>__issues.json` and
`<owner>__<repo>__prs.json`, each a saved bridge envelope (or bare
payload/list). A missing file for a discovered repo is
INCOMPLETE, never silently skipped. `examples/offline-raw/`
holds a complete toy set. Offline mode is what makes the producer
unit-testable and any live run replayable.

### Exit contract

| Exit | Meaning |
|---|---|
| 0 | Snapshots written (and, with `--check`, verdict IN_SYNC). |
| 1 | Only with `--check`: the auditor found DRIFT. |
| 2 | INCOMPLETE — bridge failure, unparseable bridge output, empty tracker result, a referenced repo whose GitHub listing failed, a sliced assembly that cannot prove completeness (cap-hit leaf slice, failed slice, conflicting duplicate), or a usage error. **Nothing is written**: snapshots are written atomically (temp file + rename) only after every fetch succeeds, so a partial snapshot never masquerades as a complete one. |

### Known scope limit: `no_installation_for_owner`

The Quantum AI App must be installed on a repo's owner before the
bridge can list its issues/PRs. As of 2026-12-06 it is **not**
installed on `dsect-net`, so any tracker snapshot referencing
`dsect-net/*` repos (the legacy refs, e.g. `gh:dsect-net/quantum#59`)
makes a live run INCOMPLETE (exit 2), naming the repo and the
`no_installation_for_owner` error verbatim. That is the honest
result, not a producer bug: the producer surfaces it instead of
writing a snapshot that would manufacture MISSING findings.
`solorion-dev` repos list normally. Separately, the bridge's
tracker list returned at most 200 records per call in the
2026-12-06 field check and ignored `offset`/`page`/`cursor`
arguments. Unfiltered live runs are no longer bounded by that
cap — sliced assembly (above) pages by status/kind instead —
but a status+kind leaf slice larger than the cap still cannot
be proven complete and honestly exits INCOMPLETE.

### Tests

```sh
python3 -m unittest discover -s tests   # full suite: 85 tests
```

The producer tests inject a fake `run_bridge(tool, args)` callable
— no test touches the network — and cover envelope parsing
(structuredContent, content-text fallback, malformed), ref
extraction parity with the auditor (including `gh:` / `github:`
prefixes, full URLs, and bare `#N`), issue/PR normalization,
offline assembly accepted end-to-end by the real drift auditor,
and the exit-2/no-files contract for bridge failures and
`no_installation_for_owner` repos. The sliced-assembly tests
(`test_snapshot_producer_sliced.py`, 13 tests, using a small
`--cap` so no test manufactures 200 records) cover the
multi-status union, cross-slice dedupe, the cap-hit status →
kind-slice fallback, cap-hit leaf / slice-failure / conflicting-
duplicate INCOMPLETE with nothing written, the explicit
`--status` path remaining a single unchanged call, and the sliced
status vocabulary pinned to the bridge's canonical seven. The
repo-fidelity tests (`test_repo_fidelity.py`, 9 tests) pin the
`gh:` / `github:` full-repo ref matching described above.
