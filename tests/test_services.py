from __future__ import annotations

from enum import IntFlag
from importlib import import_module

import pytest


def _compiled():
    inventory = import_module("world_link.inventory")
    mapping = import_module("world_link.mapping")
    entities = (
        inventory.HAEntity(
            "light.desk",
            "light",
            "hue",
            "desk-1",
            None,
            None,
            None,
            "Desk light",
            None,
            None,
            "off",
            {"brightness": 128, "supported_color_modes": ["brightness"]},
            False,
            True,
            True,
        ),
        inventory.HAEntity(
            "climate.room",
            "climate",
            "local",
            "ac-1",
            None,
            None,
            None,
            "AC",
            None,
            None,
            "cool",
            {
                "current_temperature": 25,
                "temperature": 23,
                "min_temp": 16,
                "max_temp": 30,
                "hvac_modes": ["off", "cool", "heat"],
                "fan_modes": ["auto", "high"],
            },
            False,
            True,
            True,
        ),
    )
    return mapping.compile_mapping(
        inventory.HAInventory(entities, (), (), (), temperature_unit="C")
    )


class FakeClient:
    def __init__(self) -> None:
        self.states = {
            "light.desk": {
                "entity_id": "light.desk",
                "state": "off",
                "attributes": {"brightness": 128},
            },
            "climate.room": {
                "entity_id": "climate.room",
                "state": "cool",
                "attributes": {"current_temperature": 25, "temperature": 23},
            },
        }
        self.calls = []

    async def get_state(self, entity_id):
        return self.states[entity_id]

    async def call_service(self, domain, service, target, data):
        self.calls.append((domain, service, target, data))


async def test_dispatcher_reads_state_and_executes_device_tools() -> None:
    services = import_module("world_link.services")
    client = FakeClient()
    compiled = _compiled()
    dispatcher = services.HAServiceDispatcher(client, lambda: compiled)
    light = next(
        key for key, value in compiled.devices.items() if value.name == "Desk light"
    )
    ac = next(key for key, value in compiled.devices.items() if value.name == "AC")

    assert await dispatcher.call(light, "get_state", {}) == {
        "power": "off",
        "brightness": 50,
    }
    assert await dispatcher.call(light, "set_power", {"state": "on"}) == {
        "accepted": True
    }
    assert await dispatcher.call(ac, "set_temperature", {"temperature": 26}) == {
        "accepted": True
    }
    assert await dispatcher.call(ac, "set_fan_mode", {"mode": "high"}) == {
        "accepted": True
    }
    assert await dispatcher.call(ac, "get_state", {}) == {
        "power": "on",
        "mode": "cool",
        "current_temperature": 25,
        "target_temperature": 23,
        "temperature_unit": "C",
    }
    assert client.calls == [
        ("light", "turn_on", {"entity_id": "light.desk"}, {}),
        (
            "climate",
            "set_temperature",
            {"entity_id": "climate.room"},
            {"temperature": 26},
        ),
        (
            "climate",
            "set_fan_mode",
            {"entity_id": "climate.room"},
            {"fan_mode": "high"},
        ),
    ]


class FanFeature(IntFlag):
    SET_SPEED = 1


@pytest.mark.parametrize(
    "features", [1, 49, FanFeature.SET_SPEED, 0, 48, True, None, -1]
)
async def test_fan_percentage_requires_declared_speed_support(features) -> None:
    inventory = import_module("world_link.inventory")
    mapping = import_module("world_link.mapping")
    services = import_module("world_link.services")
    entity = inventory.HAEntity(
        "fan.lab",
        "fan",
        "lab",
        "lab-1",
        None,
        None,
        None,
        "Lab fan",
        None,
        None,
        "on",
        {"supported_features": features},
        False,
        True,
        True,
    )
    compiled = mapping.compile_mapping(inventory.HAInventory((entity,), (), (), ()))
    (device,) = compiled.devices
    client = FakeClient()
    client.states["fan.lab"] = {"state": "on", "attributes": {"percentage": 66}}
    dispatcher = services.HAServiceDispatcher(client, lambda: compiled)
    if features not in (1, 49) or isinstance(features, bool):
        assert "set_percentage" not in compiled.devices[device].tools
        return
    speed = compiled.devices[device].tools["set_percentage"]
    assert speed.required_grants == {"device:write"}
    assert await dispatcher.call(device, "get_state", {}) == {
        "power": "on",
        "percentage": 66,
    }
    for invalid in (-1, 101, True, "66", 1.5):
        with pytest.raises(ValueError):
            await dispatcher.call(device, "set_percentage", {"percentage": invalid})
    for value in (0, 33, 66, 100):
        assert await dispatcher.call(
            device, "set_percentage", {"percentage": value}
        ) == {"accepted": True}
    assert client.calls == [
        ("fan", "set_percentage", {"entity_id": "fan.lab"}, {"percentage": value})
        for value in (0, 33, 66, 100)
    ]
    client.states["fan.lab"]["state"] = "unavailable"
    with pytest.raises(RuntimeError, match="unavailable"):
        await dispatcher.call(device, "set_percentage", {"percentage": 33})


async def test_dispatcher_rejects_unknown_invalid_and_unavailable_calls() -> None:
    services = import_module("world_link.services")
    client = FakeClient()
    compiled = _compiled()
    dispatcher = services.HAServiceDispatcher(client, lambda: compiled)
    ac = next(key for key, value in compiled.devices.items() if value.name == "AC")

    with pytest.raises(LookupError, match="unknown device tool"):
        await dispatcher.call(ac, "call_service", {"domain": "lock"})
    with pytest.raises(ValueError, match="tool arguments"):
        await dispatcher.call(ac, "set_temperature", {"temperature": 40})
    with pytest.raises(ValueError, match="tool arguments"):
        await dispatcher.call(ac, "set_temperature", {"temperature": "26"})
    client.states["climate.room"]["state"] = "unavailable"
    with pytest.raises(RuntimeError, match="unavailable"):
        await dispatcher.call(ac, "set_temperature", {"temperature": 26})
    assert client.calls == []
