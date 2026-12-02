# hub-catalogue-guard

Read-only, stdlib-only Python 3.10+ checker that diffs two hub tool
catalogue snapshots — a **base** (usually `main`) and a **candidate**
(usually a PR branch) — and fails when the candidate silently drops
tools the base has. It makes no network calls; snapshots are
operator-produced.

## Why it exists

Two failures motivated this tool:

- **2026-11-13 — hub-api PR #133.** The branch was cut before a tools
  deploy, so merging it would have silently deregistered
  `quantum_skills_list`, `quantum_skills_find`, and `quantum_skills_get`
  — while GitHub showed the PR clean and mergeable. Nothing in the
  normal review flow diffed the tool catalogue. This tool is that diff.
- **2026-11-20 — the 142 settlement.** The hub catalogue count was
  settled at exactly **142 TOOL_DEFS**, with the six `a2a_*` tools
  **inside** the 142. A competing claim of 150 was read at the time as
  double-counting them. On 2026-12-02 it was re-read as the gateway
  `tools/list` layer instead (see *Which number is which*).
  Lesson encoded here: duplicate names inside one snapshot make any
  count unreliable, so duplicates are an `INCOMPLETE` verdict, never
  silently deduplicated.

## Which number is which (verified 2026-12-02)

Three layers get quoted as "the catalogue count". Always say which layer a number comes from.

| Layer | What it counts | Value | Status |
|---|---|---|---|
| `TOOL_DEFS` | Hub entries in `lib/mcp-handlers.js` | **142** on hub-api `main` @ `6499bab` (136 `quantum_*` + 6 `a2a_*`; 2 viewer / 133 developer / 7 admin) | **Verified**: this guard returns base 142 with no duplicates, and a direct parse agrees |
| Gateway `tools/list` (code) | `TOOL_DEFS` + `DEV_TOOL_DEFS` (4 `dev_*`, admin) + proxied `memory_*` (as many as the Memory server lists) | 146 + however many memory tools are listed; 152 if Memory lists 6 | Derived from code; the memory part is runtime-dependent |
| Gateway `tools/list` (live) | What an admin key sees on the deployed hub | **150** reported by Cooper's Nov 28 assessment (134 `quantum_*`, 6 `memory_*`, 6 `a2a_*`, 4 `dev_*`, no duplicates) | **Not re-verified here** (no live call). 134 vs `main`'s 136 suggests the deployed hub may predate the latest `main` tool commit; unconfirmed |

So "142" and "150" are both plausible, for different layers. 150 isn't necessarily a double count of `a2a_*`. It is consistent with a gateway list that adds `memory_*` and `dev_*` on top of `TOOL_DEFS`.

**"148 after #133" is not reproducible** against current code:

| Candidate | Guard result vs `main` @ `6499bab` |
|---|---|
| hub-api PR #133 head (`feat/hub-016-command-hub`) as-is | `DEREGISTER`: base 142, candidate 145, +10 / −7. It drops `quantum_skills_{list,find,get}`, `quantum_android_{list_tools,call}` and `quantum_desktop_{list_tools,call}` |
| #133 rebased with nothing dropped (arithmetic) | 142 + 10 = 152 `TOOL_DEFS` |
| hub-api PR #134 head (`worker/cooper/command-board-tools`) as-is | `DEREGISTER`: base 142, candidate 142, +4 / −4. It drops the android and desktop pairs, adds `quantum_board_*` |

Neither PR can merge without a rebase and a `SAFE` re-run. Any doc (for example an `AGENTS.md`) that says "148 after #133" should drop the figure, or re-derive it after the rebase. Snapshots were read from git (`git show <ref>:lib/mcp-handlers.js`) on 2026-12-02.

## Usage

```bash
python3 src/hub_catalogue_guard.py \
  --base <snapshot> --candidate <snapshot> \
  [--allow-removal <file>] [--allow <name> ...] [--json]
```

## Producing snapshots (operator step — the tool never fetches)

The tool only reads files you hand it. Produce a snapshot per ref by
either:

1. **Reading TOOL_DEFS from source:** read `lib/mcp-handlers.js` (the
   file that defines `TOOL_DEFS`) on each ref — e.g. via the hub bridge
   `read_file` for the branch and for `main` — and save each read to a
   local file. The guard extracts `name: 'x'` / `name: "x"` entries
   only **after** the first `TOOL_DEFS` occurrence.
2. **Capturing a tools/list response:** save a captured MCP
   `tools/list` response (or its `result.tools` payload) as JSON.

Accepted snapshot shapes:

- JSON: a list of strings; an object with a `tools` list (entries are
  strings or objects with `name`); a tools/list-shaped object
  `{"result": {"tools": [...]}}`; or an object with a `TOOL_DEFS` list
  in either shape.
- JS/text: if the text contains `TOOL_DEFS`, name entries are extracted
  after its first occurrence only. Otherwise, for plain `.txt`, one
  tool name per non-empty, non-comment (`#`) line. JS without
  `TOOL_DEFS` is unparseable.

Tool names are case-sensitive exact strings.

## Verdicts and exit codes

| Exit | Verdict       | Meaning |
|------|---------------|---------|
| 0    | `SAFE`        | Candidate removes nothing, or every removal is allowlisted. Additions are reported, never a failure |
| 1    | `DEREGISTER`  | Candidate is missing at least one non-allowlisted base tool; each missing name is reported |
| 2    | `INCOMPLETE`  | Either input missing/unreadable/unparseable, either snapshot empty (zero tools), or duplicate names within one snapshot |

Allowlisting: `--allow-removal <file>` (JSON list of strings, or one
name per line) plus repeatable `--allow <name>`. Allowlisted removals
are reported separately as `allowed_removals` and do not fail. An
allowlist entry that matches nothing removed is reported as a
`stale_allowance` warning and does not change the verdict.

Human output is a verdict line, a counts line (`base N, candidate M,
added A, removed R, allowed X`), and one sorted line per
removed/added/allowed tool. `--json` emits `verdict`, `counts`,
`added[]`, `removed[]`, `allowed_removals[]`, `stale_allowances[]`,
plus `duplicates`/`errors` as applicable.

Exit 2 is overloaded, as in the sibling tools: an argparse usage error
also exits 2 but prints a usage message and **no verdict line** — that
is how you tell it from an `INCOMPLETE` verdict. A checker that parses
nothing must never say SAFE.

## PR-review workflow

Every hub-api PR review diffs the branch catalogue against `main`
with this tool before merge:

1. Produce the base snapshot from `main` and the candidate snapshot
   from the PR branch (see above).
2. Run the guard. `SAFE` (exit 0) clears the catalogue check.
3. `DEREGISTER` (exit 1) blocks the merge until each removal is either
   restored or deliberately allowlisted with a reason recorded on the
   PR. A branch cut before a tools deploy is the classic cause —
   rebase or cherry-pick the missing tools instead of merging the gap.
4. `INCOMPLETE` (exit 2) means no verdict exists: fix the snapshot
   (missing file, empty parse, duplicates) and re-run. Never record
   it as SAFE.

## Worked example

Using the shipped `examples/`:

```bash
cd tools/hub-catalogue-guard

# base + one added tool -> SAFE, exit 0
python3 src/hub_catalogue_guard.py \
  --base examples/base.json --candidate examples/candidate-safe.json

# base minus the three skills tools (the PR #133 shape)
# -> DEREGISTER, exit 1, naming exactly those three
python3 src/hub_catalogue_guard.py \
  --base examples/base.json --candidate examples/candidate-deregister.json

# allowlist one deliberate removal from the deregister candidate
python3 src/hub_catalogue_guard.py \
  --base examples/base.json --candidate examples/candidate-deregister.json \
  --allow quantum_skills_list --allow quantum_skills_find \
  --allow quantum_skills_get
# -> SAFE, exit 0, all three reported under allowed_removals
```

## Tests

```bash
python3 -m pytest tests/ -q   # 23 tests, subprocess-driven
```

The suite covers every snapshot shape, the PR #133 fixture, allowlist
and stale-allowance behaviour, duplicates, empty/missing/unparseable
inputs, case sensitivity, the read-only guarantee (input bytes and
mtimes pinned unchanged), and the `--json` shape.
