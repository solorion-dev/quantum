#!/bin/sh
# Morning-gate examples, run from tools/calendar-coverage-check/
# covered + clear draft -> ALLOWED exit 0
python3 src/morning_gate.py --snapshot examples/covered.json --draft examples/draft-clear.txt --now 2026-01-15T12:00:00+00:00
# gaps + clear draft -> BLOCKED exit 1
python3 src/morning_gate.py --snapshot examples/gaps.json --draft examples/draft-clear.txt --now 2026-01-15T12:00:00+00:00
# gaps + no-claim draft -> ALLOWED exit 0 (gate judges claims, not drafts)
python3 src/morning_gate.py --snapshot examples/gaps.json --draft examples/draft-no-claim.txt --now 2026-01-15T12:00:00+00:00
