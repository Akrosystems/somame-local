"""Looking after the office from the terminal.

    somame-local memory list|add TEXT|forget ID       --folder F
    somame-local routine list|add "weekdays 08:00" TEXT|remove ID --folder F
    somame-local skill list|add NAME FILE|remove NAME  --folder F
    somame-local skill search [WORDS]|install NAME|update [--index URL] --folder F
    somame-local service install|uninstall|status      --folder F [office options]
    somame-local update

``service install`` starts the web office when you log in and restarts it
if it stops: a systemd user unit on Linux, a launchd agent on macOS, a
Task Scheduler task on Windows. It runs the same command you would type,
with the options you give after ``--``.
"""

from __future__ import annotations

import argparse
import json
import platform
import shlex
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import __version__
from .marketplace import Marketplace, MarketplaceError
from .memory import Memory
from .routines import Routines
from .skills import SkillRefused, Skills

COMMANDS = ("memory", "routine", "skill", "service", "update", "conform", "desktop")
LABEL = "ai.somame.local"


def _folder(value: str) -> Path:
    folder = Path(value).expanduser().resolve()
    if not folder.is_dir():
        raise SystemExit(f"{folder} is not a folder.")
    return folder


def memory(args: list[str], folder: Path) -> int:
    store = Memory(folder)
    if not args or args[0] == "list":
        for item in store.items():
            print(f"{item['id']:>4}  {item['text']}")
        return 0
    if args[0] == "add" and len(args) > 1:
        print(f"Remembered as {store.add(' '.join(args[1:]), 'you (terminal)')['id']}.")
        return 0
    if args[0] == "forget" and len(args) == 2:
        return 0 if store.forget(int(args[1])) else 1
    raise SystemExit("memory list | add TEXT | forget ID")


def routine(args: list[str], folder: Path) -> int:
    store = Routines(folder)
    if not args or args[0] == "list":
        for item in store.items():
            print(f"{item['id']:>4}  {item['schedule']:<20} {item['request']}")
        return 0
    if args[0] == "add" and len(args) > 2:
        item = store.add(args[1], " ".join(args[2:]), "you (terminal)")
        print(f"Routine {item['id']} runs {item['schedule']}.")
        return 0
    if args[0] == "remove" and len(args) == 2:
        return 0 if store.remove(int(args[1])) else 1
    raise SystemExit('routine list | add "weekdays 08:00" TEXT | remove ID')


def skill(args: list[str], folder: Path, index: str = "") -> int:
    store = Skills(folder)
    if not args or args[0] == "list":
        versions = Marketplace(index).installed(store) if store.names() else {}
        lines = [
            name + (f"  (marketplace {versions[name]})" if name in versions else "")
            for name in store.names()
        ]
        print("\n".join(lines) or "No skills.")
        return 0
    if args[0] in ("search", "install", "update"):
        return market(args, store, index)
    if args[0] == "add" and len(args) == 3:
        try:
            notes = store.add(args[1], Path(args[2]).read_text(encoding="utf-8"))
        except SkillRefused as exc:
            print(exc, file=sys.stderr)
            return 1
        print("Added." + ("".join(f"\n  note: {n}" for n in notes)))
        return 0
    if args[0] == "remove" and len(args) == 2:
        return 0 if store.remove(args[1]) else 1
    raise SystemExit(
        "skill list | add NAME FILE | remove NAME | search [WORDS] | install NAME | update"
    )


def market(args: list[str], store: Skills, index: str) -> int:
    """Skills from a marketplace: pinned, scanned, recorded."""
    place = Marketplace(index)
    try:
        if args[0] == "search":
            have = place.installed(store)
            found = place.search(" ".join(args[1:]))
            for listing in found:
                mark = f"  [installed {have[listing.name]}]" if listing.name in have else ""
                print(f"{listing.name:<24} {listing.version:<8} {listing.summary}{mark}")
            if not found:
                print("Nothing in the marketplace matches.")
            return 0
        if args[0] == "install" and len(args) == 2:
            listing, notes = place.install(store, args[1])
            print(
                f"Installed {listing.title} {listing.version}: checksum matched, scanner passed."
                + "".join(f"\n  note: {n}" for n in notes)
            )
            return 0
        if args[0] == "update":
            pending = place.updates(store)
            if not pending:
                print("Every marketplace skill is up to date.")
                return 0
            for listing, current in pending:
                place.install(store, listing.name)
                print(f"Updated {listing.name}: {current} to {listing.version}.")
            return 0
    except MarketplaceError as exc:
        print(exc, file=sys.stderr)
        return 1
    raise SystemExit("skill search [WORDS] | install NAME | update")


def service_files(folder: Path, office_args: list[str], system: str) -> tuple[Path, str]:
    """Where the service definition goes, and what it says."""
    exe = shutil.which("somame-local") or f"{sys.executable} -m somame_local"
    command = [*shlex.split(exe), "--folder", str(folder), "--serve", *office_args]
    home = Path.home()
    if system == "Linux":
        path = home / ".config" / "systemd" / "user" / "somame-local.service"
        text = (
            "[Unit]\nDescription=Somame Local office\nAfter=network-online.target\n\n"
            f"[Service]\nExecStart={shlex.join(command)}\nRestart=on-failure\nRestartSec=10\n\n"
            "[Install]\nWantedBy=default.target\n"
        )
        return path, text
    if system == "Darwin":
        path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        arguments = "".join(f"<string>{part}</string>" for part in command)
        text = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
            f"<key>Label</key><string>{LABEL}</string>"
            f"<key>ProgramArguments</key><array>{arguments}</array>"
            "<key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>\n"
        )
        return path, text
    path = folder / ".somame" / "somame-local.cmd"
    return path, "@echo off\r\n" + subprocess.list2cmdline(command) + "\r\n"


def service(args: list[str], folder: Path, office_args: list[str]) -> int:
    system = platform.system()
    path, text = service_files(folder, office_args, system)
    action = args[0] if args else "status"
    if action == "install":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if system == "Linux":
            steps = [
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "--now", "somame-local"],
            ]
        elif system == "Darwin":
            steps = [["launchctl", "load", "-w", str(path)]]
        else:
            steps = [
                [
                    "schtasks",
                    "/Create",
                    "/F",
                    "/SC",
                    "ONLOGON",
                    "/TN",
                    "SomameLocal",
                    "/TR",
                    str(path),
                ]
            ]
        for step in steps:
            subprocess.run(step, check=False)
        print(f"Installed: {path}. The office starts when you log in and restarts if it stops.")
        return 0
    if action == "uninstall":
        if system == "Linux":
            subprocess.run(["systemctl", "--user", "disable", "--now", "somame-local"], check=False)
        elif system == "Darwin":
            subprocess.run(["launchctl", "unload", "-w", str(path)], check=False)
        else:
            subprocess.run(["schtasks", "/Delete", "/F", "/TN", "SomameLocal"], check=False)
        path.unlink(missing_ok=True)
        print("Removed. The office no longer starts by itself.")
        return 0
    print(f"{'Installed' if path.exists() else 'Not installed'}: {path}")
    return 0


def latest_version(timeout: float = 10.0) -> str:
    with urllib.request.urlopen("https://pypi.org/pypi/somame-local/json", timeout=timeout) as r:
        return str(json.loads(r.read())["info"]["version"])


def _newer(latest: str, current: str) -> bool:
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(p) for p in v.split(".") if p.isdigit())

    return parts(latest) > parts(current)


def update() -> int:
    try:
        latest = latest_version()
    except OSError as exc:
        print(f"Could not reach PyPI: {exc}", file=sys.stderr)
        return 1
    if not _newer(latest, __version__):
        print(f"somame-local {__version__} is the latest.")
        return 0
    print(
        f"somame-local {latest} is available (you have {__version__}). Update with:\n"
        f"  {sys.executable} -m pip install --upgrade somame-local\n"
        "Then restart the office (somame-local service install restarts it at login)."
    )
    return 0


def main(argv: list[str]) -> int:
    command, rest = argv[0], argv[1:]
    if command == "update":
        return update()
    if command == "conform":
        from .conformance import main as conform

        return conform(["conform", *rest])
    if command == "desktop":
        from .desktop import main as desktop

        return desktop(rest)
    office_args: list[str] = []
    if "--" in rest:
        cut = rest.index("--")
        rest, office_args = rest[:cut], rest[cut + 1 :]
    parser = argparse.ArgumentParser(prog=f"somame-local {command}")
    parser.add_argument("--folder", default=".")
    parser.add_argument("--index", default="", help="Another marketplace's index.json.")
    parser.add_argument("words", nargs="*")
    parsed = parser.parse_args(rest)
    folder = _folder(parsed.folder)
    try:
        if command == "memory":
            return memory(parsed.words, folder)
        if command == "routine":
            return routine(parsed.words, folder)
        if command == "skill":
            return skill(parsed.words, folder, parsed.index)
        return service(parsed.words, folder, office_args)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
