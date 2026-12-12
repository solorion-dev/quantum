# disk-write-guard — refuse a write into a barred filesystem

Read-only, stdlib-only Python CLI encoding Scotty's Tritium disk rules
(set Oct 7–10, 2026) as a pre-write gate. The rules existed as memory
and an Oct 9, 2026 issue spec; until now nothing enforced them at the
moment a write was about to land. Built 2026-12-12 (TRK-0879), sibling
of `tools/heavy-start-gate/` (RAM/swap/load) and
`tools/nebula-vram-guard/` (GPU) — this one owns disk.

## The rules (tool-owned thresholds)

Judged on the **projected** state — current used + `--planned-bytes` —
so a write that would carry a filesystem across a line is judged as if
it already had. Percentages are always computed from bytes with exact
integer arithmetic; percent fields in a snapshot are never trusted.

- **≥95% projected → REFUSE.** Once any filesystem hits 95% full it is
  barred from new additions; the 5% buffer is mandatory. No flag
  bypasses this hard stop.
- **Planned bytes over known free bytes → REFUSE.**
- **Root/boot mount >70% projected → REFUSE**, unless `--root-necessary`
  is given explicitly. That flag waives only the root leg — never the
  95% stop, never insufficient free space. Exactly 70% is allowed
  (the rule is *over* 70%).
- **`--strict`** additionally refuses a projected ≥90%.
- **Warnings** (still ALLOW unless a leg refuses): ≥85% warning,
  ≥90% urgent. Every verdict also reports current vs projected percent
  and `headroom_to_95_bytes` — bytes from the projected state to the
  first byte count that trips the hard stop.

## The discipline that makes it a gate

The gate and the write are **separate steps** (Nov 27, 2026 corollary,
from the heavy-start gate): run the gate, READ the verdict, and only
then compose the write command — or condition it on the exit code
(`gate && write`). Never `gate; write`, and never chain them so the
write runs regardless: a refusal you chain past is decoration.

## Usage

Exactly one input source, plus a required `--target`:

```bash
# Operator snapshot (e.g. produced on Tritium, judged anywhere)
python3 src/disk_write_guard.py --snapshot snapshot.json \
    --target /mnt/fast/models --planned-bytes 20000000000

# Live, only valid on the target host itself (shutil.disk_usage)
python3 src/disk_write_guard.py --live / /mnt/fast /mnt/ssd \
    --target /mnt/fast/models --planned-bytes 20000000000 --json

python3 src/disk_write_guard.py --snapshot examples/snapshot.json --target /mnt/fast/models   # ALLOW, exit 0
python3 src/disk_write_guard.py --snapshot examples/refuse-95.json --target /mnt/fast/models  # REFUSE, exit 1
python3 -m unittest discover -s tests
```

Snapshot JSON: a list of filesystems, or an object with a
`"filesystems"` list. Each entry: `mount`, `total_bytes`, `used_bytes`,
optional `free_bytes` (integers; anything else is INCOMPLETE). In
`--live` mode the mount label is the path as given.

`--target` resolution: exact mount match first, else the longest
mount-prefix match on path boundaries — `/mnt/fastx` does not match
`/mnt/fast`, and root `/` matches every absolute path. No match is
INCOMPLETE, never a guess. `--root-mount` overrides which mount counts
as the boot/root drive (default `/`).

## Exit discipline

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | ALLOW | No leg trips (warnings may still be named; this gate only) |
| 1 | REFUSE | ≥1 leg trips, each reason named — pick another drive or free space first |
| 2 | INCOMPLETE | Missing/unparseable snapshot, zero filesystems, duplicate mounts, non-positive total, negative used, used > total, bad planned-bytes, live path error, both/neither source, no target match — never an ALLOW |

Incompleteness dominates: a broken sibling entry makes the whole run
INCOMPLETE even when the target itself would refuse, because a snapshot
that cannot be trusted cannot ground a verdict either way.

The tool is read-only: no network, and it never writes or deletes
anything. Freeing space, moving data, or pruning stays an operator
decision under the standing disk rules — the gate only says whether
this write may land here.
