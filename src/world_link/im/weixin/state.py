"""Provider-local protected persistence for iLink credentials and cursors."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .client import WeixinSession


@dataclass(frozen=True, slots=True)
class WeixinProviderState:
    session: WeixinSession | None = None
    cursor: str = ""
    contexts: dict[str, str] = field(default_factory=dict)


class WeixinStateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def media_root(self) -> Path:
        return self._path.parent / "media"

    def load(self) -> WeixinProviderState:
        if not self._path.exists():
            return WeixinProviderState()
        try:
            value = json.loads(self._path.read_text(encoding="utf-8"))
            raw_session = value["session"]
            session = None if raw_session is None else WeixinSession(**raw_session)
            cursor = value["cursor"]
            contexts = value["contexts"]
            if (
                not isinstance(cursor, str)
                or not isinstance(contexts, dict)
                or not all(
                    isinstance(key, str) and isinstance(item, str)
                    for key, item in contexts.items()
                )
            ):
                raise ValueError
            return WeixinProviderState(session, cursor, dict(contexts))
        except OSError, KeyError, TypeError, ValueError, json.JSONDecodeError:
            raise ValueError("Weixin provider state is invalid") from None

    def save(self, state: WeixinProviderState) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        payload = {
            "session": None if state.session is None else asdict(state.session),
            "cursor": state.cursor,
            "contexts": state.contexts,
        }
        temporary.write_text(
            json.dumps(payload, ensure_ascii=True, separators=(",", ":")),
            encoding="utf-8",
        )
        if os.name != "nt":
            temporary.chmod(0o600)
        os.replace(temporary, self._path)


__all__ = ("WeixinProviderState", "WeixinStateStore")
