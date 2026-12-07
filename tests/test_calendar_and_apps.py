"""The person's calendar, and opening things on their computer."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from somame_local.apps import Applications
from somame_local.calendars import Calendars, Event, agenda, parse_ics, to_ics
from somame_local.gate import SupervisionLevel
from somame_local.model import Call, Reply
from somame_local.runtime import Intent
from somame_local.session import Specialist

FEED = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:standup@example\r\n"
    "DTSTART:20261214T090000\r\n"
    "DTEND:20261214T091500\r\n"
    "SUMMARY:Stand-up\r\n"
    "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=6\r\n"
    "EXDATE:20261216T090000\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:board@example\r\n"
    "DTSTART:20261215T140000Z\r\n"
    "DURATION:PT2H\r\n"
    "SUMMARY:Board meeting\\, quarterly\r\n"
    "LOCATION:Room 4\\; first floor\r\n"
    "DESCRIPTION:Bring the accounts.\\nAnd the minutes.\r\n"
    " Folded on.\r\n"
    "BEGIN:VALARM\r\n"
    "SUMMARY:Not the event's title\r\n"
    "END:VALARM\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:holiday@example\r\n"
    "DTSTART;VALUE=DATE:20261225\r\n"
    "DTEND;VALUE=DATE:20261226\r\n"
    "SUMMARY:Christmas Day\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:gone@example\r\n"
    "DTSTART:20261214T100000\r\n"
    "SUMMARY:Cancelled thing\r\n"
    "STATUS:CANCELLED\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_an_icalendar_feed_is_read() -> None:
    events = {e.uid: e for e in parse_ics(FEED)}
    assert set(events) == {"standup@example", "board@example", "holiday@example"}
    board = events["board@example"]
    assert board.title == "Board meeting, quarterly"
    assert board.location == "Room 4; first floor"
    assert board.notes == "Bring the accounts.\nAnd the minutes.Folded on."
    assert board.start == datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    assert board.end == datetime(2026, 12, 15, 16, 0, tzinfo=UTC)
    assert events["holiday@example"].all_day
    assert events["standup@example"].repeats


def test_repeating_events_are_expanded_within_the_window() -> None:
    week = agenda(FEED, date(2026, 12, 14), 7)
    standups = [e.start for e in week if e.title == "Stand-up"]
    # Monday, (Wednesday skipped by EXDATE), Friday.
    assert standups == [datetime(2026, 12, 14, 9, 0), datetime(2026, 12, 18, 9, 0)]
    assert [e.title for e in week].count("Board meeting, quarterly") == 1
    # COUNT=6 counts the skipped Wednesday: Mon, (Wed), Fri, Mon, Wed, Fri.
    month = agenda(FEED, date(2026, 12, 1), 31)
    assert len([e for e in month if e.title == "Stand-up"]) == 5
    # The sixth and last stand-up falls on Christmas Day; nothing after it.
    holiday = agenda(FEED, date(2026, 12, 25), 1)
    assert [e.title for e in holiday] == ["Christmas Day", "Stand-up"]
    assert agenda(FEED, date(2026, 12, 26), 7) == []


def test_an_event_written_reads_back_the_same() -> None:
    event = Event(
        uid="x@somame-local",
        title=("Supplier call; pricing, terms \\ notes " + "and a long title " * 6).strip(),
        start=datetime(2026, 12, 16, 10, 30),
        end=datetime(2026, 12, 16, 11, 0),
        location="Video",
        notes="Line one\nLine two",
    )
    text = to_ics(event)
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    back = parse_ics(text)[0]
    assert (back.title, back.start, back.end, back.location, back.notes) == (
        event.title,
        event.start,
        event.end,
        event.location,
        event.notes,
    )


class FakeServer:
    def __init__(self) -> None:
        self.events: dict[str, bytes] = {}
        self.seen: list[tuple[str, str, dict[str, str]]] = []

    def __call__(
        self, url: str, method: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        self.seen.append((method, url, dict(headers)))
        if url.startswith("https://feed.example/"):
            return 200, FEED.encode()
        if method == "PUT":
            if url in self.events and headers.get("If-None-Match") == "*":
                return 412, b""
            self.events[url] = body or b""
            return 201, b""
        if method == "DELETE":
            return (204, b"") if self.events.pop(url, None) is not None else (404, b"")
        if method == "REPORT":
            parts = "".join(
                "<d:response><d:propstat><d:prop><c:calendar-data>"
                + body.decode().replace("&", "&amp;").replace("<", "&lt;")
                + "</c:calendar-data></d:prop></d:propstat></d:response>"
                for body in self.events.values()
            )
            return 207, (
                '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                + parts
                + "</d:multistatus>"
            ).encode()
        return 405, b""


def test_caldav_events_are_added_read_and_undone(tmp_path: Path) -> None:
    server = FakeServer()
    calendars = Calendars(
        tmp_path,
        feeds=["webcal://feed.example/private-token-abc/basic.ics"],
        caldav="https://dav.example/ama/work",
        user="ama",
        password="app-pass",
        fetch=server,
    )
    added = calendars.add({"title": "Dentist", "start": "2026-12-17T08:00", "duration_minutes": 45})
    assert added["where"] == "caldav" and added["url"].startswith("https://dav.example/ama/work/")
    method, _, headers = server.seen[-1]
    assert method == "PUT" and headers["If-None-Match"] == "*"
    assert headers["Authorization"].startswith("Basic ")

    week = calendars.agenda({"start": "2026-12-14", "days": 7})
    titles = [e["title"] for e in week["events"]]
    assert "Dentist" in titles and "Board meeting, quarterly" in titles
    # The secret part of a private calendar link is never repeated back.
    assert all("private-token" not in e["calendar"] for e in week["events"])
    assert {e["calendar"] for e in week["events"]} == {"feed.example", "dav.example"}

    calendars.undo_add({}, added)
    assert server.events == {}


def test_without_caldav_an_event_is_an_ics_file_to_open(tmp_path: Path) -> None:
    calendars = Calendars(tmp_path)
    added = calendars.add({"title": "Pay VAT", "start": "2026-12-31"})
    assert added["where"] == "file"
    written = tmp_path / added["path"]
    assert written.exists() and "DTSTART;VALUE=DATE:20261231" in written.read_text()
    calendars.undo_add({}, added)
    assert not written.exists()
    with pytest.raises(ValueError, match="end after it starts"):
        calendars.add({"title": "x", "start": "2026-12-31T10:00", "end": "2026-12-31T09:00"})
    with pytest.raises(ValueError, match="not a date"):
        calendars.add({"title": "x", "start": "next Tuesday"})
    empty = calendars.agenda({})
    assert empty["events"] == [] and "No calendar is connected" in empty["note"]


def test_a_feed_that_fails_is_reported_not_fatal(tmp_path: Path) -> None:
    def down(
        url: str, method: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        return 503, b""

    local = tmp_path / "team.ics"
    local.write_text(FEED, encoding="utf-8")
    calendars = Calendars(tmp_path, feeds=["https://down.example/x.ics", str(local)], fetch=down)
    week = calendars.agenda({"start": "2026-12-14", "days": 7})
    assert week["problems"] == ["down.example: The calendar at down.example answered 503."]
    assert week["events"] and week["events"][0]["calendar"] == "team.ics"


class Launched:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, command: Sequence[str]) -> None:
        self.commands.append(list(command))


def test_only_listed_applications_open(tmp_path: Path) -> None:
    (tmp_path / ".somame").mkdir()
    (tmp_path / ".somame" / "apps.json").write_text(
        json.dumps({"Spreadsheet": ["libreoffice", "--calc"], "Notes": "notepad"})
    )
    (tmp_path / "budget.xlsx").write_bytes(b"x")
    launched = Launched()
    apps = Applications(tmp_path, launch=launched)
    assert apps.list_applications({})["applications"] == ["Notes", "Spreadsheet"]
    apps.open_application({"name": "spreadsheet", "file": "budget.xlsx"})
    assert launched.commands[-1][:2] == ["libreoffice", "--calc"]
    assert launched.commands[-1][2].endswith("budget.xlsx")
    with pytest.raises(PermissionError, match="not one of the applications"):
        apps.open_application({"name": "Terminal"})
    assert len(launched.commands) == 1


def test_documents_open_but_programs_do_not(tmp_path: Path) -> None:
    for name in ("report.pdf", "run.bat", "tool.exe", "script.sh", "link.lnk", "page.html"):
        (tmp_path / name).write_bytes(b"x")
    launched = Launched()
    apps = Applications(tmp_path, launch=launched)
    apps.open_document({"path": "report.pdf"})
    assert launched.commands[-1][-1].endswith("report.pdf")
    for name in ("run.bat", "tool.exe", "script.sh", "link.lnk", "page.html"):
        with pytest.raises(PermissionError, match="could run rather than open"):
            apps.open_document({"path": name})
    with pytest.raises(PermissionError):
        apps.open_document({"path": "../outside.pdf"})
    with pytest.raises(PermissionError):
        apps.open_document({"path": ".somame/apps.json"})
    assert len(launched.commands) == 1


def test_only_web_pages_open_in_the_browser(tmp_path: Path) -> None:
    launched = Launched()
    apps = Applications(tmp_path, launch=launched)
    apps.open_web_page({"url": "https://example.com/report?q=1"})
    assert launched.commands[-1][-1] == "https://example.com/report?q=1"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "ms-settings:", "https://a b"):
        with pytest.raises((PermissionError, ValueError)):
            apps.open_web_page({"url": bad})
    assert len(launched.commands) == 1


class Scripted:
    def __init__(self, replies: list[Reply]) -> None:
        self.replies = replies
        self.specs: list[str] = []

    def complete(self, system: str, turns: object, tools: list) -> Reply:  # type: ignore[type-arg]
        self.specs = [t.name for t in tools]
        self.system = system
        return self.replies.pop(0)


def test_a_specialist_reads_the_calendar_freely_and_asks_to_open_a_page(
    tmp_path: Path,
) -> None:
    feed = tmp_path / "me.ics"
    feed.write_text(FEED, encoding="utf-8")
    launched = Launched()
    asked: list[Intent] = []

    def ask(intent: Intent, decision: object) -> bool:
        asked.append(intent)
        return True

    model = Scripted(
        [
            Reply("", [Call("1", "calendar_agenda", {"start": "2026-12-14", "days": 2})]),
            Reply("", [Call("2", "open_web_page", {"url": "https://example.com/agenda"})]),
            Reply("Done: your Monday has a stand-up.", []),
        ]
    )
    specialist = Specialist(
        model,  # type: ignore[arg-type]
        tmp_path,
        level=SupervisionLevel.AUTONOMOUS_AUDITED,
        ask=ask,
        calendars=Calendars(tmp_path, feeds=[str(feed)]),
        apps=Applications(tmp_path, launch=launched),
    )
    answer = specialist.handle("What is on my calendar on Monday?")
    assert answer.startswith("Done")
    assert {"calendar_agenda", "calendar_add", "open_web_page"} <= set(model.specs)
    assert "calendar" in model.system
    # Reading the calendar asked nobody; opening a page in the browser asked,
    # even at the most autonomous level.
    assert [i.tool for i in asked] == ["open_web_page"]
    assert launched.commands == [[*launched.commands[0][:-1], "https://example.com/agenda"]]
    first = specialist.outcomes[0]
    assert first.ran and "Stand-up" in json.dumps(first.result)
