from __future__ import annotations

import asyncio

from world_link.im.control import IMControlCenter
from world_link.im.events import DeviceEventReceipt, DeviceEventStatus
from world_link.im.manager import IMConnectorManager, IMCredentialExpired


class Connector:
    device_id = "qq/account-a"

    def __init__(self) -> None:
        self.publish = None
        self.failure_handler = None

    async def start(self, publish) -> None:
        self.publish = publish

    async def close(self) -> None:
        return None

    def set_failure_handler(self, handler) -> None:
        self.failure_handler = handler

    def device_snapshot(self):
        return {
            "revision": 1,
            "devices": [
                {
                    "id": self.device_id,
                    "name": "QQ account",
                    "description": "authenticated QQ account",
                    "kind": "im",
                    "availability": "available",
                    "tools": [],
                    "controls": [],
                    "events": [],
                }
            ],
        }

    async def call_device_tool(self, _device_id, _name, _arguments):
        raise LookupError


class Adapter:
    platform = "qq"

    def __init__(self) -> None:
        self.authenticated = False
        self.release = asyncio.Event()
        self.auth_calls = 0
        self.connector = Connector()

    async def ensure_account(self, account_id=None):
        if account_id not in (None, "account-a"):
            return None
        return self.connector if self.authenticated else None

    async def list_accounts(self):
        return (self.connector,) if self.authenticated else ()

    async def authenticate(self, emit, *, force_new=False):
        self.auth_calls += 1
        self.force_new = force_new
        emit(
            {
                "type": "challenge",
                "kind": "qr",
                "payload": "https://example.test/qr",
                "secret": "must-not-leak",
            }
        )
        await self.release.wait()
        self.authenticated = True
        self.connector = Connector()
        emit({"type": "complete", "account_id": "account-a"})
        return "account-a"


async def accepted(event):
    return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)


async def test_authentication_controls_are_idempotent_and_publish_account_device() -> (
    None
):
    adapter = Adapter()
    revisions = []
    center = IMControlCenter(
        IMConnectorManager(()),
        (adapter,),
        devices_changed=revisions.append,
    )
    await center.start(accepted)
    try:
        assert await center.ensure_account({"platform": "qq"}) == {
            "status": "authentication_required"
        }
        first = await center.begin_auth({"platform": "qq"})
        second = await center.begin_auth({"platform": "qq"})
        assert first == second
        await asyncio.sleep(0)
        assert adapter.auth_calls == 1

        for _ in range(100):
            status = await center.auth_status({"challenge_id": first["challenge_id"]})
            if status["status"] == "challenge":
                break
            await asyncio.sleep(0)
        assert status == {
            "status": "challenge",
            "kind": "qr",
            "payload": "https://example.test/qr",
        }
        assert "secret" not in str(status)

        adapter.release.set()
        for _ in range(100):
            status = await center.auth_status({"challenge_id": first["challenge_id"]})
            if status["status"] == "complete":
                break
            await asyncio.sleep(0)
        assert status == {
            "status": "complete",
            "account_id": "account-a",
            "device_id": "qq/account-a",
        }
        assert await center.ensure_account(
            {"platform": "qq", "account_id": "account-a"}
        ) == {"status": "available", "device_id": "qq/account-a"}
        assert {item["id"] for item in center.device_snapshot()["devices"]} == {
            "im/control-center",
            "qq/account-a",
        }
        assert revisions
    finally:
        await center.close()


async def test_start_restores_each_persisted_account_without_authentication() -> None:
    adapter = Adapter()
    adapter.authenticated = True
    center = IMControlCenter(IMConnectorManager(()), (adapter,))

    await center.start(accepted)
    try:
        assert {item["id"] for item in center.device_snapshot()["devices"]} == {
            "im/control-center",
            "qq/account-a",
        }
        assert adapter.auth_calls == 0
    finally:
        await center.close()


async def test_slow_account_restore_does_not_block_control_center_start() -> None:
    release = asyncio.Event()

    class SlowConnector(Connector):
        async def start(self, publish) -> None:
            await release.wait()
            await super().start(publish)

    class SlowAdapter(Adapter):
        def __init__(self) -> None:
            super().__init__()
            self.authenticated = True
            self.connector = SlowConnector()

    center = IMControlCenter(IMConnectorManager(()), (SlowAdapter(),))
    await asyncio.wait_for(center.start(accepted), timeout=0.2)
    try:
        devices = {
            item["id"]: item["availability"]
            for item in center.device_snapshot()["devices"]
        }
        assert devices == {
            "im/control-center": "available",
            "qq/account-a": "unavailable",
        }
        release.set()
        for _ in range(100):
            devices = {
                item["id"]: item["availability"]
                for item in center.device_snapshot()["devices"]
            }
            if devices["qq/account-a"] == "available":
                break
            await asyncio.sleep(0)
        assert devices["qq/account-a"] == "available"
    finally:
        await center.close()


async def test_new_account_authentication_is_forwarded_to_platform_adapter() -> None:
    adapter = Adapter()
    center = IMControlCenter(IMConnectorManager(()), (adapter,))
    await center.start(accepted)
    try:
        challenge = await center.begin_auth({"platform": "qq", "new_account": True})
        await asyncio.sleep(0)
        assert adapter.force_new is True
        adapter.release.set()
        for _ in range(100):
            status = await center.auth_status(challenge)
            if status["status"] == "complete":
                break
            await asyncio.sleep(0)
        assert status["status"] == "complete"
    finally:
        await center.close()


async def test_expired_credential_starts_one_authentication_challenge() -> None:
    adapter = Adapter()
    adapter.authenticated = True
    revisions = []
    center = IMControlCenter(
        IMConnectorManager(()),
        (adapter,),
        devices_changed=revisions.append,
    )
    await center.start(accepted)
    try:
        assert adapter.connector.failure_handler is not None
        adapter.authenticated = False
        await adapter.connector.failure_handler(IMCredentialExpired("expired"))
        await adapter.connector.failure_handler(IMCredentialExpired("expired again"))

        for _ in range(100):
            pending = await center.pending_auth({})
            authentications = pending["authentications"]
            if authentications and authentications[0]["status"] == "challenge":
                break
            await asyncio.sleep(0)

        assert adapter.auth_calls == 1
        assert adapter.force_new is True
        assert len(authentications) == 1
        authentication = authentications[0]
        assert authentication["challenge_id"].startswith("auth-")
        assert {
            key: value for key, value in authentication.items() if key != "challenge_id"
        } == {
            "platform": "qq",
            "status": "challenge",
            "kind": "qr",
            "payload": "https://example.test/qr",
        }
        devices = {
            item["id"]: item["availability"]
            for item in center.device_snapshot()["devices"]
        }
        assert devices == {
            "im/control-center": "available",
            "qq/account-a": "unavailable",
        }
        assert revisions
    finally:
        await center.close()


async def test_completed_reauthentication_restores_the_expired_device() -> None:
    adapter = Adapter()
    adapter.authenticated = True
    center = IMControlCenter(IMConnectorManager(()), (adapter,))
    await center.start(accepted)
    try:
        assert adapter.connector.failure_handler is not None
        adapter.authenticated = False
        await adapter.connector.failure_handler(IMCredentialExpired("expired"))
        await asyncio.sleep(0)

        adapter.release.set()
        for _ in range(100):
            devices = {
                item["id"]: item["availability"]
                for item in center.device_snapshot()["devices"]
            }
            pending = await center.pending_auth({})
            if devices.get("qq/account-a") == "available" and pending == {
                "authentications": []
            }:
                break
            await asyncio.sleep(0)

        assert devices["qq/account-a"] == "available"
        assert pending == {"authentications": []}
    finally:
        await center.close()


async def test_expiry_notification_observes_the_pending_authentication() -> None:
    adapter = Adapter()
    adapter.authenticated = True
    observed = []
    holder = {}

    async def devices_changed(_revision):
        observed.append(await holder["center"].pending_auth({}))

    center = IMControlCenter(
        IMConnectorManager(()), (adapter,), devices_changed=devices_changed
    )
    holder["center"] = center
    await center.start(accepted)
    observed.clear()
    try:
        assert adapter.connector.failure_handler is not None
        adapter.authenticated = False
        await adapter.connector.failure_handler(IMCredentialExpired("expired"))

        assert len(observed) == 1
        assert len(observed[0]["authentications"]) == 1
        assert observed[0]["authentications"][0]["platform"] == "qq"
    finally:
        await center.close()


async def test_retryable_background_failure_reconnects_same_account() -> None:
    original = Connector()
    replacement = Connector()

    class RecoveringAdapter(Adapter):
        async def list_accounts(self):
            return (original,)

        async def ensure_account(self, account_id=None):
            assert account_id == "account-a"
            return replacement

    adapter = RecoveringAdapter()
    revisions = []
    center = IMControlCenter(
        IMConnectorManager(()),
        (adapter,),
        devices_changed=revisions.append,
    )
    await center.start(accepted)
    try:
        assert original.failure_handler is not None
        await original.failure_handler(ConnectionError("disconnected"))
        for _ in range(100):
            if replacement.publish is not None:
                break
            await asyncio.sleep(0)
        devices = {
            item["id"]: item["availability"]
            for item in center.device_snapshot()["devices"]
        }
        assert devices["qq/account-a"] == "available"
        assert replacement.publish is not None
        assert len(revisions) >= 2
    finally:
        await center.close()


async def test_tool_connection_failure_uses_background_reconnect_path() -> None:
    class FailingConnector(Connector):
        async def call_device_tool(self, _device_id, _name, _arguments):
            raise ConnectionError("send disconnected")

    original = FailingConnector()
    replacement = Connector()

    class RecoveringAdapter(Adapter):
        async def list_accounts(self):
            return (original,)

        async def ensure_account(self, _account_id=None):
            return replacement

    center = IMControlCenter(IMConnectorManager(()), (RecoveringAdapter(),))
    await center.start(accepted)
    try:
        try:
            await center.call_device_tool("qq/account-a", "send_message", {})
        except ConnectionError:
            pass
        else:  # pragma: no cover - the fake must fail
            raise AssertionError("tool call should preserve the connection failure")
        for _ in range(100):
            if replacement.publish is not None:
                break
            await asyncio.sleep(0)
        assert replacement.publish is not None
        assert center.device_snapshot()["devices"][1]["availability"] == "available"
    finally:
        await center.close()
