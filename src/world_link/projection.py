"""Atomic live projection of Home Assistant inventory into World-Link devices."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol
from uuid import uuid4

from .capabilities import CHANGED
from .inventory import HAInventory
from .mapping import CompiledMapping, compile_mapping
from .models import MappedDevice
from .services import read_device_state

ProviderPush = Callable[[str, dict[str, object]], object | Awaitable[object]]
EventHook = Callable[[Mapping[str, Any]], object | Awaitable[object]]
Unsubscribe = Callable[[], object | Awaitable[object]]
_REGISTRY_EVENTS = (
    "entity_registry_updated",
    "device_registry_updated",
    "area_registry_updated",
)


class ProjectionClient(Protocol):
    async def fetch_inventory(self) -> HAInventory: ...

    async def subscribe_event(
        self, event_type: str, callback: EventHook
    ) -> Unsubscribe: ...


class DescriptionRefiner(Protocol):
    async def refine(
        self, inventory: HAInventory, mapping: CompiledMapping
    ) -> CompiledMapping: ...


@dataclass(frozen=True, slots=True)
class DeviceSnapshot:
    revision: int
    devices: Mapping[str, MappedDevice]
    fingerprint: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "devices", MappingProxyType(dict(self.devices)))


class LiveProjection:
    def __init__(
        self,
        client: ProjectionClient,
        *,
        debounce_seconds: float = 0.2,
        capabilities=None,
        description_refiner: DescriptionRefiner | None = None,
    ):
        if debounce_seconds < 0:
            raise ValueError("debounce seconds must be non-negative")
        self._client = client
        self._capabilities = capabilities
        self._description_refiner = description_refiner
        self._debounce_seconds = debounce_seconds
        self._lock = asyncio.Lock()
        self._pending = False
        self._refresh_task: asyncio.Task[None] | None = None
        self._unsubscribers: list[Unsubscribe] = []
        self._push: ProviderPush | None = None
        self._mapping: CompiledMapping | None = None
        self._snapshot = DeviceSnapshot(0, {}, "")

    async def start(self, push: ProviderPush) -> None:
        if self._push is not None:
            raise RuntimeError("live projection is already started")
        if not callable(push):
            raise TypeError("provider push must be callable")
        mapping = await self._compile()
        async with self._lock:
            self._mapping = mapping
            self._snapshot = DeviceSnapshot(1, mapping.devices, mapping.fingerprint)
            self._push = push
        try:
            events = (*_REGISTRY_EVENTS, "state_changed")
            if self._capabilities is not None:
                events += (CHANGED,)
            for event_type in events:
                callback = (
                    self._on_state_changed
                    if event_type == "state_changed"
                    else self._on_registry_changed
                )
                unsubscribe = await self._client.subscribe_event(event_type, callback)
                self._unsubscribers.append(unsubscribe)
        except BaseException:
            await self.stop()
            raise

    def snapshot(self) -> DeviceSnapshot:
        return self._snapshot

    def mapping(self) -> CompiledMapping:
        if self._mapping is None:
            raise RuntimeError("live projection is not started")
        return self._mapping

    async def refresh(self) -> None:
        await self._refresh()

    async def wait_idle(self) -> None:
        while self._refresh_task is not None:
            task = self._refresh_task
            await asyncio.shield(task)
            if self._refresh_task is task:
                break

    async def stop(self) -> None:
        unsubscribers, self._unsubscribers = self._unsubscribers, []

        async def drain(unsubscribe: Unsubscribe) -> None:
            result = unsubscribe()
            if inspect.isawaitable(result):
                await result

        results = await asyncio.gather(
            *(drain(unsubscribe) for unsubscribe in reversed(unsubscribers)),
            return_exceptions=True,
        )
        task, self._refresh_task = self._refresh_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._push = None
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            raise BaseExceptionGroup("HA subscription cleanup failed", failures)

    async def _on_registry_changed(self, _event: Mapping[str, Any]) -> None:
        self._schedule_refresh()

    async def _on_state_changed(self, event: Mapping[str, Any]) -> None:
        data = event.get("data")
        if not isinstance(data, Mapping):
            return
        old_state, new_state = data.get("old_state"), data.get("new_state")
        entity_id = data.get("entity_id")
        if not isinstance(entity_id, str):
            return
        if not isinstance(new_state, Mapping):
            if isinstance(old_state, Mapping):
                self._schedule_refresh()
            return
        old_available = isinstance(old_state, Mapping) and _available(old_state)
        if old_available != _available(new_state):
            self._schedule_refresh()
            return
        if not _available(new_state):
            return
        await self._push_state(entity_id, event, old_state, new_state)

    def _schedule_refresh(self) -> None:
        self._pending = True
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = asyncio.create_task(
                self._debounced_refresh(), name="home-assistant-projection-refresh"
            )

    async def _debounced_refresh(self) -> None:
        while self._pending:
            await asyncio.sleep(self._debounce_seconds)
            self._pending = False
            await self._refresh()

    async def _refresh(self) -> None:
        push: ProviderPush | None = None
        revision = 0
        async with self._lock:
            mapping = await self._compile()
            if mapping.fingerprint == self._snapshot.fingerprint:
                return
            revision = self._snapshot.revision + 1
            self._mapping = mapping
            self._snapshot = DeviceSnapshot(
                revision, mapping.devices, mapping.fingerprint
            )
            push = self._push
        if push is not None:
            await _invoke(push, "devices/changed", {"revision": revision})

    async def _compile(self) -> CompiledMapping:
        inventory = await self._client.fetch_inventory()
        mapping = compile_mapping(inventory, self._capabilities)
        if self._description_refiner is not None:
            mapping = await self._description_refiner.refine(inventory, mapping)
        return mapping

    async def _push_state(
        self,
        entity_id: str,
        event: Mapping[str, Any],
        old_state: object,
        state: Mapping[str, Any],
    ) -> None:
        mapping, push = self._mapping, self._push
        if mapping is None or push is None:
            return
        context = event.get("context")
        context_id = context.get("id") if isinstance(context, Mapping) else None
        # An HA context groups events from one automation. Each state transition
        # needs its own ID even when several changes share that context.
        source = (
            context_id if isinstance(context_id, str) and context_id else "ha-state"
        )
        occurrence = f"{source}:{uuid4().hex}"
        for device_id, device in mapping.devices.items():
            if "state_changed" not in device.events:
                continue
            state_tool = device.tools.get("get_state")
            if state_tool is None or state_tool.entity_id != entity_id:
                continue
            try:
                value = read_device_state(state_tool, state)
            except TypeError, ValueError:
                continue
            previous: Mapping[str, object] | None = None
            if isinstance(old_state, Mapping) and _available(old_state):
                try:
                    previous = read_device_state(state_tool, old_state)
                except TypeError, ValueError:
                    previous = None
            changed = (
                list(value)
                if previous is None
                else [
                    name
                    for name in dict.fromkeys((*value, *previous))
                    if name not in previous
                    or name not in value
                    or previous[name] != value[name]
                ]
            )
            await _invoke(
                push,
                "devices/event",
                {
                    "device": device_id,
                    "event": "state_changed",
                    "eventId": f"{occurrence}:{device_id}",
                    "payload": {"state": value, "changed": changed},
                },
            )


def _available(state: Mapping[str, Any]) -> bool:
    return state.get("state") not in {None, "unknown", "unavailable"}


async def _invoke(push: ProviderPush, method: str, params: dict[str, object]) -> None:
    result = push(method, params)
    if inspect.isawaitable(result):
        await result


__all__ = ("DeviceSnapshot", "LiveProjection", "ProjectionClient", "ProviderPush")
