"""Immutable provider-owned physical-device tool mappings."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

type ToolEffect = Literal["read_only", "effectful"]


def validate_effect(effect: ToolEffect) -> None:
    if effect not in ("read_only", "effectful"):
        raise ValueError("tool effect must be read_only or effectful")


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    device_id: str | None
    domain: str | None = None
    platform: str | None = None
    unique_id: str | None = None


@dataclass(frozen=True, slots=True)
class MappedTool:
    name: str
    title: str
    description: str
    input_schema: Mapping[str, object]
    output_schema: Mapping[str, object]
    effect: ToolEffect
    entity_id: str
    domain: str
    operation: str
    source: SourceIdentity
    fast_path: bool = False
    generation: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_schema", _freeze_mapping(self.input_schema))
        object.__setattr__(self, "output_schema", _freeze_mapping(self.output_schema))
        validate_effect(self.effect)


@dataclass(frozen=True, slots=True)
class MappedEvent:
    name: str
    title: str
    description: str
    payload_schema: Mapping[str, object]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload_schema", _freeze_mapping(self.payload_schema))


@dataclass(frozen=True, slots=True)
class MappedDevice:
    device_id: str
    name: str
    description: str
    kind: str
    availability: str
    tools: Mapping[str, MappedTool]
    events: Mapping[str, MappedEvent]
    source: SourceIdentity
    integration: str | None = None

    def __post_init__(self) -> None:
        if self.availability not in {"available", "unavailable"}:
            raise ValueError("mapped device availability is invalid")
        object.__setattr__(self, "tools", MappingProxyType(dict(self.tools)))
        object.__setattr__(self, "events", MappingProxyType(dict(self.events)))


def _freeze_mapping(value: Mapping[str, object]) -> Mapping[str, object]:
    return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return _freeze_mapping(value)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


__all__ = ("MappedDevice", "MappedEvent", "MappedTool", "SourceIdentity", "ToolEffect")
