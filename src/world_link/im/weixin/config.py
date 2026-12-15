"""Weixin API configuration for the unified IM control center."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .client import DEFAULT_BASE_URL


@dataclass(frozen=True, slots=True)
class WeixinProviderConfig:
    base_url: str = DEFAULT_BASE_URL

    def __post_init__(self) -> None:
        if not self.base_url.startswith("https://"):
            raise ValueError("Weixin API base URL must use HTTPS")

    @classmethod
    def from_environment(
        cls, environ: dict[str, str] | None = None
    ) -> WeixinProviderConfig:
        values = os.environ if environ is None else environ
        return cls(values.get("WORLD_LINK_WEIXIN_BASE_URL", DEFAULT_BASE_URL))


__all__ = ("WeixinProviderConfig",)
