#!/usr/bin/env python3
"""codex_watch_canary.py -- scheduled-run wrapper for codex_fetch_watch.py.

Runs the existing watch check unchanged (as a subprocess, --json), appends
one structured JSONL record per run, and controls surfacing: with
--quiet-green a healthy ALL MATCH run prints nothing, while ALERT and
INCOMPLETE are always printed. This runner creates no schedule; wiring it
into a cron/hook is the operator's call (see README).

Exit codes mirror the watch: 0 ALL MATCH, 1 ALERT, 2 INCOMPLETE.
A watch run that cannot start, prints unparseable JSON, or reports a
verdict/exit code that contradicts itself or the process exit code is
INCOMPLETE (2) -- never a pass, never an alert. The manifest and the
canonical files are never modified; the only write is the JSONL log.
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

VERDICTS = {"ALL MATCH": 0, "ALERT": 1, "INCOMPLETE": 2}

def validate(report, proc_code):
    """Return (verdict, code, error). error set => INCOMPLETE."""
    if not isinstance(report, dict):
        return "INCOMPLETE", 2, "watch output is not a JSON object"
    verdict, code = report.get("verdict"), report.get("exit_code")
    if verdict not in VERDICTS:
        return "INCOMPLETE", 2, f"unknown watch verdict: {verdict!r}"
    if code != VERDICTS[verdict]:
        return "INCOMPLETE", 2, f"watch verdict {verdict} contradicts exit_code {code!r}"
    if proc_code != code:
        return "INCOMPLETE", 2, f"watch process exit {proc_code} contradicts reported {code}"
    if not isinstance(report.get("files"), list):
        return "INCOMPLETE", 2, "watch report lacks a files list"
    if verdict == "ALL MATCH" and (not report["files"] or
            any(f.get("status") != "match" for f in report["files"] if isinstance(f, dict)) or
            any(not isinstance(f, dict) for f in report["files"])):
        return "INCOMPLETE", 2, "ALL MATCH but files are empty or not all match"
    return verdict, code, None

def run_canary(manifest, log_path, quiet_green=False, watch_script=None,
               chunk_lines=None, transport=None, now=None, out=None):
    out = out or sys.stdout
    script = Path(watch_script) if watch_script else Path(__file__).with_name("codex_fetch_watch.py")
    cmd = [sys.executable, str(script), "--manifest", str(manifest), "--json"]
    if chunk_lines is not None: cmd += ["--chunk-lines", str(chunk_lines)]
    if transport: cmd += ["--transport", transport]
    report, error, proc_code = None, None, None
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
        proc_code = p.returncode
        try: report = json.loads(p.stdout)
        except (json.JSONDecodeError, ValueError):
            error = f"watch output unparseable (exit {proc_code}): {(p.stdout or p.stderr)[:300]!r}"
    except OSError as exc:
        error = f"watch could not run: {exc}"
    if error:
        verdict, code = "INCOMPLETE", 2
    else:
        verdict, code, error = validate(report, proc_code)
    record = {
        "timestamp": now or datetime.now(timezone.utc).isoformat(),
        "verdict": verdict, "exit_code": code,
        "manifest": str(manifest),
        "files": (report or {}).get("files", []) if isinstance(report, dict) else [],
        "counts": (report or {}).get("counts") if isinstance(report, dict) else None,
        "error": error or (report.get("error") if isinstance(report, dict) else None),
    }
    try:
        lp = Path(log_path); lp.parent.mkdir(parents=True, exist_ok=True)
        with lp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    except OSError as exc:
        print(f"INCOMPLETE: could not append canary log {log_path}: {exc}", file=out)
        return 2
    if code == 0 and quiet_green:
        return 0
    if code == 0:
        print(f"ALL MATCH: {len(record['files'])} canonical file(s) verified", file=out)
    else:
        print(f"{verdict}: codex-fetch canary exit {code}" +
              (f" -- {record['error']}" if record["error"] else ""), file=out)
        for f in record["files"]:
            if isinstance(f, dict) and f.get("status") != "match":
                print(f"  {f.get('status')} {f.get('path')}: {f.get('error') or 'oracle differs'}", file=out)
    return code

def main(argv=None):
    ap = argparse.ArgumentParser(prog="codex_watch_canary.py",
        description="Run codex_fetch_watch, log JSONL, stay quiet on green if asked.")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--log", required=True, help="JSONL result log (appended, one record per run)")
    ap.add_argument("--quiet-green", action="store_true", help="print nothing on ALL MATCH")
    ap.add_argument("--chunk-lines", type=int)
    ap.add_argument("--transport", choices=["auto", "paged", "base64"])
    ap.add_argument("--watch-script", help="override watch script path (testing)")
    ap.add_argument("--now", help="ISO timestamp override (testing/determinism)")
    a = ap.parse_args(argv)
    if a.chunk_lines is not None and a.chunk_lines < 1:
        ap.error("--chunk-lines must be >= 1")
    return run_canary(a.manifest, a.log, a.quiet_green, a.watch_script,
                      a.chunk_lines, a.transport, a.now)

if __name__ == "__main__":
    sys.exit(main())
