"""Provider-owned QQ credentials and runtime configuration."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class QQProviderConfig:
    account_id: str
    app_id: str
    secret: str

    def __post_init__(self) -> None:
        for name in ("account_id", "app_id", "secret"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(f"QQ {name} is required")

    @classmethod
    def load(cls, path: Path) -> QQProviderConfig:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            raise ValueError("QQ provider configuration is unavailable") from None
        if not isinstance(value, dict) or set(value) != {
            "account_id",
            "app_id",
            "secret",
        }:
            raise ValueError("QQ provider configuration is invalid")
        return cls(**value)


__all__ = ("QQProviderConfig",)
