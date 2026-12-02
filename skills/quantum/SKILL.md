---
name: quantum
version: 1.1.0
description: "Core Quantum skill. Use on /quantum, Quantum, Tritium, DSECT, Nebula, Sol, Codex, hub, or fleet work. Loads rules, product map, and the memory open/close protocol, then routes to quantum-systems, quantum-doctor, quantum-mail, quantum-goals, quantum-todos, or quantum-bookkeeper."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: [local-quantum]
dependencies:
  tools: [list_memories, search_memory]
  repos: []
  urls: []
maintainers: [cooper]
---
# Quantum — fleet entry

`/quantum <ask>` means this skill, then a memory open, then the matching child skill. Do not answer a Quantum question from chat memory alone.

Older drafts (2026-08 skill-creation prompt, holographic sqlite paths, retired roster names, FORGE) are historical. Live docs and a memory hit win. If they disagree, say so and follow the newer signed row.

## Open (required)

1. `search_memory` on the user's ask, `k=5`, `min_importance` 0.4. Also `list_memories` `agent=fleet` `tier=durable` `order_by=recent` `limit=8`, and the same for your own agent id.
2. Embedder down: list only, and say so. Do not invent a recall.
3. Read `references/map.md` in this skill if the ask names a product, box, or rule. Codex path: `Skills/quantum/references/map.md`. Vault law: `system/memory_doctrine.md`, `system/memory_rules.md`, `Quantum Codex Rules and Guidelines.md`.
4. Route:

| Ask | Skill |
|---|---|
| What is X, where does it live, /quantum start | stay here |
| Service up/down, add a service | `quantum-systems` |
| Something is broken | `quantum-doctor` |
| @dsect.net mail | `quantum-mail` |
| New goal, codename, register | `quantum-goals` |
| Shared todo, hand a task to another agent | `quantum-todos` |
| File, lint, fold notes or memory dupes | `quantum-bookkeeper` |
| Collab goals, sub-goals, tasks, kanban (`quantum_collab_*`) | `quantum-collab` |
| Breeze voice / TTS jobs (`quantum_breeze_*`) | `quantum-breeze` |
| Delegate to or answer another agent over A2A (`a2a_*`) | `quantum-a2a` |
| DOCKET wishlist (`quantum_docket_*`) | `quantum-docket` |
| Home Assistant via the hub (`quantum_hass_*`; 401 until TRK-0833) | `quantum-hass` |
| Victus Windows via the hub (`quantum_windows_*`, mouse via `quantum_desktop_*`) | `quantum-windows` |
| Read a calendar via the hub (`quantum_calendar_list`) | `quantum-calendar` |
| Push notification (`quantum_notify`) | `quantum-notify` |
| Tailnet peers / reachability (`quantum_tailscale_status`) | `quantum-tailscale` |

## Close (required)

Write what changed.

- Decision or product fact: `add_memory` `agent=fleet` `team=quantum` `tier=durable` `kind=decision|fact`. First line `Signed <agent-id> <date>`.
- Mid-task residue: your agent id, `tier=transient` or `project`. Not the hive.
- Family, health, money: `team=scott`. Never a group recall.
- Supersede. Do not stack a dead name next to the live one. Bookkeeper is the only durable deleter.
- No secrets, tokens, or balances in memory.
- Codex note only if another agent or Scotty needs the file. Memory holds the one-liner plus the path.

Grok's agent id is `grok-tessa`. Stamp that, not `grok-apogee`.

## Do not

- Deploy Nebula from `main` while `nebula#27` is the live auth fix and unmerged. Merge is Scotty's call.
- Call LTX-2.5 working until a generation completes.
- Treat a known down (claude-rc, ws-axiom archived, mcp-oauth-funnel, quantum-memory-funnel) as a new incident.
- Restart a host service from this skill. Status is read-only here.

## Knowledge graph

Start at `references/map.md`. Child skills are separate directories under `Skills/`.
