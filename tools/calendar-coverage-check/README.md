# calendar-coverage-check — refuse a calendar claim built on a partial scan

Stdlib-only Python CLIs — the checker is read-only; the recorder
(below) writes the snapshot JSON. It exists because of a recurring,
ordinary failure: rundowns that called a day clear after scanning only
part of the required calendar set — one calendar read carefully, the rest
assumed. The claim sounded verified; the scan behind it was partial,
stale, or truncated. Built 2026-12-14 (TRK-0883), sibling of the other
pre-claim gates in `tools/` (proof-check grades the wording, settle-check
the timing; this one grades the calendar scan itself).

The tool makes **no calendar calls and no network calls**. The agent scans
calendars through whatever calendar tool it has, records what it actually
scanned in a small snapshot JSON, and this gate judges that snapshot
before any rundown, morning note, or "the day is clear" sentence ships.

## The rule

**COVERED** only when every required calendar has exactly one `ok` scan
that was fetched within `--max-age-minutes` of now (exactly at the limit
is fresh; a future `fetched_at` is a finding, with no clock-skew
allowance — freshness is exactly what is being judged) and whose window
fully covers the requested window (`window_start <= start` and
`window_end >= end`).

A **COVERED verdict with 0 total events is the only state that supports a
"clear" claim**, and the output says so explicitly
(`clear_claim_supported`). The tool never itself claims the day is clear
beyond the snapshot: if the snapshot misrecords the scans, the verdict
inherits the lie. What the gate removes is the quiet partial scan, not
dishonest bookkeeping.

Extra (non-required) scans are reported by name and count, never block
COVERED, and their events are not counted — but a *malformed* extra scan
is still INCOMPLETE, because a snapshot with a broken record in it is not
one whose other records get trusted silently.

`total_events` is the literal sum across required `ok` scans (stale or
truncated ok scans still contribute; duplicates contribute each scan).
The number only carries a clear claim under COVERED, where there is
exactly one fresh, fully-covering ok scan per required calendar.

## Usage

```bash
python3 src/calendar_coverage_check.py --snapshot snapshot.json
python3 src/calendar_coverage_check.py --snapshot snapshot.json --json
python3 src/calendar_coverage_check.py --snapshot snapshot.json \
    --now 2026-01-15T12:00:00+00:00 --max-age-minutes 30

python3 src/calendar_coverage_check.py --snapshot examples/covered.json \
    --now 2026-01-15T12:00:00+00:00   # COVERED, exit 0, clear supported
python3 src/calendar_coverage_check.py --snapshot examples/gaps.json \
    --now 2026-01-15T12:00:00+00:00   # GAPS, exit 1 (stale+truncated, missing)
python3 -m unittest discover -s tests
```

`--now` is a timezone-aware ISO-8601 instant (default: current UTC);
`--max-age-minutes` is a positive integer (default 60). Human output is
the default and names the scope: covered/required counts, total events,
window, now, max age, extra scans, and one finding line per problem
naming the calendar and reason. `--json` carries the same fields plus
`clear_claim_supported`, `findings`, and `errors`.

## Snapshot shape

```json
{
  "required_calendars": ["primary", "work", "family"],
  "window": {"start": "2026-01-15T00:00:00-05:00",
             "end":   "2026-01-16T00:00:00-05:00"},
  "scans": [
    {"calendar": "primary", "fetched_at": "2026-01-15T11:30:00+00:00",
     "window_start": "2026-01-15T00:00:00-05:00",
     "window_end":   "2026-01-16T00:00:00-05:00",
     "event_count": 0, "status": "ok"}
  ]
}
```

All datetimes are ISO-8601 **with a timezone** (`Z` accepted); naive
datetimes are refused, since a window without an offset cannot be
compared to one with it. `status` is optional and defaults to `"ok"`;
the only other value is `"error"`. Which calendars are *required* is the
operator's input, deliberately not hardcoded here — the agent takes that
list from its own standing instructions at scan time.

## Exit discipline

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | COVERED | Every required calendar: exactly one fresh ok scan covering the full window |
| 1 | GAPS | Definite problems, each named: `missing`, `duplicate`, `error_status`, `stale`, `future`, `window_not_covered` |
| 2 | INCOMPLETE | Missing/unparseable file, wrong shapes, empty or duplicated required list, naive datetimes, invalid windows, negative/non-integer `event_count`, unknown status, bad CLI values — never a pass |

Incompleteness dominates gaps: a snapshot that cannot be trusted cannot
ground a verdict either way. An empty `scans` list is GAPS (everything
missing), never clear.

## The discipline that makes it a gate

Run the check, **read the verdict**, and only then write the rundown — or
condition the claim on the exit code. A GAPS run means go scan what is
missing and re-record the snapshot, not soften the sentence. And record
the snapshot from the scans as they happen (fetched_at, the window each
call actually requested, the count it returned), not reconstructed from
memory afterwards: a snapshot written from the claim it is meant to check
checks nothing.

## Layout

- `src/calendar_coverage_check.py` — the checker
- `src/calendar_snapshot_recorder.py` — the recorder (below)
- `src/morning_gate.py` — the morning gate (below)
- `tests/test_calendar_coverage_check.py` — unittest suite driving the
  real CLI in subprocesses (boundaries exactly at max age, future fetch,
  both truncated ends, duplicates, extras, naive datetimes,
  incomplete-dominates, JSON shape, human scope lines)
- `tests/test_calendar_snapshot_recorder.py` — the recorder suite
  (described below)
- `tests/test_morning_gate.py` — the morning-gate suite
  (described below)
- `examples/covered.json`, `examples/gaps.json` — generic calendars only
- `examples/draft-clear.txt`, `examples/draft-no-claim.txt`,
  `examples/run_examples.sh` — the morning-gate example drafts and
  their runner (described below)

## The recorder — snapshot from the scan loop (2026-12-16, TRK-0887)

`src/calendar_snapshot_recorder.py` removes the hand-written snapshot, the
gate's weakest joint. `init` once before scanning, one `record` immediately
after each calendar call returns, then `check` before composing any claim:

```bash
python3 src/calendar_snapshot_recorder.py init --snapshot snapshot.json \
    --required primary --required work \
    --window-start 2026-01-15T00:00:00-05:00 --window-end 2026-01-16T00:00:00-05:00
# ... scan primary through your calendar tool, then at once:
python3 src/calendar_snapshot_recorder.py record --snapshot snapshot.json \
    --calendar primary --event-count 0
python3 src/calendar_snapshot_recorder.py status --snapshot snapshot.json
python3 src/calendar_snapshot_recorder.py check --snapshot snapshot.json --json
```

- `init` refuses to overwrite a non-empty (in-progress) snapshot without
  explicit `--force`; required list and timezone-aware window are validated
  with the checker's own rules before anything is written.
- `record` appends exactly one scan per call. `fetched_at` defaults to now
  (UTC; `--fetched-at` exists for tests), the scan window defaults to the
  snapshot window — pass `--window-start/--window-end` when a call actually
  requested something narrower, and `--status error` when it failed, so the
  snapshot stays honest rather than flattering. A calendar already recorded
  is refused (the checker flags duplicates as ambiguous) unless `--replace`
  is explicit. Writes are atomic (temp file + replace); any refusal, bad
  value, or corrupt/missing snapshot exits 2 with the file byte-for-byte
  untouched.
- `check` runs the checker's `evaluate` in-process and mirrors its exits
  exactly (0 COVERED / 1 GAPS / 2 INCOMPLETE), with `--json`, `--now`, and
  `--max-age-minutes`. `status` lists scanned vs missing and is bookkeeping
  only — it never issues a verdict.

Validation is imported from the checker, never reimplemented, so recorder
and gate cannot drift. Still no network and no calendar calls: which
calendars are required remains the operator's input at scan time, and real
calendar names belong only in local working snapshots, never in this repo.
Tests: `tests/test_calendar_snapshot_recorder.py` (init/force, duplicate/
replace, atomic-and-untouched refusals, naive datetimes, bad counts, check
exits incl. exactly-at-max-age, status).

## Morning gate (added 2026-12-22, TRK-0901)

`src/morning_gate.py` is the draft-side companion: the checker judges a
snapshot, the gate judges the *words about to ship* against that snapshot.

- A clear claim ("day is clear", "nothing scheduled", "no events",
  "free day", "all clear", "no appointments/meetings", "nothing on the
  calendar", ... — the finite pattern list lives in the source) is
  ALLOWED only under COVERED coverage with `total_events == 0`.
- A numeric claim ("3 events") is ALLOWED only under COVERED coverage
  with the number equal to `total_events`; under GAPS a count is a
  partial-scan count and carries no claim.
- A draft with no calendar claims is ALLOWED regardless of coverage —
  the gate judges claims, not drafts; the coverage verdict is reported.
- Verdicts: ALLOWED 0 / BLOCKED 1 / INCOMPLETE 2. An INCOMPLETE coverage
  snapshot, an unreadable or empty draft, or a bad CLI value is
  INCOMPLETE and dominates — no verdict, never a pass.

```bash
python3 src/morning_gate.py --snapshot snap.json --draft morning-note.txt [--json] [--now ISO] [--max-age-minutes N]
sh examples/run_examples.sh   # covered+clear ALLOWED 0, gaps+clear BLOCKED 1, gaps+no-claim ALLOWED 0
```

Morning-note wiring: compose the draft, run the gate on the recorder
snapshot, and only ship when the gate returns ALLOWED. BLOCKED means
scan what is missing (or reword the claim to what coverage supports);
INCOMPLETE means no calendar claim ships from this run.
