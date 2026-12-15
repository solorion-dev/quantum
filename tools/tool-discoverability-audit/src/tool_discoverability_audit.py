#!/usr/bin/env python3
"""Refuse to call a tool fleet-ready when no agent can find it.

Scotty's Nov 13, 2026 rule: if an agent can use a tool, it must be able
to know it can use it. This read-only, stdlib-only auditor compares a
tools inventory (a directory, or an operator-produced snapshot of a
remote tools/ listing) against a skills root and an optional routing
file. A tool is discoverable only when a skill that actually mentions
it exists (local-<tool> by default, or an explicit --alias) or the
routing file names it as a whole token. It makes no network calls and
writes nothing.

Exit 0 DISCOVERABLE, 1 GAPS, 2 INCOMPLETE (no verdict).
"""
import argparse, json, re, sys
from pathlib import Path

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

def mentions(text, name):
    return re.search(r"(?<![A-Za-z0-9._-])" + re.escape(name) + r"(?![A-Za-z0-9._-])", text) is not None

def load_tools(args, errors):
    tools = []
    if args.tools_root:
        root = Path(args.tools_root)
        if not root.is_dir():
            errors.append(f"tools root is not a directory: {root}"); return tools
        for p in sorted(root.iterdir()):
            if p.is_dir() and not p.name.startswith("."):
                tools.append({"name": p.name, "has_readme": (p / "README.md").is_file()})
    else:
        try:
            data = json.loads(Path(args.tools_snapshot).read_text(encoding="utf-8"))
        except Exception as e:
            errors.append(f"tools snapshot unreadable: {e}"); return tools
        items = data.get("tools") if isinstance(data, dict) else data
        if not isinstance(items, list):
            errors.append("tools snapshot must be a list or {tools: [...]}"); return tools
        for it in items:
            if isinstance(it, str):
                tools.append({"name": it, "has_readme": None})
            elif isinstance(it, dict) and isinstance(it.get("name"), str) and it.get("has_readme") in (True, False, None):
                tools.append({"name": it["name"], "has_readme": it.get("has_readme")})
            else:
                errors.append(f"malformed tool entry: {it!r}")
    names = [t["name"] for t in tools]
    if not tools: errors.append("tools inventory is empty")
    if len(names) != len(set(names)): errors.append("duplicate tool names in inventory")
    for n in names:
        if not NAME.match(n): errors.append(f"invalid tool name: {n!r}")
    return tools

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--tools-root"); g.add_argument("--tools-snapshot")
    ap.add_argument("--skills-root", required=True)
    ap.add_argument("--routing", help="routing SKILL.md that may name tools")
    ap.add_argument("--exclude", action="append", default=[], metavar="NAME")
    ap.add_argument("--alias", action="append", default=[], metavar="TOOL=SKILL")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    errors, findings, warnings, covered = [], [], [], []
    tools = load_tools(args, errors)
    skills = Path(args.skills_root)
    if not skills.is_dir(): errors.append(f"skills root is not a directory: {skills}")
    routing_text = ""
    if args.routing:
        try: routing_text = Path(args.routing).read_text(encoding="utf-8")
        except Exception as e: errors.append(f"routing file unreadable: {e}")
    aliases = {}
    for a in args.alias:
        if "=" not in a: errors.append(f"alias must be TOOL=SKILL: {a!r}"); continue
        k, v = a.split("=", 1); aliases[k] = v
    known = {t["name"] for t in tools}
    for n in args.exclude:
        if n not in known: errors.append(f"excluded tool not in inventory: {n}")
    for n in aliases:
        if n not in known: errors.append(f"aliased tool not in inventory: {n}")
    if not errors:
        for t in tools:
            name = t["name"]
            if name in args.exclude:
                covered.append({"tool": name, "via": "excluded"}); continue
            skill_name = aliases.get(name, f"local-{name}")
            skill_file = skills / skill_name / "SKILL.md"
            via = None; silent = False
            if skill_file.is_file():
                try: text = skill_file.read_text(encoding="utf-8")
                except Exception as e:
                    errors.append(f"skill unreadable for {name}: {e}"); continue
                if mentions(text, name): via = f"skill:{skill_name}"
                else: silent = True
            if via is None and routing_text and mentions(routing_text, name):
                via = "routing"
            if via is None:
                findings.append({"tool": name, "kind": "skill_silent" if silent else "undiscoverable",
                                 "detail": f"skill {skill_name} exists but never names {name}" if silent
                                           else f"no {skill_name}/SKILL.md and routing does not name it"})
            else:
                covered.append({"tool": name, "via": via})
            if t["has_readme"] is False:
                findings.append({"tool": name, "kind": "missing_readme", "detail": "no README.md in tool directory"})
            elif t["has_readme"] is None:
                warnings.append({"tool": name, "kind": "readme_unknown", "detail": "snapshot did not state has_readme"})
    if errors: verdict, code = "INCOMPLETE", 2
    elif findings: verdict, code = "GAPS", 1
    else: verdict, code = "DISCOVERABLE", 0
    result = {"verdict": verdict, "exit_code": code, "tools": len(tools),
              "covered": covered, "findings": findings, "warnings": warnings, "errors": errors,
              "scope": "inventory, skills root and routing file given; a mention proves findability, not quality"}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"VERDICT: {verdict}  tools={len(tools)} covered={len(covered)} findings={len(findings)} warnings={len(warnings)}")
        for f in findings: print(f"  GAP {f['tool']}: {f['kind']} - {f['detail']}")
        for w in warnings: print(f"  WARN {w['tool']}: {w['kind']}")
        for e in errors: print(f"  ERROR {e}")
        print(f"  scope: {result['scope']}")
    return code

if __name__ == "__main__":
    sys.exit(main())
