"""Opening things on the person's computer: applications they listed,
documents in the folder, and web pages.

Only what the person allowed:

- **Applications** come from ``.somame/apps.json`` in the folder, which the
  person writes and the specialist cannot read or change, as
  ``{"Spreadsheet": ["libreoffice", "--calc"], "Notes": "notepad"}``. A
  name not in the list cannot be opened, and the command is started
  directly, never through a shell.
- **Documents** must be inside the folder and of a kind that only opens
  (a PDF, a spreadsheet, a picture...). Anything that would run instead of
  open (a script, a program, a shortcut) is refused.
- **Web pages** must be ``http`` or ``https``. A page opens in the person's
  browser with their sign-ins, so it is asked every time, at every level.

Opening is an ``execute`` action: at approve-every-write it waits for the
person. Closing what was opened is the person's: there is no undo, so
applications and documents are declared costly and web pages
irreversible. Driving an application further (keystrokes, scripting) is
``run_command``, which asks every time.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .gate import ActionClass, Reversibility
from .runtime import Tool
from .workspace import PRIVATE, Workspace

__all__ = ["Applications"]

#: Kinds of file that open in an application rather than run.
DOCUMENTS = frozenset(
    {
        ".pdf", ".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".rtf",
        ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp",
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg",
        ".mp3", ".wav", ".m4a", ".ogg", ".mp4", ".mov", ".webm", ".ics", ".vcf", ".eml",
    }
)  # fmt: skip

Launch = Callable[[Sequence[str]], None]
"""Start a program without waiting for it. Injected in tests."""


def _launch(command: Sequence[str]) -> None:
    subprocess.Popen(
        list(command),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=sys.platform != "win32",
    )


#: What hands a document or an address to its usual application, without a
#: shell parsing it.
OPENERS = {"win32": "explorer", "darwin": "open"}


def _open_with_default(target: str) -> list[str]:
    """The command that opens a file or address in its default application."""
    return [OPENERS.get(sys.platform, "xdg-open"), target]


class Applications:
    def __init__(self, folder: Path, *, launch: Launch = _launch) -> None:
        self.workspace = Workspace(folder)
        self.launch = launch

    @property
    def listed(self) -> dict[str, list[str]]:
        found = self.workspace.folder / PRIVATE / "apps.json"
        if not found.exists():
            return {}
        try:
            data = json.loads(found.read_text(encoding="utf-8"))
        except ValueError:
            return {}
        apps: dict[str, list[str]] = {}
        for name, command in dict(data).items():
            if isinstance(command, str) and command.strip():
                apps[str(name)] = [command]
            elif isinstance(command, list) and command and all(isinstance(c, str) for c in command):
                apps[str(name)] = list(command)
        return apps

    def list_applications(self, args: Mapping[str, Any]) -> dict[str, Any]:
        names = sorted(self.listed)
        out: dict[str, Any] = {"applications": names}
        if not names:
            out["note"] = (
                "No applications are listed. The person lists them in .somame/apps.json, "
                'such as {"Notes": "notepad"}.'
            )
        return out

    def open_application(self, args: Mapping[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "")
        listed = self.listed
        match = next((n for n in listed if n.lower() == name.lower()), None)
        if match is None:
            raise PermissionError(
                f"{name!r} is not one of the applications the person listed "
                f"({', '.join(sorted(listed)) or 'none'})."
            )
        command = list(listed[match])
        if args.get("file"):
            command.append(str(self._document(str(args["file"]))))
        self.launch(command)
        return {"opened": match, "file": args.get("file")}

    def _document(self, relative: str) -> Path:
        target = self.workspace.path(relative)
        if not target.is_file():
            raise FileNotFoundError(f"{relative!r} is not a file in the folder.")
        if target.suffix.lower() not in DOCUMENTS:
            raise PermissionError(
                f"{relative!r} is a {target.suffix or 'file without an extension'}, which could "
                "run rather than open. Only documents, pictures and media are opened."
            )
        return target

    def open_document(self, args: Mapping[str, Any]) -> dict[str, Any]:
        target = self._document(str(args["path"]))
        self.launch(_open_with_default(str(target)))
        return {"opened": str(args["path"])}

    def open_web_page(self, args: Mapping[str, Any]) -> dict[str, Any]:
        url = str(args.get("url") or "").strip()
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise PermissionError("Only http and https web pages are opened.")
        if any(ch in url for ch in ("\n", "\r", "\t", " ", '"')):
            raise ValueError("That address has spaces or quotes in it.")
        self.launch(_open_with_default(url))
        return {"opened": url}

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "list_applications",
                ActionClass.READ,
                Reversibility.REVERSIBLE,
                self.list_applications,
                description="The applications the person allows you to open.",
            ),
            Tool(
                "open_application",
                ActionClass.EXECUTE,
                Reversibility.COSTLY,
                self.open_application,
                description=(
                    "Open one of the person's listed applications, optionally with a document "
                    "from the folder."
                ),
            ),
            Tool(
                "open_document",
                ActionClass.EXECUTE,
                Reversibility.COSTLY,
                self.open_document,
                description="Open a document from the folder in its usual application.",
            ),
            Tool(
                "open_web_page",
                ActionClass.EXECUTE,
                Reversibility.IRREVERSIBLE,
                self.open_web_page,
                description="Open a web page in the person's browser. They are asked every time.",
            ),
        ]


SCHEMAS: dict[str, dict[str, Any]] = {
    "list_applications": {"type": "object", "properties": {}},
    "open_application": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "As list_applications names it."},
            "file": {"type": "string", "description": "Optional document in the folder."},
        },
        "required": ["name"],
    },
    "open_document": {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "The document in the folder."}},
        "required": ["path"],
    },
    "open_web_page": {
        "type": "object",
        "properties": {"url": {"type": "string", "description": "http or https only."}},
        "required": ["url"],
    },
}
