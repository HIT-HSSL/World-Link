from __future__ import annotations

import asyncio
from collections.abc import Mapping
from importlib import import_module


def _inventory(*, available: bool = True, name: str = "Desk light"):
    inventory = import_module("world_link.inventory")
    state = "off" if available else "unavailable"
    return inventory.HAInventory(
        entities=(
            inventory.HAEntity(
                "light.desk",
                "light",
                "hue",
                "desk-1",
                "desk",
                None,
                None,
                name,
                None,
                None,
                state,
                {},
                False,
                available,
                True,
            ),
        ),
        devices=(inventory.HADevice("desk", name, None, "Hue", "L1", False),),
        areas=(),
        issues=(),
        temperature_unit="C",
    )


class FakeClient:
    def __init__(self) -> None:
        self.inventory = _inventory()
        self.hooks = {}
        self.fetches = 0

    async def fetch_inventory(self):
        self.fetches += 1
        return self.inventory

    async def subscribe_event(self, event_type, callback):
        self.hooks[event_type] = callback

        async def unsubscribe():
            self.hooks.pop(event_type, None)

        return unsubscribe

    async def emit(self, event_type: str, data: Mapping[str, object]) -> None:
        await self.hooks[event_type]({"event_type": event_type, "data": data})


async def test_registry_burst_publishes_one_complete_monotonic_snapshot() -> None:
    projection_api = import_module("world_link.projection")
    client = FakeClient()
    pushed = []

    async def push(method, params):
        pushed.append((method, params))

    projection = projection_api.LiveProjection(client, debounce_seconds=0)
    await projection.start(push)
    client.inventory = _inventory(name="Reading light")
    await asyncio.gather(
        client.emit("entity_registry_updated", {"action": "create"}),
        client.emit("device_registry_updated", {"action": "update"}),
        client.emit("area_registry_updated", {"action": "update"}),
    )
    await projection.wait_idle()

    assert pushed == [("devices/changed", {"revision": 2})]
    assert projection.snapshot().revision == 2
    assert next(iter(projection.snapshot().devices.values())).name == "Reading light"
    assert client.fetches == 2


async def test_unchanged_refresh_does_not_advance_revision() -> None:
    projection_api = import_module("world_link.projection")
    client = FakeClient()
    pushed = []
    projection = projection_api.LiveProjection(client, debounce_seconds=0)
    await projection.start(lambda method, params: pushed.append((method, params)))

    await client.emit("entity_registry_updated", {"action": "update"})
    await projection.wait_idle()

    assert projection.snapshot().revision == 1
    assert pushed == []


async def test_snapshot_preserves_provider_fast_path_annotations() -> None:
    projection_api = import_module("world_link.projection")
    projection = projection_api.LiveProjection(FakeClient(), debounce_seconds=0)
    await projection.start(lambda _method, _params: None)

    [device] = projection.snapshot().devices.values()

    assert device.tools["get_state"].fast_path is True
    assert device.tools["set_power"].fast_path is True
    await projection.stop()


async def test_projection_refines_each_changed_device_before_publication() -> None:
    projection_api = import_module("world_link.projection")
    mapping_api = import_module("world_link.mapping")
    client = FakeClient()

    class Refiner:
        def __init__(self):
            self.calls = 0

        async def refine(self, inventory, mapping):
            self.calls += 1
            [device_id] = mapping.devices
            return mapping_api.publish_tool_descriptions(
                mapping,
                {(device_id, "set_power"): f"enriched-{self.calls}"},
            )

    refiner = Refiner()
    projection = projection_api.LiveProjection(
        client, debounce_seconds=0, description_refiner=refiner
    )
    await projection.start(lambda _method, _params: None)
    assert (
        next(iter(projection.snapshot().devices.values()))
        .tools["set_power"]
        .description
        == "enriched-1"
    )

    client.inventory = _inventory(name="Reading light")
    await client.emit("entity_registry_updated", {"action": "update"})
    await projection.wait_idle()

    assert refiner.calls == 2
    assert (
        next(iter(projection.snapshot().devices.values()))
        .tools["set_power"]
        .description
        == "enriched-2"
    )
    await projection.stop()


async def test_availability_change_rebuilds_snapshot_but_state_change_emits_event() -> (
    None
):
    projection_api = import_module("world_link.projection")
    client = FakeClient()
    pushed = []
    projection = projection_api.LiveProjection(client, debounce_seconds=0)
    await projection.start(lambda method, params: pushed.append((method, params)))

    await client.emit(
        "state_changed",
        {
            "entity_id": "light.desk",
            "old_state": {"state": "off", "attributes": {}},
            "new_state": {"state": "on", "attributes": {"brightness": 170}},
        },
    )
    [(method, event)] = pushed
    assert method == "devices/event"
    assert event["device"] in projection.snapshot().devices
    assert event["event"] == "state_changed"
    assert event["eventId"]
    assert event["payload"] == {"state": {"power": "on"}, "changed": ["power"]}

    pushed.clear()
    client.inventory = _inventory(available=False)
    await client.emit(
        "state_changed",
        {
            "entity_id": "light.desk",
            "old_state": {"state": "on", "attributes": {}},
            "new_state": {"state": "unavailable", "attributes": {}},
        },
    )
    await projection.wait_idle()
    assert pushed == [("devices/changed", {"revision": 2})]
    assert projection.snapshot().revision == 2
    [device] = projection.snapshot().devices.values()
    assert device.availability == "unavailable"
    assert set(device.tools) == {"get_state", "set_power"}

    pushed.clear()
    client.inventory = _inventory(available=True)
    await client.emit(
        "state_changed",
        {
            "entity_id": "light.desk",
            "old_state": {"state": "unavailable", "attributes": {}},
            "new_state": {"state": "off", "attributes": {}},
        },
    )
    await projection.wait_idle()
    assert pushed == [("devices/changed", {"revision": 3})]
    assert projection.snapshot().revision == 3
    assert (
        next(iter(projection.snapshot().devices.values())).availability == "available"
    )


async def test_stop_unsubscribes_every_event_hook() -> None:
    projection_api = import_module("world_link.projection")
    client = FakeClient()
    projection = projection_api.LiveProjection(client, debounce_seconds=0)
    await projection.start(lambda _method, _params: None)

    await projection.stop()

    assert client.hooks == {}
