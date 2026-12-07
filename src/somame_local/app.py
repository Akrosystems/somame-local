"""Somame Local as an application: open it from the Start menu, the Dock or
the desktop, and it runs the office and shows its window.

The first time, a settings window asks for the folder the specialist works
in, its role, its supervision level and its model: Claude with an
Anthropic key, an OpenAI-compatible service (NVIDIA, OpenAI, Groq, LM
Studio) or a model on this computer through Ollama. After that it starts
straight into the office window. *Settings* in that window changes them.

The model key is kept out of plain files where the system allows: on
Windows it is sealed with the system's per-user data protection (DPAPI),
so only this user on this computer can open it; on macOS and Linux it is
kept in a settings file only this user can read. It is put into this
process's environment when the office starts and goes nowhere else.

The office is the same one ``somame-local --serve`` runs, on this computer
only (127.0.0.1); closing the window stops it.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import ctypes
import importlib
import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from .model import DEFAULT_ANTHROPIC_MODEL, ModelError

__all__ = ["PROVIDERS", "Settings", "check", "load", "main", "save", "seal", "unseal"]

APP = "Somame Local"
#: Read once, as a plain string, so each system's branch is checked on every system.
PLATFORM: str = sys.platform

#: provider -> (what the person is shown, default address, default model)
PROVIDERS: dict[str, tuple[str, str, str]] = {
    "anthropic": ("Claude, with an Anthropic key", "", DEFAULT_ANTHROPIC_MODEL),
    "openai": (
        "An OpenAI-compatible service (NVIDIA, OpenAI, Groq, LM Studio)",
        "https://integrate.api.nvidia.com/v1",
        "",
    ),
    "ollama": ("A model on this computer (Ollama)", "http://localhost:11434/v1", "llama3.1"),
}

LEVELS = {
    0: "0: it reads and drafts only",
    1: "1: every change asks you first (recommended)",
    2: "2: changes land, and you can undo them",
}


def home() -> Path:
    """Where the application keeps its settings and log."""
    override = os.environ.get("SOMAME_LOCAL_HOME")
    if override:
        return Path(override)
    if PLATFORM == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP
    if PLATFORM == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "somame-local"


def default_folder() -> Path:
    documents = Path.home() / "Documents"
    return (documents if documents.is_dir() else Path.home()) / "Somame Office"


@dataclass
class Settings:
    folder: str = field(default_factory=lambda: str(default_folder()))
    role: str = "office assistant"
    level: int = 1
    provider: str = "anthropic"
    base_url: str = ""
    model: str = DEFAULT_ANTHROPIC_MODEL
    #: The key as kept on disk, sealed (see :func:`seal`); empty for none.
    key_sealed: str = ""
    calendar: str = ""
    apps: bool = True
    port: int = 8765
    open_at_sign_in: bool = False


# --------------------------------------------------------------------------
# The key, sealed
# --------------------------------------------------------------------------


class _Blob(ctypes.Structure):
    _fields_: ClassVar[list[tuple[str, Any]]] = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    """Windows' per-user data protection: only this user on this computer
    can open what it sealed."""
    windll: Any = getattr(ctypes, "windll")  # noqa: B009 - exists only on Windows
    buffer = ctypes.create_string_buffer(data, len(data))
    given = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    call = windll.crypt32.CryptProtectData if protect else windll.crypt32.CryptUnprotectData
    # 0x1: never show a prompt.
    if not call(ctypes.byref(given), None, None, None, None, 0x1, ctypes.byref(out)):
        raise OSError("Windows could not seal or open the model key for this user.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        windll.kernel32.LocalFree(out.pbData)


def seal(key: str) -> str:
    if not key:
        return ""
    if PLATFORM == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(key.encode(), protect=True)).decode()
    return "file:" + base64.b64encode(key.encode()).decode()


def unseal(sealed: str) -> str:
    if not sealed:
        return ""
    kind, _, data = sealed.partition(":")
    raw = base64.b64decode(data)
    if kind == "dpapi":
        return _dpapi(raw, protect=False).decode()
    return raw.decode()


# --------------------------------------------------------------------------
# Settings on disk
# --------------------------------------------------------------------------


def _settings_file() -> Path:
    return home() / "settings.json"


def load() -> Settings | None:
    path = _settings_file()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    known = {f for f in Settings.__dataclass_fields__}
    return Settings(**{k: v for k, v in dict(data).items() if k in known})


def save(settings: Settings) -> Path:
    path = _settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    with contextlib.suppress(OSError):
        path.chmod(0o600)  # read and written by this user only, where the system honours it
    return path


def check(settings: Settings) -> list[str]:
    """What must be fixed before the office can start."""
    problems = []
    if not settings.folder.strip():
        problems.append("Choose the folder the specialist works in.")
    if settings.provider not in PROVIDERS:
        problems.append("Choose a model.")
    elif settings.provider == "anthropic" and not settings.key_sealed:
        problems.append("Paste your Anthropic key.")
    elif settings.provider != "anthropic":
        if not settings.base_url.startswith(("http://", "https://")):
            problems.append("The model's address starts with http:// or https://.")
        if not settings.model.strip():
            problems.append("Name the model, such as llama3.1.")
    if settings.level not in LEVELS:
        problems.append("Choose a supervision level.")
    return problems


# --------------------------------------------------------------------------
# Starting the office
# --------------------------------------------------------------------------


def free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return int(probe.getsockname()[1])
    raise OSError("No port is free on this computer.")


def namespace(settings: Settings, port: int) -> argparse.Namespace:
    """The options ``somame-local --serve`` would have been given."""
    remote = settings.provider != "anthropic"
    return argparse.Namespace(
        folder=Path(settings.folder),
        base_url=settings.base_url if remote else "",
        model=settings.model,
        level=settings.level,
        allow_commands=False,
        apps=settings.apps,
        calendar=[settings.calendar] if settings.calendar.strip() else [],
        caldav=os.environ.get("SOMAME_CALDAV_URL", ""),
        database="",
        host="127.0.0.1",
        port=port,
    )


def already_running(settings: Settings) -> str | None:
    """The address of this folder's office if it is already open."""
    token_file = Path(settings.folder) / ".somame" / "office.token"
    if not token_file.exists():
        return None
    token = token_file.read_text(encoding="utf-8").strip()
    url = f"http://127.0.0.1:{settings.port}"
    request = urllib.request.Request(f"{url}/api/status", headers={"X-Office-Token": token})
    try:
        with urllib.request.urlopen(request, timeout=2):
            return url
    except (urllib.error.URLError, OSError):
        return None


def launch(settings: Settings) -> Any:
    """Start this folder's office on this computer and return it running."""
    from .cli import start_office

    Path(settings.folder).mkdir(parents=True, exist_ok=True)
    variable = "ANTHROPIC_API_KEY" if settings.provider == "anthropic" else "OPENAI_API_KEY"
    os.environ[variable] = unseal(settings.key_sealed)
    running = start_office(
        namespace(settings, free_port(settings.port)),
        settings.role,
        "",
        None,
        say=lambda message: None,
    )
    threading.Thread(target=running.server.serve_forever, daemon=True).start()
    return running


def open_at_sign_in(enabled: bool) -> None:
    """Start the application when this user signs in (Windows, installed copy)."""
    if PLATFORM != "win32" or not getattr(sys, "frozen", False):
        return
    # By name: the module exists only on Windows, and the type checker runs everywhere.
    winreg: Any = importlib.import_module("winreg")

    key = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Run",
        0,
        winreg.KEY_SET_VALUE,
    )
    with key:
        if enabled:
            winreg.SetValueEx(key, APP, 0, winreg.REG_SZ, f'"{sys.executable}"')
        else:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, APP)


# --------------------------------------------------------------------------
# The windows
# --------------------------------------------------------------------------


def ask_settings(
    current: Settings | None,
    *,
    parent: Any = None,
    problem: str = "",
) -> Settings | None:  # pragma: no cover - needs a display
    """The settings window. Returns the new settings, or None if cancelled."""
    import tkinter as tk
    from tkinter import filedialog, ttk

    settings = current or Settings()
    window: Any = tk.Toplevel(parent) if parent is not None else tk.Tk()
    window.title(f"{APP}: settings")
    window.resizable(False, False)
    from .desktop import set_icon

    set_icon(window)
    frame = ttk.Frame(window, padding=16)
    frame.grid(sticky="nsew")
    result: dict[str, Settings | None] = {"settings": None}

    folder = tk.StringVar(value=settings.folder)
    role = tk.StringVar(value=settings.role)
    provider = tk.StringVar(value=settings.provider)
    base_url = tk.StringVar(value=settings.base_url)
    model = tk.StringVar(value=settings.model)
    key = tk.StringVar()
    level = tk.StringVar(value=LEVELS.get(settings.level, LEVELS[1]))
    calendar = tk.StringVar(value=settings.calendar)
    apps = tk.BooleanVar(value=settings.apps)
    sign_in = tk.BooleanVar(value=settings.open_at_sign_in)
    message = tk.StringVar(value=problem)

    row = 0

    def label(text: str) -> None:
        ttk.Label(frame, text=text).grid(row=row, column=0, sticky="w", pady=3)

    label("Folder it works in")
    ttk.Entry(frame, textvariable=folder, width=46).grid(row=row, column=1, sticky="we")
    ttk.Button(
        frame,
        text="Choose…",
        command=lambda: folder.set(
            filedialog.askdirectory(initialdir=folder.get()) or folder.get()
        ),
    ).grid(row=row, column=2, padx=(6, 0))
    row += 1
    label("Its role")
    ttk.Entry(frame, textvariable=role, width=46).grid(row=row, column=1, sticky="we")
    row += 1
    label("Supervision")
    ttk.Combobox(
        frame, textvariable=level, values=list(LEVELS.values()), state="readonly", width=44
    ).grid(row=row, column=1, sticky="we")
    row += 1
    ttk.Separator(frame).grid(row=row, column=0, columnspan=3, sticky="we", pady=8)
    row += 1
    label("Its model")
    choices = ttk.Frame(frame)
    choices.grid(row=row, column=1, columnspan=2, sticky="w")

    def picked() -> None:
        name = provider.get()
        _, address, default_model = PROVIDERS[name]
        if name == "anthropic":
            base_url.set("")
        elif not base_url.get() or base_url.get() in (p[1] for p in PROVIDERS.values()):
            base_url.set(address)
        if not model.get() or model.get() in (p[2] for p in PROVIDERS.values() if p[2]):
            model.set(default_model)
        address_entry.configure(state="disabled" if name == "anthropic" else "normal")
        key_entry.configure(state="disabled" if name == "ollama" else "normal")

    for name, (shown, _, _) in PROVIDERS.items():
        ttk.Radiobutton(choices, text=shown, value=name, variable=provider, command=picked).pack(
            anchor="w"
        )
    row += 1
    label("Address")
    address_entry = ttk.Entry(frame, textvariable=base_url, width=46)
    address_entry.grid(row=row, column=1, sticky="we")
    row += 1
    label("Model name")
    ttk.Entry(frame, textvariable=model, width=46).grid(row=row, column=1, sticky="we")
    row += 1
    label("Key")
    key_entry = ttk.Entry(frame, textvariable=key, show="•", width=46)
    key_entry.grid(row=row, column=1, sticky="we")
    row += 1
    hint = "Kept as it is if left empty." if settings.key_sealed else "Sealed for this user only."
    ttk.Label(frame, text=hint, foreground="#666").grid(row=row, column=1, sticky="w")
    row += 1
    ttk.Separator(frame).grid(row=row, column=0, columnspan=3, sticky="we", pady=8)
    row += 1
    label("Calendar (optional)")
    ttk.Entry(frame, textvariable=calendar, width=46).grid(row=row, column=1, sticky="we")
    row += 1
    ttk.Label(frame, text="A private iCal link, or an .ics file", foreground="#666").grid(
        row=row, column=1, sticky="w"
    )
    row += 1
    ttk.Checkbutton(
        frame, text="Let it open listed apps, documents and web pages (it asks)", variable=apps
    ).grid(row=row, column=1, columnspan=2, sticky="w")
    row += 1
    if PLATFORM == "win32" and getattr(sys, "frozen", False):
        ttk.Checkbutton(frame, text="Open Somame Local when I sign in", variable=sign_in).grid(
            row=row, column=1, columnspan=2, sticky="w"
        )
        row += 1
    ttk.Label(frame, textvariable=message, foreground="#b53a25", wraplength=420).grid(
        row=row, column=0, columnspan=3, sticky="w", pady=(8, 0)
    )
    row += 1

    def done() -> None:
        chosen_level = next(n for n, text in LEVELS.items() if text == level.get())
        new = Settings(
            folder=folder.get().strip(),
            role=role.get().strip() or "office assistant",
            level=chosen_level,
            provider=provider.get(),
            base_url=base_url.get().strip(),
            model=model.get().strip(),
            key_sealed=seal(key.get().strip()) if key.get().strip() else settings.key_sealed,
            calendar=calendar.get().strip(),
            apps=bool(apps.get()),
            port=settings.port,
            open_at_sign_in=bool(sign_in.get()),
        )
        if new.provider == "ollama":
            new.key_sealed = ""
        problems = check(new)
        if problems:
            message.set(" ".join(problems))
            return
        with contextlib.suppress(OSError):
            open_at_sign_in(new.open_at_sign_in)
        result["settings"] = new
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=row, column=0, columnspan=3, sticky="e", pady=(10, 0))
    ttk.Button(buttons, text="Cancel", command=window.destroy).pack(side="right")
    ttk.Button(buttons, text="Save and open", command=done).pack(side="right", padx=6)
    picked()
    if parent is None:
        window.mainloop()
    else:
        window.transient(parent)
        window.grab_set()
        parent.wait_window(window)
    return result["settings"]


def _quiet_output() -> None:
    """An installed copy has no console: keep what it says in a log file."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    home().mkdir(parents=True, exist_ok=True)
    log = (home() / "somame-local.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - needs a display
    parser = argparse.ArgumentParser(prog="somame-local-app")
    parser.add_argument("--settings", action="store_true", help="Change the settings first.")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    _quiet_output()
    from tkinter import messagebox

    from .desktop import OfficeClient, run

    settings = load()
    if settings is None or args.settings or check(settings):
        settings = ask_settings(settings)
        if settings is None:
            return 0
        save(settings)

    def change(parent: Any) -> None:
        nonlocal settings
        new = ask_settings(settings, parent=parent)
        if new is not None:
            settings = new
            save(new)
            messagebox.showinfo(APP, "Saved. Close Somame Local and open it again to use them.")

    url = already_running(settings)
    if url is not None:
        token = (Path(settings.folder) / ".somame" / "office.token").read_text().strip()
        return run(
            OfficeClient(url, token), f"{url}/?token={token}", actions=[("Settings", change)]
        )
    while True:
        try:
            running = launch(settings)
            break
        except (ModelError, OSError, ValueError) as exc:
            new = ask_settings(settings, problem=f"It could not start: {exc}")
            if new is None:
                return 1
            settings = new
            save(new)
    try:
        return run(
            OfficeClient(running.url, running.token),
            f"{running.url}/?token={running.token}",
            actions=[("Settings", change)],
        )
    finally:
        running.close()
