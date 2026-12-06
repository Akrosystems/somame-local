"""Reaching the office from your phone and your inbox.

Telegram and email are two-way: a message from an allowed chat or sender
becomes a request, the reply goes back, and an approval can be answered
with "yes 12" or "no 12". Slack and Discord get notices through incoming
webhooks (replies and approvals waiting), one way, because their two-way
APIs need libraries this package deliberately does not use.

Every channel is opt-in by environment variable and only listens to the
people you list. Standard library only.
"""

from __future__ import annotations

import email
import email.message
import imaplib
import json
import re
import smtplib
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any

Request = Callable[[str, str], None]
Answer = Callable[[int, bool, str], bool]

_DECISION = re.compile(r"^\s*(yes|no|allow|refuse)\s+(\d+)\s*$", re.IGNORECASE)


def decision(text: str) -> tuple[int, bool] | None:
    """'yes 12' or 'no 12' as (approval id, approve)."""
    found = _DECISION.match(text)
    if not found:
        return None
    return int(found.group(2)), found.group(1).lower() in ("yes", "allow")


def _post_json(url: str, body: dict[str, Any], timeout: float = 15.0) -> Any:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw) if raw else {}


def describe(kind: str, data: dict[str, Any]) -> str:
    if kind == "approval":
        return (
            f"Waiting for your answer #{data['id']}: {data['tool']} {data['target']}".rstrip()
            + f"\n{data['reason']}\nReply yes {data['id']} or no {data['id']}."
        )
    return f"Done for {data.get('to', 'you')}:\n{data.get('text', '')}"


@dataclass
class Telegram:
    """A Telegram bot: SOMAME_TELEGRAM_TOKEN, and the chat ids allowed to use
    it in SOMAME_TELEGRAM_CHATS (comma-separated)."""

    token: str
    chats: frozenset[int]
    request: Request
    answer: Answer
    api: str = "https://api.telegram.org"
    _offset: int = 0

    def _call(self, method: str, body: dict[str, Any], timeout: float = 40.0) -> Any:
        return _post_json(f"{self.api}/bot{self.token}/{method}", body, timeout)

    def send(self, chat: int, text: str) -> None:
        self._call("sendMessage", {"chat_id": chat, "text": text[:4000]}, 15.0)

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        for chat in self.chats:
            self.send(chat, describe(kind, data))

    def poll_once(self) -> int:
        """Read new messages; returns how many were handled."""
        updates = self._call("getUpdates", {"timeout": 30, "offset": self._offset}).get(
            "result", []
        )
        handled = 0
        for update in updates:
            self._offset = max(self._offset, int(update["update_id"]) + 1)
            message = update.get("message") or {}
            chat = int((message.get("chat") or {}).get("id", 0))
            text = str(message.get("text") or "").strip()
            if chat not in self.chats or not text:
                continue
            who = (message.get("from") or {}).get("first_name") or f"Telegram {chat}"
            found = decision(text)
            if found:
                ok = self.answer(found[0], found[1], f"{who} (Telegram)")
                self.send(chat, "Answered." if ok else "That approval is no longer waiting.")
            else:
                self.request(text, f"{who} (Telegram)")
                self.send(chat, "On it. The reply comes here.")
            handled += 1
        return handled

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.poll_once()
            except (urllib.error.URLError, OSError, ValueError):
                stop.wait(10)


@dataclass
class Mailbox:
    """Email in and out: IMAP to read requests from allowed senders, SMTP to
    reply. SOMAME_EMAIL_IMAP, SOMAME_EMAIL_SMTP (host:port), SOMAME_EMAIL_USER,
    SOMAME_EMAIL_PASSWORD and SOMAME_EMAIL_ALLOWED (comma-separated)."""

    imap_host: str
    smtp_host: str
    user: str
    password: str
    allowed: frozenset[str]
    request: Request
    answer: Answer
    last_sender: str = ""

    def _smtp(self) -> smtplib.SMTP:
        host, _, port = self.smtp_host.partition(":")
        server = smtplib.SMTP(host, int(port or 587), timeout=30)
        server.starttls()
        server.login(self.user, self.password)
        return server

    def send(self, to: str, subject: str, text: str) -> None:
        message = email.message.EmailMessage()
        message["From"], message["To"], message["Subject"] = self.user, to, subject
        message.set_content(text)
        with self._smtp() as server:
            server.send_message(message)

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        for to in self.allowed:
            subject = "Waiting for your answer" if kind == "approval" else "Done"
            self.send(to, f"Somame Local: {subject}", describe(kind, data))

    def poll_once(self) -> int:
        host, _, port = self.imap_host.partition(":")
        handled = 0
        with imaplib.IMAP4_SSL(host, int(port or 993)) as box:
            box.login(self.user, self.password)
            box.select("INBOX")
            _, found = box.search(None, "UNSEEN")
            for number in (found[0] or b"").split():
                _, parts = box.fetch(number.decode(), "(RFC822)")
                raw = parts[0][1] if parts and isinstance(parts[0], tuple) else b""
                message = email.message_from_bytes(raw)
                sender = parseaddr(str(message.get("From", "")))[1].lower()
                if sender not in self.allowed:
                    continue
                body = _plain(message)
                found_decision = decision(body.splitlines()[0] if body else "")
                if found_decision:
                    self.answer(found_decision[0], found_decision[1], f"{sender} (email)")
                else:
                    subject = str(message.get("Subject", "")).strip()
                    self.request(f"{subject}\n\n{body}".strip(), f"{sender} (email)")
                handled += 1
        return handled

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(60):
            try:
                self.poll_once()
            except (imaplib.IMAP4.error, OSError):
                continue


def _plain(message: email.message.Message) -> str:
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                return (
                    payload.decode(errors="replace").strip() if isinstance(payload, bytes) else ""
                )
        return ""
    payload = message.get_payload(decode=True)
    return payload.decode(errors="replace").strip() if isinstance(payload, bytes) else ""


@dataclass
class Webhook:
    """Slack or Discord incoming webhook: notices only."""

    url: str

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        text = describe(kind, data)
        body = {"content": text[:1900]} if "discord" in self.url else {"text": text}
        _post_json(self.url, body)


def from_environment(env: dict[str, str], request: Request, answer: Answer) -> list[Any]:
    """The channels the environment turns on."""
    channels: list[Any] = []
    if env.get("SOMAME_TELEGRAM_TOKEN") and env.get("SOMAME_TELEGRAM_CHATS"):
        chats = frozenset(int(c) for c in env["SOMAME_TELEGRAM_CHATS"].split(",") if c.strip())
        channels.append(Telegram(env["SOMAME_TELEGRAM_TOKEN"], chats, request, answer))
    if all(env.get(k) for k in ("SOMAME_EMAIL_IMAP", "SOMAME_EMAIL_SMTP", "SOMAME_EMAIL_USER")):
        allowed = frozenset(
            a.strip().lower() for a in env.get("SOMAME_EMAIL_ALLOWED", "").split(",") if a.strip()
        )
        if allowed:
            channels.append(
                Mailbox(
                    env["SOMAME_EMAIL_IMAP"],
                    env["SOMAME_EMAIL_SMTP"],
                    env["SOMAME_EMAIL_USER"],
                    env.get("SOMAME_EMAIL_PASSWORD", ""),
                    allowed,
                    request,
                    answer,
                )
            )
    for key in ("SOMAME_SLACK_WEBHOOK", "SOMAME_DISCORD_WEBHOOK"):
        if env.get(key, "").startswith("https://"):
            channels.append(Webhook(env[key]))
    return channels
