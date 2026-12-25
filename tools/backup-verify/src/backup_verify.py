#!/usr/bin/env python3
"""backup-verify: verify a backup by its artifacts, not by its run log.

Origin (2026-12-25, TRK-0909): Tritium's nightly backup exited 1 because
tar returned a non-zero code on cooper.tar.gz, yet the archive itself was
intact (tar -tzf exit 0, 458,878 entries). The run log is a *claim*; the
artifacts are the truth. This tool judges the artifacts:

  * every expected artifact (from --manifest, or auto-discovered) exists
    and is at least its minimum size;
  * every .tar.gz / .tgz archive is listable via tarfile (gzip stream is
    walked end to end, so truncation / gzip corruption fails); with
    --full-read every member's data is also read, which verifies CRCs;
  * every .json artifact parses;
  * a run log that reports errors while all artifacts verify is a
    WARNING ("log_errors_unexplained"), never a failure on its own --
    and a clean log never rescues a corrupt artifact.

Verdicts: VERIFIED exit 0 / FAILED exit 1 / INCOMPLETE exit 2.
A definite artifact failure (FAILED) wins over incompleteness; structural
problems (missing directory, missing/unparseable/empty manifest, zero
artifacts, unknown kind, bad manifest fields) are INCOMPLETE -- the tool
never guesses a verdict it did not earn. Read-only; stdlib only.
"""
import argparse
import json
import os
import sys
import tarfile

LOG_ERROR_MARKERS = ("ERROR", "FAILED", "error(s)")
TAR_SUFFIXES = (".tar.gz", ".tgz", ".tar")
KNOWN_KINDS = ("auto", "file", "tar", "json")


def kind_for(path, declared):
    if declared and declared != "auto":
        return declared
    low = path.lower()
    if low.endswith(TAR_SUFFIXES):
        return "tar"
    if low.endswith(".json"):
        return "json"
    return "file"


def verify_tar(full_path, min_entries, full_read):
    """Return (entries, error). Listing walks the gzip stream; --full-read
    additionally reads member data (CRC check)."""
    count = 0
    try:
        with tarfile.open(full_path, "r:*") as tf:
            for member in tf:
                count += 1
                if full_read and member.isfile():
                    f = tf.extractfile(member)
                    if f is not None:
                        while f.read(1024 * 1024):
                            pass
    except (tarfile.TarError, EOFError, OSError, Exception) as exc:  # gzip raises varied errors
        return count, f"{type(exc).__name__}: {exc}"
    if count < (min_entries or 1):
        return count, f"only {count} entries, need >= {min_entries or 1}"
    return count, None


def verify_one(root, spec, full_read):
    rel = spec["path"]
    result = {"path": rel, "kind": kind_for(rel, spec.get("kind", "auto"))}
    full = os.path.join(root, rel)
    if not os.path.isfile(full):
        result["status"] = "missing"
        return result
    size = os.path.getsize(full)
    result["size"] = size
    min_size = spec.get("min_size", 1)
    if size < min_size:
        result["status"] = "too_small"
        result["detail"] = f"{size} bytes < min_size {min_size}"
        return result
    if result["kind"] == "tar":
        entries, err = verify_tar(full, spec.get("min_entries", 1), full_read)
        result["entries"] = entries
        if err:
            result["status"] = "corrupt"
            result["detail"] = err
            return result
    elif result["kind"] == "json":
        try:
            with open(full, "r", encoding="utf-8") as fh:
                json.load(fh)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            result["status"] = "unparseable"
            result["detail"] = f"{type(exc).__name__}: {exc}"
            return result
    result["status"] = "ok"
    return result


def discover(root):
    specs = []
    for dirpath, _dirs, files in os.walk(root):
        for name in sorted(files):
            rel = os.path.relpath(os.path.join(dirpath, name), root)
            specs.append({"path": rel})
    return specs


def audit(root, manifest, full_read=False):
    """Return (verdict, report_dict). verdict in VERIFIED/FAILED/INCOMPLETE."""
    incomplete = []
    if not os.path.isdir(root):
        return "INCOMPLETE", {"verdict": "INCOMPLETE", "artifacts": [],
                              "failures": [], "warnings": [], "full_read": bool(full_read),
                              "incomplete_reasons": [f"backup dir missing: {root}"]}
    specs = None
    run_log_rel = None
    if manifest is not None:
        if not isinstance(manifest, dict):
            incomplete.append("manifest is not a JSON object")
        else:
            arts = manifest.get("artifacts")
            if not isinstance(arts, list) or not arts:
                incomplete.append("manifest artifacts missing or empty")
            else:
                specs = []
                for i, a in enumerate(arts):
                    if not isinstance(a, dict) or not a.get("path"):
                        incomplete.append(f"manifest artifact #{i} has no path")
                        continue
                    if a.get("kind", "auto") not in KNOWN_KINDS:
                        incomplete.append(f"manifest artifact {a['path']}: unknown kind {a.get('kind')!r}")
                        continue
                    for k in ("min_size", "min_entries"):
                        if k in a and (not isinstance(a[k], int) or a[k] < 0):
                            incomplete.append(f"manifest artifact {a['path']}: bad {k}")
                    specs.append(a)
            run_log_rel = manifest.get("run_log")
    if specs is None and not incomplete:
        specs = discover(root)
        if not specs:
            incomplete.append("no artifacts found in backup dir")
    results = []
    failures = []
    for spec in specs or []:
        r = verify_one(root, spec, full_read)
        results.append(r)
        if r["status"] != "ok":
            failures.append(r)
    warnings = []
    if run_log_rel:
        log_path = os.path.join(root, run_log_rel)
        if os.path.isfile(log_path):
            try:
                text = open(log_path, "r", encoding="utf-8", errors="replace").read()
                hits = [ln.strip() for ln in text.splitlines()
                        if any(m in ln for m in LOG_ERROR_MARKERS)][:5]
                if hits and not failures:
                    warnings.append({"type": "log_errors_unexplained",
                                     "detail": "run log reports errors but every artifact verified; "
                                               "the artifact is the truth, the log line is unexplained",
                                     "lines": hits})
                elif hits:
                    warnings.append({"type": "log_errors", "lines": hits})
            except OSError as exc:
                incomplete.append(f"run log unreadable: {exc}")
        else:
            incomplete.append(f"run log named in manifest not found: {run_log_rel}")
    if failures:
        verdict = "FAILED"
    elif incomplete:
        verdict = "INCOMPLETE"
    else:
        verdict = "VERIFIED"
    report = {"verdict": verdict, "artifacts": results,
              "failures": failures, "warnings": warnings,
              "incomplete_reasons": incomplete, "full_read": bool(full_read)}
    return verdict, report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Verify a backup by its artifacts, not its run log.")
    ap.add_argument("backup_dir")
    ap.add_argument("--manifest", help="JSON manifest of expected artifacts")
    ap.add_argument("--full-read", action="store_true",
                    help="also read member data inside tar archives (CRC-level check)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    manifest = None
    if args.manifest:
        try:
            with open(args.manifest, "r", encoding="utf-8") as fh:
                manifest = json.load(fh)
        except (ValueError, OSError) as exc:
            print(f"VERDICT: INCOMPLETE\nmanifest unreadable: {exc}")
            if args.json:
                print(json.dumps({"verdict": "INCOMPLETE",
                                  "incomplete_reasons": [f"manifest unreadable: {exc}"]}))
            return 2
    verdict, report = audit(args.backup_dir, manifest, args.full_read)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"VERDICT: {verdict}")
        for r in report["artifacts"]:
            extra = f" entries={r['entries']}" if "entries" in r else ""
            det = f" ({r.get('detail')})" if r.get("detail") else ""
            print(f"  {r['status']:11s} {r['path']} size={r.get('size', '-')}{extra}{det}")
        for w in report["warnings"]:
            print(f"  WARNING {w['type']}: {w.get('detail', '')}")
        for reason in report["incomplete_reasons"]:
            print(f"  INCOMPLETE: {reason}")
    return {"VERIFIED": 0, "FAILED": 1, "INCOMPLETE": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
