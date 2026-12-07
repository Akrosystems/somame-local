"""The skill marketplace: skills someone else wrote, checked before they
reach you.

A marketplace is an index (``index.json``) that lists skills, each pinned
to the SHA-256 of its exact text. Somame Local ships with its own index and
skills inside the package, so ``skill search`` works offline. A company can
run its own: point ``--index`` (or ``SOMAME_MARKETPLACE``) at its
``index.json``, on a web address or a disk.

Installing a skill takes three checks, in order, and fails closed:

1. the text must hash to what the index pins, so a file changed after it
   was listed (on the server, in transit or on this disk) is refused;
2. the skill scanner reads it, and anything it blocks is refused, as for a
   skill you add by hand;
3. it is saved with where it came from and which version, so ``skill
   update`` knows what is newer, and every request re-scans it.

Standard library only, like the rest of the package.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from .skills import SkillRefused, Skills

__all__ = ["BUNDLED_INDEX", "Listing", "Marketplace", "MarketplaceError"]

BUNDLED_INDEX = Path(__file__).parent / "market" / "index.json"
MAX_BYTES = 200_000
TIMEOUT = 20

Fetch = Callable[[str], bytes]


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "somame-local"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data: bytes = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise MarketplaceError(f"{url} answered {exc.code}.") from exc
    except OSError as exc:
        raise MarketplaceError(f"{url} could not be reached: {exc}") from exc
    if len(data) > MAX_BYTES:
        raise MarketplaceError(f"{url} is larger than a skill may be.")
    return data


class MarketplaceError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Listing:
    name: str
    title: str
    summary: str
    version: str
    file: str
    sha256: str
    author: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def shown(self, installed: str | None = None) -> dict[str, Any]:
        out = asdict(self)
        out["tags"] = list(self.tags)
        out["installed"] = installed
        return out


_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
_HEX = re.compile(r"^[0-9a-f]{64}$")


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version)[:4])


class Marketplace:
    def __init__(self, index: str = "", *, fetch: Fetch = _fetch) -> None:
        self.index = index or os.environ.get("SOMAME_MARKETPLACE", "") or str(BUNDLED_INDEX)
        self.fetch = fetch
        self._listings: list[Listing] | None = None

    @property
    def _source(self) -> str:
        if self._remote:
            return self.index
        if Path(self.index).resolve() == BUNDLED_INDEX.resolve():
            return "bundled"
        return str(Path(self.index).resolve())

    @property
    def _remote(self) -> bool:
        return bool(re.match(r"^https?://", self.index, re.IGNORECASE))

    def _read(self, where: str) -> bytes:
        if self._remote:
            return self.fetch(where)
        path = Path(where)
        if path.stat().st_size > MAX_BYTES:
            raise MarketplaceError(f"{path.name} is larger than a skill may be.")
        return path.read_bytes()

    def _locate(self, file: str) -> str:
        if self._remote:
            return urljoin(self.index, file)
        base = Path(self.index).resolve().parent
        target = (base / file).resolve()
        if base not in target.parents:
            raise MarketplaceError(f"{file!r} is outside the marketplace.")
        return str(target)

    def listings(self) -> list[Listing]:
        if self._listings is not None:
            return self._listings
        try:
            data = json.loads(self._read(self.index).decode("utf-8"))
        except (OSError, ValueError) as exc:
            raise MarketplaceError(f"The marketplace index could not be read: {exc}") from exc
        found = []
        for item in data.get("skills") or []:
            try:
                listing = Listing(
                    name=str(item["name"]),
                    title=str(item.get("title") or item["name"]),
                    summary=str(item.get("summary") or ""),
                    version=str(item.get("version") or "0"),
                    file=str(item["file"]),
                    sha256=str(item["sha256"]).lower(),
                    author=str(item.get("author") or ""),
                    tags=tuple(str(t) for t in item.get("tags") or ()),
                )
            except (KeyError, TypeError):
                continue
            if _NAME.match(listing.name) and _HEX.match(listing.sha256):
                found.append(listing)
        self._listings = found
        return found

    def search(self, words: str = "") -> list[Listing]:
        wanted = [w for w in re.findall(r"[a-z0-9]+", words.lower()) if len(w) > 1]
        if not wanted:
            return sorted(self.listings(), key=lambda listing: listing.name)
        scored = []
        for listing in self.listings():
            hay = " ".join(
                [listing.name, listing.title, listing.summary, " ".join(listing.tags)]
            ).lower()
            score = sum(3 if w in listing.name else 1 for w in wanted if w in hay)
            if score:
                scored.append((score, listing))
        scored.sort(key=lambda pair: (-pair[0], pair[1].name))
        return [listing for _, listing in scored]

    def find(self, name: str) -> Listing:
        listing = next((item for item in self.listings() if item.name == name), None)
        if listing is None:
            raise MarketplaceError(f"The marketplace has no skill called {name!r}.")
        return listing

    def text_of(self, listing: Listing) -> str:
        data = self._read(self._locate(listing.file))
        digest = hashlib.sha256(data).hexdigest()
        if digest != listing.sha256:
            raise MarketplaceError(
                f"{listing.name} does not match the checksum its index pins "
                f"({digest[:12]}… is not {listing.sha256[:12]}…), so it was not installed."
            )
        return data.decode("utf-8")

    def install(self, skills: Skills, name: str) -> tuple[Listing, list[str]]:
        listing = self.find(name)
        text = self.text_of(listing)
        try:
            notes = skills.add(listing.name, text)
        except SkillRefused as exc:
            raise MarketplaceError(str(exc)) from exc
        record = _installed(skills)
        record[listing.name] = {
            "version": listing.version,
            "sha256": listing.sha256,
            "source": self._source,
        }
        _keep(skills, record)
        return listing, notes

    def installed(self, skills: Skills) -> dict[str, str]:
        """Each installed marketplace skill's version, for those still there."""
        present = set(skills.names())
        return {
            name: str(v.get("version")) for name, v in _installed(skills).items() if name in present
        }

    def updates(self, skills: Skills) -> list[tuple[Listing, str]]:
        have = self.installed(skills)
        out = []
        for listing in self.listings():
            current = have.get(listing.name)
            if current is not None and _version_key(listing.version) > _version_key(current):
                out.append((listing, current))
        return out


def _record_path(skills: Skills) -> Path:
    return skills.dir / "installed.json"


def _installed(skills: Skills) -> dict[str, dict[str, str]]:
    path = _record_path(skills)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {str(k): dict(v) for k, v in dict(data).items() if isinstance(v, dict)}


def _keep(skills: Skills, record: dict[str, dict[str, str]]) -> None:
    skills.dir.mkdir(parents=True, exist_ok=True)
    _record_path(skills).write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")


def pin(index: Path) -> int:
    """Write each listed file's SHA-256 into an index; for whoever publishes one."""
    data = json.loads(index.read_text(encoding="utf-8"))
    changed = 0
    for item in data.get("skills") or []:
        digest = hashlib.sha256((index.parent / item["file"]).read_bytes()).hexdigest()
        if item.get("sha256") != digest:
            item["sha256"] = digest
            changed += 1
    index.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return changed
