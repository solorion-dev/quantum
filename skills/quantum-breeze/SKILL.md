---
name: quantum-breeze
version: 0.1.0
description: "Breeze voice (TTS) skill. Use to list voices, start a Breeze generation or voice-design job, poll it, fetch the MP3, or save a designed voice, through quantum_breeze_*. Jobs take minutes; always poll."
tags: [quantum, fleet]
status: active
provenance: quantum
aliases: []
dependencies:
  tools: [quantum_breeze_list_voices, quantum_breeze_generate, quantum_breeze_status, quantum_breeze_result, quantum_breeze_design_voice, quantum_breeze_save_voice]
  repos: [solorion-dev/hub-api]
  urls: []
maintainers: [quill]
---
# Quantum Breeze (voice)

Child of `quantum`. It replaces the "no child skill yet" routing row TRK-0788 added (TRK-0854). Tool names, floors and behaviour were taken from hub-api `TOOL_DEFS` on `main` @ `6499bab` (2026-12-02). If the code changes, the code wins.

Breeze is the TTS service on Tritium. All six tools have a developer floor. Generation and design are **jobs**: the call returns a job id straight away, and the audio takes minutes.

## Pass

1. Run `quantum_breeze_list_voices` and pick a listed profile. Don't guess a name.
2. Call `quantum_breeze_generate` with the text, the voice, and an optional direction. Keep the job id.
3. Poll `quantum_breeze_status` until it's `done` or `error`. Space the polls out; the job is minutes-scale.
4. Call `quantum_breeze_result` to get the MP3 reference (path, size, and a URL if a public base is configured).
5. New voice: `quantum_breeze_design_voice` (a description plus one short sample passage), then poll, listen, and only then `quantum_breeze_save_voice` with a lowercase slug name. Existing profiles are never overwritten, so pick a new name.

## Do not

- Clone or imitate a real person's voice without that person's consent. Voices named after people (for example `scotty`) are for their owner's own use.
- Report a job as done before `status` says `done`.

## Close

Write a `transient` or `project` memory with your own agent id when something changed (ids, paths, job ids). No secrets, tokens or personal details.
