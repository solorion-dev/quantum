# calendar-coverage-check — refuse a calendar claim built on a partial scan

Read-only, stdlib-only Python CLI. It exists because of a recurring,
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

- `src/calendar_coverage_check.py` — the whole tool
- `tests/test_calendar_coverage_check.py` — unittest suite driving the
  real CLI in subprocesses (boundaries exactly at max age, future fetch,
  both truncated ends, duplicates, extras, naive datetimes,
  incomplete-dominates, JSON shape, human scope lines)
- `examples/covered.json`, `examples/gaps.json` — generic calendars only
