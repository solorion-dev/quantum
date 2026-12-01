# tracker-review-sweep

Read-only, stdlib-only Python 3.10+ auditor that surfaces **stale
in-review Tracker records** from an operator-produced snapshot JSON.
It makes no network calls; the snapshot is a file an operator hands it.

## Why it exists

On **2026-11-25** the Tracker board held **737 records with 75 in
review**. The scarce resource is not work — it is deciding. Records
sit `in_review` waiting for a decision, and the longer one sits
without even a linked PR or issue, the more likely the decision has
been forgotten rather than merely delayed. This tool names those
records so the decision debt can be swept deliberately.

Tracker record for this tool: **TRK-0744** (evolution build
2026-11-27).

## Usage

```bash
python3 src/tracker_review_sweep.py <snapshot.json> \
  [--days N] [--now ISO8601] [--json]
```

- `--days N` — staleness threshold in days (default **14**). A record
  is stale only when its age is *strictly greater* than the threshold.
- `--now ISO8601` — override "now" (deterministic runs and tests).
  Defaults to the current UTC time.
- `--json` — machine-readable output.

## Producing a snapshot (operator step — the tool never fetches)

Export Tracker records through the hub bridge and save the result:

```bash
# all in-review records (the sweep's usual input)
python3 ~/workspace/custom-connectors/custom.legacy-tritium-mcp/bin/mcp.py \
  call quantum_tracker_list '{"agent":"cooper","status":"in_review","limit":100}' \
  > snapshot.json

# or a single record in full (adds the `links` list)
python3 ~/workspace/custom-connectors/custom.legacy-tritium-mcp/bin/mcp.py \
  call quantum_tracker_get '{"agent":"cooper","id":"TRK-0123"}'
```

The bridge list response is `{"ok": true, "items": [...]}` — that
shape is accepted as-is. A bare JSON list of records, or an object
with an `items`, `records`, or `results` list, is also accepted.

## Record fields read

Extra fields are ignored. The tool reads:

| Field | Meaning |
|---|---|
| `id` | Record id, e.g. `TRK-0123`. Required; missing or duplicate ids make the snapshot INCOMPLETE |
| `status` | In-review is `in_review`, `review`, or `in-review`, case-insensitive (the real Tracker uses `in_review`) |
| `title` | Shown in STALE lines |
| `updated_at` | ISO 8601; age is measured from here first |
| `created_at` | ISO 8601; fallback when `updated_at` is missing/unparseable |
| link fields | Any of `github_pr`, `github_issue`, `pr_url`, `issue_url`, `external_ref` (non-empty), or `links` (non-empty list/dict/string). Real shapes: `quantum_tracker_list` items carry `external_ref`; `quantum_tracker_get` items additionally carry a `links` list |

## What counts as STALE

A record is flagged STALE when **all three** hold:

1. status is in-review, **and**
2. age (`now` − `updated_at`, falling back to `created_at`) is
   strictly greater than `--days` (default 14), **and**
3. it carries no linked PR/issue in any link field above.

An in-review record **with** a link, or younger than the threshold,
is not flagged. An in-review record with **no parseable timestamp**
is an INCOMPLETE finding for that record — never silently passed,
never counted stale, because its age cannot be proven.

## Verdicts and exit codes

| Exit | Verdict | Meaning |
|------|---------|---------|
| 0 | `CLEAN` | Snapshot read; no stale records and no incomplete findings |
| 1 | `STALE` | At least one stale record; each is named with id, age in days, and title |
| 2 | `INCOMPLETE` | Snapshot missing/unreadable/unparseable, empty (zero records), duplicate ids, or an in-review record whose age cannot be determined — no trustworthy verdict |

Exit 2 is overloaded, as in the sibling tools (settle-check,
hub-catalogue-guard): a command-line usage error also exits 2 but
prints a usage message and **no verdict line** — that is how you tell
it from an INCOMPLETE verdict. A checker that reads nothing must
never say CLEAN.

Human output is a verdict line, a counts line (`records, in_review,
stale, incomplete` + threshold), then one `STALE:` line per stale
record (oldest first), `INCOMPLETE:` lines for per-record findings,
and `ERROR:` lines for snapshot-level problems. `--json` emits
`verdict`, `counts`, `threshold_days`, `now`, `stale[]` (id, title,
age_days, stamp field/value), `incomplete[]`, and `errors[]`.

The input file is never modified (a test pins its bytes and mtime).

## Worked examples

Using the shipped `examples/` with a fixed `--now`:

```bash
cd tools/tracker-review-sweep

# young + linked + done records only -> CLEAN, exit 0
python3 src/tracker_review_sweep.py examples/clean.json \
  --now 2026-11-27T12:00:00+00:00

# TRK-0901 has sat in review, unlinked, since 2026-10-01 -> STALE, exit 1
python3 src/tracker_review_sweep.py examples/stale.json \
  --now 2026-11-27T12:00:00+00:00
```

## Tests

```bash
python3 -m unittest discover -s tests -v   # 48 tests (26 v1 + 10 v2 + 12 v3)
```

The suite drives the real CLI in subprocesses: stale/young/exactly-at-
threshold, linked via `github_pr` / `links` / `external_ref`,
empty-string links not counting, status spellings, `created_at`
fallback, `--days` override, no-timestamp INCOMPLETE, missing /
malformed / empty / wrong-shape / duplicate-id snapshots, usage
errors carrying no verdict line, wrapped snapshot shapes, the real
bridge shape, `--now` determinism, `--json` shape, the read-only
guarantee, and the shipped examples.

## v2 — stale `blocked` sweep (2026-11-28, TRK-0814)

`--status` selects which status class the sweep audits:

```bash
python3 src/tracker_review_sweep.py snapshot.json                  # in_review (default — v1 behaviour, unchanged)
python3 src/tracker_review_sweep.py --status blocked snapshot.json
python3 src/tracker_review_sweep.py --status all snapshot.json
```

- `in_review` (default): exactly the v1 rules above — stale means
  old, unlinked, awaiting a decision.
- `blocked`: a blocked record is STALE when its age (`updated_at`,
  falling back to `created_at`) is strictly greater than `--days`.
  Links do **not** exempt a blocked record — it is not waiting on a
  decision, it is waiting on a blocker. A blocked record with no
  parseable timestamp is a per-record INCOMPLETE finding, same as v1.
- `all`: both classes in one run; each finding carries its
  `status_class`.

### The blocker-named heuristic

Each stale blocked record is classified by whether a blocker is
NAMED. This is a **heuristic over the record's `title` + `body`
prose — not a structured field**: phrases searched (case-insensitive,
title + body) are `blocked by`, `blocker:`, `waiting on`,
`waiting for`, `depends on`, `dependency:`, `needs `, and
`awaiting`; reference shapes searched in the body only are
`TRK-####`, `PR #N`, and issue references (`#N` / `issue N`). A
record can name a blocker in words this scan misses, and a phrase
can appear without naming a real blocker — treat the flag as a
triage signal, not ground truth.

Findings report `blocker_named: true/false` and, when found, a short
`blocker_snippet` around the match. A stale blocked record with **no
blocker named is the worst class** — nobody can act on it — and the
human output flags it with a `NO BLOCKER NAMED` suffix. JSON output
is additive over v1: stale findings gain `status_class` (and
`blocker_named` / `blocker_snippet` for blocked findings), counts
gain `blocked` in blocked/all modes, and the payload gains
`status_filter`.

```bash
# one stale-named, one stale-unnamed, one fresh blocked record -> STALE, exit 1
python3 src/tracker_review_sweep.py examples/blocked.json \
  --status blocked --now 2026-11-27T12:00:00+00:00
```

## v3 — links enrichment via `--details` (2026-11-30, TRK-0826)

`quantum_tracker_list` snapshots carry `external_ref` but no `links`
field, so a record linked only via the get-shape `links` (from
`quantum_tracker_get`) read as unlinked and was over-flagged STALE.
v3 fixes that without any network calls: the operator enriches the
snapshot with get-output before the audit.

### Producing details (operator step)

```bash
# for each in-review id the unenriched sweep flags (or a sample of them):
python3 ~/workspace/custom-connectors/custom.legacy-tritium-mcp/bin/mcp.py \
  call quantum_tracker_get '{"agent":"cooper","id":"TRK-0123"}' \
  > details/TRK-0123.json
# then:
python3 src/tracker_review_sweep.py snapshot.json --details details/
python3 src/tracker_review_sweep.py snapshot.json \
  --details details/TRK-0123.json --details more-details.json
```

`--details PATH` is repeatable; PATH is a file or a directory (every
`*.json` in it, sorted). Each source may be: (1) a bare record object
with `id` + link fields; (2) a bridge wrapper `{"ok": true,
"item": {...}}` or `{"ok": true, "record": {...}}` (the real
`quantum_tracker_get` shape — the record plus its `links` /
`memories` / `relations` / `events`); (3) a JSON list of such
objects/wrappers; or (4) an object with an `items` / `records` /
`results` list.

### Merge semantics

Link-bearing fields — `links`, `external_ref`, `github_pr`,
`github_issue`, `pr_url`, `issue_url` — are merged from the detail
record into the snapshot record with the same `id`: union, and never
overwriting a non-empty snapshot value with an empty detail value.
Enrichment affects only the in-review link test; **blocked verdicts
are unchanged** (links never exempt a blocked record).

### Reporting

Human output gains an `enrichment:` line and `--json` gains an
additive top-level `enrichment` object, present only when `--details`
is used:

```json
"enrichment": {"details_records": 3, "matched": 2, "enriched": 1, "unmatched": 1}
```

`details_records` = detail records supplied, `matched` = detail ids
found in the snapshot, `enriched` = snapshot records that gained a
link field, `unmatched` = detail ids with no snapshot record
(operators may supply a superset — counted, **not** an error).

### Failure discipline (unchanged exit discipline)

A details path that is missing, a details file that is unparseable
JSON, a detail record with no usable `id`, or the same detail id
supplied twice (across all `--details` sources) is **INCOMPLETE,
exit 2** — no CLEAN/STALE verdict. Usage errors still exit 2 with no
verdict line. When `--details` is absent, v1/v2 behaviour and output
are unchanged.

### Worked example

```bash
# TRK-0921 looks stale in the list snapshot alone -> STALE, exit 1
python3 src/tracker_review_sweep.py examples/enriched.json \
  --now 2026-11-27T12:00:00+00:00
# its get-output carries links -> rescued -> CLEAN, exit 0
python3 src/tracker_review_sweep.py examples/enriched.json \
  --details examples/enriched-details.json \
  --now 2026-11-27T12:00:00+00:00
```

Tests: 48 (26 v1 + 10 v2 + 12 v3).

## v4 — weekly decision-debt digest (2026-12-01, TRK-0829)

The sweep names stale records; the digest turns that into the
weekly artifact a morning note actually wants: what is the total
decision debt, what is the oldest of it, and whose desk is it on.

```bash
python3 src/decision_debt_digest.py <snapshot.json> \
  [--days N] [--now ISO8601] [--limit N] [--details PATH ...] \
  [--status in_review|blocked|all] [--json] [--out FILE]
```

- The digest reuses the sweep's audit (`tracker_review_sweep.audit`)
  — there is no second copy of the STALE rule — and runs it in
  `--status all` mode by default: stale in-review **and** stale
  blocked records are both decision debt. `--status` restricts to
  one class. The v3 `--details` links enrichment applies unchanged
  (it can rescue an in-review record from the digest).
- Output is a Markdown digest: a title line with the as-of date, a
  one-line summary (examined N, stale in-review X, stale blocked Y,
  total stale Z, oldest age), an **Oldest stale (top N)** list
  (`--limit`, default 10; id, age days, status class, assignee or
  `unassigned`, title — plus a `NO BLOCKER NAMED` flag on stale
  blocked records with no blocker named), then a **By assignee**
  grouping of *every* stale record (count + ids oldest-first per
  group; the `unassigned` group always last). Sorting is
  deterministic: age descending, tie-break id ascending. The
  assignee is read from the record's `assignee` field (a few
  alternate spellings are accepted); records without one land in
  `unassigned`.
- `--json` emits a machine form with the same data (`summary`,
  `top`, `by_assignee`). `--out FILE` writes the Markdown digest to
  FILE instead of stdout (stdout then carries only a one-line
  note); `--json` + `--out` combine — JSON to stdout, Markdown to
  the file.
- Exit discipline matches the family: **0** = no stale (the digest
  is still produced and says so), **1** = stale present, **2** =
  INCOMPLETE (missing/unparseable/empty/duplicate snapshot or
  details errors, or an age that cannot be determined) — on
  INCOMPLETE **no digest is produced and no digest verdict is
  claimed**. Usage errors exit 2 with no digest. Read-only: inputs
  are never modified.

```bash
# the shipped example -> 3 stale of 5 examined, oldest 57.0 days, exit 1
python3 src/decision_debt_digest.py examples/digest.json \
  --now 2026-12-01T12:00:00+00:00
# (expected output: examples/digest-expected.md)
```

Tests: 65 (48 v1–v3 sweep + 17 digest).
