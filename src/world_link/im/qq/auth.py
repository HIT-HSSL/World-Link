"""QQ Bot QR authentication owned by the Provider."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Protocol

from .config import QQProviderConfig
from .state import QQStateStore


class _OnboardResult(Protocol):
    app_id: str
    client_secret: str
    user_openid: str


Onboard = Callable[..., Awaitable[_OnboardResult]]
Emit = Callable[[Mapping[str, object]], None]


async def _start_onboard(**kwargs: object) -> _OnboardResult:
    from qqbot_agent_sdk import start_onboard

    return await start_onboard(**kwargs)


async def authenticate(
    store: QQStateStore,
    *,
    emit: Emit,
    onboard: Onboard = _start_onboard,
) -> None:
    existing = await asyncio.to_thread(store.load)
    if existing is not None:
        emit({"type": "complete", "account_id": existing.account_id})
        return

    def challenge(payload: str) -> None:
        emit({"type": "challenge", "kind": "qr", "payload": payload})

    result = await onboard(on_qr_ready=challenge, source="worldlink")
    config = QQProviderConfig(
        account_id=result.app_id,
        app_id=result.app_id,
        secret=result.client_secret,
    )
    await asyncio.to_thread(store.save, config)
    emit({"type": "complete", "account_id": config.account_id})


__all__ = ("authenticate",)
