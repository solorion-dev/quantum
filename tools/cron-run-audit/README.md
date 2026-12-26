# cron-run-audit

Read-only, stdlib-only auditor for a fleet of scheduled jobs. Given an
operator-produced JSON snapshot of jobs and their last runs, it answers one
question honestly: **is the scheduled-job fleet actually running?**

A scheduler that silently stops firing, a job whose last run failed and was
never noticed, and a job created but never run are all invisible in a job
list — they only show up in run history judged against the schedule. This
tool is that judgement. It makes no network calls and reads nothing but the
snapshot it is given (operator-snapshot discipline, like settle-check and
tracker-review-sweep).

## Snapshot shape

Top-level list, or an object with a `jobs` list. Per job:

| field | required | notes |
|---|---|---|
| `id` | yes | unique, non-empty |
| `name` | no | display only |
| `enabled` | no | default `true`; disabled jobs are counted, never flagged |
| `interval_seconds` | for judgements | expected period between runs |
| `created_at` | for never-ran judgement | timezone-aware ISO-8601 |
| `last_run` | no | `null` if never run, else `{started_at, status}` |
| `schedule` | no | v2, see below; absent = v1 flat behaviour, unchanged |

`last_run.status` vocabulary: `success|succeeded|ok|completed|complete`
(pass), `failed|error|failure`, `cancelled|canceled`, `running|in_progress`.

## Schedule field (v2)

A job may carry an optional `schedule` object so silence that the schedule
itself predicts (weekends, month boundaries) is not flagged as staleness.
Supported forms — the surface is deliberately small and explicit:

- `{"kind": "weekdays", "days": ["mon","tue","wed","thu","fri"]}` — the job
  only runs on those weekdays. `days` must be a non-empty list of distinct
  3-letter lowercase abbreviations (`mon`..`sun`).
- `{"kind": "monthly", "day_of_month": N}` — the job runs once a month on
  day `N` (integer 1..31). **Clamp rule:** in a month shorter than `N`, the
  run is expected on that month's last day (e.g. day 31 → Apr 30, Feb 28/29).
- `{"kind": "daily"}` and `{"kind": "interval"}` — explicit no-ops, exactly
  equivalent to v1 flat behaviour (`interval` uses `interval_seconds`).

When a valid `weekdays`/`monthly` schedule is present, judgements use the
**longest legitimate gap** between consecutive expected run instants
instead of the flat interval:

- weekdays: the largest day-span between run days, wrapping the week
  (Mon–Fri: Fri→Mon = 3 days = 259200s).
- monthly: the largest clamped month-to-month span, computed over a
  leap-inclusive 4-year cycle (day 1: 31 days; day 31: 31 days).

Rules with a schedule:

- `STALE` — last run started more than
  `longest_gap × stale_factor + grace` ago.
- `NEVER_RAN` — enabled, no run recorded, and
  `now > created_at + longest_gap + grace` (no stale factor: a new job gets
  one full legitimate gap to produce its first run).

A schedule-aware `STALE`/`NEVER_RAN` finding names its basis: the human
detail includes the schedule kind and gap, and the JSON finding carries
additive fields `schedule_kind`, `schedule_basis`, `effective_gap_seconds`
(plus `effective_limit_seconds` for `STALE`). Findings for schedule-less
(and `daily`/`interval`) jobs keep the exact v1 shape.

A **malformed** schedule (not an object, unknown/missing `kind`, empty /
invalid / duplicate `days`, `day_of_month` not an integer in 1..31) is a
per-record problem → `INCOMPLETE` exit 2, dominating findings, exactly like
v1's other per-record problems. The tool never guesses and never silently
falls back to flat behaviour.

Origin: the Dec 20, 2026 field run flagged a Mon–Fri job STALE on a Sunday
under the flat daily interval. See `examples/scheduled.json` — that job is
HEALTHY at `--now 2026-12-20T12:00:00Z` with its schedule, and STALE
without it.

## Findings

- `FAILED_LAST` — last run ended failed/error/failure
- `CANCELLED_LAST` — last run ended cancelled/canceled
- `NEVER_RAN` — enabled, no run recorded, and
  `now > created_at + interval_seconds + grace`
  (with a schedule: `created_at + longest_gap + grace`)
- `STALE` — last run started more than
  `interval_seconds × stale_factor + grace` ago (defaults: factor 2.0,
  grace 3600s; with a schedule: `longest_gap × stale_factor + grace`).
  A job can earn both `FAILED_LAST` and `STALE`.

## Verdicts

- `HEALTHY` — exit 0: every enabled job judged, no findings
- `FINDINGS` — exit 1
- `INCOMPLETE` — exit 2: snapshot missing/unparseable/empty, duplicate job
  ids, or any per-record problem (missing id, naive/unparseable/future
  timestamps, unknown status, malformed schedule, missing
  interval/created_at where a judgement needs one). Incompleteness **dominates** findings — a fleet you cannot
  fully see is unaudited, not "healthy with findings". Usage errors also
  exit 2 but print no verdict line.

Naive timestamps are never guessed at; unknown statuses are never mapped.

## Run it

```bash
python3 src/cron_run_audit.py examples/healthy.json  --now 2026-12-20T12:00:00Z
# HEALTHY: 3 jobs (2 enabled, 1 disabled), 0 findings, 0 incomplete   (exit 0)

python3 src/cron_run_audit.py examples/findings.json --now 2026-12-20T12:00:00Z
# FINDINGS: ... FAILED_LAST / STALE / NEVER_RAN                       (exit 1)

python3 src/cron_run_audit.py examples/scheduled.json --now 2026-12-20T12:00:00Z
# HEALTHY: Mon-Fri job last ran Fri 2026-12-18; Sunday silence is scheduled (exit 0)

python3 src/cron_run_audit.py snapshot.json --json
python3 src/cron_run_audit.py snapshot.json --stale-factor 3 --grace-seconds 600
```

`--now` pins the judgement instant for deterministic runs; without it the
current UTC time is used.

## Producing a snapshot

From Muse cron tooling, map each job to the shape above: `id`, `name`,
whether it is enabled, its period in seconds, its creation time, and its
most recent run's start + status. Save it as JSON and audit the file. The
tool deliberately does not call the scheduler itself — the snapshot is the
evidence, and it can be re-audited later.

## Producing a snapshot from a Muse scheduler DB export (`--from-muse-db`)

The producer's Muse DB mode consumes an operator-produced JSON export of
the Muse scheduler DB's `scheduler.jobs` table — the operator produces it
via the muse.db read path. The tool itself is stdlib-only and makes **no
database connection**; the export is the evidence, like every other input
to this family.

```bash
python3 src/cron_snapshot_producer.py --from-muse-db muse-db-export.json --out snapshot.json [--check] [--now ISO] [--json]
```

`--from-muse-db` is mutually exclusive with the generic raw positional
argument: supplying both or neither is a usage error (exit 2, no verdict
line). Generic mode behaviour and output are unchanged; the
`skipped_runonce` summary field appears only in this mode (human and JSON).

Export shape: a JSON list of job rows, or an object with a
`jobs`/`items`/`records` list. Each row uses the DB's native columns:

| column | notes |
|---|---|
| `job_id` | text, unique, non-empty |
| `schedule_kind` | `daily` \| `weekly` \| `monthly` \| `interval` \| `runonce` |
| `schedule_expr` | see mapping table; prefix before `@` must equal `schedule_kind` |
| `enabled` | must be a JSON boolean |
| `created_at` | timezone-aware ISO-8601 (parsed by the auditor's `parse_ts`) |
| `last_run_at_utc` | epoch value (see wart below), or `null` |
| `last_status` | text or `null`; passed through unchanged (auditor validates vocabulary) |

Mapping (exact — anything else is `INCOMPLETE` exit 2, nothing written):

| `schedule_expr` | `interval_seconds` | `schedule` |
|---|---|---|
| `daily@HH:MM:SS` | 86400 | `{"kind":"daily"}` |
| `weekly@<DayList>-HH:MM:SS` | 86400 | `{"kind":"weekdays","days":[...lowercase...]}`; all seven days → `{"kind":"daily"}` |
| `monthly@<D>-HH:MM:SS` (D 1..31) | 2592000 | `{"kind":"monthly","day_of_month":D}` |
| `interval@<n><unit>` (unit `s`/`m`/`h`/`d`, n positive) | `n × unit_seconds` | `{"kind":"interval"}` |
| `runonce@...` | — | row excluded, counted in `skipped_runonce` |

`DayList` is comma-separated 3-letter English day abbreviations
(`Mon`..`Sun`); duplicate days are deduped preserving week order
(Mon..Sun). Times are validated (`HH` 0–23, `MM`/`SS` 0–59).

**The epoch-seconds wart:** despite its name, `last_run_at_utc` holds epoch
**seconds** (observed ≈1.79e9 for Dec 2026), not milliseconds and not an
ISO timestamp. Conversion rule: value ≥ 1e12 → treated as milliseconds;
1e9 ≤ value < 1e12 → seconds; anything smaller, zero, negative, or
non-numeric → `INCOMPLETE`. The converted value is emitted as a
timezone-aware UTC ISO timestamp.

**Last run:** both `last_run_at_utc` and `last_status` null → `last_run:
null`. Exactly one present → `INCOMPLETE` (mirrors the generic producer's
half-a-last-run rule).

**Runonce exclusion rationale:** the auditor judges recurring jobs'
staleness and never-ran deadlines; a one-shot has no period to judge
against, so it is excluded from the snapshot and counted in
`skipped_runonce`. One-shots belong to first-live-run-check. If *all* rows
are runonce (zero recurring jobs) the export is `INCOMPLETE`.

See `examples/muse-db-export.json` (generic job ids only) exercising
daily + weekly Mon–Fri + interval + one runonce.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Snapshot producer (added 2026-12-23)

`src/cron_snapshot_producer.py` assembles the snapshot above from a raw
scheduler export instead of by hand (the Dec 20 field run parsed intervals
manually; the Dec 21 v2 run hand-added schedule objects). It normalises
flat last-run fields, interval aliases, 5-field cron expressions, the
`@daily/@hourly/@weekly/@monthly` aliases, and `every 15m/6h/2d` strings
into auditor records — deriving a v2 `schedule` object (weekdays /
monthly / daily / interval) wherever the expression determines one
exactly. Anything it cannot derive exactly (month restrictions, both
day-of-month and day-of-week set, steps that do not divide their period,
an explicit interval contradicting the expression) is INCOMPLETE, exit 2,
and nothing is written. The snapshot is written atomically only on full
success. `--check` runs the auditor in-process and mirrors its exit code.

```sh
python3 src/cron_snapshot_producer.py examples/raw-export.json \
  --out snapshot.json --check --now 2026-12-20T12:00:00+00:00
# PRODUCED: 2 jobs -> snapshot.json ; AUDIT HEALTHY (the Mon-Fri job's
# Friday run is not stale on Sunday -- the Dec 21 shape, end to end)
```

## Fleet digest (added 2026-12-26)

`src/fleet_digest.py` is the one-command companion that turns a fleet
audit into a morning-note-ready Markdown digest. Previous field runs
hand-assembled producer → auditor and eyeballed the auditor's JSON; the
digest runs the whole chain in-process and renders the verdict the way a
morning note carries it.

```bash
# From an auditor-shaped snapshot:
python3 src/fleet_digest.py examples/findings.json --now 2026-12-20T12:00:00Z
# (exit 1) -- see examples/fleet-digest.md for the exact expected output

# Straight from a Muse scheduler DB export (producer conversion is
# reused in-process, never reimplemented; runonce rows are excluded and
# counted in the summary):
python3 src/fleet_digest.py --from-muse-db examples/muse-db-export.json \
  --now 2026-12-20T12:00:00Z

# Machine form to stdout, Markdown to a file:
python3 src/fleet_digest.py snapshot.json --json --out digest.md
```

Exactly one input is required — the snapshot positional or
`--from-muse-db`; both or neither is a usage error (exit 2, no digest).
`--now`, `--stale-factor` and `--grace-seconds` pass through to the
auditor unchanged.

Digest shape: a header line (verdict + timestamp), summary counts
(enabled judged, disabled, runonce skipped when applicable, findings
total), then a section per non-empty group — **Failed / cancelled last
run** (job id, last status, last run time, age), **Stale** (job id, age,
limit basis including `schedule_kind` when present, oldest first), and
**Never ran** (job id, created, deadline). A job that earned both
`FAILED_LAST` and `STALE` appears in both sections, mirroring auditor
semantics. A clean fleet renders the summary plus `No findings.` Fields
the auditor/producer does not supply are omitted, never guessed; ages,
limits and deadlines are derived only from the input's own fields plus
the pass-through auditor parameters.

Exits follow the family discipline: `0` HEALTHY and `1` FINDINGS (digest
produced either way), `2` INCOMPLETE — **no digest is produced and no
`--out` file is written** when the input is missing, unparseable or
empty, or when producer/auditor incompleteness dominates. `--out` writes
the Markdown atomically (temp file + rename); `--json` emits the machine
form (verdict, counts, findings grouped) to stdout, and combined with
`--out` the Markdown still goes to the file.
