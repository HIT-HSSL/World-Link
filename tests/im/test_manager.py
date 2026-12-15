from __future__ import annotations

import asyncio
from dataclasses import dataclass

from world_link.im.events import DeviceEvent, DeviceEventReceipt, DeviceEventStatus
from world_link.im.manager import IMConnectorManager


@dataclass
class FakeConnector:
    device_id: str
    fail_start: bool = False

    def __post_init__(self) -> None:
        self.publish = None
        self.calls = []
        self.closed = False

    async def start(self, publish) -> None:
        if self.fail_start:
            raise RuntimeError(f"{self.device_id} unavailable")
        self.publish = publish

    async def close(self) -> None:
        self.closed = True

    def device_snapshot(self):
        return {
            "revision": 1,
            "devices": [
                {
                    "id": self.device_id,
                    "name": self.device_id,
                    "description": "test connector",
                    "kind": "im",
                    "availability": "available",
                    "tools": [],
                    "controls": [],
                    "events": [],
                }
            ],
        }

    async def call_device_tool(self, device_id, name, arguments):
        self.calls.append((device_id, name, arguments))
        return {"connector": self.device_id}


async def accepted(event):
    return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)


async def test_manager_multiplexes_accounts_and_routes_exact_device() -> None:
    qq = FakeConnector("qq/account-a")
    weixin = FakeConnector("weixin/account-b")
    manager = IMConnectorManager((qq, weixin))
    events = []

    async def publish(event):
        events.append(event)
        return await accepted(event)

    await manager.start(publish)
    try:
        assert {item["id"] for item in manager.device_snapshot()["devices"]} == {
            "qq/account-a",
            "weixin/account-b",
        }
        result = await manager.call_device_tool(
            "weixin/account-b", "send_message", {"text": "hello"}
        )
        assert result == {"connector": "weixin/account-b"}
        assert qq.calls == []
        assert weixin.calls == [("weixin/account-b", "send_message", {"text": "hello"})]

        await qq.publish(DeviceEvent("qq/account-a", "message_received", "q1", {}))
        await weixin.publish(
            DeviceEvent("weixin/account-b", "message_received", "w1", {})
        )
        assert [event.device_id for event in events] == [
            "qq/account-a",
            "weixin/account-b",
        ]
    finally:
        await manager.close()


async def test_connector_start_failure_does_not_hide_healthy_account() -> None:
    qq = FakeConnector("qq/account-a", fail_start=True)
    weixin = FakeConnector("weixin/account-b")
    manager = IMConnectorManager((qq, weixin))

    await manager.start(accepted)
    try:
        assert manager.health("qq/account-a").available is False
        assert manager.health("weixin/account-b").available is True
        devices = {
            item["id"]: item["availability"]
            for item in manager.device_snapshot()["devices"]
        }
        assert devices == {
            "qq/account-a": "unavailable",
            "weixin/account-b": "available",
        }
    finally:
        await manager.close()


async def test_failed_dynamic_connector_can_be_retried() -> None:
    failed = FakeConnector("qq/account-a", fail_start=True)
    manager = IMConnectorManager(())
    await manager.start(accepted)
    try:
        try:
            await manager.add_connector(failed)
        except RuntimeError:
            pass
        else:  # pragma: no cover - the fake is required to fail
            raise AssertionError("connector start should fail")

        assert not manager.has_device("qq/account-a")
        replacement = FakeConnector("qq/account-a")
        await manager.add_connector(replacement)
        assert manager.health("qq/account-a").available is True
    finally:
        await manager.close()


async def test_reconnect_replaces_unavailable_connector_atomically() -> None:
    original = FakeConnector("qq/account-a")
    replacement = FakeConnector("qq/account-a")
    manager = IMConnectorManager((original,))
    await manager.start(accepted)
    try:
        await manager.mark_unavailable(
            "qq/account-a", ConnectionError("lost"), expected=original
        )
        await manager.reconnect_device("qq/account-a", replacement, expected=original)
        assert original.closed is True
        assert manager.health("qq/account-a").available is True
        assert manager.device_snapshot()["devices"][0]["availability"] == "available"
    finally:
        await manager.close()


async def test_close_during_reconnect_closes_started_replacement() -> None:
    original = FakeConnector("qq/account-a")
    replacement = FakeConnector("qq/account-a")
    replacement.started = asyncio.Event()
    replacement.release = asyncio.Event()

    async def blocking_start(publish):
        replacement.publish = publish
        replacement.started.set()
        await replacement.release.wait()

    replacement.start = blocking_start
    manager = IMConnectorManager((original,))
    await manager.start(accepted)
    reconnect = asyncio.create_task(
        manager.reconnect_device("qq/account-a", replacement, expected=original)
    )
    await replacement.started.wait()
    closing = asyncio.create_task(manager.close())
    replacement.release.set()
    await reconnect
    await closing

    assert replacement.closed is True
