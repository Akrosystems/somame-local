"""`somame-local` — a supervised specialist in your terminal.

    somame-local --folder ~/books --role "bookkeeper" \\
                 --standard "ACCA Applied Skills: Financial Reporting"

    # a model you run yourself, through Ollama:
    somame-local --folder . --base-url http://localhost:11434/v1 --model llama3.1

    somame-local --folder ~/books --verify     # check the audit log

    somame-local gate                  # what needs a person, at every level
    somame-local verify audit.jsonl    # check an exported chain, Cloud's too

    # overseen from a Somame Cloud workspace, with a role from its catalogue:
    export SOMAME_CLOUD_KEY=somame_local_...
    somame-local --folder ~/books --cloud https://app.somame.example \\
                 --catalogue-role accounts-payable-specialist

    # keep the workspace's catalogue on this machine, then use it offline:
    somame-local --cloud https://app.somame.example --roles
    somame-local --folder ~/books --catalogue-role accounts-payable-specialist

    # the web office, for everyone in the room, in a browser:
    somame-local --folder ~/books --role bookkeeper --serve

    # your calendar (read a private iCal link; add events over CalDAV),
    # and opening the applications listed in .somame/apps.json:
    export SOMAME_CALDAV_USER=ama SOMAME_CALDAV_PASSWORD=app-password
    somame-local --folder ~/office --calendar https://calendar.example/private.ics \
                 --caldav https://caldav.example/ama/work/ --apps

Your key is read from ``ANTHROPIC_API_KEY`` (or ``OPENAI_API_KEY`` for an
OpenAI-compatible server that needs one). Type a request; when the
specialist wants to change something, you are shown exactly what and
asked. ``exit`` or Ctrl-D ends the session.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__, admin, channels, checks
from .apps import Applications
from .audit import AuditLog, TamperDetected
from .calendars import Calendars
from .cloud import Cloud, CloudError, Disconnected
from .gate import Decision, SupervisionLevel
from .model import DEFAULT_ANTHROPIC_MODEL, Anthropic, Model, ModelError, OpenAICompatible
from .office import Office, office_token, serve
from .roles import find as find_role
from .roles import keep as keep_roles
from .runtime import Intent
from .session import Specialist
from .store import Store, StoreError, open_store
from .workspace import PRIVATE


def _ask_in_terminal(intent: Intent, decision: Decision) -> bool:
    print(f"\n  The specialist wants to {intent.tool}: {intent.target or ''}")
    print(f"  Why it needs you: {decision.reason}")
    shown = {k: v for k, v in intent.args.items()}
    if "content" in shown:
        content = str(shown.pop("content"))
        print("  New content:\n" + "\n".join(f"    {line}" for line in content.splitlines()[:40]))
        if content.count("\n") >= 40:
            print("    …")
    if shown:
        print(f"  Details: {json.dumps(shown)}")
    try:
        answer = input("  Allow it? [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


def _calendars(args: argparse.Namespace, folder: Path) -> Calendars | None:
    """The person's calendars, when they connected any."""
    if not args.calendar and not args.caldav:
        return None
    return Calendars(
        folder,
        feeds=list(args.calendar),
        caldav=args.caldav,
        user=os.environ.get("SOMAME_CALDAV_USER", ""),
        password=os.environ.get("SOMAME_CALDAV_PASSWORD", ""),
    )


def _notice(message: str) -> None:
    print(f"  {message}")


def _download_roles(args: argparse.Namespace) -> int:
    if not args.cloud:
        print("--roles downloads a workspace's catalogue: add --cloud.", file=sys.stderr)
        return 2
    try:
        cloud = Cloud(args.cloud, os.environ.get("SOMAME_CLOUD_KEY", ""))
        policy = cloud.connect({"folder": "", "role": "", "standard": "", "level": None})
        roles = cloud.roles()
    except CloudError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    path = keep_roles(roles, policy.workspace)
    print(f"Kept {len(roles)} roles from {policy.workspace}'s catalogue in {path}.")
    return 0


@dataclass
class RunningOffice:
    """An office listening on its port, and how to stop it."""

    server: ThreadingHTTPServer
    office: Office
    store: Store
    stop: threading.Event
    token: str
    url: str

    def close(self) -> None:
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.office.close()
        self.store.close()


def start_office(
    args: argparse.Namespace,
    role: str,
    standard: str,
    cloud: Cloud | None,
    *,
    say: Any = print,
) -> RunningOffice:
    """Build the office and bind its port; the caller runs ``serve_forever``.

    Raises ``ModelError`` when the model cannot be used and ``OSError`` when
    the port is taken.
    """
    folder = args.folder.resolve()
    store = open_store(args.database, folder, folder.name)
    token = office_token(folder)

    holder: dict[str, Office] = {}

    def make(ask: Any, notice: Any) -> Specialist:
        return Specialist(
            _model(args),
            folder,
            role=role,
            standard=standard,
            level=SupervisionLevel(args.level),
            commands=args.allow_commands,
            ask=ask,
            cloud=cloud,
            notice=notice,
            context=lambda: holder["office"].context() if "office" in holder else "",
            calendars=_calendars(args, folder),
            apps=Applications(folder) if args.apps else None,
        )

    try:
        office = Office(make, store, token, folder=folder)
    except BaseException:
        store.close()
        raise
    holder["office"] = office
    stop = threading.Event()
    for channel in channels.from_environment(dict(os.environ), office.request, office.answer):
        office.listeners.append(channel.notify)
        if hasattr(channel, "handle"):
            office.webhooks[channel.route] = channel.handle
        if hasattr(channel, "run"):
            threading.Thread(target=channel.run, args=(stop,), daemon=True).start()
        say(f"  Listening on {type(channel).__name__}.")
    try:
        server = serve(office, args.host, args.port)
    except OSError:
        stop.set()
        office.close()
        store.close()
        raise
    shown = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{shown}:{server.server_address[1]}"
    return RunningOffice(server, office, store, stop, token, url)


def _serve(args: argparse.Namespace, role: str, standard: str, cloud: Cloud | None) -> int:
    try:
        running = start_office(args, role, standard, cloud)
    except OSError as exc:
        print(f"Could not listen on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 2
    print(f"The {role}'s office is open at {running.url}/?token={running.token}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "  It listens beyond this machine. Anyone with the link can use it: share it only "
            "inside your network, and put it behind HTTPS before it leaves the building."
        )
    try:
        running.server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        running.stop.set()
        running.server.server_close()
        running.office.close()
        running.store.close()
    return 0


def _model(args: argparse.Namespace) -> Model:
    if args.base_url:
        return OpenAICompatible(args.base_url, args.model, os.environ.get("OPENAI_API_KEY", ""))
    return Anthropic(os.environ.get("ANTHROPIC_API_KEY", ""), args.model or DEFAULT_ANTHROPIC_MODEL)


def _verify(folder: Path) -> int:
    path = folder.resolve() / PRIVATE / "audit.jsonl"
    if not path.exists():
        print("No audit log yet: the specialist has not done anything in this folder.")
        return 0
    log = AuditLog.from_jsonl(path.read_text(encoding="utf-8"))
    try:
        log.verify()
    except TamperDetected as exc:
        print(f"The audit log does not reproduce: {exc}")
        return 1
    print(f"The audit log reproduces: {len(log)} entries, head {log.head[:16]}…")
    return 0


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if given and given[0] in checks.COMMANDS:
        return checks.main(given)
    if given and given[0] in admin.COMMANDS:
        return admin.main(given)
    parser = argparse.ArgumentParser(prog="somame-local", description=__doc__.split("\n\n")[0])
    parser.add_argument("--folder", type=Path, default=Path.cwd(), help="Where it works.")
    parser.add_argument("--role", default="general assistant", help="What it does.")
    parser.add_argument("--standard", default="", help="The standard it works to.")
    parser.add_argument(
        "--level",
        type=int,
        choices=[0, 1, 2],
        default=1,
        help="0 read only, 1 every write asks you (default), 2 writes land with an undo.",
    )
    parser.add_argument("--allow-commands", action="store_true", help="Offer run_command.")
    parser.add_argument(
        "--calendar",
        action="append",
        default=[c for c in os.environ.get("SOMAME_CALENDAR", "").split(",") if c.strip()],
        help="An iCalendar address or file to read (repeatable). Read only.",
    )
    parser.add_argument(
        "--caldav",
        default=os.environ.get("SOMAME_CALDAV_URL", ""),
        help="A CalDAV calendar to read and add to (SOMAME_CALDAV_USER, SOMAME_CALDAV_PASSWORD).",
    )
    parser.add_argument(
        "--apps",
        action="store_true",
        help="Offer opening listed applications (.somame/apps.json), documents and web pages.",
    )
    parser.add_argument(
        "--model", default=os.environ.get("SOMAME_MODEL", ""), help="The model's name."
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("SOMAME_BASE_URL", ""),
        help="An OpenAI-compatible server's address.",
    )
    parser.add_argument("--verify", action="store_true", help="Check the audit log and stop.")
    parser.add_argument(
        "--cloud",
        default=os.environ.get("SOMAME_CLOUD_URL", ""),
        help="A Somame Cloud workspace that oversees this install (key in SOMAME_CLOUD_KEY).",
    )
    parser.add_argument(
        "--catalogue-role",
        default="",
        help="Take a role, and the standard it works to, from the workspace's catalogue.",
    )
    parser.add_argument(
        "--roles",
        action="store_true",
        help="Download the workspace's catalogue (with --cloud) to use offline, and stop.",
    )
    parser.add_argument("--serve", action="store_true", help="Run the web office.")
    parser.add_argument("--host", default="127.0.0.1", help="Where the web office listens.")
    parser.add_argument("--port", type=int, default=8765, help="The web office's port.")
    parser.add_argument(
        "--database",
        default=os.environ.get("SOMAME_DATABASE", ""),
        help="The web office's PostgreSQL database; SQLite in the folder if left out.",
    )
    parser.add_argument("--version", action="version", version=f"somame-local {__version__}")
    args = parser.parse_args(argv)

    if not args.roles and not args.folder.is_dir():
        print(f"{args.folder} is not a folder.", file=sys.stderr)
        return 2
    if args.verify:
        return _verify(args.folder)
    if args.roles:
        return _download_roles(args)
    role, standard = args.role, args.standard
    cloud = None
    try:
        if args.cloud:
            # Oversight was asked for: without it, nothing starts.
            cloud = Cloud(args.cloud, os.environ.get("SOMAME_CLOUD_KEY", ""))
            if args.catalogue_role:
                role, standard = cloud.role(args.catalogue_role)
                keep_roles(
                    [{"slug": args.catalogue_role, "title": role, "standard": standard}],
                    "",
                )
        elif args.catalogue_role:
            kept = find_role(args.catalogue_role)
            if kept is None:
                print(
                    f"{args.catalogue_role} is not in the catalogue kept on this machine. "
                    "Download it once with --cloud ... --roles.",
                    file=sys.stderr,
                )
                return 2
            role, standard = str(kept["title"]), str(kept.get("standard") or "")
        if args.serve:
            return _serve(args, role, standard, cloud)
        specialist = Specialist(
            _model(args),
            args.folder,
            role=role,
            standard=standard,
            level=SupervisionLevel(args.level),
            commands=args.allow_commands,
            ask=_ask_in_terminal,
            cloud=cloud,
            notice=_notice,
            calendars=_calendars(args, args.folder),
            apps=Applications(args.folder) if args.apps else None,
        )
    except (ModelError, TamperDetected, CloudError, StoreError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(
        f"A {role} is working in {specialist.workspace.folder} at level "
        f"{int(specialist.level)}. Type a request, or exit."
    )
    if cloud is not None and cloud.policy is not None:
        answered = "there" if cloud.policy.approvals_in_cloud else "here"
        print(
            f"Overseen by {cloud.policy.workspace} in Somame Cloud as "
            f"\u201c{cloud.policy.install}\u201d: its log is sent there, and what it holds "
            f"is answered {answered}."
        )
    while True:
        try:
            request = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if request.lower() in ("exit", "quit"):
            return 0
        if not request:
            continue
        try:
            print(f"\n{role}> {specialist.handle(request)}")
        except Disconnected as exc:
            print(f"\n{exc} Stopping.", file=sys.stderr)
            return 3
        except ModelError as exc:
            print(f"\n{exc}", file=sys.stderr)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
