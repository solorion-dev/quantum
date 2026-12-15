# tool-discoverability-audit

A tool is not done until the fleet can find it (Scotty, Nov 13, 2026:
"If an agent can use it, it should be able to know it can use it").
Until now that rule was enforced by memory and one backfill arc. This
read-only, stdlib-only CLI enforces it mechanically.

It compares a tools inventory — a local directory (`--tools-root`) or
an operator-produced snapshot of a remote `tools/` listing
(`--tools-snapshot`, see `examples/tools-snapshot.json`) — against a
skills root and an optional routing file. A tool is discoverable only
when `local-<tool>/SKILL.md` (or an explicit `--alias TOOL=SKILL`)
exists **and names the tool as a whole token**, or the routing file
names it. Substrings do not count: `alpha-check` does not cover
`alpha`. A skill folder that never mentions its tool is a
`skill_silent` gap, not coverage. Missing `README.md` is a gap when
known; a snapshot that does not state `has_readme` warns instead of
guessing. `--exclude NAME` is reported, never silent, and excluding
or aliasing a tool not in the inventory is INCOMPLETE.

Verdicts: `DISCOVERABLE` 0, `GAPS` 1, `INCOMPLETE` 2 (empty or
duplicate inventory, malformed snapshot, missing roots — no verdict,
never a pass). No network calls; writes nothing. Scope honesty: a
mention proves findability, not that the skill is good.

```bash
python3 src/tool_discoverability_audit.py --tools-root tools \
  --skills-root ~/workspace/custom-skills \
  --routing ~/workspace/custom-skills/local-quantum/SKILL.md
python3 src/tool_discoverability_audit.py \
  --tools-snapshot examples/tools-snapshot.json \
  --skills-root ~/workspace/custom-skills --json
python3 -m unittest discover -s tests
```

Canonical home: `tools/tool-discoverability-audit/` in the quantum
monorepo. Discoverability skill: `local-tool-discoverability-audit`
(shipped in the same build, per the rule this tool enforces).
