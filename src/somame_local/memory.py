"""What the specialist was asked to remember, kept in the folder and
editable by you.

``.somame/memory.json`` holds short notes ("invoices go out on the 25th").
Every request the specialist works on starts with them. You can read,
change and delete each one from the office page or ``somame-local memory``;
nothing is remembered that you cannot see.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PRIVATE = ".somame"
LIMIT = 200


class Memory:
    def __init__(self, folder: Path) -> None:
        self.path = folder / PRIVATE / "memory.json"
        self._lock = threading.Lock()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            items = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError:
            return []
        return [i for i in items if isinstance(i, dict) and "id" in i and "text" in i]

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    def items(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load()

    def add(self, text: str, by: str) -> dict[str, Any]:
        clean = " ".join(text.split())[:500]
        if not clean:
            raise ValueError("Write what to remember.")
        with self._lock:
            items = self._load()
            if len(items) >= LIMIT:
                raise ValueError(f"Memory holds {LIMIT} notes at most. Forget one first.")
            item = {
                "id": max((int(i["id"]) for i in items), default=0) + 1,
                "text": clean,
                "by": by[:80],
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            items.append(item)
            self._save(items)
            return item

    def update(self, item_id: int, text: str) -> bool:
        clean = " ".join(text.split())[:500]
        with self._lock:
            items = self._load()
            for item in items:
                if int(item["id"]) == item_id and clean:
                    item["text"] = clean
                    self._save(items)
                    return True
            return False

    def forget(self, item_id: int) -> bool:
        with self._lock:
            items = self._load()
            kept = [i for i in items if int(i["id"]) != item_id]
            if len(kept) == len(items):
                return False
            self._save(kept)
            return True

    def prompt(self) -> str:
        items = self.items()
        if not items:
            return ""
        notes = "\n".join(f"- {i['text']}" for i in items)
        return f"\n\nWhat you were asked to remember (people can see and change this):\n{notes}"
