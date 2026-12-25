# backup-verify

Verify a backup by its **artifacts**, not by its run log.

## Why

On 2026-12-25 (TRK-0909) Tritium's nightly backup exited 1: tar returned a
non-zero code on `cooper.tar.gz` and the run was reported as a partial
failure. The archive itself was intact — `tar -tzf` exited 0 over 458,878
entries, and the two prior nights' archives were also clean. The log was a
claim; the artifact was the truth, and checking it by hand took a separate
diagnosis run. This tool makes that check one command, the morning after
any backup, before anyone declares the backup good *or* bad.

## What it checks

Given a backup directory and an optional manifest of expected artifacts:

- every expected artifact exists and is at least `min_size` bytes;
- every tar archive (`.tar.gz` / `.tgz` / `.tar`, or `kind: "tar"`) is
  listable end-to-end via Python `tarfile` — the gzip stream is walked, so
  truncation and gzip corruption fail; `min_entries` sets a floor on the
  member count. `--full-read` additionally reads every member's data,
  which verifies gzip CRCs (slower; use for spot checks, not nightly on
  multi-GB archives);
- every `kind: "json"` (or auto-detected `.json`) artifact parses;
- if the manifest names a `run_log`, error lines in it are reported as
  warnings only. **Log errors + all artifacts verified = VERIFIED with a
  `log_errors_unexplained` warning** (the Dec 25 shape). A clean log never
  rescues a corrupt artifact.

With no manifest, artifacts are auto-discovered by walking the directory;
an empty directory is INCOMPLETE, never VERIFIED.

## Verdicts

| Verdict | Exit | Meaning |
|---|---|---|
| VERIFIED | 0 | Every expected artifact present, sized, and readable |
| FAILED | 1 | An artifact is missing, too small, corrupt, or unparseable |
| INCOMPLETE | 2 | The check itself could not be earned: dir/manifest missing, unparseable or empty, unknown kind, named run log absent, zero artifacts |

A definite artifact failure wins over incompleteness (both are listed);
incompleteness alone is never upgraded to a pass.

## Usage

```bash
python3 src/backup_verify.py /path/to/backup-20261225-033121 \
    --manifest examples/manifest.json [--full-read] [--json]
python3 src/backup_verify.py /path/to/backup-dir          # auto-discovery
```

Manifest shape: see `examples/manifest.json`. Paths are relative to the
backup directory.

## Tests

```bash
python3 -m pytest tests/ -q     # or: python3 -m unittest discover -s tests
```

## Field note

First field target: Tritium's `backup-20261225-033121` directory — the
Dec 25 run whose log said ERROR while `cooper.tar.gz` verified intact.
Expected: VERIFIED with the `log_errors_unexplained` warning, matching the
manual diagnosis (TRK-0909 / tritium-stacks#87).
