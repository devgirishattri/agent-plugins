#!/usr/bin/env python3
"""Count anonymous, adjudicated Codex trial observations. No hooks, log access or network.

Give one JSON object per eligible opportunity on stdin. Use --start YYYY-MM-DD
and date, profile (full/lean), role (owner/executor/reviewer/solo), skill
(plugin:skill), choice (skill/native/neither), outcome (verified/failed/unknown).
Optional fields are reads and operations (counts), refusal (policy/helper/none)
and recovered (bool). Record recovery only when the original intent succeeded.
No project name, command, note, free text or session identifier is accepted.
"""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import sys


def summarize(lines, start, skills):
    groups = defaultdict(Counter)
    for number, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
            day = date.fromisoformat(row.pop("date"))
            profile, role, skill = (row.pop(k) for k in ("profile", "role", "skill"))
            choice, outcome = row.pop("choice"), row.pop("outcome")
            refusal, recovered = row.pop("refusal", "none"), row.pop("recovered", False)
            reads, operations = row.pop("reads", 0), row.pop("operations", 0)
            if (row or profile not in ("full", "lean") or skill not in skills
                    or role not in ("owner", "executor", "reviewer", "solo")
                    or choice not in ("skill", "native", "neither")
                    or outcome not in ("verified", "failed", "unknown")
                    or refusal not in ("policy", "helper", "none")
                    or type(recovered) is not bool or (recovered and (refusal == "none" or outcome != "verified"))
                    or not all(type(n) is int and n >= 0 for n in (reads, operations))):
                raise ValueError
        except (TypeError, KeyError, ValueError, AttributeError, RecursionError):
            raise ValueError(f"invalid anonymous observation at line {number}") from None
        if not start <= day < start + timedelta(days=30):
            continue
        counts = groups[profile, role, skill]
        counts.update(eligible=1, reads=reads, operations=operations, recovered=int(recovered))
        counts["choice_" + choice] += 1
        counts[outcome] += 1
        if refusal != "none":
            counts[refusal + "_refusal"] += 1
    return [dict(profile=p, role=r, skill=s, **counts) for (p, r, s), counts in sorted(groups.items())]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / "codex/plugins"
    names = {p.parents[2].name + ":" + p.parent.name for p in root.glob("*/skills/*/SKILL.md")}
    try:
        print(json.dumps(summarize(sys.stdin, args.start, names), indent=2, sort_keys=True))
    except ValueError as error:
        sys.exit(str(error))
