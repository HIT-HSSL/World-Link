"""Compile reviewed Home Assistant capabilities into physical-device tools."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from . import ha_defaults as defaults
from .capabilities import Capabilities
from .inventory import HADevice, HAEntity, HAInventory
from .models import MappedDevice, MappedEvent, MappedTool


@dataclass(frozen=True, slots=True)
class MappingIssue:
    code: str
    entity_id: str


@dataclass(frozen=True, slots=True)
class CompiledMapping:
    devices: Mapping[str, MappedDevice]
    issues: tuple[MappingIssue, ...]
    fingerprint: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "devices", MappingProxyType(dict(self.devices)))


def compile_mapping(
    inventory: HAInventory,
    capabilities: Mapping[tuple[str, str, str], Capabilities] | None = None,
) -> CompiledMapping:
    declared = {}

    issues: list[MappingIssue] = []
    groups: dict[str, list[HAEntity]] = {}
    stable_identities: set[tuple[str, str, str]] = set()
    registry_devices = {item.device_id: item for item in inventory.devices}

    for entity in sorted(inventory.entities, key=lambda item: item.entity_id):
        if entity.disabled:
            issues.append(MappingIssue("disabled_entity", entity.entity_id))
            continue
        if not entity.platform or not entity.unique_id:
            issues.append(MappingIssue("unstable_identity", entity.entity_id))
            continue
        identity = (entity.domain, entity.platform, entity.unique_id)
        if capabilities and identity in capabilities:
            declared[entity.entity_id] = capabilities[identity]
        elif issue := defaults.unsupported_reason(entity, inventory.temperature_unit):
            issues.append(MappingIssue(issue, entity.entity_id))
            continue
        if not entity.available:
            issues.append(MappingIssue("unavailable_entity", entity.entity_id))
        if identity in stable_identities:
            raise ValueError("Home Assistant generated ID collision")
        stable_identities.add(identity)
        groups.setdefault(_stable_device_id(entity), []).append(entity)

    devices: dict[str, MappedDevice] = {}
    for device_id in sorted(groups):
        entities = sorted(groups[device_id], key=defaults.entity_order)
        primary = next((e for e in entities if e.entity_id in declared), entities[0])
        registry_device = registry_devices.get(primary.device_id)
        tools: dict[str, MappedTool] = {}
        if spec := declared.get(primary.entity_id):
            state_tool = defaults.tool(
                primary,
                "get_state",
                "Get state",
                f"Read state of {defaults.entity_label(primary)}.",
                defaults.object_schema({}, []),
                defaults.object_schema(
                    {"state": {"type": "string"}, **spec.state_fields}, ["state"]
                ),
                "get_state",
                "device:read",
                generation=spec.generation,
            )
        else:
            state_tool = defaults.state_tool(primary, inventory.temperature_unit)
        tools[state_tool.name] = state_tool
        for entity in entities:
            if spec := declared.get(entity.entity_id):
                actions = [
                    defaults.tool(
                        entity,
                        name,
                        action.title,
                        action.description,
                        action.input_schema,
                        action.output_schema,
                        name,
                        "device:write",
                        generation=spec.generation,
                    )
                    for name, action in spec.actions.items()
                ]
            else:
                actions = defaults.action_tools(entity, inventory.temperature_unit)
            for tool in actions:
                name = _unique_tool_name(tool.name, entity, tools)
                if name != tool.name:
                    tool = replace(
                        tool,
                        name=name,
                        title=f"{tool.title} ({defaults.entity_label(entity)})",
                        description=f"{tool.description} Target: {defaults.entity_label(entity)}.",
                        fast_path=False,
                    )
                tools[name] = tool
        tools = defaults.distinguish_duplicate_actions(tools, entities)
        if not tools:
            continue
        devices[device_id] = MappedDevice(
            device_id=device_id,
            name=_device_name(primary, registry_device),
            description=_device_description(primary, registry_device),
            kind=primary.domain,
            availability=(
                "available"
                if any(entity.available for entity in entities)
                else "unavailable"
            ),
            tools={name: tools[name] for name in sorted(tools)},
            events={"state_changed": _state_changed_event(state_tool)},
            source=defaults.source(primary, device_only=True),
            integration=primary.platform,
        )

    sorted_issues = tuple(sorted(issues, key=lambda item: (item.entity_id, item.code)))
    return CompiledMapping(
        devices,
        sorted_issues,
        _mapping_fingerprint(devices, sorted_issues),
    )


def publish_tool_descriptions(
    mapping: CompiledMapping,
    descriptions: Mapping[tuple[str, str], str],
    disabled: Mapping[str, str] = MappingProxyType({}),
) -> CompiledMapping:
    devices: dict[str, MappedDevice] = {}
    for device_id, device in mapping.devices.items():
        if device_id in disabled:
            devices[device_id] = replace(
                device,
                description=f"{device.description} {disabled[device_id]}.",
                availability="unavailable",
                tools={},
                events={},
            )
            continue
        tools = {
            name: replace(
                tool,
                description=descriptions.get((device_id, name), tool.description),
            )
            for name, tool in device.tools.items()
        }
        devices[device_id] = replace(device, tools=tools)
    return CompiledMapping(
        devices,
        mapping.issues,
        _mapping_fingerprint(devices, mapping.issues),
    )


def _state_changed_event(state_tool: MappedTool) -> MappedEvent:
    properties = state_tool.output_schema.get("properties", {})
    if not isinstance(properties, Mapping):  # pragma: no cover - owned schema
        raise TypeError("state tool properties must be a mapping")
    fields = list(properties)
    return MappedEvent(
        name="state_changed",
        title="State changed",
        description="The complete physical-device state changed.",
        payload_schema={
            "type": "object",
            "properties": {
                "state": state_tool.output_schema,
                "changed": {
                    "type": "array",
                    "items": {"type": "string", "enum": fields},
                    "uniqueItems": True,
                    "description": "Public state fields whose values changed.",
                },
            },
            "required": ["state", "changed"],
            "additionalProperties": False,
        },
    )


def _stable_device_id(entity: HAEntity) -> str:
    identity = (
        f"device:{entity.device_id}"
        if entity.device_id is not None
        else f"entity:{entity.domain}:{entity.platform}:{entity.unique_id}"
    )
    return "ha-" + hashlib.sha256(identity.encode()).hexdigest()[:16]


def _unique_tool_name(
    preferred: str, entity: HAEntity, tools: Mapping[str, object]
) -> str:
    if preferred not in tools:
        return preferred
    suffix = hashlib.sha256(entity.entity_id.encode()).hexdigest()[:8]
    candidate = f"{preferred}_{suffix}"
    if candidate in tools:
        raise ValueError("Home Assistant generated tool collision")
    return candidate


def _device_name(entity: HAEntity, device: HADevice | None) -> str:
    return device.name if device is not None else defaults.entity_label(entity)


def _device_description(entity: HAEntity, device: HADevice | None) -> str:
    name = _device_name(entity, device)
    details = []
    if device is not None and device.manufacturer:
        details.append(f"manufacturer {device.manufacturer}")
    if device is not None and device.model:
        details.append(f"model {device.model}")
    suffix = f" ({', '.join(details)})" if details else ""
    return f"{entity.platform} {entity.domain} device {name}{suffix}."


def _mapping_fingerprint(
    devices: Mapping[str, MappedDevice], issues: tuple[MappingIssue, ...]
) -> str:
    payload = {
        "devices": {
            device_id: {
                "name": device.name,
                "description": device.description,
                "kind": device.kind,
                "integration": device.integration,
                "availability": device.availability,
                "tools": {
                    name: {
                        "title": tool.title,
                        "description": tool.description,
                        "input": _plain(tool.input_schema),
                        "output": _plain(tool.output_schema),
                        "grants": sorted(tool.required_grants),
                        "entity": tool.entity_id,
                        "operation": tool.operation,
                        "generation": tool.generation,
                        "fast_path": tool.fast_path,
                    }
                    for name, tool in sorted(device.tools.items())
                },
                "events": {
                    name: {
                        "title": event.title,
                        "description": event.description,
                        "payload": _plain(event.payload_schema),
                    }
                    for name, event in sorted(device.events.items())
                },
            }
            for device_id, device in sorted(devices.items())
        },
        "issues": [
            {"code": issue.code, "entity_id": issue.entity_id} for issue in issues
        ],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


__all__ = (
    "CompiledMapping",
    "MappingIssue",
    "compile_mapping",
    "publish_tool_descriptions",
)
