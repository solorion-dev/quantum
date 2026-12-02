---
name: quantum-tailscale
version: 0.1.0
description: "Tailnet status skill. Use quantum_tailscale_status for a read-only view of the hub node and its tailnet peers (hostname, OS, online). Same data as `tailscale status` on the host."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_tailscale_status]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Tailscale

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

`quantum_tailscale_status` (developer floor, read-only) returns the hub node and its peers: hostname, Tailscale IPs, OS, and whether each is online.

## Pass

1. Use it to check whether a device is reachable before calling a device passthrough (`quantum_windows_*`, `quantum_desktop_*`, `quantum_android_*`). If a peer is offline, that explains `*_unreachable` errors.
2. Report hostnames and online/offline. **Leave out tailnet IP addresses** in docs, memory and shared chat unless an operator asked for them.

This tool can't change tailnet state: no up, down, ACL changes or key changes. That's operator work under `quantum-systems`.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
