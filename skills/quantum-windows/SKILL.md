---
name: quantum-windows
version: 0.1.0
description: "Victus Windows via the hub. Use for quantum_windows_* (shell, PowerShell, files, processes, launch, screenshot, clipboard, keys) on the Victus Windows side, and to choose between that route and quantum_desktop_* when the mouse is needed."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_windows_system_info, quantum_windows_command, quantum_windows_run_script, quantum_windows_list_dir, quantum_windows_read_file, quantum_windows_write_file, quantum_windows_list_processes, quantum_windows_kill_process, quantum_windows_launch, quantum_windows_screenshot, quantum_windows_active_window, quantum_windows_clipboard_get, quantum_windows_clipboard_set, quantum_windows_type_text, quantum_windows_key_press, quantum_desktop_list_tools, quantum_desktop_call]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Windows (Victus)

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

The 15 `quantum_windows_*` tools (developer floor) proxy the authenticated Victus Windows MCP server ("Server A"). It's stateless and has **no mouse tools**. The path preference map is in hub-api `docs/device-connectors.md`.

## Route

1. **Default: `quantum_windows_*`.** Use it for system info, `cmd` and PowerShell, files, processes, launch, screenshot, active window, clipboard, typing and key presses.
2. **Only for the mouse or window focus: `quantum_desktop_list_tools` then `quantum_desktop_call`** ("Server B"). It runs without auth today, and a dropped stream retries once, so a mutating call can run twice. Check the result before you repeat anything.
3. Don't use direct connectors to either server for routine work. They skip the hub's audit.

## Pass

1. Start with `quantum_windows_system_info`. A `victus_unreachable` error means the laptop is off, asleep or booted into Ubuntu. Stop and say so.
2. Read before you write: `list_dir`, `read_file`, `list_processes`.
3. `kill_process` is destructive. Name the pid or image, and only kill something the task asked for.
4. `screenshot` returns a base64 PNG. Don't save it anywhere shared unless the task asks you to.

## Do not

- Type or paste secrets with `type_text`, `clipboard_set` or `key_press`.
- Run the same action through both servers "to be sure".

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
