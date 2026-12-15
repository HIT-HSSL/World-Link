from __future__ import annotations

from types import SimpleNamespace

from world_link.im.adapters import QQPlatformAdapter, WeixinPlatformAdapter
from world_link.im.qq.config import QQProviderConfig
from world_link.im.qq.state import QQStateStore
from world_link.im.weixin.client import WeixinSession
from world_link.im.weixin.state import WeixinProviderState, WeixinStateStore


async def test_qq_adapter_authenticates_and_restores_requested_account(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("WORLD_LINK_IM_STATE_DIR", str(tmp_path))

    async def authenticate(store, *, emit):
        emit({"type": "challenge", "kind": "qr", "payload": "qq://qr"})
        store.save(QQProviderConfig("qq-1", "app", "secret"))

    monkeypatch.setattr("world_link.im.adapters.qq_authenticate", authenticate)
    adapter = QQPlatformAdapter()
    events = []

    assert await adapter.authenticate(events.append) == "qq-1"
    assert events == [{"type": "challenge", "kind": "qr", "payload": "qq://qr"}]
    assert (await adapter.ensure_account("other")) is None
    connector = await adapter.ensure_account("qq-1")
    assert connector is not None
    assert connector.device_snapshot()["devices"][0]["id"] == "qq/qq-1"
    assert len(tuple((tmp_path / "qq").glob("*.json"))) == 1


async def test_weixin_adapter_authenticates_and_restores_requested_account(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("WORLD_LINK_IM_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("WORLD_LINK_WEIXIN_BASE_URL", "https://ilink.example")
    session = WeixinSession("https://lane.example", "token", "wx-1", "owner")
    closed = []

    class Client:
        def __init__(self, *, session=None, base_url):
            self.session = session
            self.base_url = base_url

        async def begin_qr_login(self):
            assert self.session is None
            return SimpleNamespace(
                image_url="https://example.test/weixin-qr",
                wait_confirmed=_confirmed,
            )

        async def close(self):
            closed.append(self.session)

    async def _confirmed():
        return session

    monkeypatch.setattr("world_link.im.adapters.WeixinClient", Client)
    adapter = WeixinPlatformAdapter()
    events = []

    assert await adapter.authenticate(events.append) == "wx-1"
    assert events == [
        {
            "type": "challenge",
            "kind": "qr",
            "payload": "https://example.test/weixin-qr",
        }
    ]
    assert closed == [None]
    assert (await adapter.ensure_account("other")) is None
    connector = await adapter.ensure_account("wx-1")
    assert connector is not None
    assert connector.device_snapshot()["devices"][0]["id"] == "weixin/wx-1"
    paths = tuple((tmp_path / "weixin").glob("*.json"))
    assert len(paths) == 1
    assert WeixinStateStore(paths[0]).load() == WeixinProviderState(session)


async def test_weixin_adapter_reuses_existing_authentication(
    tmp_path, monkeypatch
) -> None:
    state_path = tmp_path / "weixin" / "account.json"
    session = WeixinSession("https://lane.example", "token", "wx-1", "owner")
    WeixinStateStore(state_path).save(WeixinProviderState(session))
    monkeypatch.setenv("WORLD_LINK_IM_STATE_DIR", str(tmp_path))

    adapter = WeixinPlatformAdapter()
    events = []

    assert await adapter.authenticate(events.append) == "wx-1"
    assert events == []


async def test_adapters_restore_every_persisted_account(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("WORLD_LINK_IM_STATE_DIR", str(tmp_path))
    qq_root = tmp_path / "qq"
    QQStateStore(qq_root / "one.json").save(
        QQProviderConfig("qq-1", "app-1", "secret-1")
    )
    QQStateStore(qq_root / "two.json").save(
        QQProviderConfig("qq-2", "app-2", "secret-2")
    )
    wx_root = tmp_path / "weixin"
    for account in ("wx-1", "wx-2"):
        session = WeixinSession("https://lane.example", "token", account, "owner")
        WeixinStateStore(wx_root / f"{account}.json").save(WeixinProviderState(session))

    qq = await QQPlatformAdapter().list_accounts()
    weixin = await WeixinPlatformAdapter().list_accounts()

    assert {item.device_snapshot()["devices"][0]["id"] for item in qq} == {
        "qq/qq-1",
        "qq/qq-2",
    }
    assert {item.device_snapshot()["devices"][0]["id"] for item in weixin} == {
        "weixin/wx-1",
        "weixin/wx-2",
    }


async def test_adapters_restore_only_runtime_referenced_accounts(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("WORLD_LINK_IM_STATE_DIR", str(tmp_path))
    required = ("qq/qq-2", "weixin/wx-1")
    qq_root = tmp_path / "qq"
    QQStateStore(qq_root / "one.json").save(
        QQProviderConfig("qq-1", "app-1", "secret-1")
    )
    QQStateStore(qq_root / "two.json").save(
        QQProviderConfig("qq-2", "app-2", "secret-2")
    )
    wx_root = tmp_path / "weixin"
    for account in ("wx-1", "wx-2"):
        WeixinStateStore(wx_root / f"{account}.json").save(
            WeixinProviderState(
                WeixinSession("https://lane.example", "token", account, "owner")
            )
        )

    qq = await QQPlatformAdapter(tmp_path, required).list_accounts()
    weixin = await WeixinPlatformAdapter(tmp_path, required).list_accounts()

    assert [item.device_snapshot()["devices"][0]["id"] for item in qq] == ["qq/qq-2"]
    assert [item.device_snapshot()["devices"][0]["id"] for item in weixin] == [
        "weixin/wx-1"
    ]
