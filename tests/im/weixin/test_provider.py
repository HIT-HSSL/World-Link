from __future__ import annotations

import asyncio

from world_link.im.events import (
    DeviceEventReceipt,
    DeviceEventStatus,
)
from world_link.im.manager import IMCredentialExpired
from world_link.im.weixin.client import (
    SendResult,
    UpdateBatch,
    WeixinSession,
    WeixinSessionExpired,
)
from world_link.im.weixin.provider import WeixinProvider
from world_link.im.weixin.state import WeixinProviderState, WeixinStateStore


class FakeClient:
    def __init__(self, batch: UpdateBatch) -> None:
        self.batch = batch
        self.sent = []
        self.typing = []

    async def get_updates(self, _cursor):
        return self.batch

    async def send_message(self, message):
        self.sent.append(message)
        return SendResult(message.delivery_id, True)

    async def set_typing(self, conversation_id, context_token, active):
        self.typing.append((conversation_id, context_token, active))

    async def close(self):
        return None


class BlockingPollClient(FakeClient):
    def __init__(self) -> None:
        super().__init__(UpdateBatch("", ()))
        self.poll_started = asyncio.Event()
        self.release_poll = asyncio.Event()

    async def get_updates(self, _cursor):
        self.poll_started.set()
        await self.release_poll.wait()
        return self.batch


class CountingPollClient(FakeClient):
    def __init__(self) -> None:
        super().__init__(UpdateBatch("", ()))
        self.poll_count = 0

    async def get_updates(self, _cursor):
        self.poll_count += 1
        await asyncio.sleep(0)
        return self.batch


class ExpiredPollClient(FakeClient):
    async def get_updates(self, _cursor):
        raise WeixinSessionExpired("expired")


def group_batch() -> UpdateBatch:
    return UpdateBatch(
        "cursor-2",
        (
            {
                "message_id": 7,
                "from_user_id": "u1",
                "group_id": "g1",
                "create_time_ms": 2000,
                "context_token": "ctx-1",
                "mentioned": True,
                "item_list": [{"type": 1, "text_item": {"text": "hello"}}],
            },
        ),
    )


async def test_start_does_not_run_message_polling_before_protocol_handshake(
    tmp_path,
) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(
        WeixinProviderState(WeixinSession("https://lane", "token", "bot", "owner"))
    )
    client = BlockingPollClient()
    provider = WeixinProvider(client, store)

    async def publish(event):
        return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)

    await provider.start(publish)
    try:
        assert not client.poll_started.is_set()
    finally:
        await provider.close()


async def test_successful_empty_polls_are_rate_limited(tmp_path) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(
        WeixinProviderState(WeixinSession("https://lane", "token", "bot", "owner"))
    )
    client = CountingPollClient()
    provider = WeixinProvider(client, store)

    async def publish(event):
        return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)

    await provider.start(publish)
    try:
        await asyncio.sleep(0.02)
        assert client.poll_count == 1
    finally:
        await provider.close()


async def test_expired_session_reports_terminal_background_failure(tmp_path) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(
        WeixinProviderState(WeixinSession("https://lane", "token", "bot", "owner"))
    )
    provider = WeixinProvider(ExpiredPollClient(UpdateBatch("", ())), store)
    failed = asyncio.Event()
    errors = []

    async def failure_handler(error):
        errors.append(error)
        failed.set()

    provider.set_failure_handler(failure_handler)

    async def publish(event):
        return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)

    await provider.start(publish)
    try:
        await asyncio.wait_for(failed.wait(), timeout=1)
        assert isinstance(errors[0], IMCredentialExpired)
    finally:
        await provider.close()


async def test_accepted_group_message_commits_cursor_and_context(tmp_path) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(
        WeixinProviderState(
            WeixinSession("https://lane", "token", "bot", "owner"), "cursor-1", {}
        )
    )
    provider = WeixinProvider(FakeClient(group_batch()), store)
    events = []

    async def publish(event):
        events.append(event)
        return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)

    assert await provider.poll_once(publish) is True
    assert events[0].payload == {
        "message_id": "7",
        "conversation_id": "g1",
        "conversation_type": "group",
        "sender_id": "u1",
        "text": "hello",
        "addressed_to_assistant": True,
        "timestamp": 2.0,
    }
    assert store.load().cursor == "cursor-2"
    assert store.load().contexts == {"g1": "ctx-1"}


async def test_busy_receipt_retains_cursor_for_retry(tmp_path) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    initial = WeixinProviderState(
        WeixinSession("https://lane", "token", "bot", "owner"), "cursor-1", {}
    )
    store.save(initial)
    provider = WeixinProvider(FakeClient(group_batch()), store)

    async def busy(event):
        return DeviceEventReceipt(DeviceEventStatus.BUSY, event.event_id)

    assert await provider.poll_once(busy) is False
    assert store.load() == initial


async def test_send_and_typing_use_latest_private_context(tmp_path) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(
        WeixinProviderState(
            WeixinSession("https://lane", "token", "bot", "owner"),
            "",
            {"u1": "ctx-1"},
        )
    )
    client = FakeClient(UpdateBatch("", ()))
    provider = WeixinProvider(client, store)

    result = await provider.send_message(
        {"conversation_id": "u1", "text": "hi", "delivery_id": "d1"}
    )
    typing = await provider.set_typing({"conversation_id": "u1", "active": True})

    assert result == {"message_id": "d1", "accepted": True}
    assert client.sent[0].context_token == "ctx-1"
    assert client.typing == [("u1", "ctx-1", True)]
    assert typing == {"accepted": True}


def test_account_capabilities(tmp_path) -> None:
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(
        WeixinProviderState(WeixinSession("https://lane", "token", "bot", "owner"))
    )
    snapshot = WeixinProvider(FakeClient(UpdateBatch("", ())), store).device_snapshot()
    assert snapshot["devices"][0]["typing"] is True


async def test_media_is_durable_before_publication_and_deduplicated(tmp_path):
    import base64
    import hashlib

    import httpx
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    from world_link.im.weixin.client import WeixinClient

    data = b"example-media"
    key = bytes(range(16))
    pad = PKCS7(128).padder()
    encrypted = (
        Cipher(algorithms.AES(key), modes.ECB())
        .encryptor()
        .update(pad.update(data) + pad.finalize())
    )
    batch = group_batch()
    batch.messages[0]["item_list"] = [
        {
            "type": 3,
            "voice_item": {"media": {"encrypt_query_param": "abc"}, "text": "spoken"},
        },
        {"type": 2, "image_item": {"media": {"encrypt_query_param": "abc"}}},
        {
            "type": 5,
            "video_item": {
                "media": {
                    "encrypt_query_param": "xyz",
                    "aes_key": base64.b64encode(key).decode(),
                }
            },
        },
    ]
    session = WeixinSession("https://lane", "token", "bot", "owner")
    store = WeixinStateStore(tmp_path / "state.json")
    store.save(WeixinProviderState(session))

    class Client(WeixinClient):
        async def get_updates(self, cursor):
            return batch

    async def publish(event):
        digest = hashlib.sha256(data).hexdigest()
        assert (store.media_root / digest).read_bytes() == data
        assert [r["kind"] for r in event.payload["media_refs"]] == [
            "audio",
            "image",
            "video",
        ]
        assert "spoken" in event.payload["text"]
        assert len(list(store.media_root.iterdir())) == 1
        return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                content=encrypted
                if r.url.params["encrypted_query_param"] == "xyz"
                else data,
            )
        )
    ) as http:
        provider = WeixinProvider(Client(session=session, http=http), store)
        assert await provider.poll_once(publish)
