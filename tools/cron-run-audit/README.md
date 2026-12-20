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

`last_run.status` vocabulary: `success|succeeded|ok|completed|complete`
(pass), `failed|error|failure`, `cancelled|canceled`, `running|in_progress`.

## Findings

- `FAILED_LAST` — last run ended failed/error/failure
- `CANCELLED_LAST` — last run ended cancelled/canceled
- `NEVER_RAN` — enabled, no run recorded, and
  `now > created_at + interval_seconds + grace`
- `STALE` — last run started more than
  `interval_seconds × stale_factor + grace` ago (defaults: factor 2.0,
  grace 3600s). A job can earn both `FAILED_LAST` and `STALE`.

## Verdicts

- `HEALTHY` — exit 0: every enabled job judged, no findings
- `FINDINGS` — exit 1
- `INCOMPLETE` — exit 2: snapshot missing/unparseable/empty, duplicate job
  ids, or any per-record problem (missing id, naive/unparseable/future
  timestamps, unknown status, missing interval/created_at where a judgement
  needs one). Incompleteness **dominates** findings — a fleet you cannot
  fully see is unaudited, not "healthy with findings". Usage errors also
  exit 2 but print no verdict line.

Naive timestamps are never guessed at; unknown statuses are never mapped.

## Run it

```bash
python3 src/cron_run_audit.py examples/healthy.json  --now 2026-12-20T12:00:00Z
# HEALTHY: 3 jobs (2 enabled, 1 disabled), 0 findings, 0 incomplete   (exit 0)

python3 src/cron_run_audit.py examples/findings.json --now 2026-12-20T12:00:00Z
# FINDINGS: ... FAILED_LAST / STALE / NEVER_RAN                       (exit 1)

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

## Tests

```bash
python3 -m unittest discover -s tests -v
```
