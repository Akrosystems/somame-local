"""Skills: instructions you add to what the specialist knows how to do.

A skill is a Markdown file. It is read by the same scanner Somame Cloud
uses before it can be added, and refused if the scanner finds injection,
exfiltration, destruction or evasion. Added skills live in
``.somame/skills/`` and reach every request; removing one is deleting it.
"""

from __future__ import annotations

import re
from pathlib import Path

from .skill_scanner import is_blocked, scan

PRIVATE = ".somame"
LIMIT_CHARS = 20_000


class SkillRefused(ValueError):
    pass


def declared_tools(text: str) -> list[str]:
    """The tools a skill's front matter declares (``declared_tools: [a, b]``)."""
    head = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not head:
        return []
    found = re.search(r"^declared_tools:\s*\[([^\]]*)\]", head.group(1), re.MULTILINE)
    if not found:
        return []
    return [t.strip().strip("'\"") for t in found.group(1).split(",") if t.strip()]


class Skills:
    def __init__(self, folder: Path) -> None:
        self.dir = folder / PRIVATE / "skills"

    def names(self) -> list[str]:
        if not self.dir.exists():
            return []
        return sorted(p.stem for p in self.dir.glob("*.md"))

    def add(self, name: str, text: str) -> list[str]:
        """Add a skill; returns the scanner's notes. Refused if it blocks."""
        slug = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")[:60]
        if not slug:
            raise SkillRefused("Give the skill a name.")
        if len(text) > LIMIT_CHARS:
            raise SkillRefused(f"A skill is limited to {LIMIT_CHARS:,} characters.")
        findings = scan(text, declared_tools(text))
        if is_blocked(findings):
            worst = "; ".join(f"{f.title}: {f.detail}" for f in findings[:3])
            raise SkillRefused(f"The scanner refused this skill: {worst}")
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{slug}.md").write_text(text, encoding="utf-8")
        return [f"{f.severity.value}: {f.detail}" for f in findings]

    def remove(self, name: str) -> bool:
        path = self.dir / f"{name}.md"
        if not path.exists():
            return False
        path.unlink()
        return True

    def prompt(self) -> str:
        parts = []
        for name in self.names():
            text = (self.dir / f"{name}.md").read_text(encoding="utf-8")
            # Re-scanned on every use: a file edited by hand is held to the same rule.
            if is_blocked(scan(text, declared_tools(text))):
                continue
            parts.append(f"## Skill: {name}\n{text.strip()}")
        return "\n\nSkills you have been given:\n\n" + "\n\n".join(parts) if parts else ""
