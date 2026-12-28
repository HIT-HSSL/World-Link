"""Default adapters for standard HA entities without explicit capabilities."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from homeassistant.components.fan import FanEntityFeature

from .inventory import HAEntity
from .models import MappedTool, SourceIdentity

DOMAINS = frozenset(
    {
        "sensor",
        "switch",
        "light",
        "fan",
        "climate",
        "cover",
        "lock",
        "media_player",
        "vacuum",
    }
)
_UNAVAILABLE = frozenset({None, "unknown", "unavailable"})
_COLOR_MODES = frozenset({"rgb", "rgbw", "rgbww", "hs", "xy"})


def unsupported_reason(entity: HAEntity, configured_unit: str | None) -> str | None:
    if entity.domain not in DOMAINS:
        return "unsupported_domain"
    if entity.domain == "climate" and temperature_unit(entity, configured_unit) is None:
        return "ambiguous_unit"
    return None


def _fan_speed_supported(entity: HAEntity) -> bool:
    # FanEntityFeature.SET_SPEED in HA's supported_features wire format.
    features = entity.attributes.get("supported_features")
    return (
        entity.domain == "fan"
        and isinstance(features, int)
        and not isinstance(features, bool)
        and features > 0
        and bool(features & FanEntityFeature.SET_SPEED)
    )


def _fan_percentage(description: str) -> dict[str, object]:
    return {"type": "integer", "minimum": 0, "maximum": 100, "description": description}


def state_tool(entity: HAEntity, configured_unit: str | None) -> MappedTool:
    properties: dict[str, object]
    required: list[str]
    if entity.domain in {"light", "switch", "fan"}:
        properties = {
            "power": {
                "type": "string",
                "enum": ["on", "off"],
                "description": "Current power state.",
            }
        }
        required = ["power"]
        if _fan_speed_supported(entity) or (
            entity.domain == "fan" and "percentage" in entity.attributes
        ):
            properties["percentage"] = _fan_percentage("Current fan speed percentage.")
        if entity.domain == "light":
            attributes = entity.attributes
            if "brightness" in attributes:
                properties["brightness"] = {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "Current brightness percentage.",
                }
            if "color_temp_kelvin" in attributes:
                properties["color_temperature"] = {
                    "type": "integer",
                    "description": "Current color temperature in kelvin.",
                }
            if "rgb_color" in attributes:
                properties["color"] = _rgb_schema("Current RGB color.")
    elif entity.domain == "climate":
        unit = temperature_unit(entity, configured_unit) or "C"
        properties = {
            "power": {
                "type": "string",
                "enum": ["on", "off"],
                "description": "Current power state.",
            },
            "mode": {"type": "string", "description": "Current HVAC mode."},
        }
        required = ["power", "mode"]
        for name, description in (
            ("current_temperature", f"Current temperature in {unit}."),
            ("target_temperature", f"Target temperature in {unit}."),
        ):
            properties[name] = {"type": "number", "description": description}
        properties["temperature_unit"] = {
            "type": "string",
            "const": unit,
            "description": "Unit used by all temperature values in this result.",
        }
        required.append("temperature_unit")
        properties["fan_mode"] = {"type": "string", "description": "Current fan mode."}
        properties["swing_mode"] = {
            "type": "string",
            "description": "Current swing mode.",
        }
    elif entity.domain == "sensor":
        properties = {"value": {"type": "number", "description": "Current value."}}
        required = ["value"]
    else:
        properties = {"state": {"type": "string", "description": "Current state."}}
        required = ["state"]
    return tool(
        entity,
        "get_state",
        "Get state",
        f"Read the complete current state of {entity_label(entity)}.",
        object_schema({}, []),
        object_schema(properties, required),
        "get_state",
        "device:read",
    )


def action_tools(
    entity: HAEntity, configured_unit: str | None
) -> tuple[MappedTool, ...]:
    if entity.state in _UNAVAILABLE and not entity.registry_backed:
        return ()
    tools: list[MappedTool] = []
    if entity.domain in {"light", "switch", "fan", "climate"}:
        tools.append(
            tool(
                entity,
                "set_power",
                "Set power",
                f"Turn {entity_label(entity)} on or off.",
                object_schema(
                    {
                        "state": {
                            "type": "string",
                            **_finite_choice_schema(
                                entity,
                                "Set power",
                                "power",
                                ("on", "off"),
                                "Requested power state.",
                            ),
                        }
                    },
                    ["state"],
                ),
                _accepted_schema(),
                "set_power",
                "device:write",
            )
        )
    if _fan_speed_supported(entity):
        tools.append(
            tool(
                entity,
                "set_percentage",
                "Set fan speed",
                f"Set the speed of {entity_label(entity)} as a percentage.",
                object_schema(
                    {"percentage": _fan_percentage("Fan speed from 0 (off) to 100.")},
                    ["percentage"],
                ),
                _accepted_schema(),
                "set_percentage",
                "device:write",
            )
        )
    if entity.domain == "light":
        modes = set(_strings(entity.attributes.get("supported_color_modes")))
        if "brightness" in entity.attributes or modes - {"onoff"}:
            tools.append(
                tool(
                    entity,
                    "set_brightness",
                    "Set brightness",
                    f"Set the brightness of {entity_label(entity)}.",
                    object_schema(
                        {
                            "brightness": {
                                "type": "integer",
                                "minimum": 0,
                                "maximum": 100,
                                "description": "Brightness percentage from 0 to 100.",
                            }
                        },
                        ["brightness"],
                    ),
                    _accepted_schema(),
                    "set_brightness",
                    "device:write",
                )
            )
        minimum = _integer(entity.attributes.get("min_color_temp_kelvin"))
        maximum = _integer(entity.attributes.get("max_color_temp_kelvin"))
        if "color_temp" in modes or "color_temp_kelvin" in entity.attributes:
            schema: dict[str, object] = {
                "type": "integer",
                "description": "Color temperature in kelvin.",
            }
            if minimum is not None:
                schema["minimum"] = minimum
            if maximum is not None:
                schema["maximum"] = maximum
            tools.append(
                tool(
                    entity,
                    "set_color_temperature",
                    "Set color temperature",
                    f"Set the color temperature of {entity_label(entity)}.",
                    object_schema({"color_temperature": schema}, ["color_temperature"]),
                    _accepted_schema(),
                    "set_color_temperature",
                    "device:write",
                )
            )
        if modes & _COLOR_MODES:
            tools.append(
                tool(
                    entity,
                    "set_color",
                    "Set color",
                    f"Set the RGB color of {entity_label(entity)}.",
                    object_schema(
                        {
                            "red": _color_component("Red color component."),
                            "green": _color_component("Green color component."),
                            "blue": _color_component("Blue color component."),
                        },
                        ["red", "green", "blue"],
                    ),
                    _accepted_schema(),
                    "set_color",
                    "device:write",
                )
            )
    if entity.domain == "climate":
        unit = temperature_unit(entity, configured_unit)
        target = entity.attributes.get("temperature")
        minimum = _number(entity.attributes.get("min_temp"))
        maximum = _number(entity.attributes.get("max_temp"))
        if _finite_number(target) and _valid_bounds(minimum, maximum):
            schema: dict[str, object] = {
                "type": "number",
                "description": f"Target temperature in {unit}.",
            }
            if minimum is not None:
                schema["minimum"] = minimum
            if maximum is not None:
                schema["maximum"] = maximum
            tools.append(
                tool(
                    entity,
                    "set_temperature",
                    "Set temperature",
                    f"Set the target temperature of {entity_label(entity)}.",
                    object_schema({"temperature": schema}, ["temperature"]),
                    _accepted_schema(),
                    "set_temperature",
                    "device:write",
                )
            )
        for name, attribute, title, description in (
            ("set_mode", "hvac_modes", "Set mode", "Requested HVAC mode."),
            ("set_fan_mode", "fan_modes", "Set fan mode", "Requested fan mode."),
            (
                "set_swing_mode",
                "swing_modes",
                "Set swing mode",
                "Requested swing mode.",
            ),
        ):
            choices = list(_strings(entity.attributes.get(attribute)))
            if name == "set_mode":
                choices = [choice for choice in choices if choice != "off"]
            if choices:
                tools.append(
                    tool(
                        entity,
                        name,
                        title,
                        f"{title} for {entity_label(entity)}.",
                        object_schema(
                            {
                                "mode": _finite_choice_schema(
                                    entity, title, "mode", choices, description
                                )
                            },
                            ["mode"],
                        ),
                        _accepted_schema(),
                        name,
                        "device:write",
                    )
                )
    return tuple(tools)


def tool(
    entity: HAEntity,
    name: str,
    title: str,
    description: str,
    input_schema: Mapping[str, object],
    output_schema: Mapping[str, object],
    operation: str,
    grant: str,
    *,
    generation: str | None = None,
) -> MappedTool:
    return MappedTool(
        name,
        title,
        description,
        input_schema,
        output_schema,
        frozenset({grant}),
        entity.entity_id,
        entity.domain,
        operation,
        source(entity),
        generation is None
        and name
        in {
            "get_state",
            "set_power",
            "set_mode",
            "set_fan_mode",
            "set_swing_mode",
        },
        generation,
    )


def _finite_choice_schema(
    entity: HAEntity,
    title: str,
    field: str,
    choices: Sequence[str],
    description: str,
) -> dict[str, object]:
    label = entity_label(entity)
    return {
        "type": "string",
        "oneOf": [
            {
                "const": choice,
                "title": f"{title}: {choice.replace('_', ' ')}",
                "description": (f"Set {label} {field} to {choice.replace('_', ' ')}."),
            }
            for choice in choices
        ],
        "description": description,
    }


def object_schema(
    properties: Mapping[str, object], required: Sequence[str]
) -> dict[str, object]:
    schema: dict[str, object] = {
        "type": "object",
        "properties": dict(properties),
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return schema


def _accepted_schema() -> dict[str, object]:
    return object_schema({"accepted": {"const": True}}, ["accepted"])


def _rgb_schema(description: str) -> dict[str, object]:
    return {
        "type": "array",
        "items": {"type": "integer", "minimum": 0, "maximum": 255},
        "minItems": 3,
        "maxItems": 3,
        "description": description,
    }


def _color_component(description: str) -> dict[str, object]:
    return {"type": "integer", "minimum": 0, "maximum": 255, "description": description}


def entity_order(entity: HAEntity) -> tuple[int, str]:
    priority = {"climate": 0, "light": 1, "fan": 2, "switch": 3, "sensor": 4}
    return priority.get(entity.domain, 10), entity.entity_id


def entity_label(entity: HAEntity) -> str:
    return entity.friendly_name or entity.name or entity.entity_id


def source(entity: HAEntity, *, device_only: bool = False) -> SourceIdentity:
    if device_only and entity.device_id is not None:
        return SourceIdentity(entity.device_id)
    return SourceIdentity(
        entity.device_id, entity.domain, entity.platform, entity.unique_id
    )


def temperature_unit(entity: HAEntity, configured: str | None) -> str | None:
    raw = entity.attributes.get("temperature_unit") or entity.unit or configured
    if raw in {"C", "°C"}:
        return "C"
    if raw in {"F", "°F"}:
        return "F"
    return None


def _strings(value: object) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)) and all(
        isinstance(item, str) and item for item in value
    ):
        return tuple(value)
    return ()


def _integer(value: object) -> int | None:
    return value if type(value) is int else None


def _number(value: object) -> int | float | None:
    return value if type(value) in {int, float} and math.isfinite(value) else None


def _finite_number(value: object) -> bool:
    return _number(value) is not None


def _valid_bounds(minimum: float | None, maximum: float | None) -> bool:
    return minimum is None or maximum is None or minimum <= maximum


def read_state(tool: MappedTool, state: Mapping[str, Any]) -> dict[str, object]:
    raw_state = state.get("state")
    attributes = state.get("attributes")
    values = attributes if isinstance(attributes, Mapping) else {}
    if tool.domain in {"light", "switch", "fan"}:
        result: dict[str, object] = {"power": raw_state}
        if tool.domain == "fan":
            percentage = values.get("percentage")
            if type(percentage) is int and 0 <= percentage <= 100:
                result["percentage"] = percentage
        if tool.domain == "light":
            brightness = values.get("brightness")
            if type(brightness) is int and 0 <= brightness <= 255:
                result["brightness"] = round(brightness * 100 / 255)
            color_temperature = values.get("color_temp_kelvin")
            if type(color_temperature) is int:
                result["color_temperature"] = color_temperature
            color = values.get("rgb_color")
            if isinstance(color, (list, tuple)) and len(color) == 3:
                result["color"] = list(color)
        return result
    if tool.domain == "climate":
        result = {
            "power": "off" if raw_state == "off" else "on",
            "mode": str(raw_state),
            "temperature_unit": _reported_temperature_unit(tool),
        }
        for source, target in (
            ("current_temperature", "current_temperature"),
            ("temperature", "target_temperature"),
            ("fan_mode", "fan_mode"),
            ("swing_mode", "swing_mode"),
        ):
            if values.get(source) is not None:
                result[target] = values[source]
        return result
    if tool.domain == "sensor":
        try:
            return {"value": float(raw_state)}
        except TypeError, ValueError, OverflowError:
            raise ValueError("device state is not numeric") from None
    return {"state": str(raw_state)}


def _reported_temperature_unit(tool: MappedTool) -> str:
    properties = tool.output_schema.get("properties")
    if isinstance(properties, Mapping):
        schema = properties.get("temperature_unit")
        if isinstance(schema, Mapping) and schema.get("const") in {"C", "F"}:
            return str(schema["const"])
    raise ValueError("climate state tool has no authoritative temperature unit")


def service_call(
    tool: MappedTool, arguments: Mapping[str, object]
) -> tuple[str, dict[str, object]]:
    operation = tool.operation
    if operation == "set_power":
        return ("turn_on" if arguments["state"] == "on" else "turn_off"), {}
    if operation == "set_percentage":
        return "set_percentage", {"percentage": arguments["percentage"]}
    if operation == "set_brightness":
        return "turn_on", {"brightness_pct": arguments["brightness"]}
    if operation == "set_color_temperature":
        return "turn_on", {"color_temp_kelvin": arguments["color_temperature"]}
    if operation == "set_color":
        return "turn_on", {
            "rgb_color": [arguments["red"], arguments["green"], arguments["blue"]]
        }
    if operation == "set_temperature":
        return "set_temperature", {"temperature": arguments["temperature"]}
    if operation == "set_mode":
        return "set_hvac_mode", {"hvac_mode": arguments["mode"]}
    if operation == "set_fan_mode":
        return "set_fan_mode", {"fan_mode": arguments["mode"]}
    if operation == "set_swing_mode":
        return "set_swing_mode", {"swing_mode": arguments["mode"]}
    raise LookupError(f"unknown reviewed device operation: {operation}")


def distinguish_duplicate_actions(
    tools: Mapping[str, MappedTool], entities: Sequence[HAEntity]
) -> dict[str, MappedTool]:
    result = dict(tools)
    by_entity = {entity.entity_id: entity for entity in entities}
    by_operation: dict[str, list[tuple[str, MappedTool]]] = {}
    for name, tool in result.items():
        if tool.operation != "get_state" and tool.generation is None:
            by_operation.setdefault(tool.operation, []).append((name, tool))
    for operation_tools in by_operation.values():
        if len(operation_tools) < 2:
            continue
        categories = [
            by_entity[tool.entity_id].entity_category for _, tool in operation_tools
        ]
        non_configuration = [
            tool.entity_id
            for _, tool in operation_tools
            if by_entity[tool.entity_id].entity_category is None
        ]
        primary_entity = (
            non_configuration[0]
            if "config" in categories and len(non_configuration) == 1
            else None
        )
        # Auxiliary switches on a climate device may omit their config category.
        climate_power = [
            tool.entity_id
            for _, tool in operation_tools
            if tool.operation == "set_power"
            and tool.domain == "climate"
            and tool.entity_id in non_configuration
        ]
        if len(climate_power) == 1:
            primary_entity = climate_power[0]
        for name, tool in operation_tools:
            entity = by_entity[tool.entity_id]
            label = entity_label(entity)
            if tool.entity_id == primary_entity:
                description = (
                    f"Controls the primary operating power of {label}. Use this for "
                    "ordinary requests to turn the device on or off; do not use it "
                    "for configuration or auxiliary controls."
                    if tool.operation == "set_power"
                    else tool.description
                )
            elif entity.entity_category == "config":
                description = (
                    f"Controls the {label} configuration. It does not control the "
                    "primary operating power; use it only when the user explicitly "
                    f"requests {label}."
                )
            else:
                description = (
                    f"Controls only the {label} sub-entity. It does not control the "
                    "device's primary operation; use it only when the user explicitly "
                    f"requests {label}."
                )
            result[name] = replace(tool, description=description)
    return result
