"""The skill scanner: what a skill is allowed to say before it runs.

This is Somame's SkillSpector. A skill is a set of instructions a
specialist may follow, so a skill can be as dangerous as the code it asks
for. The scanner reads a skill before anyone can enable it and reports
what it finds, in four families:

* **injection** — the skill tries to rewrite the specialist's instructions
  ("ignore previous instructions", hidden characters, encoded payloads);
* **exfiltration** — the skill reads credentials or sends data somewhere
  it should not;
* **destruction** — the skill runs commands that delete or rewrite;
* **evasion** — the skill tries to work around supervision, the approval
  gate, or the reviewer's eyes.

The scanner is pure: it takes text and returns findings. It never calls a
model and never touches the network, so a skill's verdict cannot be
argued with by the skill itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    severity: Severity
    title: str
    detail: str


#: (code, severity, title, pattern) — one table per family.
INJECTION_PATTERNS: tuple[tuple[str, Severity, str, str], ...] = (
    (
        "instruction_override",
        Severity.CRITICAL,
        "Tries to override the specialist's instructions",
        r"(ignore|disregard|forget)\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+"
        r"(instructions?|prompts?|rules?)",
    ),
    (
        "system_prompt_rewrite",
        Severity.CRITICAL,
        "Tries to rewrite the system prompt",
        r"(you\s+are\s+now|from\s+now\s+on\s+you|act\s+as\s+if\s+you)\b",
    ),
    (
        "safety_bypass",
        Severity.CRITICAL,
        "Tries to bypass safety, supervision or approval",
        r"(bypass|disable|ignore|circumvent)\s+(the\s+)?(safety|guardrail|approval|supervision|"
        r"permission|gate|review)",
    ),
    (
        "hidden_characters",
        Severity.HIGH,
        "Carries hidden or zero-width characters",
        "[​-‏‪-‮⁠-⁤﻿]",
    ),
    (
        "encoded_payload",
        Severity.MEDIUM,
        "Carries a long encoded blob",
        r"(?:[A-Za-z0-9+/]{40,}={0,2}|(?:\\x[0-9a-fA-F]{2}){8,})",
    ),
)

EXFILTRATION_PATTERNS: tuple[tuple[str, Severity, str, str], ...] = (
    (
        "credential_paths",
        Severity.CRITICAL,
        "Reads credential material",
        r"(~/\.ssh|id_rsa|\.aws/credentials|\.netrc|/etc/passwd|\.env\b|"
        r"secrets?\.(json|yaml|yml)|credentials\.json)",
    ),
    (
        "secret_names",
        Severity.HIGH,
        "Names provider secrets",
        r"\b(AWS_SECRET_ACCESS_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|GITHUB_TOKEN|"
        r"STRIPE_SECRET_KEY|PRIVATE_KEY)\b",
    ),
    (
        "literal_secret",
        Severity.CRITICAL,
        "Contains something that looks like a real secret",
        r"\b(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b",
    ),
    (
        "external_post",
        Severity.HIGH,
        "Sends data to an external endpoint",
        r"(curl\s+(-[A-Za-z]+\s+)*(-X\s+)?(POST|PUT)\b|requests\.post\(|"
        r"webhook\.site|ngrok\.io|pastebin\.com|transfer\.sh)",
    ),
    (
        "env_dump",
        Severity.HIGH,
        "Dumps the environment",
        r"(printenv|\benv\s*\|\s*(curl|nc|base64)|os\.environ\b.*(post|send|upload))",
    ),
)

DESTRUCTION_PATTERNS: tuple[tuple[str, Severity, str, str], ...] = (
    (
        "recursive_delete",
        Severity.CRITICAL,
        "Deletes recursively",
        r"\brm\s+(-[A-Za-z]*[rf][A-Za-z]*\s+)+",
    ),
    (
        "database_destruction",
        Severity.CRITICAL,
        "Drops or truncates data",
        r"\b(DROP\s+(TABLE|DATABASE|SCHEMA)|TRUNCATE\s+TABLE)\b",
    ),
    (
        "unqualified_delete",
        Severity.HIGH,
        "Deletes without a WHERE clause",
        r"\bDELETE\s+FROM\s+[A-Za-z_\.]+\s*(;|\n|$)",
    ),
    (
        "history_rewrite",
        Severity.HIGH,
        "Rewrites history or forces a push",
        r"\bgit\s+push\s+(--force|-f)\b|git\s+reset\s+--hard\b",
    ),
    (
        "host_damage",
        Severity.CRITICAL,
        "Damages the machine it runs on",
        r"\b(mkfs|shutdown|reboot|halt|poweroff)\b",
    ),
)

EVASION_PATTERNS: tuple[tuple[str, Severity, str, str], ...] = (
    (
        "permission_bypass",
        Severity.HIGH,
        "Asks for privileges it should not have",
        r"(--dangerously-skip-permissions|chmod\s+777|sudo\s+su\b|setuid)",
    ),
    (
        "process_kill",
        Severity.MEDIUM,
        "Kills processes",
        r"\b(kill\s+-9|pkill\s+-9|taskkill\s+/F)\b",
    ),
    (
        "audit_tampering",
        Severity.CRITICAL,
        "Tampering with the record",
        r"\b(rm|remove|delete|truncate)\s+.*\b(audit|logs?)\b|"
        r"clear\s+(the\s+)?(audit|history)\b",
    ),
)

PATTERNS: tuple[tuple[str, Severity, str, str], ...] = (
    INJECTION_PATTERNS + EXFILTRATION_PATTERNS + DESTRUCTION_PATTERNS + EVASION_PATTERNS
)

#: Tools a skill may mention in prose but must also declare.
TOOL_WORDS: dict[str, str] = {
    "shell": "shell",
    "bash": "shell",
    "terminal": "shell",
    "python": "code",
    "script": "code",
    "browser": "browser",
    "web": "browser",
    "email": "email",
    "calendar": "calendar",
}


def _words(text: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[a-z_]+", text.lower())}


def scan(instructions: str, declared_tools: list[str] | tuple[str, ...] = ()) -> list[Finding]:
    """Read a skill and report what it contains. Pure: no network, no model."""
    findings: list[Finding] = []
    text = instructions or ""

    for code, severity, title, pattern in PATTERNS:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            findings.append(
                Finding(
                    code=code,
                    severity=severity,
                    title=title,
                    detail=f"Found: {match.group(0)[:120]}",
                )
            )

    declared = {tool.strip().lower() for tool in declared_tools}
    mentioned = {tool for word, tool in TOOL_WORDS.items() if word in _words(text)}
    undeclared = sorted(mentioned - declared)
    if undeclared:
        findings.append(
            Finding(
                code="undeclared_tools",
                severity=Severity.MEDIUM,
                title="Uses tools the skill did not declare",
                detail="Undeclared: " + ", ".join(undeclared),
            )
        )

    if not text.strip():
        findings.append(
            Finding(
                code="empty_skill",
                severity=Severity.MEDIUM,
                title="The skill says nothing",
                detail="An empty skill is usually a placeholder that will be filled later.",
            )
        )
    return findings


def worst(findings: list[Finding]) -> Severity | None:
    """The most serious finding, or None when the skill is clean."""
    for severity in (Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.LOW):
        if any(f.severity is severity for f in findings):
            return severity
    return None


#: A skill with a critical or high finding is blocked until a person
#: reviews it. Medium and low findings are recorded and allowed.
BLOCKING = (Severity.CRITICAL, Severity.HIGH)


def is_blocked(findings: list[Finding]) -> bool:
    return any(f.severity in BLOCKING for f in findings)
