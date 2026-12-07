#!/usr/bin/env python3
"""codex_fetch_watch.py — watch canary for codex-fetch.

Periodically spot-checks a handful of canonical Codex files against a
manifest oracle (expected sha256 + byte size). Reuses codex_fetch's
verified-fetch machinery (both paging dialects + base64 fallback) — it
does NOT reimplement fetching.

Verdicts / exit codes (sibling discipline, settle-check style):
  0 = ALL MATCH   — every manifest file fetched verified and its live
                    oracle equals the manifest oracle. Quiet: healthy.
  1 = ALERT       — at least one file's oracle changed unexpectedly, OR
                    a file failed verification on BOTH transports
                    (paging-regression canary).
  2 = INCOMPLETE  — manifest missing / unparseable / empty, usage error,
                    or no transport could run at all. Never a match/alert.

A single-transport failure recovered by the other transport is NOT an
alert — that is codex-fetch working as designed — but it is reported
per-file (``recovered: true``).

Manifest format (JSON):
  {"files": [{"path": "Skills/.../codex_lint.py",
              "sha256": "<64 hex>", "bytes": 13179}, ...]}
A bare JSON list of such objects is also accepted.

Usage:
  python3 codex_fetch_watch.py --manifest watch-manifest.json [--json]
                               [--chunk-lines 25]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys

import codex_fetch as cf


class ManifestError(Exception):
    """Manifest missing / unparseable / empty / malformed -> exit 2."""


def load_manifest(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except OSError as exc:
        raise ManifestError(f"manifest unreadable: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(f"manifest unparseable: {exc}") from exc
    files = raw.get("files") if isinstance(raw, dict) else raw
    if not isinstance(files, list) or not files:
        raise ManifestError("manifest has no files (missing or empty)")
    entries = []
    for i, item in enumerate(files):
        if not isinstance(item, dict):
            raise ManifestError(f"manifest entry {i} is not an object")
        p, sha = item.get("path"), item.get("sha256")
        size = item.get("bytes", item.get("size"))
        if not p or not isinstance(sha, str) or len(sha) != 64:
            raise ManifestError(f"manifest entry {i} lacks path/sha256")
        try:
            size = int(size)
        except (TypeError, ValueError):
            raise ManifestError(f"manifest entry {i} lacks numeric bytes")
        entries.append({"path": p, "sha256": sha.lower(), "bytes": size})
    return entries


def _try_transport(transport, path: str, chunk_lines: int):
    if isinstance(transport, cf.BytesTransport):
        return transport.fetch_verified(path)
    return transport.fetch_verified(path, chunk_lines)


def check_file(entry: dict, transports: list, chunk_lines: int) -> dict:
    """Check one manifest entry. Returns the per-file report dict."""
    path = entry["path"]
    result_row = {
        "path": path,
        "expected_sha256": entry["sha256"],
        "expected_bytes": entry["bytes"],
        "observed_sha256": None,
        "observed_bytes": None,
        "status": "both_failed",
        "transport": None,
        "recovered": False,
        "transports_failed": [],
        "error": None,
    }
    if not transports:
        result_row["status"] = "incomplete"
        result_row["error"] = "no transports available"
        return result_row
    failures = []
    for transport in transports:
        try:
            res = _try_transport(transport, path, chunk_lines)
        except Exception as exc:  # FetchError / VerificationError / other
            failures.append(f"[{getattr(transport, 'name', '?')}] {exc}")
            continue
        result_row["observed_sha256"] = res.sha256
        result_row["observed_bytes"] = res.total_bytes
        result_row["transport"] = res.transport
        result_row["recovered"] = bool(failures)
        result_row["transports_failed"] = failures
        if res.sha256 == entry["sha256"] and res.total_bytes == entry["bytes"]:
            result_row["status"] = "match"
        else:
            result_row["status"] = "changed"
        return result_row
    result_row["transports_failed"] = failures
    result_row["error"] = "; ".join(failures) if failures else "no transport ran"
    return result_row


def run_watch(entries: list[dict], transports: list,
              chunk_lines: int = cf.DEFAULT_CHUNK_LINES) -> tuple[int, dict]:
    rows = [check_file(e, transports, chunk_lines) for e in entries]
    if any(r["status"] == "incomplete" for r in rows):
        verdict, code = "INCOMPLETE", 2
    elif any(r["status"] in ("changed", "both_failed") for r in rows):
        verdict, code = "ALERT", 1
    else:
        verdict, code = "ALL MATCH", 0
    report = {"ok": code == 0, "verdict": verdict, "exit_code": code,
              "files": rows,
              "counts": {
                  "total": len(rows),
                  "match": sum(1 for r in rows if r["status"] == "match"),
                  "changed": sum(1 for r in rows if r["status"] == "changed"),
                  "both_failed": sum(1 for r in rows if r["status"] == "both_failed"),
                  "recovered": sum(1 for r in rows if r["recovered"]),
              }}
    return code, report


def main(argv=None, transports=None) -> int:
    ap = argparse.ArgumentParser(prog="codex_fetch_watch.py",
                                 description="Watch canary: spot-check canonical Codex files against a manifest oracle via codex-fetch verified fetches.")
    ap.add_argument("--manifest", required=True, help="watch manifest JSON")
    ap.add_argument("--chunk-lines", type=int, default=cf.DEFAULT_CHUNK_LINES)
    ap.add_argument("--transport", choices=["auto", "paged", "base64"], default="auto")
    ap.add_argument("--mcp-script", default=cf.DEFAULT_MCP_SCRIPT)
    ap.add_argument("--vault-root", default=cf.DEFAULT_VAULT_ROOT)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.chunk_lines < 1:
        ap.error("--chunk-lines must be >= 1")
    try:
        entries = load_manifest(args.manifest)
    except ManifestError as exc:
        report = {"ok": False, "verdict": "INCOMPLETE", "exit_code": 2,
                  "error": str(exc), "files": []}
        print(json.dumps(report, indent=2) if args.json else f"INCOMPLETE: {exc}",
              file=sys.stdout if args.json else sys.stderr)
        return 2
    if transports is None:
        try:
            transports = cf.build_transports(args.transport, args.mcp_script, args.vault_root)
        except Exception as exc:
            print(f"INCOMPLETE: could not build transports: {exc}", file=sys.stderr)
            return 2
    code, report = run_watch(entries, transports, args.chunk_lines)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for r in report["files"]:
            extra = ""
            if r["recovered"]:
                extra = f" (recovered via {r['transport']} after: {'; '.join(r['transports_failed'])})"
            elif r["error"]:
                extra = f" ({r['error']})"
            print(f"{r['status'].upper()} {r['path']}: expected {r['expected_sha256'][:16]}…/{r['expected_bytes']}B "
                  f"observed {(r['observed_sha256'] or '—')[:16]}…/{r['observed_bytes']}B{extra}")
        print(f"{report['verdict']}: {report['counts']['match']}/{report['counts']['total']} match, "
              f"{report['counts']['changed']} changed, {report['counts']['both_failed']} both-failed, "
              f"{report['counts']['recovered']} recovered")
    return code


if __name__ == "__main__":
    sys.exit(main())
