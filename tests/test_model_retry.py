"""A model service that says "not now" is asked again; one that says "no" is not."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from somame_local import model
from somame_local.model import ModelError, OpenAICompatible


@pytest.fixture
def server() -> Iterator[tuple[str, list[int], list[int]]]:
    """Answers with the statuses queued in the list, then 200."""
    queued: list[int] = []
    seen: list[int] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status = queued.pop(0) if queued else 200
            seen.append(status)
            body = (
                {"choices": [{"message": {"content": "Ready."}}]}
                if status == 200
                else {"status": status, "title": "Too Many Requests"}
            )
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if status == 429:
                self.send_header("Retry-After", "0")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/v1", seen, queued
    httpd.shutdown()
    httpd.server_close()


def test_a_rate_limit_is_waited_out(server: tuple[str, list[int], list[int]]) -> None:
    url, seen, queued = server
    queued.extend([429, 503])
    reply = OpenAICompatible(url, "m").complete("system", [{"role": "user", "text": "hi"}], [])
    assert reply.text == "Ready."
    assert seen == [429, 503, 200]


def test_a_limit_that_does_not_lift_is_said_plainly(
    server: tuple[str, list[int], list[int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, seen, queued = server
    monkeypatch.setattr(model, "RETRY_WAITS", (0.0, 0.0))
    queued.extend([429, 429, 429, 429])
    with pytest.raises(ModelError, match="limiting requests"):
        OpenAICompatible(url, "m").complete("system", [{"role": "user", "text": "hi"}], [])
    assert seen == [429, 429, 429]


def test_a_refusal_is_not_asked_again(server: tuple[str, list[int], list[int]]) -> None:
    url, seen, queued = server
    queued.append(400)
    with pytest.raises(ModelError, match=r"refused \(400\)"):
        OpenAICompatible(url, "m").complete("system", [{"role": "user", "text": "hi"}], [])
    assert seen == [400]
