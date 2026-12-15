"""Typed management controls for the built-in IM service."""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from world_link.im.events import JSONValue

from .manager import (
    IMConnector,
    IMConnectorManager,
    IMConnectorOperationError,
    IMCredentialExpired,
    PublishEvent,
)

logger = logging.getLogger(__name__)
_RECONNECT_DELAYS_SECONDS = (0.0, 0.25, 1.0)


class IMPlatformAdapter(Protocol):
    platform: str

    async def list_accounts(self) -> Sequence[IMConnector]: ...

    async def ensure_account(
        self, account_id: str | None = None
    ) -> IMConnector | None: ...

    async def authenticate(
        self,
        emit: Callable[[Mapping[str, object]], None],
        *,
        force_new: bool = False,
    ) -> str: ...


@dataclass(slots=True)
class _Authentication:
    challenge_id: str
    platform: str
    status: dict[str, JSONValue]
    force_new: bool = False
    task: asyncio.Task[None] | None = None


class IMControlCenter:
    def __init__(
        self,
        manager: IMConnectorManager,
        adapters: Sequence[IMPlatformAdapter],
        *,
        devices_changed: Callable[[int], object] | None = None,
    ) -> None:
        self._manager = manager
        self._adapters = {adapter.platform: adapter for adapter in adapters}
        if len(self._adapters) != len(tuple(adapters)):
            raise ValueError("duplicate IM platform adapter")
        self._devices_changed = devices_changed
        self._authentications: dict[str, _Authentication] = {}
        self._active_auth: dict[str, str] = {}
        self._reconnect_tasks: dict[str, asyncio.Task[None]] = {}
        self._restore_tasks: set[asyncio.Task[None]] = set()
        self._started = False

    async def start(self, publish: PublishEvent) -> None:
        if self._started:
            raise RuntimeError("IM control center is already started")
        self._started = True
        await self._manager.start(publish)
        for adapter in self._adapters.values():
            try:
                connectors = await adapter.list_accounts()
            except Exception as error:  # noqa: BLE001 - isolate each platform
                logger.warning(
                    "Unable to restore IM platform accounts platform=%s error=%s",
                    adapter.platform,
                    type(error).__name__,
                )
                continue
            for connector in connectors:
                task = asyncio.create_task(
                    self._restore_account(adapter.platform, connector),
                    name=f"im-restore:{adapter.platform}",
                )
                self._restore_tasks.add(task)
                task.add_done_callback(self._restore_tasks.discard)
        # Let connectors that do not perform I/O become visible immediately,
        # without making startup wait for remote gateways.
        await asyncio.sleep(0)

    async def close(self) -> None:
        tasks = [
            auth.task
            for auth in self._authentications.values()
            if auth.task is not None and not auth.task.done()
        ]
        for task in tasks:
            task.cancel()
        reconnects = tuple(self._reconnect_tasks.values())
        restores = tuple(self._restore_tasks)
        for task in reconnects:
            task.cancel()
        for task in restores:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(*reconnects, return_exceptions=True)
        await asyncio.gather(*restores, return_exceptions=True)
        self._reconnect_tasks.clear()
        self._restore_tasks.clear()
        self._active_auth.clear()
        await self._manager.close()
        self._started = False

    async def _restore_account(self, platform: str, connector: IMConnector) -> None:
        self._attach_failure_handler(connector)
        try:
            await self._manager.add_connector(connector)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - isolate each account
            logger.warning(
                "Unable to restore one IM account platform=%s error=%s",
                platform,
                type(error).__name__,
            )
            return
        await self._notify_devices_changed()

    async def begin_auth(
        self, arguments: Mapping[str, JSONValue]
    ) -> dict[str, JSONValue]:
        platform = _platform(arguments, fields={"platform", "new_account"})
        force_new = arguments.get("new_account", False)
        if type(force_new) is not bool:
            raise TypeError("new_account must be boolean")
        active = self._active_auth.get(platform)
        if active is not None:
            return {"challenge_id": active}
        challenge_id = f"auth-{uuid.uuid4().hex}"
        auth = _Authentication(
            challenge_id,
            platform,
            {"status": "pending"},
            force_new,
        )
        self._authentications[challenge_id] = auth
        self._active_auth[platform] = challenge_id
        auth.task = asyncio.create_task(
            self._run_authentication(auth), name=f"im-auth:{platform}"
        )
        return {"challenge_id": challenge_id}

    async def auth_status(
        self, arguments: Mapping[str, JSONValue]
    ) -> dict[str, JSONValue]:
        if set(arguments) != {"challenge_id"}:
            raise ValueError("invalid auth_status fields")
        challenge_id = _text(arguments.get("challenge_id"), "challenge_id")
        try:
            return dict(self._authentications[challenge_id].status)
        except KeyError as error:
            raise LookupError("unknown authentication challenge") from error

    async def pending_auth(
        self, arguments: Mapping[str, JSONValue]
    ) -> dict[str, JSONValue]:
        if arguments:
            raise ValueError("pending_auth does not accept fields")
        authentications: list[JSONValue] = []
        for platform, challenge_id in sorted(self._active_auth.items()):
            auth = self._authentications[challenge_id]
            authentications.append(
                {
                    "challenge_id": challenge_id,
                    "platform": platform,
                    **auth.status,
                }
            )
        return {"authentications": authentications}

    async def ensure_account(
        self, arguments: Mapping[str, JSONValue]
    ) -> dict[str, JSONValue]:
        platform = _platform(arguments, fields={"platform", "account_id"})
        raw_account = arguments.get("account_id")
        account_id = None if raw_account is None else _text(raw_account, "account_id")
        connector = await self._adapters[platform].ensure_account(account_id)
        if connector is None:
            return {"status": "authentication_required"}
        device_id = _single_device_id(connector)
        self._attach_failure_handler(connector)
        if self._manager.has_device(device_id):
            if self._manager.health(device_id).available:
                return {"status": "available", "device_id": device_id}
            current = self._manager.connector(device_id)
            try:
                await self._manager.reconnect_device(
                    device_id, connector, expected=current
                )
            except Exception as error:  # noqa: BLE001 - account must reauthenticate
                logger.warning(
                    "Unable to reconnect IM account platform=%s error=%s",
                    platform,
                    type(error).__name__,
                )
                return {"status": "authentication_required"}
            await self._notify_devices_changed()
            return {"status": "available", "device_id": device_id}
        try:
            await self._manager.add_connector(connector)
        except Exception as error:  # noqa: BLE001 - account must reauthenticate
            logger.warning(
                "Unable to reconnect IM account platform=%s error=%s",
                platform,
                type(error).__name__,
            )
            return {"status": "authentication_required"}
        else:
            await self._notify_devices_changed()
        return {"status": "available", "device_id": device_id}

    def device_snapshot(self) -> dict[str, object]:
        snapshot = self._manager.device_snapshot()
        return {
            "revision": snapshot["revision"],
            "devices": [_management_device(), *snapshot["devices"]],
        }

    async def call_device_tool(
        self,
        device_id: str,
        name: str,
        arguments: Mapping[str, JSONValue],
    ) -> Mapping[str, JSONValue]:
        try:
            return await self._manager.call_device_tool(device_id, name, arguments)
        except IMConnectorOperationError as failure:
            await self._handle_connector_failure(
                device_id, failure.connector, failure.error
            )
            raise failure.error

    async def call_device_control(
        self,
        device_id: str,
        name: str,
        arguments: Mapping[str, JSONValue],
    ) -> Mapping[str, JSONValue]:
        if device_id != "im/control-center":
            try:
                return await self._manager.call_device_control(
                    device_id, name, arguments
                )
            except IMConnectorOperationError as failure:
                await self._handle_connector_failure(
                    device_id, failure.connector, failure.error
                )
                raise failure.error
        controls = {
            "begin_auth": self.begin_auth,
            "auth_status": self.auth_status,
            "pending_auth": self.pending_auth,
            "ensure_account": self.ensure_account,
        }
        try:
            operation = controls[name]
        except KeyError as error:
            raise LookupError("unknown IM management control") from error
        return await operation(arguments)

    async def _run_authentication(self, auth: _Authentication) -> None:
        def emit(event: Mapping[str, object]) -> None:
            kind = event.get("type")
            if kind == "challenge":
                auth.status = {
                    "status": "challenge",
                    "kind": _text(event.get("kind"), "challenge kind"),
                    "payload": _text(event.get("payload"), "challenge payload"),
                }

        try:
            account_id = await self._adapters[auth.platform].authenticate(
                emit, force_new=auth.force_new
            )
            available = await self.ensure_account(
                {"platform": auth.platform, "account_id": account_id}
            )
            auth.status = {
                "status": "complete",
                "account_id": account_id,
                "device_id": available["device_id"],
            }
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - sanitized provider boundary
            auth.status = {"status": "error", "error": type(error).__name__}
        finally:
            self._active_auth.pop(auth.platform, None)

    async def _notify_devices_changed(self) -> None:
        if self._devices_changed is None:
            return
        result = self._devices_changed(self._manager.revision)
        if inspect.isawaitable(result):
            await result

    def _attach_failure_handler(self, connector: IMConnector) -> None:
        setter = getattr(connector, "set_failure_handler", None)
        if setter is None:
            return
        device_id = _single_device_id(connector)

        async def failed(error: BaseException) -> None:
            await self._handle_connector_failure(device_id, connector, error)

        setter(failed)

    async def _handle_connector_failure(
        self,
        device_id: str,
        connector: IMConnector,
        error: BaseException,
    ) -> None:
        if not self._manager.has_device(device_id):
            return
        changed = await self._manager.mark_unavailable(
            device_id, error, expected=connector
        )
        if not changed:
            return
        if isinstance(error, IMCredentialExpired):
            platform, separator, _ = device_id.partition("/")
            if separator and platform in self._adapters:
                await self.begin_auth({"platform": platform, "new_account": True})
            await self._notify_devices_changed()
            return
        await self._notify_devices_changed()
        current = self._reconnect_tasks.get(device_id)
        if current is not None and not current.done():
            return
        task = asyncio.create_task(
            self._retry_connector(device_id, connector),
            name=f"im-reconnect:{device_id}",
        )
        self._reconnect_tasks[device_id] = task
        task.add_done_callback(
            lambda completed: (
                self._reconnect_tasks.pop(device_id, None)
                if self._reconnect_tasks.get(device_id) is completed
                else None
            )
        )

    async def _retry_connector(self, device_id: str, connector: IMConnector) -> None:
        platform, separator, account_id = device_id.partition("/")
        if separator != "/" or not account_id:
            return
        adapter = self._adapters.get(platform)
        if adapter is None:
            return
        for delay in _RECONNECT_DELAYS_SECONDS:
            if delay:
                await asyncio.sleep(delay)
            replacement = await adapter.ensure_account(account_id)
            if replacement is None:
                return
            self._attach_failure_handler(replacement)
            try:
                await self._manager.reconnect_device(
                    device_id, replacement, expected=connector
                )
            except ConnectionError:
                return
            except Exception as reconnect_error:  # noqa: BLE001
                logger.warning(
                    "Unable to reconnect IM account platform=%s error=%s",
                    platform,
                    type(reconnect_error).__name__,
                )
                continue
            await self._notify_devices_changed()
            return


def _management_device() -> dict[str, object]:
    return {
        "id": "im/control-center",
        "kind": "management",
        "availability": "available",
    }


def _platform(arguments: Mapping[str, JSONValue], *, fields: set[str]) -> str:
    if set(arguments) - fields or "platform" not in arguments:
        raise ValueError("invalid platform control fields")
    platform = _text(arguments.get("platform"), "platform")
    if platform not in {"qq", "weixin"}:
        raise ValueError("unsupported IM platform")
    return platform


def _single_device_id(connector: IMConnector) -> str:
    devices = connector.device_snapshot().get("devices", ())
    if not isinstance(devices, list | tuple) or len(devices) != 1:
        raise ValueError("account connector must expose exactly one device")
    device = devices[0]
    if not isinstance(device, Mapping):
        raise TypeError("account connector device is invalid")
    return _text(device.get("id"), "device ID")


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError(f"{label} must be a non-empty string")
    return value


__all__ = ("IMControlCenter", "IMPlatformAdapter")
