from __future__ import annotations

import json
from types import SimpleNamespace

from world_link.im.qq.auth import authenticate
from world_link.im.qq.config import QQProviderConfig
from world_link.im.qq.state import QQStateStore


async def test_qr_authentication_emits_no_secret_and_persists_credentials(
    tmp_path,
) -> None:
    events: list[dict[str, object]] = []

    async def onboard(*, on_qr_ready, source):
        assert source == "worldlink"
        on_qr_ready("https://example.test/qq-qr")
        return SimpleNamespace(
            app_id="app-1",
            client_secret="secret-1",
            user_openid="user-1",
        )

    store = QQStateStore(tmp_path / "qq.json")
    await authenticate(store, emit=events.append, onboard=onboard)

    assert events == [
        {
            "type": "challenge",
            "kind": "qr",
            "payload": "https://example.test/qq-qr",
        },
        {"type": "complete", "account_id": "app-1"},
    ]
    assert "secret-1" not in json.dumps(events)
    assert store.load() == QQProviderConfig("app-1", "app-1", "secret-1")


async def test_existing_qq_authentication_skips_qr(tmp_path) -> None:
    store = QQStateStore(tmp_path / "qq.json")
    store.save(QQProviderConfig("app-1", "app-1", "secret-1"))
    events: list[dict[str, object]] = []

    async def onboard(**_kwargs):
        raise AssertionError("existing authentication must not open a QR flow")

    await authenticate(store, emit=events.append, onboard=onboard)

    assert events == [{"type": "complete", "account_id": "app-1"}]
