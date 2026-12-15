from __future__ import annotations

from dataclasses import dataclass

import pytest

from world_link.im.events import (
    DeviceEventReceipt,
    DeviceEventStatus,
)
from world_link.im.qq.provider import QQInboundMessage, QQProvider


@dataclass
class NativeResult:
    message_id: str


class FakeQQ:
    def __init__(self) -> None:
        self.callback = None
        self.sent: list[tuple[str, str, str | None]] = []

    async def start(self, callback) -> None:
        self.callback = callback

    async def close(self) -> None:
        return None

    async def send_message(
        self, conversation_id: str, text: str, reply_to_message_id: str | None
    ) -> NativeResult:
        self.sent.append((conversation_id, text, reply_to_message_id))
        return NativeResult(f"native-{len(self.sent)}")


class FakeMHS:
    def __init__(self) -> None:
        self.events = []

    async def publish(self, event):
        self.events.append(event)
        return DeviceEventReceipt(DeviceEventStatus.ACCEPTED, event.event_id)


async def test_private_and_group_messages_publish_the_im_v1_shape() -> None:
    qq, mhs = FakeQQ(), FakeMHS()
    provider = QQProvider(qq, account_id="bot")
    await provider.start(mhs.publish)

    await qq.callback(
        QQInboundMessage(
            message_id="m1",
            conversation_id="u1",
            conversation_type="direct",
            sender_id="u1",
            sender_name="Alice",
            text="hello",
            addressed_to_assistant=True,
            timestamp=10.0,
        )
    )
    await qq.callback(
        QQInboundMessage(
            message_id="m2",
            conversation_id="g1",
            conversation_type="group",
            sender_id="u2",
            sender_name=None,
            text="@bot help",
            addressed_to_assistant=True,
            timestamp=11.0,
            reply_to_message_id="m0",
        )
    )

    assert [event.payload for event in mhs.events] == [
        {
            "message_id": "m1",
            "conversation_id": "u1",
            "conversation_type": "direct",
            "sender_id": "u1",
            "sender_name": "Alice",
            "text": "hello",
            "addressed_to_assistant": True,
            "timestamp": 10.0,
        },
        {
            "message_id": "m2",
            "conversation_id": "g1",
            "conversation_type": "group",
            "sender_id": "u2",
            "text": "@bot help",
            "addressed_to_assistant": True,
            "reply_to_message_id": "m0",
            "timestamp": 11.0,
        },
    ]


async def test_send_message_is_idempotent_by_delivery_id() -> None:
    qq = FakeQQ()
    provider = QQProvider(qq, account_id="bot")

    arguments = {
        "conversation_id": "g1",
        "text": "hi",
        "delivery_id": "d1",
        "reply_to_message_id": "m1",
    }
    first = await provider.send_message(arguments)
    second = await provider.send_message(arguments)

    assert first == second == {"message_id": "native-1", "accepted": True}
    assert qq.sent == [("g1", "hi", "m1")]


async def test_reused_delivery_id_cannot_change_the_message() -> None:
    qq = FakeQQ()
    provider = QQProvider(qq, account_id="bot")
    await provider.send_message(
        {"conversation_id": "u1", "text": "one", "delivery_id": "d1"}
    )

    with pytest.raises(ValueError, match="delivery_id"):
        await provider.send_message(
            {"conversation_id": "u1", "text": "two", "delivery_id": "d1"}
        )


def test_account_capabilities() -> None:
    snapshot = QQProvider(FakeQQ(), account_id="bot").device_snapshot()
    assert snapshot["devices"][0]["typing"] is False
