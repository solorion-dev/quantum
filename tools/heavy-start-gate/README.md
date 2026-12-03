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
