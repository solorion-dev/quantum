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
  be full GitHub URLs, `owner/repo#N`, `repo#N`, or bare `#N`.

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
| `INCOMPLETE` | 2 | A snapshot is missing/unreadable/unparseable, either snapshot is empty (zero records), duplicate tracker ids, duplicate (number, kind) pairs in the GitHub snapshot, a tracker record without an id, or a GitHub entry without a number. |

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
│   └── tracker_github_drift.py
├── tests/
│   └── test_tracker_github_drift.py
└── examples/
    ├── in-sync.json
    └── drift.json
```
