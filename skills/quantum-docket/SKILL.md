---
name: quantum-docket
version: 0.1.0
description: "DOCKET wishlist skill. Use to add, list, or change the status of DOCKET wishlist items (queued, approved, purchased, dropped) through quantum_docket_*. There is no delete."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_docket_add, quantum_docket_list, quantum_docket_set_status]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Docket

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

DOCKET is the shared wishlist. Three tools, all with a developer floor. **There is no delete**: to remove an item, set it to `dropped`.

## Pass

1. Run `quantum_docket_list` with `q`, category or tag before adding, so you don't add a duplicate.
2. `quantum_docket_add` adds an item. Leave out prices or account details you can't source.
3. `quantum_docket_set_status` moves an item to `queued`, `approved`, `purchased` or `dropped`.

## Do not

- Set `approved` or `purchased` on your own say-so. Approving or buying is Scotty's call, and only `purchased` records a purchase he made.
- Put card numbers, account details or other secrets in item text. The audit log keeps a digest of the parameters.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
