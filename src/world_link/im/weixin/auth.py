"""QR login values for the Weixin iLink client."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client import WeixinSession


@dataclass(frozen=True, slots=True)
class QRLogin:
    qrcode: str
    image_url: str
    _poll: Callable[[str], Awaitable[WeixinSession | None]]

    def __post_init__(self) -> None:
        if not self.qrcode or not self.image_url:
            raise ValueError("Weixin QR response is incomplete")

    async def wait_confirmed(self) -> WeixinSession:
        while True:
            session = await self._poll(self.qrcode)
            if session is not None:
                return session


__all__ = ("QRLogin",)
