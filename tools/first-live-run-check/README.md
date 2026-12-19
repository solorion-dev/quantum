# first-live-run-check

Verify that a repaired or newly installed **scheduled job's first live run**
actually happened — and that what it produced is still there later.

Origin (2026-12-19): a repaired backup script passed its manual test, but
its first *scheduled* run had to be re-verified by hand twice, because the
old bug had deleted the fresh snapshot in the same run that created it.
"Service ran once by hand" and "timer exited 0" are not the verification.
The verification is: the run happened inside its expected window, it
succeeded, and its artifacts survived a stated window afterwards.

## How it works

Operator-snapshot style, like settle-check: the tool makes **no** network or
service calls. The operator builds a JSON snapshot from the authoritative
surface (systemd journal / cron log / scheduler history) plus a fresh
artifact listing taken at survival-check time:

```json
{
  "job": "example-backup",
  "expected_window": {"not_before": "2026-12-19T03:00:00-05:00",
                      "not_after":  "2026-12-19T04:00:00-05:00"},
  "run": {"started_at": "2026-12-19T03:31:57-05:00",
          "finished_at": "2026-12-19T03:34:27-05:00",
          "result": "success", "exit_code": 0},
  "artifacts": [{"path": "/srv/backups/backup-20261219", "exists": true,
                 "size_bytes": 2800000000, "min_size_bytes": 1000000}],
  "survival": {"checked_at": "2026-12-19T09:39:00-05:00",
               "min_survival_seconds": 3600}
}
```

```bash
python3 src/first_live_run_check.py snapshot.json [--json]
```

## Verdicts

| Verdict | Exit | Meaning |
|---|---|---|
| VERIFIED | 0 | Run in window + success; every artifact present and at/above its minimum size; survival window (if given) fully elapsed with artifacts still present. |
| FAILED | 1 | Observed failure: run failed or outside its window, an artifact missing or too small. |
| INCOMPLETE | 2 | Missing/unparseable/naive-timestamp/empty/self-contradictory input, or the survival window has not elapsed yet. Never a verdict on an unproven run. |

Rules that matter:

- Timestamps must be ISO-8601 **with a timezone**; naive timestamps are
  INCOMPLETE, never guessed.
- An empty artifacts list can never verify — output is the point of the job.
- Checking too early is INCOMPLETE, not FAILED and never VERIFIED: book the
  survival check, don't rush it.
- The `survival` block is optional, but without it you have only proven the
  run, not that its output survived.

## The workflow this encodes

1. Repair/install the job.
2. Book the first-live-run check for *after* the first scheduled fire plus
   the survival window (an hour is a good default for backup-class jobs).
3. At check time, read the run from the authoritative surface, list the
   artifacts fresh, build the snapshot, run this tool.
4. Record only the verdict the exit code supports.

## Tests

```bash
python3 -m pytest tests/   # or: python3 -m unittest discover -s tests
```

Examples: `examples/verified.json` exits 0;
`examples/failed-self-pruned.json` (the origin shape: run succeeded, its
snapshot is gone) exits 1.
