"""Inbound messages and durable delivery acknowledgements."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

type JSONValue = (
    str
    | int
    | float
    | bool
    | None
    | Mapping[str, JSONValue]
    | list[JSONValue]
    | tuple[JSONValue, ...]
)


@dataclass(frozen=True, slots=True)
class DeviceEvent:
    device_id: str
    name: str
    event_id: str
    payload: Mapping[str, JSONValue] = field(default_factory=dict, repr=False)


class DeviceEventStatus(StrEnum):
    ACCEPTED = "accepted"
    MERGED = "merged"
    BUSY = "busy"
    UNROUTABLE = "unroutable"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class DeviceEventReceipt:
    status: DeviceEventStatus
    event_id: str
    detail: str = ""
