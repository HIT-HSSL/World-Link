"""Normalized, secret-safe Home Assistant inventory."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

_ENTITY_ID = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_]+$")
_ON_OFF = frozenset({"on", "off"})
_KNOWN_STATES = {
    "cover": frozenset({"open", "opening", "closed", "closing"}),
    "lock": frozenset({"locked", "locking", "unlocked", "unlocking", "jammed"}),
    "media_player": frozenset({"off", "on", "idle", "playing", "paused", "standby"}),
    "vacuum": frozenset({"docked", "cleaning", "returning", "idle", "paused", "error"}),
}
_TEMPERATURE_UNITS = {"°C": "°C", "C": "°C", "°F": "°F", "F": "°F"}


class HomeAssistantInventoryClient(Protocol):
    async def get_states(self) -> Sequence[Mapping[str, Any]]: ...
    async def get_config(self) -> Mapping[str, Any]: ...
    async def get_entity_registry(self) -> Sequence[Mapping[str, Any]]: ...
    async def get_device_registry(self) -> Sequence[Mapping[str, Any]]: ...
    async def get_area_registry(self) -> Sequence[Mapping[str, Any]]: ...


@dataclass(frozen=True, slots=True)
class HAEntity:
    entity_id: str
    domain: str
    platform: str | None
    unique_id: str | None
    device_id: str | None
    area_id: str | None
    name: str | None
    friendly_name: str | None
    device_class: str | None
    unit: str | None
    state: str | None = field(repr=False)
    attributes: Mapping[str, object] = field(repr=False)
    disabled: bool
    available: bool
    registry_backed: bool
    entity_category: str | None = None
    original_name: str | None = None


@dataclass(frozen=True, slots=True)
class HADevice:
    device_id: str
    name: str
    area_id: str | None
    manufacturer: str | None
    model: str | None
    disabled: bool


@dataclass(frozen=True, slots=True)
class HAArea:
    area_id: str
    name: str


@dataclass(frozen=True, slots=True)
class InventoryIssue:
    category: str
    count: int


@dataclass(frozen=True, slots=True, repr=False)
class HAInventory:
    entities: tuple[HAEntity, ...]
    devices: tuple[HADevice, ...]
    areas: tuple[HAArea, ...]
    issues: tuple[InventoryIssue, ...]
    temperature_unit: str | None = None

    @property
    def counts(self) -> Mapping[str, int]:
        return MappingProxyType(
            {
                "entities": len(self.entities),
                "devices": len(self.devices),
                "areas": len(self.areas),
                "issues": sum(issue.count for issue in self.issues),
            }
        )

    def __repr__(self) -> str:
        return (
            "HAInventory(entities={entities}, devices={devices}, "
            "areas={areas}, issues={issues})"
        ).format(**self.counts)


async def import_inventory(client: HomeAssistantInventoryClient) -> HAInventory:
    issues: Counter[str] = Counter()
    try:
        ha_config = await client.get_config()
    except Exception:  # noqa: BLE001 - source exceptions can contain credentials
        ha_config = None
    unit_system = (
        ha_config.get("unit_system") if isinstance(ha_config, Mapping) else None
    )
    configured_unit = (
        unit_system.get("temperature") if isinstance(unit_system, Mapping) else None
    )
    temperature_unit = (
        _TEMPERATURE_UNITS.get(configured_unit)
        if isinstance(configured_unit, str)
        else None
    )
    if temperature_unit is None:
        issues["temperature_unit_unavailable"] += 1

    states = await _read(client.get_states, "states", issues)
    registry = await _read(client.get_entity_registry, "entity_registry", issues)
    device_rows = await _read(client.get_device_registry, "device_registry", issues)
    area_rows = await _read(client.get_area_registry, "area_registry", issues)

    areas = _areas(area_rows, issues)
    devices = _devices(device_rows, issues)
    state_by_id = _states(states, issues)
    registry_by_id = _registry(registry, issues)

    entities: list[HAEntity] = []
    for entity_id in sorted(registry_by_id.keys() | state_by_id.keys()):
        row = registry_by_id.get(entity_id)
        state_row = state_by_id.get(entity_id)
        if row is None and (
            state_row is None or not _typed_state(entity_id, state_row)
        ):
            issues["ambiguous_state"] += 1
            continue
        attributes = state_row["attributes"] if state_row is not None else {}
        device_id = _optional_text(row.get("device_id")) if row is not None else None
        area_id = _optional_text(row.get("area_id")) if row is not None else None
        if area_id is None and device_id in devices:
            area_id = devices[device_id].area_id
        disabled = bool(row.get("disabled_by")) if row is not None else False
        if device_id in devices and devices[device_id].disabled:
            disabled = True
        if disabled:
            issues["disabled_entity"] += 1
        state_value = state_row["state"] if state_row is not None else None
        entities.append(
            HAEntity(
                entity_id=entity_id,
                domain=entity_id.split(".", 1)[0],
                platform=row["platform"] if row is not None else None,
                unique_id=row["unique_id"] if row is not None else None,
                device_id=device_id,
                area_id=area_id,
                name=_optional_text(row.get("name")) if row is not None else None,
                friendly_name=_optional_text(attributes.get("friendly_name")),
                device_class=_optional_text(attributes.get("device_class")),
                unit=_optional_text(attributes.get("unit_of_measurement")),
                state=state_value,
                attributes=_freeze(attributes),
                disabled=disabled,
                available=state_value not in {None, "unknown", "unavailable"},
                registry_backed=row is not None,
                entity_category=(
                    _optional_text(row.get("entity_category"))
                    if row is not None
                    else None
                ),
                original_name=(
                    _optional_text(row.get("original_name"))
                    if row is not None
                    else None
                ),
            )
        )

    return HAInventory(
        entities=tuple(entities),
        devices=tuple(devices[key] for key in sorted(devices)),
        areas=tuple(areas[key] for key in sorted(areas)),
        issues=tuple(InventoryIssue(key, issues[key]) for key in sorted(issues)),
        temperature_unit=temperature_unit,
    )


def _areas(rows: Sequence[object], issues: Counter[str]) -> dict[str, HAArea]:
    result: dict[str, HAArea] = {}
    duplicates: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            issues["malformed_area"] += 1
            continue
        area_id, name = row.get("area_id"), row.get("name")
        if not _text(area_id) or not _text(name):
            issues["malformed_area"] += 1
            continue
        if area_id in result:
            duplicates.add(area_id)
            issues["duplicate_area"] += 1
            continue
        result[area_id] = HAArea(area_id, name)
    for area_id in duplicates:
        result.pop(area_id, None)
    return result


def _devices(rows: Sequence[object], issues: Counter[str]) -> dict[str, HADevice]:
    result: dict[str, HADevice] = {}
    duplicates: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping) or not _text(row.get("id")):
            issues["malformed_device"] += 1
            continue
        device_id = row["id"]
        if device_id in result:
            duplicates.add(device_id)
            issues["duplicate_device"] += 1
            continue
        result[device_id] = HADevice(
            device_id=device_id,
            name=(
                _optional_text(row.get("name_by_user"))
                or _optional_text(row.get("name"))
                or device_id
            ),
            area_id=_optional_text(row.get("area_id")),
            manufacturer=_optional_text(row.get("manufacturer")),
            model=_optional_text(row.get("model")),
            disabled=bool(row.get("disabled_by")),
        )
    for device_id in duplicates:
        result.pop(device_id, None)
    disabled = sum(device.disabled for device in result.values())
    if disabled:
        issues["disabled_device"] += disabled
    return result


def _states(
    rows: Sequence[object], issues: Counter[str]
) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    duplicates: set[str] = set()
    for row in rows:
        if (
            not isinstance(row, Mapping)
            or not _valid_entity_id(row.get("entity_id"))
            or not isinstance(row.get("attributes"), Mapping)
            or not isinstance(row.get("state"), str)
        ):
            issues["malformed_state"] += 1
            continue
        entity_id = row["entity_id"]
        if entity_id in result:
            duplicates.add(entity_id)
            issues["duplicate_state"] += 1
        else:
            result[entity_id] = row
    for entity_id in duplicates:
        result.pop(entity_id, None)
    return result


def _registry(
    rows: Sequence[object], issues: Counter[str]
) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    duplicates: set[str] = set()
    for row in rows:
        if (
            not isinstance(row, Mapping)
            or not _valid_entity_id(row.get("entity_id"))
            or not _text(row.get("platform"))
            or not _text(row.get("unique_id"))
            or (row.get("device_id") is not None and not _text(row.get("device_id")))
        ):
            issues["malformed_entity"] += 1
            continue
        entity_id = row["entity_id"]
        if entity_id in result:
            duplicates.add(entity_id)
            issues["duplicate_entity"] += 1
        else:
            result[entity_id] = row
    for entity_id in duplicates:
        result.pop(entity_id, None)
    return result


async def _read(method: Any, label: str, issues: Counter[str]) -> Sequence[object]:
    try:
        rows = await method()
    except Exception:  # noqa: BLE001 - source exceptions can contain credentials
        issues[label + "_error"] += 1
        return ()
    if not isinstance(rows, (list, tuple)):
        issues[label + "_error"] += 1
        return ()
    return rows


def _typed_state(entity_id: str, row: Mapping[str, Any]) -> bool:
    domain = entity_id.split(".", 1)[0]
    value = row["state"]
    if value in {"unknown", "unavailable"}:
        return False
    if domain == "sensor":
        return _finite_number(value)
    if domain in {"switch", "light", "fan"}:
        return value in _ON_OFF
    if domain == "climate":
        return any(
            key in row["attributes"] and _finite_number(row["attributes"][key])
            for key in ("current_temperature", "temperature")
        )
    return value in _KNOWN_STATES.get(domain, ())


def _finite_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except TypeError, ValueError, OverflowError:
        return False


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _optional_text(value: object) -> str | None:
    return value if _text(value) else None


def _valid_entity_id(value: object) -> bool:
    return isinstance(value, str) and _ENTITY_ID.fullmatch(value) is not None


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


__all__ = (
    "HAArea",
    "HADevice",
    "HAEntity",
    "HAInventory",
    "HomeAssistantInventoryClient",
    "InventoryIssue",
    "import_inventory",
)
