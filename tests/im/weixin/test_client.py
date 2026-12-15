from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from world_link.im.weixin.client import (
    OutboundMessage,
    WeixinAPIError,
    WeixinClient,
    WeixinSession,
    WeixinSessionExpired,
)


def transport(responses):
    requests = []
    queue = list(responses)

    async def handler(request):
        requests.append(request)
        response = queue.pop(0)
        if isinstance(response, Exception):
            raise response
        return httpx.Response(200, json=response, request=request)

    return httpx.MockTransport(handler), requests


async def test_qr_login_follows_confirmed_base_url() -> None:
    backend, requests = transport(
        [
            {"qrcode": "qr-1", "qrcode_img_content": "https://example/qr"},
            {
                "status": "confirmed",
                "bot_token": "secret-token",
                "ilink_bot_id": "bot-1",
                "baseurl": "https://lane.weixin.qq.com",
                "ilink_user_id": "owner-1",
            },
        ]
    )
    async with httpx.AsyncClient(transport=backend) as http:
        client = WeixinClient(http=http)
        login = await client.begin_qr_login()
        session = await login.wait_confirmed()

    assert login.image_url == "https://example/qr"
    assert session == WeixinSession(
        "https://lane.weixin.qq.com", "secret-token", "bot-1", "owner-1"
    )
    assert requests[0].url.path == "/ilink/bot/get_bot_qrcode"
    assert requests[1].url.path == "/ilink/bot/get_qrcode_status"


async def test_qr_login_follows_redirect_host_before_confirmation() -> None:
    backend, requests = transport(
        [
            {"qrcode": "qr-1", "qrcode_img_content": "qr-image"},
            {"status": "scaned_but_redirect", "redirect_host": "redirect.example"},
            {
                "status": "confirmed",
                "bot_token": "token",
                "ilink_bot_id": "bot",
                "baseurl": "https://lane.example",
                "ilink_user_id": "owner",
            },
        ]
    )
    async with httpx.AsyncClient(transport=backend) as http:
        session = await (
            await WeixinClient(http=http).begin_qr_login()
        ).wait_confirmed()

    assert session.base_url == "https://lane.example"
    assert requests[2].url.host == "redirect.example"


async def test_updates_send_and_typing_follow_current_protocol() -> None:
    backend, requests = transport(
        [
            {
                "ret": 0,
                "get_updates_buf": "cursor-2",
                "msgs": [
                    {
                        "message_id": 7,
                        "from_user_id": "u1",
                        "context_token": "ctx-1",
                        "item_list": [{"type": 1, "text_item": {"text": "hi"}}],
                    }
                ],
            },
            {"ret": 0},
            {"ret": 0, "typing_ticket": "ticket"},
            {"ret": 0},
        ]
    )
    session = WeixinSession("https://lane.weixin.qq.com", "token", "bot", "owner")
    async with httpx.AsyncClient(transport=backend) as http:
        client = WeixinClient(http=http, session=session)
        updates = await client.get_updates("cursor-1")
        sent = await client.send_message(OutboundMessage("u1", "hello", "d1", "ctx-1"))
        await client.set_typing("u1", "ctx-1", True)

    assert updates.next_cursor == "cursor-2"
    assert updates.messages[0]["context_token"] == "ctx-1"
    assert sent.message_id == "d1"
    update_body = json.loads(requests[0].content)
    send_body = json.loads(requests[1].content)
    assert update_body["get_updates_buf"] == "cursor-1"
    assert send_body["msg"]["context_token"] == "ctx-1"
    assert send_body["msg"]["item_list"][0]["text_item"]["text"] == "hello"
    assert json.loads(requests[3].content)["status"] == 1


@pytest.mark.parametrize("field", ["ret", "errcode"])
async def test_expired_update_session_has_a_typed_error(field) -> None:
    backend, _ = transport([{field: -14, "errmsg": "token secret-token expired"}])
    session = WeixinSession("https://lane", "secret-token", "bot", "owner")
    async with httpx.AsyncClient(transport=backend) as http:
        client = WeixinClient(http=http, session=session)
        with pytest.raises(WeixinSessionExpired) as caught:
            await client.get_updates("")
    assert "secret-token" not in str(caught.value)


async def test_nonzero_business_error_is_sanitized() -> None:
    backend, _ = transport([{"ret": 9, "errmsg": "bad secret-token"}])
    session = WeixinSession("https://lane", "secret-token", "bot", "owner")
    async with httpx.AsyncClient(transport=backend) as http:
        client = WeixinClient(http=http, session=session)
        with pytest.raises(WeixinAPIError) as caught:
            await client.get_updates("")
    assert str(caught.value) == "Weixin getUpdates failed (9)"


async def test_http_failure_does_not_reflect_credentials() -> None:
    async def handler(request):
        return httpx.Response(503, text="secret-token", request=request)

    session = WeixinSession("https://lane", "secret-token", "bot", "owner")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await WeixinClient(http=http, session=session).get_updates("")
    assert "secret-token" not in str(caught.value)


async def test_long_poll_cancellation_is_not_swallowed() -> None:
    entered = asyncio.Event()

    async def handler(_request):
        entered.set()
        await asyncio.Future()

    session = WeixinSession("https://lane", "token", "bot", "owner")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        task = asyncio.create_task(
            WeixinClient(http=http, session=session).get_updates("")
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
