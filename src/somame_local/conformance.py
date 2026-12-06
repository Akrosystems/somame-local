"""The conformance cases for the Supervised Work Specification.

Every action class at every reversibility and supervision level, with the
gate's decision: allowed, needs a person, or blocked, and the rule that
decided. ``spec/conformance.json`` is this table. Any implementation that
claims the specification runs its own gate over the same inputs and must
reproduce every row:

    somame-local conform spec/conformance.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .gate import ActionClass, Reversibility, SupervisionLevel, decide

SPEC_VERSION = "1.0"


def cases() -> list[dict[str, Any]]:
    rows = []
    for action in ActionClass:
        for reversibility in Reversibility:
            for level in SupervisionLevel:
                decision = decide(action, reversibility, level)
                rows.append(
                    {
                        "action": action.value,
                        "reversibility": reversibility.value,
                        "level": int(level),
                        "allowed": decision.allowed,
                        "needs_human": decision.needs_human,
                        "blocked": decision.blocked,
                        "rule": decision.rule,
                    }
                )
    return rows


def document() -> dict[str, Any]:
    return {"specification": "Somame Supervised Work", "version": SPEC_VERSION, "cases": cases()}


def check(path: Path) -> list[str]:
    """Rows in ``path`` this gate does not reproduce."""
    expected = json.loads(path.read_text(encoding="utf-8"))["cases"]
    mine = {(c["action"], c["reversibility"], c["level"]): c for c in cases()}
    problems = []
    for row in expected:
        got = mine.get((row["action"], row["reversibility"], row["level"]))
        if got != row:
            problems.append(
                f"{row['action']}/{row['reversibility']}/level {row['level']}: expected {row}, got {got}"
            )
    return problems


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else Path("spec/conformance.json")
    if len(argv) > 1 and argv[1] == "--write":
        target = Path(argv[2]) if len(argv) > 2 else Path("spec/conformance.json")
        target.write_text(json.dumps(document(), indent=1) + "\n", encoding="utf-8")
        print(f"Wrote {len(cases())} cases to {target}.")
        return 0
    problems = check(path)
    for problem in problems:
        print(problem)
    print(f"{'Conforms' if not problems else 'Does not conform'}: {len(cases())} cases checked.")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
