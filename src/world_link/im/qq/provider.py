"""Provider-neutral QQ account projection into ``im.v1``."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from world_link.im.events import DeviceEvent, DeviceEventReceipt, JSONValue


@dataclass(frozen=True, slots=True)
class QQInboundMessage:
    message_id: str
    conversation_id: str
    conversation_type: Literal["direct", "group"]
    sender_id: str
    sender_name: str | None
    text: str
    addressed_to_assistant: bool
    timestamp: float
    reply_to_message_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("message_id", "conversation_id", "sender_id"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise TypeError(f"{name} must be a non-empty string")
        if self.conversation_type not in {"direct", "group"}:
            raise ValueError("unsupported QQ conversation type")
        if not isinstance(self.text, str):
            raise TypeError("text must be a string")
        if type(self.addressed_to_assistant) is not bool:
            raise TypeError("addressed_to_assistant must be boolean")
        if not isinstance(self.timestamp, int | float) or self.timestamp < 0:
            raise ValueError("timestamp must be non-negative")


class QQSendResult(Protocol):
    message_id: str


class QQClient(Protocol):
    async def start(
        self, callback: Callable[[QQInboundMessage], Awaitable[None]]
    ) -> None: ...

    async def close(self) -> None: ...

    async def send_message(
        self,
        conversation_id: str,
        text: str,
        reply_to_message_id: str | None,
    ) -> QQSendResult: ...


PublishEvent = Callable[[DeviceEvent], Awaitable[DeviceEventReceipt]]


class QQProvider:
    """Own QQ transport state while exposing only the shared IM contract."""

    def __init__(
        self,
        client: QQClient,
        *,
        account_id: str,
        delivery_cache_size: int = 4096,
    ) -> None:
        if not account_id.strip():
            raise ValueError("QQ account ID must not be empty")
        if delivery_cache_size < 1:
            raise ValueError("delivery cache size must be positive")
        self._client = client
        self._device_id = f"qq/{account_id}"
        self._publish: PublishEvent | None = None
        self._deliveries: OrderedDict[
            str, tuple[tuple[str, str, str | None], dict[str, JSONValue]]
        ] = OrderedDict()
        self._delivery_cache_size = delivery_cache_size

    def set_failure_handler(
        self, handler: Callable[[BaseException], Awaitable[None]]
    ) -> None:
        setter = getattr(self._client, "set_failure_handler", None)
        if setter is not None:
            setter(handler)

    @property
    def device_id(self) -> str:
        return self._device_id

    async def start(self, publish: PublishEvent) -> None:
        if self._publish is not None:
            raise RuntimeError("QQ provider is already started")
        self._publish = publish
        try:
            await self._client.start(self._receive)
        except BaseException:
            self._publish = None
            raise

    async def close(self) -> None:
        self._publish = None
        await self._client.close()

    async def _receive(self, message: QQInboundMessage) -> None:
        if not isinstance(message, QQInboundMessage):
            raise TypeError("QQ client emitted an invalid message")
        publish = self._publish
        if publish is None:
            raise RuntimeError("QQ provider is not started")
        payload: dict[str, JSONValue] = {
            "message_id": message.message_id,
            "conversation_id": message.conversation_id,
            "conversation_type": message.conversation_type,
            "sender_id": message.sender_id,
            "text": message.text,
            "addressed_to_assistant": message.addressed_to_assistant,
            "timestamp": float(message.timestamp),
        }
        if message.sender_name is not None:
            payload["sender_name"] = message.sender_name
        if message.reply_to_message_id is not None:
            payload["reply_to_message_id"] = message.reply_to_message_id
        await publish(
            DeviceEvent(
                self._device_id,
                "message_received",
                message.message_id,
                payload,
            )
        )

    async def send_message(
        self, arguments: Mapping[str, JSONValue]
    ) -> dict[str, JSONValue]:
        required = {"conversation_id", "text", "delivery_id"}
        optional = {"reply_to_message_id"}
        if set(arguments) - required - optional or required - set(arguments):
            raise ValueError("invalid send_message fields")
        conversation_id = _text(arguments["conversation_id"], "conversation_id")
        text = _text(arguments["text"], "text")
        delivery_id = _text(arguments["delivery_id"], "delivery_id")
        raw_reply = arguments.get("reply_to_message_id")
        reply_to = (
            None if raw_reply is None else _text(raw_reply, "reply_to_message_id")
        )
        fingerprint = (conversation_id, text, reply_to)
        cached = self._deliveries.get(delivery_id)
        if cached is not None:
            if cached[0] != fingerprint:
                raise ValueError("delivery_id was reused for different content")
            self._deliveries.move_to_end(delivery_id)
            return dict(cached[1])

        native = await self._client.send_message(conversation_id, text, reply_to)
        message_id = _text(native.message_id, "QQ message ID")
        result: dict[str, JSONValue] = {
            "message_id": message_id,
            "accepted": True,
        }
        self._deliveries[delivery_id] = (fingerprint, result)
        while len(self._deliveries) > self._delivery_cache_size:
            self._deliveries.popitem(last=False)
        return dict(result)

    def device_snapshot(self) -> dict[str, object]:
        return {
            "revision": 1,
            "devices": [
                {
                    "id": self._device_id,
                    "name": "QQ personal assistant",
                    "description": "Connected QQ assistant account.",
                    "kind": "im",
                    "availability": "available",
                    "typing": False,
                }
            ],
        }

    async def call_device_tool(
        self,
        device_id: str,
        tool_name: str,
        arguments: Mapping[str, JSONValue],
    ) -> Mapping[str, JSONValue]:
        if device_id != self._device_id or tool_name != "send_message":
            raise LookupError("unknown QQ device tool")
        return await self.send_message(arguments)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError(f"{label} must be a non-empty string")
    return value


__all__ = ("QQInboundMessage", "QQProvider")
