#!/usr/bin/env python3
"""swap-census — name the top swap residents on a host (companion to
heavy-start-gate).

The gate (heavy_start_gate.py) can REFUSE a heavy start when swap is
pinned, but it cannot say WHAT is resident in swap. This tool is the
census: a read-only ranking of per-process swap (VmSwap from
/proc/<pid>/status, or an operator-produced snapshot of the same data)
so a REFUSE verdict comes with a pick-list — largest non-protected
residents first, in the AGENTS.md pick-list spirit (idle daemons first,
then Scotty's call on the big hogs).

Fleet lifelines (cloudflared, tailscaled, hub-api / dsect-hub — the
processes carrying OOMScoreAdjust=-800) are labelled PROTECTED. That is
labelling only: they still count in every total, and this tool never
kills, signals, or renices anything. It ranks; it never retires.

Read-only, stdlib-only, no network, no process control.

Input — exactly one source (conflicting/missing source is a usage
error, exit 2, no verdict line):
  * --snapshot PATH : JSON, a list of process records or an object with
    a "processes" list. Record: pid (int >0), name (non-empty string),
    swap_kib (int >=0), optional cmdline / user (strings).
  * --proc-root PATH: a /proc-like directory (numeric subdirs with a
    "status" file; optional NUL-separated "cmdline").
  * --live          : shorthand for --proc-root /proc (target host only).

Verdicts: CENSUS exit 0 / INCOMPLETE exit 2. There is no exit 1 — a
census is a measurement, not a refusal; the gate owns refusal. A census
where processes were seen but zero swap is resident is a legitimate
CENSUS (empty resident list, total 0, exit 0).

Gate mode (--gate): run the census AND the heavy-start gate
(heavy_start_gate.evaluate, imported — thresholds are never
reimplemented here) in one pass, so a REFUSE comes with its pick-list
attached. Gate data comes from exactly one source: gate fields embedded
at the top level of an object-form census snapshot, or a separate
--gate-file snapshot. Combined verdicts: PASS exit 0 / REFUSE exit 1 /
INCOMPLETE exit 2 — incompleteness on either side dominates, even over
a REFUSE.
"""
import argparse, json, os, sys

PROTECTED_TOKENS = ("cloudflared", "tailscaled", "hub-api", "dsect-hub")
CMDLINE_MAX = 120

class Incomplete(Exception):
    pass

def is_protected(name):
    low = name.lower()
    return any(tok in low for tok in PROTECTED_TOKENS)

def _mib(kib):
    return round(kib / 1024.0, 1)

def _validate_record(rec, seen_pids):
    if not isinstance(rec, dict):
        raise Incomplete("process record is not an object")
    pid = rec.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise Incomplete(f"pid must be an int > 0, got {pid!r}")
    if pid in seen_pids:
        raise Incomplete(f"duplicate pid {pid}")
    seen_pids.add(pid)
    name = rec.get("name")
    if not isinstance(name, str) or not name.strip():
        raise Incomplete(f"pid {pid}: name must be a non-empty string")
    swap = rec.get("swap_kib")
    if isinstance(swap, bool) or not isinstance(swap, int) or swap < 0:
        raise Incomplete(f"pid {pid}: swap_kib must be an int >= 0, got {swap!r}")
    out = {"pid": pid, "name": name, "swap_kib": swap}
    for opt in ("cmdline", "user"):
        if opt in rec and rec[opt] is not None:
            if not isinstance(rec[opt], str):
                raise Incomplete(f"pid {pid}: {opt} must be a string")
            out[opt] = rec[opt][:CMDLINE_MAX] if opt == "cmdline" else rec[opt]
    return out

def parse_snapshot(data):
    if isinstance(data, dict):
        if "processes" not in data:
            raise Incomplete("snapshot object has no 'processes' list")
        data = data["processes"]
    if not isinstance(data, list):
        raise Incomplete("snapshot must be a list of process records or an object with a 'processes' list")
    if not data:
        raise Incomplete("snapshot process list is empty")
    seen = set()
    return [_validate_record(r, seen) for r in data], 0

def load_snapshot(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except OSError as e:
        raise Incomplete(f"snapshot unreadable: {e}")
    except json.JSONDecodeError as e:
        raise Incomplete(f"snapshot is malformed JSON: {e}")
    return parse_snapshot(data)

# --- gate mode (--gate) -------------------------------------------------
# Gate fields that may be embedded at the top level of an object-form
# census snapshot, or carried by a --gate-file snapshot. Includes the
# gate's alias spellings and its ignored threshold-override keys, so an
# override attempt embedded in a snapshot still surfaces in
# evaluate()'s ignored_keys instead of vanishing.
GATE_KEYS = ("mem_available_mib", "MemAvailableMiB", "swap_total_mib",
             "swap_used_mib", "swap_free_mib", "load1", "load_1",
             "job_mib", "swap_max_pct", "mem_min_mib", "load1_max",
             "thresholds")

def load_snapshot_with_raw(path):
    """Like load_snapshot, but also returns the raw decoded JSON so gate
    mode can look for embedded gate fields on an object-form snapshot."""
    try:
        with open(path) as f:
            data = json.load(f)
    except OSError as e:
        raise Incomplete(f"snapshot unreadable: {e}")
    except json.JSONDecodeError as e:
        raise Incomplete(f"snapshot is malformed JSON: {e}")
    records, skipped = parse_snapshot(data)
    return data, records, skipped

def embedded_gate_data(raw):
    """Gate fields embedded on an object-form snapshot, or None."""
    if not isinstance(raw, dict):
        return None
    data = {k: raw[k] for k in GATE_KEYS if k in raw}
    return data if data else None

def load_gate_file(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except OSError as e:
        raise Incomplete(f"gate-file unreadable: {e}")
    except json.JSONDecodeError as e:
        raise Incomplete(f"gate-file is malformed JSON: {e}")
    if not isinstance(data, dict):
        raise Incomplete("gate-file must be a JSON object")
    return data

def run_gate(gate_data):
    """Evaluate gate_data via heavy_start_gate.evaluate (imported, never
    reimplemented). Any import failure or gate-side Incomplete becomes
    this module's Incomplete, so the combined verdict is INCOMPLETE."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import heavy_start_gate
    except Exception as e:
        raise Incomplete(f"heavy_start_gate unavailable: {e}")
    try:
        return heavy_start_gate.evaluate(gate_data)
    except heavy_start_gate.Incomplete as e:
        raise Incomplete(str(e))

def _read_status(path):
    name = None
    swap_kib = 0
    with open(path) as f:
        for line in f:
            if line.startswith("Name:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("VmSwap:"):
                parts = line.split()
                try:
                    swap_kib = int(parts[1])
                except (IndexError, ValueError):
                    raise Incomplete(f"{path}: VmSwap unparseable")
    return name, swap_kib

def _read_cmdline(path):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    text = raw.decode(errors="replace").replace("\x00", " ").strip()
    return text[:CMDLINE_MAX] if text else None

def read_proc_root(root):
    if not os.path.isdir(root):
        raise Incomplete(f"proc-root {root} is not a directory")
    records, skipped = [], 0
    for entry in sorted(os.listdir(root)):
        if not entry.isdigit():
            continue  # non-numeric entries are ignored, not skipped
        pid = int(entry)
        pdir = os.path.join(root, entry)
        try:
            name, swap_kib = _read_status(os.path.join(pdir, "status"))
        except (OSError, Incomplete):
            skipped += 1
            continue
        cmdline = _read_cmdline(os.path.join(pdir, "cmdline"))
        if not name:
            # Name from status is authoritative; only when it is missing
            # fall back to the cmdline's first token basename.
            if cmdline:
                name = os.path.basename(cmdline.split()[0])
            else:
                skipped += 1
                continue
        rec = {"pid": pid, "name": name, "swap_kib": swap_kib}
        if cmdline:
            rec["cmdline"] = cmdline
        records.append(rec)
    if not records:
        raise Incomplete(f"proc-root {root}: zero readable process entries ({skipped} skipped)")
    return records, skipped

def build_census(records, skipped=0):
    residents = sorted((r for r in records if r["swap_kib"] > 0),
                       key=lambda r: (-r["swap_kib"], r["pid"]))
    total = sum(r["swap_kib"] for r in residents)
    out_residents = []
    for r in residents:
        o = {"pid": r["pid"], "name": r["name"], "swap_kib": r["swap_kib"],
             "swap_mib": _mib(r["swap_kib"]), "protected": is_protected(r["name"])}
        for opt in ("user", "cmdline"):
            if r.get(opt):
                o[opt] = r[opt]
        out_residents.append(o)
    by_name = {}
    for r in residents:
        g = by_name.setdefault(r["name"], {"name": r["name"], "swap_kib": 0, "processes": 0})
        g["swap_kib"] += r["swap_kib"]
        g["processes"] += 1
    groups = sorted(by_name.values(), key=lambda g: (-g["swap_kib"], g["name"]))
    # Deterministic group order: swap DESC; name ASC as the tie-break
    # (groups have no pid, so the name itself is the stable key).
    out_groups = [{"name": g["name"], "swap_kib": g["swap_kib"],
                   "swap_mib": _mib(g["swap_kib"]), "processes": g["processes"],
                   "protected": is_protected(g["name"])} for g in groups]
    return {
        "verdict": "CENSUS",
        "total_swap_kib": total,
        "total_swap_mib": _mib(total),
        "processes_seen": len(records),
        "processes_resident": len(residents),
        "skipped": skipped,
        "residents": out_residents,
        "groups": out_groups,
    }

def render_human(c, limit):
    lines = ["VERDICT: CENSUS"]
    lines.append(f"total_swap={c['total_swap_kib']} KiB ({c['total_swap_mib']} MiB) "
                 f"across {c['processes_resident']} resident processes "
                 f"({c['processes_seen']} seen, {c['skipped']} skipped)")
    lines.append("Top swap residents:")
    if c["residents"]:
        for i, r in enumerate(c["residents"][:limit], 1):
            mark = " [PROTECTED — lifeline, Scotty's call only]" if r["protected"] else ""
            lines.append(f"  {i}. {r['name']} (pid {r['pid']}) — {r['swap_mib']} MiB{mark}")
    else:
        lines.append("  (none — no swap is resident)")
    lines.append("By process name:")
    if c["groups"]:
        for i, g in enumerate(c["groups"][:limit], 1):
            mark = " [PROTECTED — lifeline, Scotty's call only]" if g["protected"] else ""
            noun = "process" if g["processes"] == 1 else "processes"
            lines.append(f"  {i}. {g['name']} — {g['swap_mib']} MiB across {g['processes']} {noun}{mark}")
    else:
        lines.append("  (none — no swap is resident)")
    if any(not r["protected"] for r in c["residents"]):
        lines.append("Pick-list order: largest non-protected residents first; protected lifelines are Scotty's call.")
    else:
        lines.append("Pick-list: no non-protected swap residents — nothing to pick; protected lifelines are Scotty's call.")
    return "\n".join(lines)

def main(argv=None):
    ap = argparse.ArgumentParser(prog="swap-census")
    ap.add_argument("--snapshot", help="snapshot JSON file (list of records, or object with a 'processes' list)")
    ap.add_argument("--proc-root", help="/proc-like directory to read")
    ap.add_argument("--live", action="store_true", help="read this host's /proc (target host only)")
    ap.add_argument("--limit", type=int, default=10, help="top-N for human output (default 10, must be >= 1)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--gate", action="store_true",
                    help="also run the heavy-start gate (embedded snapshot fields or --gate-file)")
    ap.add_argument("--gate-file", help="separate gate snapshot JSON object (gate mode only)")
    ap.add_argument("--job-mib", type=float, help="job estimate in MiB; overrides job_mib in gate data (gate mode only)")
    args = ap.parse_args(argv)
    sources = sum(bool(x) for x in (args.snapshot, args.proc_root, args.live))
    if sources != 1:
        ap.print_usage(sys.stderr)
        print("swap-census: exactly one source is required (--snapshot, --proc-root, or --live)", file=sys.stderr)
        return 2
    if args.limit < 1:
        ap.print_usage(sys.stderr)
        print("swap-census: --limit must be >= 1", file=sys.stderr)
        return 2
    if not args.gate and (args.gate_file or args.job_mib is not None):
        ap.print_usage(sys.stderr)
        print("swap-census: --gate-file and --job-mib require --gate", file=sys.stderr)
        return 2
    try:
        raw = None
        if args.snapshot:
            if args.gate:
                raw, records, skipped = load_snapshot_with_raw(args.snapshot)
            else:
                records, skipped = load_snapshot(args.snapshot)
        else:
            records, skipped = read_proc_root("/proc" if args.live else args.proc_root)
        census = build_census(records, skipped)
        gate_result = None
        if args.gate:
            embedded = embedded_gate_data(raw)
            if args.gate_file and embedded is not None:
                raise Incomplete("gate data ambiguous: both embedded snapshot fields and --gate-file given")
            if args.gate_file:
                gate_data = load_gate_file(args.gate_file)
            elif embedded is not None:
                gate_data = embedded
            else:
                raise Incomplete("gate mode: no gate data (no embedded fields in snapshot and no --gate-file)")
            if args.job_mib is not None:
                if args.job_mib < 0:
                    raise Incomplete("--job-mib is negative")
                gate_data = dict(gate_data)
                gate_data["job_mib"] = args.job_mib
            gate_result = run_gate(gate_data)
    except Incomplete as e:
        print(f"VERDICT: INCOMPLETE — {e}")
        if args.json:
            print(json.dumps({"verdict": "INCOMPLETE", "error": str(e)}))
        return 2
    if gate_result is not None:
        if args.json:
            print(json.dumps({"verdict": gate_result["verdict"],
                              "gate": gate_result, "census": census}, indent=2))
        else:
            lines = [f"VERDICT: {gate_result['verdict']}",
                     f"swap_used_pct={gate_result['swap_used_pct']} "
                     f"mem_available_mib={gate_result['mem_available_mib']} "
                     f"load1={gate_result['load1']}"]
            for r in gate_result["reasons"]:
                lines.append(f"REFUSE: {r}")
            if gate_result["ignored_keys"]:
                lines.append(f"ignored threshold-override keys: {', '.join(gate_result['ignored_keys'])}")
            lines.append("\n".join(render_human(census, args.limit).splitlines()[1:]))
            print("\n".join(lines))
        return 1 if gate_result["verdict"] == "REFUSE" else 0
    if args.json:
        print(json.dumps(census, indent=2))
    else:
        print(render_human(census, args.limit))
    return 0

if __name__ == "__main__":
    sys.exit(main())
