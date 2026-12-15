"""Publish one personal Weixin account as a messaging device."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from world_link.im.events import (
    DeviceEvent,
    DeviceEventReceipt,
    DeviceEventStatus,
    JSONValue,
)

from ..manager import IMCredentialExpired
from .client import OutboundMessage, WeixinClient, WeixinSessionExpired
from .state import WeixinProviderState, WeixinStateStore

PublishEvent = Callable[[DeviceEvent], Awaitable[DeviceEventReceipt]]


class UnsupportedWeixinMessage(ValueError):
    pass


class WeixinProvider:
    def __init__(self, client: WeixinClient, store: WeixinStateStore) -> None:
        self._client = client
        self._store = store
        state = store.load()
        if state.session is None:
            raise ValueError("Weixin account login is required")
        self._state = state
        self._device_id = f"weixin/{state.session.bot_id}"
        self._task: asyncio.Task[None] | None = None
        self._failure_handler: Callable[[BaseException], Awaitable[None]] | None = None

    def set_failure_handler(
        self, handler: Callable[[BaseException], Awaitable[None]]
    ) -> None:
        self._failure_handler = handler

    async def start(self, publish: PublishEvent) -> None:
        if self._task is not None:
            raise RuntimeError("Weixin Provider is already started")
        self._task = asyncio.create_task(
            self._poll_loop(publish), name="weixin-mhs-updates"
        )

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._client.close()

    async def _poll_loop(self, publish: PublishEvent) -> None:
        delay = 0.1
        while True:
            committed = False
            try:
                committed = await self.poll_once(publish)
                delay = 0.1 if committed else min(delay * 2, 5.0)
            except asyncio.CancelledError:
                raise
            except WeixinSessionExpired as error:
                if self._failure_handler is not None:
                    await self._failure_handler(IMCredentialExpired(str(error)))
                return
            except Exception:  # noqa: BLE001 - provider retries sanitized failures
                delay = min(delay * 2, 5.0)
            await asyncio.sleep(delay)

    async def poll_once(self, publish: PublishEvent) -> bool:
        batch = await self._client.get_updates(self._state.cursor)
        contexts = dict(self._state.contexts)
        for raw in batch.messages:
            try:
                event, conversation_id, context = await self._event(raw)
            except UnsupportedWeixinMessage:
                continue
            receipt = await publish(event)
            if receipt.status not in {
                DeviceEventStatus.ACCEPTED,
                DeviceEventStatus.MERGED,
            }:
                return False
            if context is not None:
                contexts[conversation_id] = context
        self._state = WeixinProviderState(
            self._state.session, batch.next_cursor, contexts
        )
        await asyncio.to_thread(self._store.save, self._state)
        return True

    async def _event(
        self, raw: Mapping[str, Any]
    ) -> tuple[DeviceEvent, str, str | None]:
        message_id = str(raw.get("message_id", ""))
        sender_id = _text(raw.get("from_user_id"), "from_user_id")
        group = raw.get("group_id")
        is_group = isinstance(group, str) and bool(group)
        conversation_id = group if is_group else sender_id
        assert isinstance(conversation_id, str)
        items = raw.get("item_list")
        if not isinstance(items, list) or not items:
            raise UnsupportedWeixinMessage("Weixin message has no text")
        text_parts = []
        refs: list[JSONValue] = []
        reply_to: str | None = None
        for item in items:
            if not isinstance(item, Mapping):
                continue
            if item.get("type") != 1:
                spec = {
                    2: ("image", "image_item"),
                    3: ("audio", "voice_item"),
                    5: ("video", "video_item"),
                }.get(item.get("type"))
                if spec is None:
                    continue
                kind, field = spec
                attachment = item.get(field)
                if not isinstance(attachment, Mapping):
                    continue
                try:
                    ref = await self._client.receive_media(
                        attachment, self._store.media_root
                    )
                except ValueError:
                    text_parts.append(f"[{kind} unavailable]")
                    continue
                refs.append({"kind": kind, "ref": ref})
                text_parts.append(f"[{kind} attachment]")
                if kind == "audio" and isinstance(attachment.get("text"), str):
                    text_parts.append(attachment["text"])
                continue
            text_item = item.get("text_item")
            if not isinstance(text_item, Mapping):
                raise UnsupportedWeixinMessage("Weixin text item is invalid")
            text_parts.append(_text(text_item.get("text"), "text"))
            reference = item.get("ref_msg")
            if isinstance(reference, Mapping) and reference.get("msg_id") is not None:
                reply_to = str(reference["msg_id"])
        if not text_parts:
            raise UnsupportedWeixinMessage("no supported items")
        created = raw.get("create_time_ms", 0)
        if not isinstance(created, int | float) or created < 0:
            created = 0
        payload: dict[str, JSONValue] = {
            "message_id": _text(message_id, "message_id"),
            "conversation_id": conversation_id,
            "conversation_type": "group" if is_group else "direct",
            "sender_id": sender_id,
            "text": "".join(text_parts),
            "addressed_to_assistant": (
                True if not is_group else bool(raw.get("mentioned", False))
            ),
            "timestamp": float(created) / 1000,
        }
        if refs:
            payload["media_refs"] = refs
        sender_name = raw.get("sender_name")
        if isinstance(sender_name, str) and sender_name:
            payload["sender_name"] = sender_name
        if reply_to:
            payload["reply_to_message_id"] = reply_to
        context = raw.get("context_token")
        return (
            DeviceEvent(
                self._device_id,
                "message_received",
                message_id,
                payload,
            ),
            conversation_id,
            context if isinstance(context, str) and context else None,
        )

    async def send_message(
        self, arguments: Mapping[str, JSONValue]
    ) -> dict[str, JSONValue]:
        conversation_id = _text(arguments.get("conversation_id"), "conversation_id")
        text = _text(arguments.get("text"), "text")
        delivery_id = _text(arguments.get("delivery_id"), "delivery_id")
        raw_reply = arguments.get("reply_to_message_id")
        reply_to = (
            None if raw_reply is None else _text(raw_reply, "reply_to_message_id")
        )
        result = await self._client.send_message(
            OutboundMessage(
                conversation_id,
                text,
                delivery_id,
                self._state.contexts.get(conversation_id),
                reply_to,
            )
        )
        return {"message_id": result.message_id, "accepted": result.accepted}

    async def set_typing(
        self, arguments: Mapping[str, JSONValue]
    ) -> Mapping[str, JSONValue]:
        conversation_id = _text(arguments.get("conversation_id"), "conversation_id")
        active = arguments.get("active")
        if type(active) is not bool:
            raise TypeError("active must be boolean")
        await self._client.set_typing(
            conversation_id, self._state.contexts.get(conversation_id), active
        )
        return {"accepted": True}

    def device_snapshot(self) -> dict[str, object]:
        return {
            "revision": 1,
            "devices": [
                {
                    "id": self._device_id,
                    "name": "Weixin personal assistant",
                    "description": "Connected personal Weixin account.",
                    "kind": "im",
                    "availability": "available",
                    "typing": True,
                }
            ],
        }

    async def call_device_tool(
        self, device_id: str, name: str, arguments: Mapping[str, JSONValue]
    ) -> Mapping[str, JSONValue]:
        if device_id != self._device_id or name != "send_message":
            raise LookupError("unknown Weixin device tool")
        return await self.send_message(arguments)

    async def call_device_control(
        self, device_id: str, name: str, arguments: Mapping[str, JSONValue]
    ) -> Mapping[str, JSONValue]:
        if device_id != self._device_id or name != "set_typing":
            raise LookupError("unknown Weixin device control")
        return await self.set_typing(arguments)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError(f"{label} must be a non-empty string")
    return value


__all__ = ("UnsupportedWeixinMessage", "WeixinProvider")
