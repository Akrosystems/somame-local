"""The desktop window's client and view, against a real running office.
(The Tk window itself needs a display; what it shows comes from View.)"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from somame_local.desktop import OfficeClient, OfficeUnavailable, View, office_address
from tests.test_local_assistant import Recording, _office


def test_the_window_shows_the_office_and_sends_requests(tmp_path: Path) -> None:
    office, server = _office(tmp_path, Recording())
    try:
        base, token = office_address(tmp_path, "127.0.0.1", server.server_address[1])
        client = OfficeClient(base, token)
        view = View()
        assert view.refresh(client) is False
        assert view.status["role"] == "bookkeeper" and "ready" in view.state()
        client.ask("Summarise this week's receipts", "ama (desktop)")
        for _ in range(50):
            view.refresh(client)
            if any(line.startswith("specialist") or "Done." in line for line in view.lines):
                break
            time.sleep(0.05)
        assert any("Summarise this week's receipts" in line for line in view.lines)
        assert any("Done." in line for line in view.lines)
        assert view.title() == "Somame Local: bookkeeper"
        with pytest.raises(OfficeUnavailable, match="no longer waiting"):
            client.answer(99, True, "ama (desktop)")
        wrong = View()
        wrong.refresh(OfficeClient(base, "not-the-token"))
        assert "token" in wrong.problem
    finally:
        server.shutdown()
        office.close()
    gone = View()
    gone.refresh(OfficeClient(base, token))
    assert "not running" in gone.problem


def test_a_folder_without_an_office_says_how_to_start_one(tmp_path: Path) -> None:
    with pytest.raises(OfficeUnavailable, match="somame-local office"):
        office_address(tmp_path, "127.0.0.1", 8765)
