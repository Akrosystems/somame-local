"""Somame Local as an application: settings, the sealed key, the office."""

from __future__ import annotations

import json
import os
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

from somame_local import app


@pytest.fixture(autouse=True)
def app_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "app-home"
    monkeypatch.setenv("SOMAME_LOCAL_HOME", str(home))
    # Set then removed, so whatever the application sets is undone afterwards.
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return home


def test_a_key_is_sealed_and_opened_again() -> None:
    sealed = app.seal("nvapi-secret-123")
    assert "nvapi-secret-123" not in sealed
    assert app.unseal(sealed) == "nvapi-secret-123"
    assert app.seal("") == "" and app.unseal("") == ""
    if sys.platform == "win32":
        assert sealed.startswith("dpapi:")


def test_settings_are_kept_without_the_key_in_plain_text(app_home: Path) -> None:
    assert app.load() is None
    settings = app.Settings(
        folder=str(app_home / "office"),
        provider="openai",
        base_url="https://integrate.api.nvidia.com/v1",
        model="minimaxai/minimax-m3.1-flash",
        key_sealed=app.seal("nvapi-secret-123"),
    )
    path = app.save(settings)
    text = path.read_text(encoding="utf-8")
    if sys.platform == "win32":
        assert "nvapi-secret-123" not in text
    assert app.load() == settings
    # A settings file from a newer version keeps working.
    data = json.loads(text) | {"something_new": True}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert app.load() == settings


def test_what_must_be_fixed_is_said() -> None:
    assert app.check(app.Settings(provider="anthropic")) == ["Paste your Anthropic key."]
    ollama = app.Settings(provider="ollama", base_url="localhost:11434", model="")
    assert app.check(ollama) == [
        "The model's address starts with http:// or https://.",
        "Name the model, such as llama3.1.",
    ]
    fine = app.Settings(provider="ollama", base_url="http://localhost:11434/v1", model="llama3.1")
    assert app.check(fine) == []


def test_the_settings_become_the_office_options(tmp_path: Path) -> None:
    settings = app.Settings(
        folder=str(tmp_path),
        provider="anthropic",
        base_url="https://ignored.example",
        level=2,
        calendar="https://calendar.example/private.ics",
        apps=False,
    )
    options = app.namespace(settings, 9999)
    assert options.base_url == "" and options.level == 2 and options.port == 9999
    assert options.calendar == ["https://calendar.example/private.ics"]
    assert options.apps is False and options.allow_commands is False
    assert options.host == "127.0.0.1"


def test_a_taken_port_is_passed_over() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert app.free_port(port) != port


def test_the_application_starts_the_office_on_this_computer(tmp_path: Path) -> None:
    settings = app.Settings(
        folder=str(tmp_path / "Somame Office"),
        provider="openai",
        # Nothing is asked of the model until someone makes a request.
        base_url="http://127.0.0.1:9/v1",
        model="any-model",
        key_sealed=app.seal("key-for-this-process"),
        port=app.free_port(0),
    )
    assert app.already_running(settings) is None
    running = app.launch(settings)
    try:
        assert running.url.startswith("http://127.0.0.1:")
        assert os.environ["OPENAI_API_KEY"] == "key-for-this-process"
        request = urllib.request.Request(
            running.url + "/api/status", headers={"X-Office-Token": running.token}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.loads(response.read())["folder"] == "Somame Office"
        settings.port = int(running.url.rsplit(":", 1)[1])
        assert app.already_running(settings) == running.url
    finally:
        running.close()
    assert app.already_running(settings) is None
