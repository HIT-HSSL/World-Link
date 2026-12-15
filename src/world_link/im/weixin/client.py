"""HTTP client for Tencent's maintained Weixin iLink protocol."""

from __future__ import annotations

import base64
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from .auth import QRLogin

DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "3.0.1/world-agent-0.1.0"


class WeixinAPIError(RuntimeError):
    pass


class WeixinSessionExpired(WeixinAPIError):
    pass


@dataclass(frozen=True, slots=True)
class WeixinSession:
    base_url: str
    bot_token: str
    bot_id: str
    user_id: str

    def __post_init__(self) -> None:
        for name in ("base_url", "bot_token", "bot_id", "user_id"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(f"Weixin {name} is required")


@dataclass(frozen=True, slots=True)
class UpdateBatch:
    next_cursor: str
    messages: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True)
class OutboundMessage:
    conversation_id: str
    text: str
    delivery_id: str
    context_token: str | None
    reply_to_message_id: str | None = None


@dataclass(frozen=True, slots=True)
class SendResult:
    message_id: str
    accepted: bool


class WeixinClient:
    def __init__(
        self,
        *,
        http: httpx.AsyncClient | None = None,
        session: WeixinSession | None = None,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self._http = http or httpx.AsyncClient(timeout=40)
        self._owns_http = http is None
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._qr_base_url = self._base_url

    @property
    def session(self) -> WeixinSession | None:
        return self._session

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def begin_qr_login(self) -> QRLogin:
        value = await self._post_public(
            "/ilink/bot/get_bot_qrcode",
            {"local_token_list": []},
            params={"bot_type": "3"},
        )
        return QRLogin(
            _required_text(value, "qrcode"),
            _required_text(value, "qrcode_img_content"),
            self._poll_qr,
        )

    async def _poll_qr(self, qrcode: str) -> WeixinSession | None:
        response = await self._http.get(
            self._qr_base_url + "/ilink/bot/get_qrcode_status",
            params={"qrcode": qrcode},
            headers=self._application_headers(),
            timeout=40,
        )
        response.raise_for_status()
        value = _object(response.json(), "QR status")
        status = value.get("status")
        if status == "scaned_but_redirect":
            host = _required_text(value, "redirect_host")
            self._qr_base_url = f"https://{host}" if "://" not in host else host
            return None
        if status in {"wait", "scaned"} or (
            isinstance(status, str) and "need_verifycode" in status
        ):
            return None
        if status != "confirmed":
            raise WeixinAPIError("Weixin QR login failed")
        session = WeixinSession(
            _required_text(value, "baseurl").rstrip("/"),
            _required_text(value, "bot_token"),
            _required_text(value, "ilink_bot_id"),
            _required_text(value, "ilink_user_id"),
        )
        self._session = session
        return session

    async def receive_media(self, item, root):
        from .media import receive

        return await receive(self._http, item, root)

    async def get_updates(self, cursor: str) -> UpdateBatch:
        value = await self._post_authenticated(
            "/ilink/bot/getupdates", {"get_updates_buf": cursor}
        )
        _check_business(value, "getUpdates", expired=True)
        raw_messages = value.get("msgs", [])
        if not isinstance(raw_messages, list) or not all(
            isinstance(item, Mapping) for item in raw_messages
        ):
            raise WeixinAPIError("Weixin getUpdates returned invalid messages")
        next_cursor = value.get("get_updates_buf", cursor)
        if not isinstance(next_cursor, str):
            raise WeixinAPIError("Weixin getUpdates returned an invalid cursor")
        return UpdateBatch(next_cursor, tuple(dict(item) for item in raw_messages))

    async def send_message(self, message: OutboundMessage) -> SendResult:
        body: dict[str, Any] = {
            "from_user_id": "",
            "to_user_id": message.conversation_id,
            "client_id": message.delivery_id,
            "message_type": 2,
            "message_state": 2,
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": message.text},
                    **(
                        {"ref_msg": {"msg_id": message.reply_to_message_id}}
                        if message.reply_to_message_id is not None
                        else {}
                    ),
                }
            ],
        }
        if message.context_token:
            body["context_token"] = message.context_token
        value = await self._post_authenticated("/ilink/bot/sendmessage", {"msg": body})
        _check_business(value, "sendMessage")
        return SendResult(message.delivery_id, True)

    async def set_typing(
        self, conversation_id: str, context_token: str | None, active: bool
    ) -> None:
        config = await self._post_authenticated(
            "/ilink/bot/getconfig",
            {
                "ilink_user_id": conversation_id,
                **(
                    {"context_token": context_token}
                    if context_token is not None
                    else {}
                ),
            },
        )
        _check_business(config, "getConfig")
        ticket = _required_text(config, "typing_ticket")
        await self._post_authenticated(
            "/ilink/bot/sendtyping",
            {
                "ilink_user_id": conversation_id,
                "typing_ticket": ticket,
                "status": 1 if active else 2,
            },
        )

    async def _post_public(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        params: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        response = await self._http.post(
            self._base_url + path,
            params=params,
            json=dict(body),
            headers=self._public_headers(),
        )
        response.raise_for_status()
        return _object(response.json(), "Weixin response")

    async def _post_authenticated(
        self, path: str, body: Mapping[str, object]
    ) -> Mapping[str, Any]:
        session = self._session
        if session is None:
            raise WeixinAPIError("Weixin account is not authenticated")
        response = await self._http.post(
            session.base_url + path,
            json={**body, "base_info": _base_info()},
            headers={
                **self._public_headers(),
                "Authorization": f"Bearer {session.bot_token}",
            },
        )
        response.raise_for_status()
        return _object(response.json(), "Weixin response")

    def _application_headers(self) -> dict[str, str]:
        return {
            "iLink-App-Id": "bot",
            "iLink-App-ClientVersion": str(0x00030001),
        }

    def _public_headers(self) -> dict[str, str]:
        uin = str(secrets.randbits(32)).encode("ascii")
        return {
            **self._application_headers(),
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "X-WECHAT-UIN": base64.b64encode(uin).decode("ascii"),
        }


def _base_info() -> dict[str, str]:
    return {"channel_version": CHANNEL_VERSION, "bot_agent": "WorldAgent"}


def _object(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise WeixinAPIError(f"{label} is invalid")
    return value


def _required_text(value: Mapping[str, Any], field: str) -> str:
    result = value.get(field)
    if not isinstance(result, str) or not result:
        raise WeixinAPIError(f"Weixin response is missing {field}")
    return result


def _check_business(
    value: Mapping[str, Any], operation: str, *, expired: bool = False
) -> None:
    code = value.get("ret", value.get("errcode", 0))
    if type(code) is not int:
        raise WeixinAPIError(f"Weixin {operation} returned an invalid status")
    if expired and code == -14:
        raise WeixinSessionExpired("Weixin account session expired")
    if code != 0:
        raise WeixinAPIError(f"Weixin {operation} failed ({code})")


__all__ = (
    "OutboundMessage",
    "SendResult",
    "UpdateBatch",
    "WeixinAPIError",
    "WeixinClient",
    "WeixinSession",
    "WeixinSessionExpired",
)
