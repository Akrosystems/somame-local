"""The person's calendar: read it, and add to it with their approval.

Three kinds of calendar, all optional, all chosen by the person:

- **Feeds** (``--calendar``): an iCalendar address or file, such as the
  private iCal link Google Calendar, Outlook or Apple Calendar gives for a
  calendar. Read only.
- **CalDAV** (``--caldav``): a calendar on a CalDAV server (Fastmail,
  iCloud, Nextcloud, Zoho...). Read, and written to when the person
  approves. The user name and password come from ``SOMAME_CALDAV_USER``
  and ``SOMAME_CALDAV_PASSWORD``, never from a flag, so they stay out of
  the shell history and the process list.
- Without CalDAV, an event the specialist adds is an ``.ics`` file in the
  folder: open it and your calendar application adds it.

Adding is a reversible write: the undo removes exactly the event it added.
Nothing here sends an invitation, so an event concerns only the person's
own calendar. Standard library only, like the rest of the package.
"""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from .gate import ActionClass, Reversibility
from .runtime import Tool

__all__ = ["Calendars", "Event", "parse_ics", "to_ics"]

#: The longest window one agenda read covers.
MAX_DAYS = 62
#: The most occurrences one repeating event expands to.
MAX_REPEATS = 1_000
FETCH_TIMEOUT = 20
MAX_FEED_BYTES = 5_000_000

Fetch = Callable[[str, str, Mapping[str, str], bytes | None], tuple[int, bytes]]
"""(url, method, headers, body) -> (status, body). Injected in tests."""


def _fetch(
    url: str, method: str, headers: Mapping[str, str], body: bytes | None
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as response:
            return response.status, response.read(MAX_FEED_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(10_000)


@dataclass(frozen=True, slots=True)
class Event:
    uid: str
    title: str
    start: datetime | date
    end: datetime | date | None
    location: str = ""
    notes: str = ""
    calendar: str = ""
    repeats: bool = False

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)

    def shown(self) -> dict[str, Any]:
        def text(value: datetime | date | None) -> str | None:
            if value is None:
                return None
            if isinstance(value, datetime) and value.tzinfo is not None:
                value = value.astimezone()  # the computer's own time zone
            return value.isoformat()

        out: dict[str, Any] = {
            "title": self.title,
            "start": text(self.start),
            "end": text(self.end),
            "all_day": self.all_day,
            "calendar": self.calendar,
        }
        if self.location:
            out["location"] = self.location
        if self.notes:
            out["notes"] = self.notes[:500]
        if self.repeats:
            out["repeats"] = True
        return out


# --------------------------------------------------------------------------
# iCalendar, read
# --------------------------------------------------------------------------


@dataclass(slots=True)
class _Line:
    name: str
    params: dict[str, str]
    value: str


def _lines(text: str) -> list[_Line]:
    # Unfold: a line that starts with a space or a tab continues the last.
    unfolded = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n"))
    out = []
    for raw in unfolded.split("\n"):
        if ":" not in raw:
            continue
        head, value = _split_value(raw)
        name, *params = head.split(";")
        found = {}
        for param in params:
            key, _, val = param.partition("=")
            found[key.upper()] = val.strip('"')
        out.append(_Line(name.upper(), found, value))
    return out


def _split_value(raw: str) -> tuple[str, str]:
    # The first colon outside a quoted parameter value ends the name.
    quoted = False
    for i, ch in enumerate(raw):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            return raw[:i], raw[i + 1 :]
    return raw, ""


def _unescape(value: str) -> str:
    return re.sub(
        r"\\([\\;,nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value
    ).strip()


def _zone(name: str) -> tzinfo | None:
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - unknown zone, or no zone database on this system
        return None


def _when(line: _Line) -> datetime | date:
    value = line.value.strip()
    if line.params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d").date()
    moment = datetime.strptime(value.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return moment.replace(tzinfo=UTC)
    zone = _zone(line.params["TZID"]) if "TZID" in line.params else None
    # Without a zone it is "floating": the same clock time wherever you are.
    return moment.replace(tzinfo=zone) if zone else moment


@dataclass(slots=True)
class _Raw:
    props: dict[str, _Line] = field(default_factory=dict)
    exdates: list[datetime | date] = field(default_factory=list)


def _events(text: str) -> list[_Raw]:
    found: list[_Raw] = []
    current: _Raw | None = None
    depth = 0
    for line in _lines(text):
        if line.name == "BEGIN" and line.value.upper() == "VEVENT":
            current, depth = _Raw(), 0
        elif current is not None and line.name == "BEGIN":
            depth += 1  # an alarm inside the event: not the event's own fields
        elif current is not None and line.name == "END" and line.value.upper() != "VEVENT":
            depth -= 1
        elif line.name == "END" and line.value.upper() == "VEVENT" and current is not None:
            found.append(current)
            current = None
        elif current is not None and depth == 0:
            if line.name == "EXDATE":
                for part in line.value.split(","):
                    current.exdates.append(_when(_Line("EXDATE", line.params, part)))
            else:
                current.props.setdefault(line.name, line)
    return found


def _event_of(raw: _Raw, calendar: str) -> Event | None:
    if "DTSTART" not in raw.props:
        return None
    if "STATUS" in raw.props and raw.props["STATUS"].value.upper() == "CANCELLED":
        return None

    def text(name: str) -> str:
        return _unescape(raw.props[name].value) if name in raw.props else ""

    start = _when(raw.props["DTSTART"])
    end: datetime | date | None = None
    if "DTEND" in raw.props:
        end = _when(raw.props["DTEND"])
    elif "DURATION" in raw.props:
        end = start + _duration(raw.props["DURATION"].value)
    return Event(
        uid=raw.props["UID"].value if "UID" in raw.props else "",
        title=text("SUMMARY"),
        start=start,
        end=end,
        location=text("LOCATION"),
        notes=text("DESCRIPTION"),
        calendar=calendar,
        repeats="RRULE" in raw.props,
    )


def parse_ics(text: str, *, calendar: str = "") -> list[Event]:
    """Every event in an iCalendar text, repeating ones once (see :func:`agenda`)."""
    return [e for raw in _events(text) if (e := _event_of(raw, calendar)) is not None]


def _duration(value: str) -> timedelta:
    found = re.fullmatch(
        r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip()
    )
    if not found:
        return timedelta(0)
    sign, weeks, days, hours, minutes, seconds = found.groups()
    span = timedelta(
        weeks=int(weeks or 0),
        days=int(days or 0),
        hours=int(hours or 0),
        minutes=int(minutes or 0),
        seconds=int(seconds or 0),
    )
    return -span if sign == "-" else span


_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _occurrences(
    raw: _Raw, start: datetime | date, until_window: datetime | date
) -> list[datetime | date]:
    """When a repeating event happens, up to the end of the window.

    DAILY, WEEKLY (with BYDAY), MONTHLY (on the same day of the month) and
    YEARLY, with INTERVAL, COUNT, UNTIL and EXDATE. Other parts of a rule
    are not expanded: the event then shows on its first date only.
    """
    rule = dict(
        part.split("=", 1) for part in raw.props["RRULE"].value.upper().split(";") if "=" in part
    )
    freq = rule.get("FREQ", "")
    interval = max(1, int(rule.get("INTERVAL", "1") or 1))
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = _when(_Line("UNTIL", {}, rule["UNTIL"])) if "UNTIL" in rule else None
    unsupported = set(rule) - {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "WKST"}
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or unsupported:
        return [start]
    if "BYDAY" in rule and freq != "WEEKLY":
        return [start]
    by_day = sorted(_DAYS[d[-2:]] for d in rule.get("BYDAY", "").split(",") if d[-2:] in _DAYS)

    def before_end(moment: datetime | date) -> bool:
        if until is not None and _compare(moment) > _compare(until):
            return False
        return _compare(moment) <= _compare(until_window)

    found: list[datetime | date] = []
    produced = 0
    step = 0
    while produced < MAX_REPEATS:
        if freq == "DAILY":
            candidates = [start + timedelta(days=step * interval)]
        elif freq == "WEEKLY":
            week = start + timedelta(weeks=step * interval)
            monday = week - timedelta(days=week.weekday())
            days = by_day or [start.weekday()]
            candidates = [monday + timedelta(days=d) for d in days]
        elif freq == "MONTHLY":
            candidates = [c for c in [_add_months(start, step * interval)] if c is not None]
        else:
            candidates = [c for c in [_add_months(start, 12 * step * interval)] if c is not None]
        stop = False
        for moment in candidates:
            if _compare(moment) < _compare(start):
                continue
            if not before_end(moment) or (count is not None and produced >= count):
                stop = True
                break
            produced += 1
            if not any(_compare(moment) == _compare(x) for x in raw.exdates):
                found.append(moment)
        if stop:
            break
        step += 1
        if step > MAX_REPEATS * 12:
            break
    return found


def _add_months(moment: datetime | date, months: int) -> datetime | date | None:
    year, month = divmod(moment.month - 1 + months, 12)
    try:
        return moment.replace(year=moment.year + year, month=month + 1)
    except ValueError:
        return None  # the 31st in a 30-day month: the rule skips it


def _compare(moment: datetime | date) -> datetime:
    """One scale for dates, floating times and zoned times."""
    if isinstance(moment, datetime):
        if moment.tzinfo is None:
            return moment.astimezone().astimezone(UTC).replace(tzinfo=None)
        return moment.astimezone(UTC).replace(tzinfo=None)
    return datetime.combine(moment, time.min).astimezone().astimezone(UTC).replace(tzinfo=None)


def agenda(text: str, first: date, days: int, *, calendar: str = "") -> list[Event]:
    """Events in a calendar text that fall on ``first`` or the following
    days, repeating events expanded."""
    window_start = _compare(datetime.combine(first, time.min))
    window_end = datetime.combine(first + timedelta(days=days), time.min) - timedelta(seconds=1)
    found = []
    for raw in _events(text):
        event = _event_of(raw, calendar)
        if event is None:
            continue
        try:
            span = event.end - event.start if event.end is not None else None
        except TypeError:  # a date and a time mixed: keep the start alone
            span = None
        starts = _occurrences(raw, event.start, window_end) if event.repeats else [event.start]
        for start in starts:
            end = start + span if span is not None else None
            begins = _compare(start)
            ends = _compare(end) if end is not None else begins
            if ends < window_start or (ends == window_start and begins < window_start):
                continue
            if begins > _compare(window_end):
                continue
            found.append(
                Event(
                    event.uid,
                    event.title,
                    start,
                    end,
                    event.location,
                    event.notes,
                    event.calendar,
                    event.repeats,
                )
            )
    found.sort(key=lambda e: _compare(e.start))
    return found


# --------------------------------------------------------------------------
# iCalendar, written
# --------------------------------------------------------------------------


def _escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    # Lines longer than 75 octets continue on the next, after a space.
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts: list[str] = []
    current = b""
    for ch in line:
        encoded = ch.encode("utf-8")
        if len(current) + len(encoded) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _stamp(moment: datetime | date) -> str:
    if not isinstance(moment, datetime):
        return f";VALUE=DATE:{moment:%Y%m%d}"
    if moment.tzinfo is not None:
        return f":{moment.astimezone(UTC):%Y%m%dT%H%M%SZ}"
    return f":{moment:%Y%m%dT%H%M%S}"


def to_ics(event: Event) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Somame//somame-local//EN",
        "BEGIN:VEVENT",
        f"UID:{event.uid}",
        f"DTSTAMP:{datetime.now(UTC):%Y%m%dT%H%M%SZ}",
        f"DTSTART{_stamp(event.start)}",
    ]
    if event.end is not None:
        lines.append(f"DTEND{_stamp(event.end)}")
    lines.append(f"SUMMARY:{_escape(event.title)}")
    if event.location:
        lines.append(f"LOCATION:{_escape(event.location)}")
    if event.notes:
        lines.append(f"DESCRIPTION:{_escape(event.notes)}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


# --------------------------------------------------------------------------
# The person's calendars, as tools
# --------------------------------------------------------------------------


def _parse_start(value: str) -> datetime | date:
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(
            f"{value!r} is not a date (2026-12-14) or a date and time (2026-12-14T09:30)."
        ) from None
    return moment


class Calendars:
    """The calendars the person chose, and the folder for ``.ics`` files."""

    def __init__(
        self,
        folder: Path,
        *,
        feeds: list[str] | None = None,
        caldav: str = "",
        user: str = "",
        password: str = "",
        fetch: Fetch = _fetch,
    ) -> None:
        self.folder = folder.resolve()
        self.feeds = [f for f in (feeds or []) if f.strip()]
        self.caldav = caldav.rstrip("/") + "/" if caldav else ""
        self.user, self.password = user, password
        self.fetch = fetch

    @property
    def writes_to(self) -> str:
        return "your CalDAV calendar" if self.caldav else "an .ics file in the folder"

    def _auth(self) -> dict[str, str]:
        if not self.user:
            return {}
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    def _feed_text(self, feed: str) -> str:
        if re.match(r"^(https?|webcal)://", feed, re.IGNORECASE):
            url = re.sub(r"^webcal://", "https://", feed, flags=re.IGNORECASE)
            status, body = self.fetch(url, "GET", {"Accept": "text/calendar"}, None)
            if status >= 400:
                raise OSError(f"The calendar at {_safe(url)} answered {status}.")
            if len(body) > MAX_FEED_BYTES:
                raise OSError(f"The calendar at {_safe(url)} is too large to read.")
            return body.decode("utf-8", "replace")
        return Path(feed).expanduser().read_text(encoding="utf-8", errors="replace")

    def _caldav_text(self, first: date, days: int) -> str:
        start = datetime.combine(first, time.min).astimezone().astimezone(UTC)
        end = start + timedelta(days=days)
        query = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            "<d:prop><c:calendar-data/></d:prop>"
            '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
            f'<c:time-range start="{start:%Y%m%dT%H%M%SZ}" end="{end:%Y%m%dT%H%M%SZ}"/>'
            "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
        )
        status, body = self.fetch(
            self.caldav,
            "REPORT",
            {**self._auth(), "Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
            query.encode(),
        )
        if status == 401:
            raise PermissionError(
                "The CalDAV server refused the user name or password "
                "(SOMAME_CALDAV_USER, SOMAME_CALDAV_PASSWORD)."
            )
        if status >= 400:
            raise OSError(f"The CalDAV server answered {status}.")
        root = ElementTree.fromstring(body)
        texts = [
            node.text or "" for node in root.iter("{urn:ietf:params:xml:ns:caldav}calendar-data")
        ]
        return "\n".join(texts)

    def agenda(self, args: Mapping[str, Any]) -> dict[str, Any]:
        first = date.fromisoformat(str(args.get("start") or date.today().isoformat())[:10])
        days = max(1, min(MAX_DAYS, int(args.get("days") or 7)))
        events: list[Event] = []
        problems: list[str] = []
        sources = [(f, "feed") for f in self.feeds] + (
            [(self.caldav, "caldav")] if self.caldav else []
        )
        for source, kind in sources:
            name = _safe(source)
            try:
                text = (
                    self._caldav_text(first, days) if kind == "caldav" else self._feed_text(source)
                )
                events += agenda(text, first, days, calendar=name)
            except (OSError, ValueError, ElementTree.ParseError) as exc:
                problems.append(f"{name}: {exc}")
        events.sort(key=lambda e: _compare(e.start))
        out: dict[str, Any] = {
            "from": first.isoformat(),
            "days": days,
            "events": [e.shown() for e in events[:500]],
        }
        if not sources:
            out["note"] = (
                "No calendar is connected. Start Somame Local with --calendar or --caldav."
            )
        if problems:
            out["problems"] = problems
        return out

    def add(self, args: Mapping[str, Any]) -> dict[str, Any]:
        title = str(args.get("title") or "").strip()
        if not title:
            raise ValueError("An event needs a title.")
        start = _parse_start(str(args["start"]))
        end: datetime | date | None
        if args.get("end"):
            end = _parse_start(str(args["end"]))
        elif isinstance(start, datetime):
            end = start + timedelta(minutes=int(args.get("duration_minutes") or 60))
        else:
            end = start + timedelta(days=1)
        if end is not None and _compare(end) <= _compare(start):
            raise ValueError("The event must end after it starts.")
        event = Event(
            uid=f"{uuid.uuid4()}@somame-local",
            title=title[:300],
            start=start,
            end=end,
            location=str(args.get("location") or "")[:300],
            notes=str(args.get("notes") or "")[:4000],
        )
        body = to_ics(event)
        if self.caldav:
            url = f"{self.caldav}{event.uid}.ics"
            status, answer = self.fetch(
                url,
                "PUT",
                {
                    **self._auth(),
                    "Content-Type": "text/calendar; charset=utf-8",
                    "If-None-Match": "*",
                },
                body.encode(),
            )
            if status >= 400:
                raise OSError(f"The CalDAV server did not save the event ({status}).")
            return {"added": event.shown(), "where": "caldav", "url": url}
        stem = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "event"
        relative = Path("calendar") / f"{str(start)[:10]}-{stem}-{event.uid[:8]}.ics"
        target = self.folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8", newline="")
        return {
            "added": event.shown(),
            "where": "file",
            "path": relative.as_posix(),
            "note": "Open this file and your calendar application adds the event.",
        }

    def undo_add(self, args: Mapping[str, Any], result: Any) -> None:
        if not isinstance(result, dict):
            return
        if result.get("where") == "caldav":
            status, _ = self.fetch(str(result["url"]), "DELETE", self._auth(), None)
            if status >= 400 and status != 404:
                raise OSError(f"The CalDAV server did not remove the event ({status}).")
        elif result.get("where") == "file":
            (self.folder / str(result["path"])).unlink(missing_ok=True)

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "calendar_agenda",
                ActionClass.READ,
                Reversibility.REVERSIBLE,
                self.agenda,
                description="The person's calendar events from a day, for a number of days.",
            ),
            Tool(
                "calendar_add",
                ActionClass.CREATE,
                Reversibility.REVERSIBLE,
                self.add,
                description=(
                    f"Add an event to the person's calendar ({self.writes_to}). "
                    "No invitations are sent."
                ),
                undo=self.undo_add,
            ),
        ]


def _safe(source: str) -> str:
    """A calendar's name without the secret part of a private link."""
    if re.match(r"^(https?|webcal)://", source, re.IGNORECASE):
        found = re.match(r"^\w+://([^/]+)", source)
        return found.group(1) if found else "calendar"
    return Path(source).name


SCHEMAS: dict[str, dict[str, Any]] = {
    "calendar_agenda": {
        "type": "object",
        "properties": {
            "start": {"type": "string", "description": "First day, YYYY-MM-DD; today if left out."},
            "days": {"type": "integer", "description": f"How many days, 1 to {MAX_DAYS}."},
        },
    },
    "calendar_add": {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "start": {
                "type": "string",
                "description": "YYYY-MM-DD for all day, or YYYY-MM-DDTHH:MM local time.",
            },
            "end": {"type": "string", "description": "Optional, in the same form as start."},
            "duration_minutes": {"type": "integer", "description": "If no end: 60 by default."},
            "location": {"type": "string"},
            "notes": {"type": "string"},
        },
        "required": ["title", "start"],
    },
}
