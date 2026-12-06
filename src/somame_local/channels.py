"""Reaching the office from your phone, your inbox and your team chat.

Every channel is two-way: a message from someone you allowed becomes a
request, the reply goes back, and an approval is answered with "yes 12" or
"no 12".

- Telegram, Slack and Discord are read by polling their web APIs, so the
  office needs no public address.
- Email is read over IMAP and answered over SMTP.
- WhatsApp (the Cloud API) can only deliver to a public HTTPS address: the
  office answers it at /channels/whatsapp, and every delivery must carry
  Meta's signature made with your app secret, or it is refused.
- A Slack or Discord incoming webhook still works for notices only.

Every channel is opt-in by environment variable and only listens to the
people you list. Standard library only.
"""

from __future__ import annotations

import email
import email.message
import hashlib
import hmac
import imaplib
import json
import re
import smtplib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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


def _post_json(
    url: str, body: dict[str, Any], timeout: float = 15.0, headers: dict[str, str] | None = None
) -> Any:
    return _call_json("POST", url, body, timeout, headers)


def _call_json(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> Any:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw) if raw else {}


def _handle_text(
    text: str, who: str, request: Request, answer: Answer, reply: Callable[[str], None]
) -> None:
    """One message from an allowed person: an answer to an approval, or a request."""
    found = decision(text)
    if found:
        ok = answer(found[0], found[1], who)
        reply("Answered." if ok else "That approval is no longer waiting.")
    else:
        request(text, who)
        reply("On it. The reply comes here.")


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
class Slack:
    """Two-way Slack through a bot in one channel: SOMAME_SLACK_TOKEN (the
    bot's xoxb- token, with channels:history, groups:history and chat:write),
    SOMAME_SLACK_CHANNEL (the channel id) and SOMAME_SLACK_USERS (the member
    ids allowed to use it, comma-separated). Read by polling."""

    token: str
    channel: str
    users: frozenset[str]
    request: Request
    answer: Answer
    api: str = "https://slack.com/api"
    every: float = 15.0
    _latest: str = ""

    def _call(self, method: str, params: dict[str, str] | None = None, body: Any = None) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            found = _call_json("POST", f"{self.api}/{method}", body, 15.0, headers)
        else:
            query = urllib.parse.urlencode(params or {})
            found = _call_json("GET", f"{self.api}/{method}?{query}", None, 15.0, headers)
        if not found.get("ok"):
            raise ValueError(f"Slack said: {found.get('error', 'not ok')}")
        return found

    def send(self, text: str) -> None:
        self._call("chat.postMessage", body={"channel": self.channel, "text": text[:3900]})

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        self.send(describe(kind, data))

    def poll_once(self) -> int:
        if not self._latest:
            # Start from now: what was said before the office opened is not a request.
            self._latest = f"{time.time():.6f}"
            return 0
        found = self._call(
            "conversations.history",
            {"channel": self.channel, "oldest": self._latest, "limit": "50"},
        )
        handled = 0
        for message in sorted(found.get("messages") or [], key=lambda m: float(m.get("ts", 0))):
            self._latest = max(self._latest, str(message.get("ts", "")), key=float)
            user = str(message.get("user") or "")
            text = str(message.get("text") or "").strip()
            if message.get("subtype") or message.get("bot_id") or user not in self.users:
                continue
            if text:
                _handle_text(text, f"{user} (Slack)", self.request, self.answer, self.send)
                handled += 1
        return handled

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(self.every):
            try:
                self.poll_once()
            except (urllib.error.URLError, OSError, ValueError):
                stop.wait(30)


@dataclass
class Discord:
    """Two-way Discord through a bot in one channel: SOMAME_DISCORD_TOKEN (the
    bot token; turn on its Message Content intent), SOMAME_DISCORD_CHANNEL
    (the channel id) and SOMAME_DISCORD_USERS (the user ids allowed).
    Read by polling."""

    token: str
    channel: str
    users: frozenset[str]
    request: Request
    answer: Answer
    api: str = "https://discord.com/api/v10"
    every: float = 10.0
    _after: str = ""

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bot {self.token}",
            "User-Agent": "DiscordBot (https://github.com/Akrosystems/somame-local, 0.3)",
        }

    def send(self, text: str) -> None:
        _call_json(
            "POST",
            f"{self.api}/channels/{self.channel}/messages",
            {"content": text[:1900]},
            15.0,
            self._headers(),
        )

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        self.send(describe(kind, data))

    def poll_once(self) -> int:
        url = f"{self.api}/channels/{self.channel}/messages?limit="
        if not self._after:
            newest = _call_json("GET", url + "1", None, 15.0, self._headers()) or []
            self._after = str(newest[0]["id"]) if newest else "0"
            return 0
        found = _call_json("GET", f"{url}50&after={self._after}", None, 15.0, self._headers())
        handled = 0
        for message in sorted(found or [], key=lambda m: int(m.get("id", 0))):
            self._after = str(max(int(self._after), int(message.get("id", 0))))
            author = message.get("author") or {}
            text = str(message.get("content") or "").strip()
            if author.get("bot") or str(author.get("id") or "") not in self.users or not text:
                continue
            who = f"{author.get('username') or author.get('id')} (Discord)"
            _handle_text(text, who, self.request, self.answer, self.send)
            handled += 1
        return handled

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(self.every):
            try:
                self.poll_once()
            except (urllib.error.URLError, OSError, ValueError):
                stop.wait(30)


@dataclass
class WhatsApp:
    """WhatsApp through Meta's Cloud API: SOMAME_WHATSAPP_TOKEN,
    SOMAME_WHATSAPP_PHONE_ID, SOMAME_WHATSAPP_VERIFY (a phrase you choose for
    Meta's webhook check), SOMAME_WHATSAPP_APP_SECRET (to check each
    delivery's signature) and SOMAME_WHATSAPP_ALLOWED (phone numbers, digits
    with country code). Meta delivers to /channels/whatsapp, so the office
    needs a public HTTPS address (a tunnel to it is enough).

    WhatsApp lets a business message someone freely only within 24 hours of
    their last message; a notice outside that window may not arrive."""

    token: str
    phone_id: str
    verify_token: str
    app_secret: str
    allowed: frozenset[str]
    request: Request
    answer: Answer
    api: str = "https://graph.facebook.com/v21.0"
    route: str = "/channels/whatsapp"
    _seen: list[str] = field(default_factory=list)

    def send(self, to: str, text: str) -> None:
        _post_json(
            f"{self.api}/{self.phone_id}/messages",
            {
                "messaging_product": "whatsapp",
                "to": to,
                "type": "text",
                "text": {"body": text[:4000]},
            },
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        for number in self.allowed:
            self.send(number, describe(kind, data))

    def handle(
        self, method: str, query: Mapping[str, list[str]], headers: Mapping[str, str], body: bytes
    ) -> tuple[int, str]:
        """Meta's webhook: the subscription check, then signed deliveries."""
        if method == "GET":
            mode = (query.get("hub.mode") or [""])[0]
            given = (query.get("hub.verify_token") or [""])[0]
            if mode == "subscribe" and hmac.compare_digest(given, self.verify_token):
                return 200, (query.get("hub.challenge") or [""])[0]
            return 403, "Not verified."
        signature = headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(self.app_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return 401, "Bad signature."
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            return 400, "Not JSON."
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                for message in (change.get("value") or {}).get("messages") or []:
                    self._one(message)
        return 200, "ok"

    def _one(self, message: dict[str, Any]) -> None:
        number = str(message.get("from") or "")
        message_id = str(message.get("id") or "")
        if message_id in self._seen or number not in self.allowed:
            return
        self._seen = [*self._seen[-499:], message_id]  # Meta may deliver twice
        text = str((message.get("text") or {}).get("body") or "").strip()
        if message.get("type") != "text" or not text:
            return
        _handle_text(
            text,
            f"+{number} (WhatsApp)",
            self.request,
            self.answer,
            lambda reply: self.send(number, reply),
        )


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

    def listed(key: str) -> frozenset[str]:
        return frozenset(v.strip() for v in env.get(key, "").split(",") if v.strip())

    if env.get("SOMAME_SLACK_TOKEN") and env.get("SOMAME_SLACK_CHANNEL"):
        users = listed("SOMAME_SLACK_USERS")
        if users:
            channels.append(
                Slack(
                    env["SOMAME_SLACK_TOKEN"], env["SOMAME_SLACK_CHANNEL"], users, request, answer
                )
            )
    if env.get("SOMAME_DISCORD_TOKEN") and env.get("SOMAME_DISCORD_CHANNEL"):
        users = listed("SOMAME_DISCORD_USERS")
        if users:
            channels.append(
                Discord(
                    env["SOMAME_DISCORD_TOKEN"],
                    env["SOMAME_DISCORD_CHANNEL"],
                    users,
                    request,
                    answer,
                )
            )
    whatsapp = ("TOKEN", "PHONE_ID", "VERIFY", "APP_SECRET", "ALLOWED")
    if all(env.get(f"SOMAME_WHATSAPP_{k}") for k in whatsapp):
        numbers = frozenset(
            re.sub(r"\D", "", n) for n in env["SOMAME_WHATSAPP_ALLOWED"].split(",") if n.strip()
        )
        channels.append(
            WhatsApp(
                env["SOMAME_WHATSAPP_TOKEN"],
                env["SOMAME_WHATSAPP_PHONE_ID"],
                env["SOMAME_WHATSAPP_VERIFY"],
                env["SOMAME_WHATSAPP_APP_SECRET"],
                numbers,
                request,
                answer,
            )
        )
    for key in ("SOMAME_SLACK_WEBHOOK", "SOMAME_DISCORD_WEBHOOK"):
        if env.get(key, "").startswith("https://"):
            channels.append(Webhook(env[key]))
    return channels
