from __future__ import annotations

from importlib import import_module
from types import MappingProxyType

import pytest


def _apis():
    inventory = import_module("world_link.inventory")
    mapping = import_module("world_link.mapping")
    return inventory, mapping


def _entity(
    entity_id: str,
    *,
    unique_id: str,
    device_id: str | None,
    state: str,
    attributes=None,
    disabled: bool = False,
    entity_category: str | None = None,
    original_name: str | None = None,
):
    inventory, _mapping = _apis()
    return inventory.HAEntity(
        entity_id=entity_id,
        domain=entity_id.split(".", 1)[0],
        platform="test-platform",
        unique_id=unique_id,
        device_id=device_id,
        area_id=None,
        name=None,
        friendly_name=entity_id,
        device_class=None,
        unit=None,
        state=state,
        attributes=MappingProxyType(attributes or {}),
        disabled=disabled,
        available=state not in {"unknown", "unavailable"},
        registry_backed=True,
        entity_category=entity_category,
        original_name=original_name,
    )


def _inventory(*entities, devices=(), temperature_unit="C"):
    inventory, _mapping = _apis()
    return inventory.HAInventory(
        entities=entities,
        devices=devices,
        areas=(),
        issues=(),
        temperature_unit=temperature_unit,
    )


def test_compiler_groups_light_and_ac_as_physical_device_tools() -> None:
    inventory_api, mapping = _apis()
    light = _entity(
        "light.living_room",
        unique_id="light-1",
        device_id="light-device",
        state="off",
        attributes={
            "brightness": 128,
            "color_temp_kelvin": 3200,
            "min_color_temp_kelvin": 2200,
            "max_color_temp_kelvin": 6500,
            "rgb_color": [255, 128, 0],
            "supported_color_modes": ["color_temp", "rgb"],
        },
    )
    climate = _entity(
        "climate.living_room",
        unique_id="ac-1",
        device_id="ac-device",
        state="cool",
        attributes={
            "current_temperature": 25,
            "temperature": 23,
            "min_temp": 16,
            "max_temp": 30,
            "hvac_modes": ["off", "cool", "heat", "dry", "fan_only"],
            "fan_modes": ["auto", "low", "medium", "high"],
            "swing_modes": ["off", "vertical", "horizontal", "both"],
        },
    )
    devices = (
        inventory_api.HADevice(
            "light-device", "Ceiling light", None, "Xiaomi", "L1", False
        ),
        inventory_api.HADevice(
            "ac-device", "Air conditioner", None, "Midea", "AC1", False
        ),
    )

    compiled = mapping.compile_mapping(_inventory(light, climate, devices=devices))

    by_name = {device.name: device for device in compiled.devices.values()}
    assert tuple(by_name["Ceiling light"].events) == ("state_changed",)
    state_event = by_name["Ceiling light"].events["state_changed"]
    assert state_event.payload_schema["properties"]["state"] == (
        by_name["Ceiling light"].tools["get_state"].output_schema
    )
    assert state_event.payload_schema["properties"]["changed"]["items"]["enum"] == (
        "power",
        "brightness",
        "color_temperature",
        "color",
    )
    light_tools = by_name["Ceiling light"].tools
    assert tuple(light_tools) == (
        "get_state",
        "set_brightness",
        "set_color",
        "set_color_temperature",
        "set_power",
    )
    assert light_tools["set_brightness"].input_schema["properties"]["brightness"] == {
        "type": "integer",
        "minimum": 0,
        "maximum": 100,
        "description": "Brightness percentage from 0 to 100.",
    }
    assert light_tools["set_color_temperature"].input_schema["properties"][
        "color_temperature"
    ] == {
        "type": "integer",
        "minimum": 2200,
        "maximum": 6500,
        "description": "Color temperature in kelvin.",
    }

    ac_tools = by_name["Air conditioner"].tools
    assert tuple(ac_tools) == (
        "get_state",
        "set_fan_mode",
        "set_mode",
        "set_power",
        "set_swing_mode",
        "set_temperature",
    )
    assert ac_tools["set_temperature"].input_schema["properties"]["temperature"] == {
        "type": "number",
        "minimum": 16,
        "maximum": 30,
        "description": "Target temperature in C.",
    }
    assert ac_tools["set_mode"].input_schema["properties"]["mode"]["oneOf"] == (
        {
            "const": "cool",
            "title": "Set mode: cool",
            "description": "Set climate.living_room mode to cool.",
        },
        {
            "const": "heat",
            "title": "Set mode: heat",
            "description": "Set climate.living_room mode to heat.",
        },
        {
            "const": "dry",
            "title": "Set mode: dry",
            "description": "Set climate.living_room mode to dry.",
        },
        {
            "const": "fan_only",
            "title": "Set mode: fan only",
            "description": "Set climate.living_room mode to fan only.",
        },
    )
    assert (
        ac_tools["set_fan_mode"].input_schema["properties"]["mode"]["description"]
        == "Requested fan mode."
    )
    assert ac_tools["get_state"].input_schema == {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    assert {
        name: tool.fast_path for name, tool in {**light_tools, **ac_tools}.items()
    } == {
        "get_state": True,
        "set_brightness": False,
        "set_color": False,
        "set_color_temperature": False,
        "set_fan_mode": True,
        "set_mode": True,
        "set_power": True,
        "set_swing_mode": True,
        "set_temperature": False,
    }
    for tool_name in ("set_power", "set_mode", "set_fan_mode", "set_swing_mode"):
        tool = ac_tools[tool_name]
        [argument] = tool.input_schema["properties"].values()
        assert "enum" not in argument
        assert all(
            set(branch) == {"const", "title", "description"}
            for branch in argument["oneOf"]
        )


def test_compiler_only_exports_primary_duplicate_action_to_fast_path() -> None:
    inventory_api, mapping = _apis()
    main = _entity(
        "switch.main",
        unique_id="main-power",
        device_id="shared-device",
        state="on",
    )
    feature = _entity(
        "switch.night_light",
        unique_id="night-power",
        device_id="shared-device",
        state="off",
    )
    device = inventory_api.HADevice(
        "shared-device", "Ceiling light", None, "Xiaomi", "L1", False
    )

    compiled = mapping.compile_mapping(_inventory(main, feature, devices=(device,)))

    [mapped] = compiled.devices.values()
    power_tools = [
        tool for tool in mapped.tools.values() if tool.name.startswith("set_power")
    ]
    assert len(power_tools) == 2
    assert power_tools[0].fast_path is True
    assert power_tools[1].fast_path is False


def test_duplicate_power_descriptions_distinguish_primary_from_configuration() -> None:
    inventory_api, mapping = _apis()
    main = _entity(
        "light.living_room",
        unique_id="main-light",
        device_id="shared-device",
        state="on",
        original_name="Ceiling light",
    )
    lingdong = _entity(
        "switch.lingdong",
        unique_id="lingdong-config",
        device_id="shared-device",
        state="on",
        entity_category="config",
        original_name="Lingdong switch",
    )
    device = inventory_api.HADevice(
        "shared-device", "客厅大灯", None, "Xiaomi", "L1", False
    )

    compiled = mapping.compile_mapping(_inventory(main, lingdong, devices=(device,)))

    [mapped] = compiled.devices.values()
    by_entity = {
        tool.entity_id: tool
        for tool in mapped.tools.values()
        if tool.operation == "set_power"
    }
    assert "primary operating power" in by_entity["light.living_room"].description
    assert "configuration" in by_entity["switch.lingdong"].description
    assert "does not control the primary operating power" in (
        by_entity["switch.lingdong"].description
    )


def test_climate_power_remains_primary_with_auxiliary_switches() -> None:
    inventory_api, mapping = _apis()
    climate = _entity(
        "climate.ac",
        unique_id="ac",
        device_id="ac-device",
        state="cool",
        attributes={"hvac_modes": ["off", "cool"]},
    )
    switches = [
        _entity(
            f"switch.{name}",
            unique_id=name,
            device_id="ac-device",
            state="on",
            entity_category=category,
        )
        for name, category in (("aux_heat", None), ("silent", "config"))
    ]
    device = inventory_api.HADevice("ac-device", "AC", None, "Midea", "AC1", False)
    compiled = mapping.compile_mapping(
        _inventory(*switches, climate, devices=(device,))
    )
    [mapped] = compiled.devices.values()
    main = mapped.tools["set_power"]
    assert main.entity_id == "climate.ac"
    assert main.description.startswith("Controls the primary operating power")
    auxiliary = [tool for tool in mapped.tools.values() if tool.domain == "switch"]
    assert len(auxiliary) == 2
    assert all("does not control" in tool.description for tool in auxiliary)


def test_compiler_is_deterministic_and_omits_unsupported_entities() -> None:
    _inventory_api, mapping = _apis()
    light = _entity("light.desk", unique_id="light-1", device_id=None, state="on")
    button = _entity(
        "button.scene", unique_id="button-1", device_id=None, state="unknown"
    )
    disabled = _entity(
        "switch.disabled",
        unique_id="switch-1",
        device_id=None,
        state="on",
        disabled=True,
    )

    first = mapping.compile_mapping(_inventory(light, button, disabled))
    second = mapping.compile_mapping(_inventory(disabled, button, light))

    assert first == second
    assert len(first.devices) == 1
    assert [(issue.code, issue.entity_id) for issue in first.issues] == [
        ("unsupported_domain", "button.scene"),
        ("disabled_entity", "switch.disabled"),
    ]


def test_compiler_fingerprint_tracks_device_presentation() -> None:
    inventory_api, mapping = _apis()
    entity = _entity("light.desk", unique_id="light-1", device_id="desk", state="on")
    old = inventory_api.HADevice("desk", "Desk light", None, "Xiaomi", "L1", False)
    new = inventory_api.HADevice("desk", "Reading light", None, "Xiaomi", "L1", False)

    first = mapping.compile_mapping(_inventory(entity, devices=(old,)))
    reordered = mapping.compile_mapping(_inventory(entity, devices=(old,)))
    renamed = mapping.compile_mapping(_inventory(entity, devices=(new,)))

    assert len(first.fingerprint) == 64
    assert first.fingerprint == reordered.fingerprint
    assert first.fingerprint != renamed.fingerprint


def test_compiler_rejects_duplicate_stable_registry_identity() -> None:
    _inventory_api, mapping = _apis()
    first = _entity("light.first", unique_id="same", device_id=None, state="on")
    second = _entity("light.second", unique_id="same", device_id=None, state="off")

    with pytest.raises(ValueError, match="generated ID collision"):
        mapping.compile_mapping(_inventory(first, second))


def test_multiple_lights_on_one_device_get_distinct_power_tools() -> None:
    inventory_api, mapping = _apis()
    ceiling = _entity(
        "light.ceiling", unique_id="ceiling-1", device_id="controller", state="on"
    )
    strip = _entity(
        "light.strip", unique_id="strip-1", device_id="controller", state="off"
    )
    device = inventory_api.HADevice(
        "controller", "Living room lights", None, "Xiaomi", "Hub", False
    )

    compiled = mapping.compile_mapping(_inventory(ceiling, strip, devices=(device,)))

    mapped = next(iter(compiled.devices.values()))
    power_tools = [
        tool for tool in mapped.tools.values() if tool.operation == "set_power"
    ]
    assert len(power_tools) == 2
    assert [tool.entity_id for tool in power_tools] == ["light.ceiling", "light.strip"]
    assert power_tools[0].name != power_tools[1].name
    assert all("primary operating" not in tool.description for tool in power_tools)


def test_climate_without_authoritative_temperature_unit_is_not_published() -> None:
    _inventory_api, mapping = _apis()
    climate = _entity(
        "climate.room",
        unique_id="climate-1",
        device_id=None,
        state="cool",
        attributes={"current_temperature": 25},
    )

    result = mapping.compile_mapping(_inventory(climate, temperature_unit=None))

    assert result.devices == {}
    assert [(issue.code, issue.entity_id) for issue in result.issues] == [
        ("ambiguous_unit", "climate.room")
    ]


def test_unavailable_device_remains_in_catalog_with_tools() -> None:
    _inventory_api, mapping = _apis()
    light = _entity(
        "light.ceiling",
        unique_id="ceiling-1",
        device_id=None,
        state="unavailable",
    )

    result = mapping.compile_mapping(_inventory(light))

    [device] = result.devices.values()
    assert device.availability == "unavailable"
    assert {tool.operation for tool in device.tools.values()} == {
        "get_state",
        "set_power",
    }
    assert [(issue.code, issue.entity_id) for issue in result.issues] == [
        ("unavailable_entity", "light.ceiling")
    ]
