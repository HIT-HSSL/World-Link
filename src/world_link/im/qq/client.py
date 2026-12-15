"""QQ Agent SDK client owned entirely by the QQ Provider."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from types import ModuleType
from typing import Any

import httpx

from .config import QQProviderConfig
from .provider import QQInboundMessage


@dataclass(frozen=True, slots=True)
class QQNativeSendResult:
    message_id: str


class QQBotClient:
    def __init__(self, config: QQProviderConfig) -> None:
        self._config = config
        self._api: Any | None = None
        self._websocket: Any | None = None
        self._http_client: httpx.AsyncClient | None = None
        self._failure_handler: Callable[[BaseException], Awaitable[None]] | None = None
        self._connected: asyncio.Future[None] | None = None
        self._session_id: str | None = None
        self._session_sequence: int | None = None
        self._closing = False

    def set_failure_handler(
        self, handler: Callable[[BaseException], Awaitable[None]]
    ) -> None:
        self._failure_handler = handler

    async def start(
        self, callback: Callable[[QQInboundMessage], Awaitable[None]]
    ) -> None:
        if self._websocket is not None:
            raise RuntimeError("QQ client is already started")
        sdk = _load_qq_sdk()
        loop = asyncio.get_running_loop()
        connected = loop.create_future()
        http_client = httpx.AsyncClient(timeout=60.0)
        api = sdk.QQApiClient(
            self._config.app_id,
            self._config.secret,
            log_tag="WorldAgent",
        )
        api.setup(http_client)
        parser = sdk.EventParser()

        async def receive(event_type: str, raw: dict[str, Any]) -> None:
            message = self.normalize_event(parser.parse(event_type, raw))
            if message is not None:
                await callback(message)

        def did_connect() -> None:
            loop.call_soon_threadsafe(self._mark_connected)

        def fatal_error(code: str, message: str) -> None:
            error = ConnectionError(
                f"QQ gateway rejected the connection ({code}): {message}"
            )
            loop.call_soon_threadsafe(self._report_failure, error)

        callbacks = sdk.WSCallbacks(
            on_message_event=receive,
            on_connected=did_connect,
            on_disconnected=lambda: None,
            on_fatal_error=fatal_error,
            get_token=api.ensure_token_sync,
            get_gateway_url=api.get_gateway_url_sync,
            get_session=lambda: (self._session_id, self._session_sequence),
            set_session=self._set_session,
            set_heartbeat_interval=lambda _interval: None,
            clear_token=api.clear_token,
            fail_pending=lambda _reason: None,
        )
        websocket = sdk.QQWebSocket(callbacks=callbacks, log_tag="WorldAgent")
        self._api = api
        self._websocket = websocket
        self._http_client = http_client
        self._connected = connected
        self._closing = False
        try:
            gateway_url = await asyncio.to_thread(api.get_gateway_url_sync)
            websocket.start(gateway_url, loop)
            await connected
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        self._closing = True
        websocket, self._websocket = self._websocket, None
        http_client, self._http_client = self._http_client, None
        self._api = None
        connected, self._connected = self._connected, None
        if connected is not None and not connected.done():
            connected.cancel()
        if websocket is not None:
            await websocket.async_stop()
        if http_client is not None:
            await http_client.aclose()

    async def send_message(
        self,
        conversation_id: str,
        text: str,
        reply_to_message_id: str | None,
    ) -> QQNativeSendResult:
        api = self._api
        if api is None:
            raise RuntimeError("QQ client is not connected")
        kind, separator, target = conversation_id.partition(":")
        if separator != ":" or not target or kind not in {"c2c", "group"}:
            raise ValueError("unknown QQ conversation")
        message = _load_qq_sdk().MessageToCreate(
            content=text,
            msg_type=0,
            msg_id=reply_to_message_id or "",
        )
        if kind == "c2c":
            result = await api.post_c2c_message(target, message)
        else:
            result = await api.post_group_message(target, message)
        native_id = result.get("id") or result.get("message_id")
        if not isinstance(native_id, str) or not native_id:
            raise TypeError("QQ send response requires a message ID")
        return QQNativeSendResult(native_id)

    def _mark_connected(self) -> None:
        connected = self._connected
        if connected is not None and not connected.done():
            connected.set_result(None)

    def _report_failure(self, error: BaseException) -> None:
        connected = self._connected
        if connected is not None and not connected.done():
            connected.set_exception(error)
            return
        if self._closing or self._failure_handler is None:
            return
        asyncio.create_task(self._failure_handler(error), name="qq-provider-failure")

    def _set_session(self, session_id: str | None, sequence: int | None) -> None:
        self._session_id = session_id
        self._session_sequence = sequence

    @staticmethod
    def normalize_event(event: object) -> QQInboundMessage | None:
        if event is None:
            return None
        scope = getattr(event, "chat_scope", None)
        target = (
            getattr(event, "user_id", None)
            if scope == "c2c"
            else getattr(event, "chat_id", None)
            if scope == "group"
            else None
        )
        message_id = getattr(event, "message_id", None)
        sender_id = getattr(event, "user_id", None)
        text = getattr(event, "content", None)
        if not all(
            isinstance(value, str) and value
            for value in (target, message_id, sender_id, text)
        ):
            return None
        sender_name = getattr(event, "user_name", None)
        return QQInboundMessage(
            message_id=message_id,
            conversation_id=f"{scope}:{target}",
            conversation_type="direct" if scope == "c2c" else "group",
            sender_id=sender_id,
            sender_name=(
                sender_name if isinstance(sender_name, str) and sender_name else None
            ),
            text=text,
            addressed_to_assistant=True,
            timestamp=_timestamp(getattr(event, "timestamp", None)),
        )


def _timestamp(value: object) -> float:
    if isinstance(value, int | float) and value >= 0:
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).timestamp()
        except ValueError:
            pass
    return 0.0


def _load_qq_sdk() -> ModuleType:
    try:
        return importlib.import_module("qqbot_agent_sdk")
    except ModuleNotFoundError:
        raise RuntimeError("qqbot-agent-sdk is required") from None


__all__ = ("QQBotClient", "QQNativeSendResult")
