"""Requests that run on a schedule: "every weekday at 08:00, list what
came in overnight".

``.somame/routines.json`` keeps each routine and when it last ran, so a
routine missed while the machine was off runs once when the office starts
again, not once for every missed slot. Schedules, in local time:

    hourly            every N minutes (N >= 15)
    daily HH:MM       weekdays HH:MM       weekly mon HH:MM
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

PRIVATE = ".somame"
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_SCHEDULE = re.compile(
    r"^(hourly|every (\d{2,4}) minutes|daily (\d{1,2}):(\d{2})|weekdays (\d{1,2}):(\d{2})"
    r"|weekly (mon|tue|wed|thu|fri|sat|sun) (\d{1,2}):(\d{2}))$"
)


def parse(schedule: str) -> str:
    text = " ".join(schedule.lower().split())
    found = _SCHEDULE.match(text)
    if not found:
        raise ValueError(
            "Use hourly, every N minutes, daily HH:MM, weekdays HH:MM or weekly mon HH:MM."
        )
    if found.group(2) and int(found.group(2)) < 15:
        raise ValueError("Every 15 minutes is the most often a routine runs.")
    return text


def last_slot(schedule: str, now: datetime) -> datetime:
    """The most recent time at or before ``now`` the schedule fired."""
    text = parse(schedule)
    if text == "hourly":
        return now.replace(minute=0, second=0, microsecond=0)
    every = re.match(r"every (\d+) minutes", text)
    if every:
        step = int(every.group(1))
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        minutes = int((now - midnight).total_seconds() // 60)
        return midnight + timedelta(minutes=minutes - minutes % step)
    hour, minute = (int(x) for x in text.rsplit(" ", 1)[1].split(":"))
    slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if slot > now:
        slot -= timedelta(days=1)
    if text.startswith("weekdays"):
        while slot.weekday() > 4:
            slot -= timedelta(days=1)
    elif text.startswith("weekly"):
        wanted = DAYS[text.split()[1]]
        while slot.weekday() != wanted:
            slot -= timedelta(days=1)
    return slot


class Routines:
    def __init__(self, folder: Path) -> None:
        self.path = folder / PRIVATE / "routines.json"
        self._lock = threading.Lock()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            return [r for r in json.loads(self.path.read_text(encoding="utf-8")) if "id" in r]
        except ValueError:
            return []

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    def items(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load()

    def add(
        self, schedule: str, request: str, by: str, now: datetime | None = None
    ) -> dict[str, Any]:
        text = parse(schedule)
        if not request.strip():
            raise ValueError("Say what the routine should do.")
        now = now or datetime.now()
        with self._lock:
            items = self._load()
            item = {
                "id": max((int(i["id"]) for i in items), default=0) + 1,
                "schedule": text,
                "request": request.strip()[:4000],
                "by": by[:80],
                # It first runs at its next slot, not straight away.
                "last_run": last_slot(text, now).isoformat(timespec="minutes"),
            }
            items.append(item)
            self._save(items)
            return item

    def remove(self, item_id: int) -> bool:
        with self._lock:
            items = self._load()
            kept = [i for i in items if int(i["id"]) != item_id]
            self._save(kept)
            return len(kept) != len(items)

    def due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Routines whose latest slot is after their last run; marks them run."""
        now = now or datetime.now()
        with self._lock:
            items = self._load()
            ready = []
            for item in items:
                slot = last_slot(item["schedule"], now)
                if datetime.fromisoformat(item["last_run"]) < slot:
                    item["last_run"] = slot.isoformat(timespec="minutes")
                    ready.append(item)
            if ready:
                self._save(items)
            return ready
