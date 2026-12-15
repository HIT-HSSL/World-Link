"""Platform ownership adapters for the unified IM control center."""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

from .qq.auth import authenticate as qq_authenticate
from .qq.client import QQBotClient
from .qq.config import QQProviderConfig
from .qq.provider import QQProvider
from .qq.state import QQStateStore
from .weixin.client import WeixinClient
from .weixin.config import WeixinProviderConfig
from .weixin.provider import WeixinProvider
from .weixin.state import WeixinProviderState, WeixinStateStore


class _Accounts:
    platform: str

    def __init__(self, root: Path | None = None, required=None):
        self.root = root
        self.required = required

    def directory(self):
        root = (self.root or _state_root()) / self.platform
        root.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            root.chmod(0o700)
        return root

    def paths(self):
        return sorted(
            path
            for path in self.directory().glob("*.json")
            if not path.name.startswith(".")
        )

    def required_accounts(self):
        if self.required is None:
            return None
        prefix = self.platform + "/"
        return {
            item[len(prefix) :] for item in self.required if item.startswith(prefix)
        }


class QQPlatformAdapter(_Accounts):
    platform = "qq"

    async def list_accounts(self) -> tuple[QQProvider, ...]:
        return tuple(
            QQProvider(QQBotClient(config), account_id=config.account_id)
            for config in await asyncio.to_thread(self._configs, required_only=True)
        )

    async def ensure_account(self, account_id: str | None = None) -> QQProvider | None:
        configs = await asyncio.to_thread(self._configs)
        matches = (
            configs
            if account_id is None
            else tuple(item for item in configs if item.account_id == account_id)
        )
        if len(matches) != 1:
            return None
        config = matches[0]
        return QQProvider(QQBotClient(config), account_id=config.account_id)

    async def authenticate(
        self,
        emit: Callable[[Mapping[str, object]], None],
        *,
        force_new: bool = False,
    ) -> str:
        existing = await asyncio.to_thread(self._configs)
        if existing and not force_new:
            return existing[0].account_id
        root = await asyncio.to_thread(self.directory)
        pending_path = root / f".pending-{uuid.uuid4().hex}.json"
        store = QQStateStore(pending_path)

        def forward(event: Mapping[str, object]) -> None:
            if event.get("type") == "challenge":
                emit(event)

        try:
            await qq_authenticate(store, emit=forward)
            config = await asyncio.to_thread(store.load)
            if config is None:
                raise RuntimeError("QQ authentication did not persist an account")
            destination = _account_path(root, config.account_id)
            await asyncio.to_thread(QQStateStore(destination).save, config)
            return config.account_id
        finally:
            await asyncio.to_thread(pending_path.unlink, missing_ok=True)

    def _configs(self, *, required_only: bool = False) -> tuple[QQProviderConfig, ...]:
        values = []
        required = self.required_accounts() if required_only else None
        for path in self.paths():
            config = QQStateStore(path).load()
            if config is not None and (
                required is None or config.account_id in required
            ):
                values.append(config)
        return tuple(sorted(values, key=lambda item: item.account_id))


class WeixinPlatformAdapter(_Accounts):
    platform = "weixin"

    async def list_accounts(self) -> tuple[WeixinProvider, ...]:
        return await asyncio.to_thread(self._restore)

    def _restore(self):
        required = self.required_accounts()
        return (
            tuple(
                self._provider(path)
                for path in self.paths()
                if _weixin_account_id(path) in required
            )
            if required is not None
            else tuple(self._provider(path) for path in self.paths())
        )

    async def ensure_account(
        self, account_id: str | None = None
    ) -> WeixinProvider | None:
        return await asyncio.to_thread(self._find, account_id)

    def _find(self, account_id):
        matches = []
        for path in self.paths():
            state = WeixinStateStore(path).load()
            if state.session is not None and (
                account_id is None or state.session.bot_id == account_id
            ):
                matches.append(path)
        if len(matches) != 1:
            return None
        return self._provider(matches[0])

    async def authenticate(
        self,
        emit: Callable[[Mapping[str, object]], None],
        *,
        force_new: bool = False,
    ) -> str:
        existing = await asyncio.to_thread(self.paths)
        if existing and not force_new:
            session = (
                await asyncio.to_thread(WeixinStateStore(existing[0]).load)
            ).session
            if session is not None:
                return session.bot_id

        config = WeixinProviderConfig.from_environment()
        client = WeixinClient(base_url=config.base_url)
        try:
            pending = await client.begin_qr_login()
            emit(
                {
                    "type": "challenge",
                    "kind": "qr",
                    "payload": pending.image_url,
                }
            )
            session = await pending.wait_confirmed()
            root = await asyncio.to_thread(self.directory)
            await asyncio.to_thread(
                WeixinStateStore(_account_path(root, session.bot_id)).save,
                WeixinProviderState(session),
            )
            return session.bot_id
        finally:
            await client.close()

    def _provider(self, path: Path) -> WeixinProvider:
        store = WeixinStateStore(path)
        state = store.load()
        if state.session is None:
            raise ValueError("Weixin account state has no session")
        config = WeixinProviderConfig.from_environment()
        return WeixinProvider(
            WeixinClient(session=state.session, base_url=config.base_url), store
        )


def _state_root() -> Path:
    return Path(
        os.environ.get(
            "WORLD_LINK_IM_STATE_DIR",
            str(Path.home() / ".world-link" / "providers" / "im"),
        )
    )


def _account_path(root: Path, account_id: str) -> Path:
    digest = hashlib.sha256(account_id.encode("utf-8")).hexdigest()
    return root / f"{digest}.json"


def _weixin_account_id(path: Path) -> str | None:
    state = WeixinStateStore(path).load()
    return None if state.session is None else state.session.bot_id


__all__ = ("QQPlatformAdapter", "WeixinPlatformAdapter")
