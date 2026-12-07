"""The office in a desktop window.

``somame-local desktop`` opens a native window (Tk, part of Python's
standard library, on Windows, macOS and Linux) onto an office already
running in a folder, the way ``somame-local service install`` runs one at
login. It shows the specialist's replies, asks you about waiting approvals
with Approve and Decline buttons, takes new requests, and opens the full
web office in your browser. It reads the folder's office token, so it
works only for the person whose folder it is.

The window is a client of the office's own API: everything it does, the
web office and Telegram can do too, and everything is in the same audit.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

POLL_MS = 2500


class OfficeUnavailable(RuntimeError):
    pass


class OfficeClient:
    """The office's API, with its token."""

    def __init__(self, base: str, token: str) -> None:
        self.base = base.rstrip("/")
        self.token = token

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        request = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"X-Office-Token": self.token, "Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read() or b"{}").get("detail") or str(exc)
            except ValueError:
                detail = str(exc)
            raise OfficeUnavailable(str(detail)) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise OfficeUnavailable(
                "The office is not running here. Start it with `somame-local office` or "
                "`somame-local service install`, then try again."
            ) from exc
        return json.loads(raw) if raw else {}

    def status(self) -> dict[str, Any]:
        return dict(self._call("GET", "/api/status"))

    def messages(self, after: int = 0) -> list[dict[str, Any]]:
        return list(self._call("GET", f"/api/messages?after={after}"))

    def approvals(self) -> list[dict[str, Any]]:
        return list(self._call("GET", "/api/approvals"))

    def ask(self, text: str, by: str) -> None:
        self._call("POST", "/api/requests", {"text": text, "by": by})

    def answer(self, approval_id: int, approve: bool, by: str) -> None:
        self._call("POST", f"/api/approvals/{approval_id}", {"approve": approve, "by": by})


@dataclass
class View:
    """What the window shows, kept apart from Tk so it can be tested."""

    status: dict[str, Any] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)
    waiting: list[dict[str, Any]] = field(default_factory=list)
    last: int = 0
    problem: str = ""

    def refresh(self, client: OfficeClient) -> bool:
        """Fetch what changed. True when there is a new approval to ask about."""
        try:
            self.status = client.status()
            for message in client.messages(after=self.last):
                self.last = max(self.last, int(message["id"]))
                who = message.get("author") or message.get("role") or ""
                self.lines.append(f"{who}: {message.get('text', '')}".strip())
            before = {a["id"] for a in self.waiting}
            self.waiting = [a for a in client.approvals() if a.get("state") == "pending"]
            self.problem = ""
        except OfficeUnavailable as exc:
            self.problem = str(exc)
            return False
        self.lines = self.lines[-500:]
        return any(a["id"] not in before for a in self.waiting)

    def title(self) -> str:
        role = str(self.status.get("role") or "office").replace("-", " ")
        count = len(self.waiting)
        return f"({count}) Somame Local: {role}" if count else f"Somame Local: {role}"

    def state(self) -> str:
        if self.problem:
            return self.problem
        if self.status.get("stopped"):
            return f"Stopped: {self.status['stopped']}"
        busy = "working" if self.status.get("busy") else "ready"
        return f"{self.status.get('folder', '')} · supervision level {self.status.get('level')} · {busy}"


def office_address(folder: Path, host: str, port: int) -> tuple[str, str]:
    """The office's base address and token for a folder."""
    token_file = folder.resolve() / ".somame" / "office.token"
    if not token_file.exists():
        raise OfficeUnavailable(
            f"No office has run in {folder.resolve()} yet. Start one there first with "
            "`somame-local office --folder ...`."
        )
    return f"http://{host}:{port}", token_file.read_text(encoding="utf-8").strip()


def set_icon(window: Any) -> None:  # pragma: no cover - needs a display
    """Somame's mark on a window, on Windows (elsewhere the system decides)."""
    icon = Path(__file__).parent / "assets" / "somame.ico"
    if sys.platform == "win32" and icon.exists():
        import contextlib

        with contextlib.suppress(Exception):
            window.iconbitmap(default=str(icon))


def run(
    client: OfficeClient,
    web_url: str,
    actions: Sequence[tuple[str, Callable[[Any], None]]] = (),
) -> int:  # pragma: no cover - needs a display
    """The window. ``actions`` are extra buttons, each given the window."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    if sys.platform == "win32":
        # Sharp text on scaled screens instead of a blurred bitmap.
        import contextlib
        import ctypes

        with contextlib.suppress(AttributeError, OSError):
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    me = getpass.getuser() or "me"
    view = View()
    root = tk.Tk()
    root.title("Somame Local")
    root.geometry("860x560")
    root.minsize(560, 380)
    set_icon(root)

    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    state = ttk.Label(top, text="Connecting…")
    state.pack(side="left")
    ttk.Button(top, text="Open the web office", command=lambda: webbrowser.open(web_url)).pack(
        side="right"
    )

    def on_window(act: Callable[[Any], None]) -> Callable[[], None]:
        return lambda: act(root)

    for name, action in actions:
        ttk.Button(top, text=name, command=on_window(action)).pack(side="right", padx=(0, 6))

    panes = ttk.PanedWindow(root, orient="horizontal")
    panes.pack(fill="both", expand=True, padx=8)
    left = ttk.Frame(panes)
    right = ttk.Frame(panes, padding=(8, 0, 0, 0))
    panes.add(left, weight=3)
    panes.add(right, weight=2)

    ttk.Label(left, text="Conversation").pack(anchor="w")
    log = tk.Text(left, wrap="word", state="disabled", height=20, font="TkDefaultFont")
    log.pack(fill="both", expand=True)

    ttk.Label(right, text="Waiting for your answer").pack(anchor="w")
    waiting = tk.Listbox(right, height=10, activestyle="dotbox")
    waiting.pack(fill="both", expand=True)
    reason = ttk.Label(right, text="", wraplength=300, justify="left")
    reason.pack(fill="x", pady=4)
    buttons = ttk.Frame(right)
    buttons.pack(fill="x")

    def chosen() -> dict[str, Any] | None:
        picked = waiting.curselection()  # type: ignore[no-untyped-call]
        return view.waiting[picked[0]] if picked and picked[0] < len(view.waiting) else None

    def decide(approve: bool) -> None:
        item = chosen()
        if item is None:
            return
        verb = "approve" if approve else "decline"
        if not messagebox.askyesno(
            "Somame Local", f"{verb.title()} #{item['id']}: {item['tool']} {item['target']}?"
        ):
            return
        try:
            client.answer(int(item["id"]), approve, f"{me} (desktop)")
        except OfficeUnavailable as exc:
            messagebox.showerror("Somame Local", str(exc))
        tick(schedule=False)

    ttk.Button(buttons, text="Approve", command=lambda: decide(True)).pack(side="left")
    ttk.Button(buttons, text="Decline", command=lambda: decide(False)).pack(side="left", padx=6)

    def show_reason(_event: object = None) -> None:
        item = chosen()
        reason.configure(text=str(item.get("reason", "")) if item else "")

    waiting.bind("<<ListboxSelect>>", show_reason)

    bottom = ttk.Frame(root, padding=8)
    bottom.pack(fill="x")
    entry = ttk.Entry(bottom)
    entry.pack(side="left", fill="x", expand=True)

    def send(_event: object = None) -> None:
        text = entry.get().strip()
        if not text:
            return
        try:
            client.ask(text, f"{me} (desktop)")
            entry.delete(0, "end")
        except OfficeUnavailable as exc:
            messagebox.showerror("Somame Local", str(exc))
        tick(schedule=False)

    entry.bind("<Return>", send)
    ttk.Button(bottom, text="Ask", command=send).pack(side="left", padx=(6, 0))

    shown = {"lines": 0}

    def tick(schedule: bool = True) -> None:
        fresh = view.refresh(client)
        state.configure(text=view.state())
        root.title(view.title())
        if len(view.lines) != shown["lines"]:
            log.configure(state="normal")
            log.delete("1.0", "end")
            log.insert("end", "\n\n".join(view.lines))
            log.configure(state="disabled")
            log.see("end")
            shown["lines"] = len(view.lines)
        waiting.delete(0, "end")
        for item in view.waiting:
            waiting.insert("end", f"#{item['id']} {item['tool']} {item['target']}"[:120])
        if fresh:
            root.bell()
            root.deiconify()
            root.lift()
        if schedule:
            root.after(POLL_MS, tick)

    tick()
    root.mainloop()
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="somame-local desktop")
    parser.add_argument("--folder", type=Path, default=Path("."))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    try:
        base, token = office_address(args.folder, args.host, args.port)
    except OfficeUnavailable as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        import tkinter  # noqa: F401
    except ImportError:  # pragma: no cover - some Linux Pythons ship without Tk
        print(
            "This Python has no Tk. Install it (for example `sudo apt install python3-tk`) or "
            f"use the web office at {base}/?token={token}",
            file=sys.stderr,
        )
        return 2
    return run(OfficeClient(base, token), f"{base}/?token={token}")
