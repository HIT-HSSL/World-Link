"""Aggregate platform connectors behind one IM device catalog."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from world_link.im.events import DeviceEvent, DeviceEventReceipt, JSONValue

PublishEvent = Callable[[DeviceEvent], Awaitable[DeviceEventReceipt]]


class IMCredentialExpired(RuntimeError):
    """An account requires foreground authentication before it can reconnect."""


class IMConnector(Protocol):
    async def start(self, publish: PublishEvent) -> None: ...

    async def close(self) -> None: ...

    def device_snapshot(self) -> Mapping[str, object]: ...

    async def call_device_tool(
        self,
        device_id: str,
        name: str,
        arguments: Mapping[str, JSONValue],
    ) -> Mapping[str, JSONValue]: ...


class IMConnectorOperationError(RuntimeError):
    def __init__(self, connector: IMConnector, error: BaseException) -> None:
        super().__init__(str(error))
        self.connector = connector
        self.error = error


@dataclass(frozen=True, slots=True)
class IMConnectorHealth:
    available: bool
    error: str | None = None


class IMConnectorManager:
    def __init__(self, connectors: Sequence[IMConnector]) -> None:
        self._connectors = list(connectors)
        self._health: dict[int, IMConnectorHealth] = {
            id(connector): IMConnectorHealth(False, "not started")
            for connector in self._connectors
        }
        self._started = False
        self._publish: PublishEvent | None = None
        self._revision = 1
        self._lifecycle_lock = asyncio.Lock()

    async def start(self, publish: PublishEvent) -> None:
        async with self._lifecycle_lock:
            if self._started:
                raise RuntimeError("IM connector manager is already started")
            self._started = True
            self._publish = publish
            for connector in self._connectors:
                try:
                    await connector.start(publish)
                except Exception as error:  # noqa: BLE001 - isolates platform failures
                    self._health[id(connector)] = IMConnectorHealth(
                        False, type(error).__name__
                    )
                else:
                    self._health[id(connector)] = IMConnectorHealth(True)

    async def close(self) -> None:
        async with self._lifecycle_lock:
            if not self._started:
                return
            self._started = False
            self._publish = None
            await asyncio.gather(
                *(connector.close() for connector in self._connectors),
                return_exceptions=True,
            )
            for connector in self._connectors:
                self._health[id(connector)] = IMConnectorHealth(False, "closed")

    @property
    def revision(self) -> int:
        return self._revision

    def has_device(self, device_id: str) -> bool:
        try:
            self._connector_for(device_id, require_available=False)
        except LookupError:
            return False
        return True

    async def add_connector(self, connector: IMConnector) -> None:
        async with self._lifecycle_lock:
            offered = _device_ids(connector)
            if not offered:
                raise ValueError("IM connector must publish at least one device")
            if any(self.has_device(device_id) for device_id in offered):
                return
            self._connectors.append(connector)
            self._health[id(connector)] = IMConnectorHealth(False, "not started")
            if self._started:
                assert self._publish is not None
                try:
                    await connector.start(self._publish)
                except Exception:
                    self._connectors.remove(connector)
                    self._health.pop(id(connector), None)
                    await asyncio.gather(connector.close(), return_exceptions=True)
                    raise
                self._health[id(connector)] = IMConnectorHealth(True)
            self._revision += 1

    def health(self, device_id: str) -> IMConnectorHealth:
        connector = self._connector_for(device_id, require_available=False)
        return self._health[id(connector)]

    def connector(self, device_id: str) -> IMConnector:
        return self._connector_for(device_id, require_available=False)

    async def remove_device(self, device_id: str) -> None:
        async with self._lifecycle_lock:
            connector = self._connector_for(device_id, require_available=False)
            self._connectors.remove(connector)
            self._health.pop(id(connector), None)
            await asyncio.gather(connector.close(), return_exceptions=True)
            self._revision += 1

    async def reconnect_device(
        self,
        device_id: str,
        replacement: IMConnector,
        *,
        expected: IMConnector,
    ) -> None:
        async with self._lifecycle_lock:
            connector = self._connector_for(device_id, require_available=False)
            if connector is not expected:
                raise ConnectionError("IM connector changed before reconnect")
            if replacement is connector:
                raise ValueError("replacement connector must be a new instance")
            if _device_ids(replacement) != (device_id,):
                raise ValueError("replacement connector must expose the same device")
            if not self._started or self._publish is None:
                raise RuntimeError("IM connector manager is not started")
            try:
                await replacement.start(self._publish)
            except BaseException:
                await asyncio.gather(replacement.close(), return_exceptions=True)
                raise
            index = self._connectors.index(connector)
            self._connectors[index] = replacement
            self._health.pop(id(connector), None)
            self._health[id(replacement)] = IMConnectorHealth(True)
            await asyncio.gather(connector.close(), return_exceptions=True)
            self._revision += 1

    async def mark_unavailable(
        self,
        device_id: str,
        error: BaseException,
        *,
        expected: IMConnector,
    ) -> bool:
        async with self._lifecycle_lock:
            connector = self._connector_for(device_id, require_available=False)
            if connector is not expected:
                return False
            self._health[id(connector)] = IMConnectorHealth(False, type(error).__name__)
            self._revision += 1
            return True

    def device_snapshot(self) -> dict[str, object]:
        devices: list[object] = []
        for connector in self._connectors:
            health = self._health[id(connector)]
            snapshot = connector.device_snapshot()
            raw_devices = snapshot.get("devices", ())
            if not isinstance(raw_devices, list | tuple):
                raise TypeError("connector devices must be a sequence")
            for device in raw_devices:
                if not isinstance(device, Mapping):
                    raise TypeError("connector device must be an object")
                projected = dict(device)
                projected["availability"] = (
                    "available" if health.available else "unavailable"
                )
                devices.append(projected)
        return {"revision": self._revision, "devices": devices}

    async def call_device_tool(
        self,
        device_id: str,
        name: str,
        arguments: Mapping[str, JSONValue],
    ) -> Mapping[str, JSONValue]:
        connector = self._connector_for(device_id, require_available=True)
        try:
            return await connector.call_device_tool(device_id, name, arguments)
        except (ConnectionError, RuntimeError) as error:
            raise IMConnectorOperationError(connector, error) from error

    async def call_device_control(
        self,
        device_id: str,
        name: str,
        arguments: Mapping[str, JSONValue],
    ) -> Mapping[str, JSONValue]:
        connector = self._connector_for(device_id, require_available=True)
        operation = getattr(connector, "call_device_control", None)
        if operation is None:
            raise LookupError("unknown IM device control")
        try:
            return await operation(device_id, name, arguments)
        except (ConnectionError, RuntimeError) as error:
            raise IMConnectorOperationError(connector, error) from error

    def _connector_for(self, device_id: str, *, require_available: bool) -> IMConnector:
        for connector in self._connectors:
            snapshot = connector.device_snapshot()
            devices = snapshot.get("devices", ())
            if any(
                isinstance(device, Mapping) and device.get("id") == device_id
                for device in devices
            ):
                if require_available and not self._health[id(connector)].available:
                    raise RuntimeError("IM account is unavailable")
                return connector
        raise LookupError("unknown IM device")


def _device_ids(connector: IMConnector) -> tuple[str, ...]:
    devices = connector.device_snapshot().get("devices", ())
    if not isinstance(devices, list | tuple):
        raise TypeError("connector devices must be a sequence")
    result = []
    for device in devices:
        if not isinstance(device, Mapping) or not isinstance(device.get("id"), str):
            raise TypeError("connector device must have a string ID")
        result.append(device["id"])
    return tuple(result)


__all__ = (
    "IMConnectorHealth",
    "IMConnectorManager",
    "IMConnectorOperationError",
    "IMCredentialExpired",
)
