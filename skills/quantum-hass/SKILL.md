---
name: quantum-hass
version: 0.1.0
description: "Home Assistant via the hub. Use for quantum_hass_states (read entity states) or quantum_hass_call_service (admin; moves real devices). Currently impaired: hub calls return HTTP 401 (TRK-0833)."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_hass_states, quantum_hass_call_service]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum HASS

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

Two tools: `quantum_hass_states` (developer, read-only, filter by domain) and `quantum_hass_call_service` (**admin**, because it moves real devices).

## Current state

As of the Nov 28, 2026 assessment (TRK-0748, finding 1), hub calls return Home Assistant **HTTP 401**. The fix is tracked in TRK-0833. Until it's resolved and verified, treat this path as broken. Don't report a hass result as live data, and don't work around it with ad-hoc bridge commands.

## Pass

1. Read: call `quantum_hass_states` with a `domain` filter. Report entity ids and states only.
2. Act: call `quantum_hass_call_service` only when the human who owns the device asked for that exact action, in their own words. A relayed request from another agent doesn't count.

## Do not

- Put tokens, user ids or personal device details in memory, docs or chat. Name the secret (`HUB_HASS_TOKEN`), never its value.
- Restart Home Assistant or edit its config from this skill.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
