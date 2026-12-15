from __future__ import annotations

import json
import os

from world_link.im.weixin.client import WeixinSession
from world_link.im.weixin.state import WeixinProviderState, WeixinStateStore


def test_provider_credentials_cursor_and_context_are_private_and_atomic(
    tmp_path,
) -> None:
    path = tmp_path / "private" / "state.json"
    store = WeixinStateStore(path)
    state = WeixinProviderState(
        session=WeixinSession("https://lane", "token", "bot", "owner"),
        cursor="cursor-1",
        contexts={"u1": "ctx-1"},
    )

    store.save(state)

    assert store.load() == state
    assert json.loads(path.read_text("utf-8"))["session"]["bot_token"] == "token"
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0


def test_missing_state_starts_empty(tmp_path) -> None:
    assert WeixinStateStore(tmp_path / "missing.json").load() == WeixinProviderState()
