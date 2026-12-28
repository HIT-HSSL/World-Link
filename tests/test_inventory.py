from __future__ import annotations

from dataclasses import FrozenInstanceError
from importlib import import_module

import pytest


class InventoryClient:
    def __init__(self, *, states=(), entities=(), devices=(), areas=(), config=None):
        self.states = states
        self.entities = entities
        self.devices = devices
        self.areas = areas
        self.config = config or {"unit_system": {"temperature": "°C"}}

    async def get_config(self):
        return self.config

    async def get_states(self):
        return self.states

    async def get_entity_registry(self):
        return self.entities

    async def get_device_registry(self):
        return self.devices

    async def get_area_registry(self):
        return self.areas


def _inventory_api():
    return import_module("world_link.inventory")


async def test_inventory_normalizes_live_light_and_climate_registry() -> None:
    import_inventory = _inventory_api().import_inventory
    attributes = {
        "friendly_name": "Living room light",
        "nested": {"values": ["original"]},
    }
    client = InventoryClient(
        states=[
            {
                "entity_id": "light.living_room",
                "state": "off",
                "attributes": attributes,
            },
            {
                "entity_id": "climate.living_room",
                "state": "cool",
                "attributes": {
                    "friendly_name": "Living room AC",
                    "current_temperature": 25,
                    "temperature": 23,
                    "min_temp": 16,
                    "max_temp": 30,
                },
            },
        ],
        entities=[
            {
                "entity_id": "light.living_room",
                "platform": "xiaomi_home",
                "unique_id": "light-1",
                "device_id": "light-device",
                "disabled_by": None,
                "entity_category": "config",
                "original_name": "Ceiling light configuration",
            },
            {
                "entity_id": "climate.living_room",
                "platform": "midea_ac_lan",
                "unique_id": "ac-1",
                "device_id": "ac-device",
                "disabled_by": None,
            },
        ],
        devices=[
            {"id": "light-device", "name": "Ceiling light", "area_id": "living"},
            {"id": "ac-device", "name": "Air conditioner", "area_id": "living"},
        ],
        areas=[{"area_id": "living", "name": "Living room"}],
    )

    inventory = await import_inventory(client)

    assert inventory.temperature_unit == "°C"
    assert inventory.counts == {"entities": 2, "devices": 2, "areas": 1, "issues": 0}
    assert [entity.entity_id for entity in inventory.entities] == [
        "climate.living_room",
        "light.living_room",
    ]
    light = inventory.entities[1]
    assert (light.domain, light.platform, light.unique_id, light.area_id) == (
        "light",
        "xiaomi_home",
        "light-1",
        "living",
    )
    attributes["nested"]["values"].append("changed")
    assert light.attributes["nested"]["values"] == ("original",)
    assert light.entity_category == "config"
    assert light.original_name == "Ceiling light configuration"
    with pytest.raises(FrozenInstanceError):
        light.entity_id = "light.changed"


async def test_inventory_retains_unavailable_registry_identity_and_counts_disabled() -> (
    None
):
    import_inventory = _inventory_api().import_inventory
    inventory = await import_inventory(
        InventoryClient(
            states=[
                {
                    "entity_id": "light.offline",
                    "state": "unavailable",
                    "attributes": {},
                },
            ],
            entities=[
                {
                    "entity_id": "light.offline",
                    "platform": "xiaomi_home",
                    "unique_id": "offline-1",
                    "disabled_by": None,
                },
                {
                    "entity_id": "sensor.disabled",
                    "platform": "demo",
                    "unique_id": "disabled-1",
                    "disabled_by": "user",
                },
            ],
        )
    )

    assert inventory.entities[0].disabled is False
    assert inventory.entities[0].available is False
    assert inventory.entities[0].registry_backed is True
    assert inventory.entities[1].disabled is True
    assert [(issue.category, issue.count) for issue in inventory.issues] == [
        ("disabled_entity", 1)
    ]


async def test_inventory_reports_ambiguous_state_without_leaking_payload() -> None:
    import_inventory = _inventory_api().import_inventory
    secret = "secret-state-payload"

    inventory = await import_inventory(
        InventoryClient(
            states=[
                {"entity_id": "sensor.valid", "state": "12.5", "attributes": {}},
                {"entity_id": "sensor.ambiguous", "state": secret, "attributes": {}},
                {"entity_id": "light.invalid", "state": "maybe", "attributes": {}},
            ]
        )
    )

    assert [entity.entity_id for entity in inventory.entities] == ["sensor.valid"]
    assert [(issue.category, issue.count) for issue in inventory.issues] == [
        ("ambiguous_state", 2)
    ]
    assert secret not in repr(inventory)
