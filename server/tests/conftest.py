import asyncio
import datetime as dt
import os
import time

import pytest

from app import core as core_module, portal as portal_module
from app.config import Config
from app.core import Core
from app.notify import Notifier
from app.schedule import TEHRAN
from app.store import Store
from university import PASSWORD, USERNAME, University

INVITE = "invite-code-1"


class Clock:
    """Saturday 19 December 2026, 10:05 in Tehran."""

    def __init__(self):
        self.now = dt.datetime(2026, 12, 19, 10, 5, tzinfo=TEHRAN)

    def __call__(self):
        return self.now


@pytest.fixture
async def core(tmp_path, monkeypatch):
    monkeypatch.setattr(core_module, "RETRY_SECONDS", 0.5)
    monkeypatch.setattr(portal_module, "JOIN_RETRY_SECONDS", 3)
    config = Config(secret="s" * 32, invite_code=INVITE, public_url="https://class.example", data_dir=tmp_path)
    store = Store(tmp_path / "classes.db", config.secret)
    value = Core(config, store, University(os.environ.get("CHROMIUM_PATH", "")), Notifier(store, config), Clock())
    yield value
    await value.close()


@pytest.fixture
def member(core):
    """A person who signed up earlier and has no classes yet."""
    return core.store.save_credentials(USERNAME, PASSWORD)


async def until(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "Timed out"
        await asyncio.sleep(0.05)


def kinds(core, user_id):
    return [e["kind"] for e in reversed(core.store.events(user_id))]
