"""Slack, Discord and WhatsApp, both ways: only the people you list are
heard, approvals are answered by reply, and a WhatsApp delivery without
Meta's signature is refused before anything reads it."""

from __future__ import annotations

import hashlib
import hmac
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from somame_local import channels
from somame_local.channels import Discord, Slack, WhatsApp, from_environment
from tests.test_local_assistant import Recording, _office


class Calls:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.made: list[tuple[str, str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        body: dict[str, Any] | None = None,
        timeout: float = 15.0,
        headers: dict[str, str] | None = None,
    ) -> Any:
        self.made.append((method, url, body))
        for key, value in self.answers.items():
            if key in url and method in ("GET", "POST"):
                return value(url) if callable(value) else value
        return {"ok": True}


def _people() -> tuple[list[tuple[str, str]], list[tuple[int, bool, str]], Any, Any]:
    requests: list[tuple[str, str]] = []
    answers: list[tuple[int, bool, str]] = []
    return (
        requests,
        answers,
        lambda text, by: requests.append((text, by)),
        lambda i, ok, by: answers.append((i, ok, by)) or True,
    )


def test_slack_both_ways(monkeypatch: pytest.MonkeyPatch) -> None:
    requests, answers, request, answer = _people()
    history = {
        "ok": True,
        "messages": [
            {"ts": "102.0", "user": "U2", "text": "yes 4"},
            {"ts": "101.0", "user": "U1", "text": "Send the invoice to Kofi"},
            {"ts": "103.0", "user": "U9", "text": "I am not on the list"},
            {"ts": "104.0", "bot_id": "B1", "text": "On it."},
        ],
    }
    calls = Calls({"conversations.history": history})
    monkeypatch.setattr(channels, "_call_json", calls)
    slack = Slack("xoxb-1", "C1", frozenset({"U1", "U2"}), request, answer)
    assert slack.poll_once() == 0  # the first look only marks where now is
    assert float(slack._latest) > 1_000_000_000
    slack._latest = "100.0"  # as if these came in after the office opened
    assert slack.poll_once() == 2
    assert requests == [("Send the invoice to Kofi", "U1 (Slack)")]
    assert answers == [(4, True, "U2 (Slack)")]
    sent = [body["text"] for method, url, body in calls.made if "chat.postMessage" in url]
    assert sent == ["On it. The reply comes here.", "Answered."]
    assert slack._latest == "104.0"


def test_discord_both_ways(monkeypatch: pytest.MonkeyPatch) -> None:
    requests, answers, request, answer = _people()
    newest = [{"id": "100"}]
    later = [
        {"id": "102", "author": {"id": "7", "username": "ama"}, "content": "no 3"},
        {"id": "101", "author": {"id": "7", "username": "ama"}, "content": "Book the van"},
        {"id": "103", "author": {"id": "8", "bot": True}, "content": "On it."},
    ]
    calls = Calls({"after=": later, "limit=1": newest})
    monkeypatch.setattr(channels, "_call_json", calls)
    discord = Discord("bot", "55", frozenset({"7"}), request, answer)
    assert discord.poll_once() == 0 and discord._after == "100"
    assert discord.poll_once() == 2
    assert requests == [("Book the van", "ama (Discord)")]
    assert answers == [(3, False, "ama (Discord)")]
    assert discord._after == "103"


def _signed(secret: str, payload: dict[str, Any]) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    return body, "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_whatsapp_through_the_office(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    office, server = _office(tmp_path, Recording())
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        channels,
        "_post_json",
        lambda url, body, timeout=15.0, headers=None: sent.append((url, body)),
    )
    found = from_environment(
        {
            "SOMAME_WHATSAPP_TOKEN": "EAAG",
            "SOMAME_WHATSAPP_PHONE_ID": "1555",
            "SOMAME_WHATSAPP_VERIFY": "our phrase",
            "SOMAME_WHATSAPP_APP_SECRET": "app-secret",
            "SOMAME_WHATSAPP_ALLOWED": "+233 24 000 0001",
        },
        office.request,
        office.answer,
    )
    whatsapp = next(c for c in found if isinstance(c, WhatsApp))
    assert whatsapp.allowed == frozenset({"233240000001"})
    office.webhooks[whatsapp.route] = whatsapp.handle
    base = f"http://127.0.0.1:{server.server_address[1]}/channels/whatsapp"
    try:
        check = urllib.request.urlopen(
            f"{base}?hub.mode=subscribe&hub.verify_token=our%20phrase&hub.challenge=42", timeout=5
        )
        assert check.read() == b"42"
        with pytest.raises(urllib.error.HTTPError) as wrong:
            urllib.request.urlopen(
                f"{base}?hub.mode=subscribe&hub.verify_token=guess&hub.challenge=42", timeout=5
            )
        assert wrong.value.code == 403

        message = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": "233240000001",
                                        "id": "wamid.1",
                                        "type": "text",
                                        "text": {"body": "What did we spend on fuel?"},
                                    },
                                    {
                                        "from": "233999999999",
                                        "id": "wamid.2",
                                        "type": "text",
                                        "text": {"body": "stranger"},
                                    },
                                ]
                            }
                        }
                    ]
                }
            ]
        }
        body, signature = _signed("app-secret", message)
        forged = urllib.request.Request(
            base, data=body, headers={"X-Hub-Signature-256": "sha256=00"}, method="POST"
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(forged, timeout=5)
        assert refused.value.code == 401
        good = urllib.request.Request(
            base, data=body, headers={"X-Hub-Signature-256": signature}, method="POST"
        )
        assert urllib.request.urlopen(good, timeout=5).read() == b"ok"
        # Meta delivers twice sometimes: the second is ignored.
        assert urllib.request.urlopen(good, timeout=5).read() == b"ok"
    finally:
        server.shutdown()
        office.close()
    asked = [m["text"] for m in office.store.messages() if m["role"] == "person"]
    assert asked == ["What did we spend on fuel?"]
    assert [b["to"] for _, b in sent] == ["233240000001"]
    assert sent[0][0].endswith("/1555/messages")


def test_channels_need_their_people_listed() -> None:
    nothing = from_environment(
        {"SOMAME_SLACK_TOKEN": "x", "SOMAME_SLACK_CHANNEL": "C1", "SOMAME_DISCORD_TOKEN": "y"},
        lambda *_: None,
        lambda *_: True,
    )
    assert nothing == []
    no_secret = from_environment(
        {
            "SOMAME_WHATSAPP_TOKEN": "a",
            "SOMAME_WHATSAPP_PHONE_ID": "b",
            "SOMAME_WHATSAPP_VERIFY": "c",
            "SOMAME_WHATSAPP_ALLOWED": "1",
        },
        lambda *_: None,
        lambda *_: True,
    )
    assert no_secret == []  # without the app secret, deliveries could not be checked
