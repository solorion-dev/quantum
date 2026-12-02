---
name: quantum-notify
version: 0.1.0
description: "Push notification skill. Use quantum_notify to send a push notification via the on-host ntfy server for build completions, alerts and reminders. Not a chat channel."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_notify]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Notify

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

`quantum_notify` (developer floor, audited) sends a push through the ntfy server on Tritium.

## Use for

- A build or long job finishing, or failing.
- An alert a human needs to see soon.
- A reminder somebody asked for.

## Do not

- Use it as chat, or for anything that needs a reply. Use mail (`quantum-mail`) or A2A (`quantum-a2a`) for that.
- Put secrets, tokens, codes or personal details in the title or body. Notifications show on lock screens.
- Send in loops. One notification per event.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
