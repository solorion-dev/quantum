# heavy-start-gate

Pre-flight refusal for heavy starts on Tritium — the 2026-11-01 gate as code.

On 2026-11-01 a heavy first boot into a swap-pinned Tritium cascaded to load
135, a starved cloudflared (~20 min 1033 outage), an OOM kill, and fleet-wide
timeouts. AGENTS.md has carried the rule ever since: before starting or
restarting any service expected to take >2 GiB RAM, check `free -h` + `uptime`
and STOP when swap is ≥90% used OR MemAvailable < 4 GiB OR load1 > 20. A rule
in prose gets skipped under pressure (on 2026-11-25 a `;`-chained preflight
REFUSED and the restart ran anyway). This tool makes the verdict mechanical —
and the standing discipline is unchanged: run the gate as a **separate step**,
read its verdict, and only then compose the start command. Never `gate; start`.

## Verdicts

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | PASS | No leg trips; the start may proceed (this gate only) |
| 1 | REFUSE | ≥1 leg trips — each reason is named |
| 2 | INCOMPLETE | Input missing/unparseable/negative/inconsistent, or usage error — never a PASS |

Thresholds are **tool-owned** (swap ≥90%, MemAvailable <4096 MiB, load1 >20).
Snapshot keys attempting to override them (`swap_max_pct`, `mem_min_mib`,
`load1_max`, `thresholds`) are reported in `ignored_keys` and never honoured.
An optional job estimate (`job_mib` / `--job-mib`) also refuses when the job
alone exceeds MemAvailable.

## Run it

```bash
# operator snapshot (produced on Tritium, e.g. from `free -m` + /proc/loadavg)
python3 src/heavy_start_gate.py snapshot.json [--job-mib 3072] [--json]

# saved /proc files from the target host
python3 src/heavy_start_gate.py --meminfo meminfo.txt --loadavg loadavg.txt

# on the target host itself only
python3 src/heavy_start_gate.py --live

python3 examples/../src/heavy_start_gate.py examples/pass.json              # PASS, exit 0
python3 src/heavy_start_gate.py examples/refuse-swap-full.json             # REFUSE, exit 1
python3 -m unittest discover -s tests                                      # suite
```

Snapshot JSON fields: `mem_available_mib`, `swap_total_mib`, and
`swap_used_mib` (or `swap_free_mib`, from which used is derived), `load1`,
optional `job_mib`. Read-only, stdlib-only, no network calls.

## Origin / field note

Built 2026-12-02 (TRK-0830). First field run the same day, against Tritium's
live `/proc` values (swap 8,191/8,191 MiB = 100%, MemAvailable 28,896 MiB,
load1 0.68): **REFUSE** on the swap leg alone — the same verdict that correctly
keeps the finished Soliloquy rebuild (TRK-0827) undeployed until stale swap
residents are retired.

## swap-census — who is resident in swap?

The gate says REFUSE when swap is pinned; it cannot say *what* is in
swap. `src/swap_census.py` is the companion census (built 2026-12-03):
a read-only ranking of per-process swap so a REFUSE comes with the
pick-list — largest non-protected residents first (idle daemons first,
then Scotty's call on the big hogs, per the AGENTS.md pick-list). It
ranks only: it never kills, signals, or renices anything.

Fleet lifelines — names containing `cloudflared`, `tailscaled`,
`hub-api`, or `dsect-hub` (the OOMScoreAdjust=-800 processes) — are
labelled `protected` in JSON and
`[PROTECTED — lifeline, Scotty's call only]` in human output. They
still count in every total; the label exists so the pick-list never
silently suggests retiring a lifeline.

```bash
# operator snapshot: a JSON list of {pid, name, swap_kib[, cmdline, user]}
# records, or an object with a "processes" list of the same
python3 src/swap_census.py --snapshot census.json [--limit 10] [--json]

# a saved /proc tree from the target host
python3 src/swap_census.py --proc-root /path/to/proc

# on the target host itself only
python3 src/swap_census.py --live

python3 src/swap_census.py --snapshot examples/census.json   # CENSUS, exit 0
```

Exactly one source is required; conflicting/missing source is a usage
error (exit 2, no verdict line). Verdicts: **CENSUS** exit 0 (including
the legitimate all-zero-swap census: residents list empty, total 0) /
**INCOMPLETE** exit 2 (malformed snapshot, duplicate pids, negative
swap, empty process list, or a proc-root with zero readable entries).
There is no exit 1 — a census is a measurement, not a refusal; the
gate owns refusal. Numeric proc entries whose `status` is
missing/unreadable are skipped and counted in `skipped`; non-numeric
entries are ignored. Processes with zero swap count in
`processes_seen` but are excluded from the resident list and the
groups (groups aggregate resident processes by name). `--json` always
carries the full resident list and groups; `--limit N` (default 10)
bounds only the human output. JSON carries no timestamps, so output
is deterministic.

## swap-census `--gate` — census + gate in one pass (TRK-0858)

`--gate` runs the census **and** the heavy-start gate in a single
invocation, so a REFUSE arrives with its pick-list already attached —
no second command, and no way to chain past the refusal without seeing
what is resident. The gate verdict comes from
`heavy_start_gate.evaluate`, imported by `swap_census.py`; the
thresholds are never reimplemented in the census, and snapshot
threshold-override keys are ignored exactly as the gate ignores them
(they surface in `ignored_keys`).

Gate data comes from **exactly one** source:

- **Embedded** — an object-form census snapshot (`--snapshot`) whose
  top level also carries gate fields: `mem_available_mib`,
  `swap_total_mib`, `swap_used_mib` (or `swap_free_mib`), `load1`,
  optional `job_mib`.
- **`--gate-file PATH`** — a separate gate snapshot JSON object with
  the same fields. Usable with any census source (`--snapshot`,
  `--proc-root`, or `--live`).

Specifying both embedded fields and `--gate-file` is ambiguous, and
yielding gate data from neither is a gap: both are **INCOMPLETE**
(exit 2). `--job-mib N` in gate mode sets/overrides `job_mib` in the
gate data (the operator flag wins, mirroring the gate's own CLI); a
negative value is INCOMPLETE. `--gate-file` and `--job-mib` require
`--gate` (usage error, exit 2, no verdict line).

```bash
python3 src/swap_census.py --snapshot examples/census-gate-refuse.json --gate   # REFUSE, exit 1, pick-list attached
python3 src/swap_census.py --proc-root /path/to/proc --gate --gate-file gate.json [--job-mib 3072] [--json]
```

| Combined verdict | Exit | Meaning |
|---|---|---|
| PASS | 0 | Gate passes; the census is still reported in full |
| REFUSE | 1 | ≥1 gate leg trips; each reason is named, census pick-list attached |
| INCOMPLETE | 2 | Census-side *or* gate-side input missing/unparseable/negative/inconsistent, gate data missing or ambiguous, or the gate module unavailable |

**Incompleteness dominates:** if either side is incomplete the
combined verdict is INCOMPLETE (exit 2) — even when the gate data
would have REFUSED and even when the census alone would have been a
clean CENSUS. An INCOMPLETE is never upgraded to a verdict, the same
discipline as the settle-check / proof-check siblings.

Human output in gate mode: `VERDICT: PASS` or `VERDICT: REFUSE`, then
the gate summary line (`swap_used_pct` / `mem_available_mib` /
`load1`) and one `REFUSE: <reason>` line per gate reason, then the
census body (without its duplicate `VERDICT: CENSUS` line). JSON
output in gate mode is
`{"verdict": "PASS"|"REFUSE", "gate": <evaluate() result>, "census": <census>}`;
an INCOMPLETE in gate mode prints `VERDICT: INCOMPLETE — <error>` and,
with `--json`, the INCOMPLETE JSON object. Without `--gate`, behaviour
is unchanged: embedded gate fields on a snapshot are simply ignored
and the census reports CENSUS exit 0 as before.
