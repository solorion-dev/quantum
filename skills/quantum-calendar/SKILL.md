---
name: quantum-calendar
version: 0.1.0
description: "Hub calendar read skill. Use quantum_calendar_list to read events on a Google Calendar in a time window (default now to +7 days). Read-only; it cannot create or change events."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_calendar_list]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Calendar

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

`quantum_calendar_list` (developer floor, read-only) lists events on a Google Calendar in a time window. The default window is now to +7 days. It needs the hub's `HUB_GOOGLE_*` configuration; if that's missing, the call fails, so report the error as it came back.

## Pass

1. Give a calendar and a window. Use ISO times with an explicit offset, and report times in the reader's time zone with a label.
2. Summarise titles and times. Leave out attendee emails, phone numbers and private notes unless the person who owns the calendar asked for them.

This tool can't create, move or delete events. Those changes need the owner's calendar tools and the owner's approval.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
