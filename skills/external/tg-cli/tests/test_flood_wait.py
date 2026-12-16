#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "click==8.3.3",
#     "telethon==1.44.0",
#     "pytest==9.1.1",
# ]
#
# [tool.uv]
# exclude-newer = "2026-10-27T00:00:00Z"
# ///
"""How `_client` bounds and surfaces Telegram flood waits, against a stub client."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import logging
import sys
from pathlib import Path

import click
import pytest
from telethon import errors

loader = importlib.machinery.SourceFileLoader("tg_cli", str(Path(__file__).parent.parent / "tg_cli.py"))
spec = importlib.util.spec_from_loader("tg_cli", loader)
tg = importlib.util.module_from_spec(spec)
sys.modules["tg_cli"] = tg
loader.exec_module(tg)


class StubClient:
    """Authorized offline client that records its constructor kwargs."""

    kwargs: dict = {}

    def __init__(self, *args, **kwargs):
        StubClient.kwargs = kwargs

    def connect(self):
        pass

    def is_user_authorized(self):
        return True

    def disconnect(self):
        pass


@pytest.fixture
def stub_client(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "TelegramClient", StubClient)
    monkeypatch.setattr(tg, "_load_credentials", lambda: (1, "hash"))
    monkeypatch.setattr(tg, "_secure_dir", lambda: None)
    return StubClient


@pytest.fixture
def flood_error(stub_client):
    """The ClickException `_client` raises when a call exceeds the flood-sleep bound."""
    with pytest.raises(click.ClickException) as caught:
        with tg._client():
            raise errors.FloodWaitError(request=None, capture=95)
    return caught.value


def test_client_bounds_flood_sleep(stub_client):
    with tg._client():
        pass
    assert stub_client.kwargs["flood_sleep_threshold"] == tg.FLOOD_SLEEP_MAX


def test_flood_wait_error_names_the_wait(flood_error):
    assert "95s" in flood_error.message


def test_flood_wait_error_names_the_batch_command(flood_error):
    assert "tg folder" in flood_error.message


def test_flood_sleep_log_is_visible():
    assert logging.getLogger("telethon.client.users").isEnabledFor(logging.INFO)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
