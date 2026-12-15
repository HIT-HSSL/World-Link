from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import world_link.im.qq.client as qq_client_module
from world_link.im.qq.client import QQBotClient
from world_link.im.qq.config import QQProviderConfig


def test_direct_event_normalization_uses_opaque_qq_identity() -> None:
    event = SimpleNamespace(
        chat_scope="c2c",
        chat_id="u1",
        user_id="u1",
        message_id="m1",
        content="hello",
        timestamp="2026-12-02T01:02:03+00:00",
        user_name="Alice",
    )

    result = QQBotClient.normalize_event(event)

    assert result is not None
    assert result.conversation_id == "c2c:u1"
    assert result.sender_id == "u1"
    assert result.sender_name == "Alice"
    assert result.addressed_to_assistant is True


def test_group_event_is_normalized_as_an_explicit_mention() -> None:
    event = SimpleNamespace(
        chat_scope="group",
        chat_id="g1",
        user_id="u2",
        message_id="m2",
        content="help",
        timestamp=10,
    )

    result = QQBotClient.normalize_event(event)

    assert result is not None
    assert result.conversation_id == "group:g1"
    assert result.conversation_type == "group"
    assert result.addressed_to_assistant is True


def test_invalid_native_message_is_dropped() -> None:
    assert QQBotClient.normalize_event(SimpleNamespace()) is None


class FakeAPI:
    def __init__(self, result):
        self.result = result
        self.sent = []

    async def post_c2c_message(self, target, message):
        self.sent.append((target, message))
        return self.result


class FakeMessageToCreate:
    def __init__(self, **values):
        self.__dict__.update(values)


@pytest.mark.asyncio
async def test_send_message_uses_qq_api_response_id(monkeypatch) -> None:
    client = QQBotClient(QQProviderConfig("bot", "app", "secret"))
    api = FakeAPI({"id": "qq-message-1"})
    client._api = api
    monkeypatch.setattr(
        qq_client_module,
        "_load_qq_sdk",
        lambda: SimpleNamespace(MessageToCreate=FakeMessageToCreate),
    )

    result = await client.send_message("c2c:user-1", "hello", "incoming-1")

    assert result.message_id == "qq-message-1"
    target, message = api.sent[0]
    assert target == "user-1"
    assert (message.content, message.msg_type, message.msg_id) == (
        "hello",
        0,
        "incoming-1",
    )


@pytest.mark.asyncio
async def test_send_message_rejects_success_response_without_message_id(
    monkeypatch,
) -> None:
    client = QQBotClient(QQProviderConfig("bot", "app", "secret"))
    client._api = FakeAPI({})
    monkeypatch.setattr(
        qq_client_module,
        "_load_qq_sdk",
        lambda: SimpleNamespace(MessageToCreate=FakeMessageToCreate),
    )

    with pytest.raises(TypeError, match="message ID"):
        await client.send_message("c2c:user-1", "hello", "incoming-1")


async def test_background_connection_failure_is_reported(monkeypatch) -> None:
    created, sdk = _fake_sdk()
    monkeypatch.setattr(qq_client_module, "_load_qq_sdk", lambda: sdk)
    client = QQBotClient(QQProviderConfig("bot", "app", "secret"))
    failed = asyncio.Event()
    errors = []

    async def failure_handler(error):
        errors.append(error)
        failed.set()

    client.set_failure_handler(failure_handler)
    starting = asyncio.create_task(client.start(lambda _message: None))
    await asyncio.sleep(0)
    created.websocket.callbacks.on_connected()
    await asyncio.wait_for(starting, timeout=1)
    try:
        created.websocket.callbacks.on_fatal_error("4004", "QQ disconnected")
        await asyncio.wait_for(failed.wait(), timeout=1)
        assert isinstance(errors[0], ConnectionError)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_start_waits_for_agent_sdk_gateway_connection(monkeypatch) -> None:
    created, sdk = _fake_sdk()
    monkeypatch.setattr(qq_client_module, "_load_qq_sdk", lambda: sdk)

    client = QQBotClient(QQProviderConfig("bot", "app", "secret"))
    starting = asyncio.create_task(client.start(lambda _message: None))
    await asyncio.sleep(0)

    assert not starting.done()
    created.websocket.callbacks.on_connected()
    await asyncio.wait_for(starting, timeout=1)
    await client.close()


def _fake_sdk():
    created = SimpleNamespace(api=None, websocket=None)

    class API:
        def __init__(self, app_id, client_secret, *, log_tag):
            assert (app_id, client_secret, log_tag) == ("app", "secret", "WorldAgent")
            created.api = self

        def setup(self, _http_client):
            return None

        def get_gateway_url_sync(self):
            return "wss://gateway.example"

        def ensure_token_sync(self):
            return "token"

        def clear_token(self):
            return None

    class WebSocket:
        def __init__(self, *, callbacks, log_tag):
            assert log_tag == "WorldAgent"
            self.callbacks = callbacks
            created.websocket = self

        def start(self, gateway_url, _loop):
            assert gateway_url == "wss://gateway.example"

        async def async_stop(self):
            return None

    sdk = SimpleNamespace(
        QQApiClient=API,
        QQWebSocket=WebSocket,
        WSCallbacks=lambda **values: SimpleNamespace(**values),
        EventParser=object,
        MessageToCreate=object,
    )
    return created, sdk
