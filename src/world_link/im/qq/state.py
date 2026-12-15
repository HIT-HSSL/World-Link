"""Provider-local protected persistence for QQ Bot credentials."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from .config import QQProviderConfig


class QQStateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> QQProviderConfig | None:
        if not self._path.exists():
            return None
        return QQProviderConfig.load(self._path)

    def save(self, config: QQProviderConfig) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(
            json.dumps(asdict(config), ensure_ascii=True, separators=(",", ":")),
            encoding="utf-8",
        )
        if os.name != "nt":
            temporary.chmod(0o600)
        os.replace(temporary, self._path)


__all__ = ("QQStateStore",)
