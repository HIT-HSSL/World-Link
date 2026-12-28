from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from world_link import Action, register_capabilities
from world_link.capabilities import CHANGED
from world_link.catalog import DeviceCatalog
from world_link.inventory import HAEntity, HAInventory

EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}


class Lab:
    def __init__(self, domain):
        self.hass = SimpleNamespace(data={}, bus=Mock())
        self.entity = HAEntity(
            f"{domain}.bench",
            domain,
            "wa_lab",
            "bench",
            None,
            None,
            "Bench",
            None,
            None,
            None,
            "on",
            {},
            False,
            True,
            True,
        )
        self.hooks = {}

    async def fetch_inventory(self):
        return HAInventory((self.entity,), (), (), (), temperature_unit="C")

    async def get_state(self, entity_id):
        assert entity_id == self.entity.entity_id
        return {"state": "on", "attributes": {"level": 2, "private": "ignored"}}

    async def subscribe_event(self, event, callback):
        self.hooks[event] = callback
        return lambda: self.hooks.pop(event)


@pytest.fixture
def lab(monkeypatch):
    def make(domain):
        link = Lab(domain)
        monkeypatch.setattr(
            "world_link.capabilities.entity_registry.async_get",
            lambda hass: SimpleNamespace(async_get=lambda key: link.entity),
        )
        return link

    return make


async def test_installed_capabilities_override_defaults_and_revoke(lab):
    link = lab("fan")
    catalog = DeviceCatalog(link)
    events = []
    calls = []

    async def pulse(args):
        calls.append(args)
        return {}

    async def inspect(args):
        return {}

    def install():
        return register_capabilities(
            link.hass,
            link.entity,
            state_fields={"level": {"type": "integer"}},
            actions={
                "pulse": Action("Pulse", "Pulse once", pulse, EMPTY, EMPTY),
                "inspect": Action(
                    "Inspect",
                    "Read diagnostics",
                    inspect,
                    EMPTY,
                    EMPTY,
                    effect="read_only",
                ),
            },
        )

    unload = install()
    link.hass.bus.async_fire.assert_called_with(CHANGED)
    await catalog.projection.start(lambda method, data: events.append((method, data)))
    try:
        first = catalog.snapshot()["snapshot"]
        (device,) = first["devices"]
        assert {t["name"]: t["effect"] for t in device["tools"]} == {
            "get_state": "read_only",
            "inspect": "read_only",
            "pulse": "effectful",
        }
        assert all("requiredGrants" not in t for t in device["tools"])
        key = device["id"]

        async def call(name, **args):
            return await catalog.call(key, name, args, revision=first["revision"])

        assert await call("get_state") == {"state": "on", "level": 2}
        assert await call("inspect") == {}
        with pytest.raises(LookupError):
            await call("set_power", state="off")
        with pytest.raises(ValueError):
            await call("pulse", entity_id="other")
        await call("pulse")
        state = await link.get_state(link.entity.entity_id)
        await link.hooks["state_changed"](
            {
                "data": {
                    "entity_id": link.entity.entity_id,
                    "old_state": state,
                    "new_state": {"state": "on", "attributes": {"private": "ignored"}},
                }
            }
        )
        assert events[-1][1]["payload"] == {
            "state": {"state": "on"},
            "changed": ["level"],
        }
        remove = install()
        unload()
        with pytest.raises(RuntimeError, match="capabilities changed"):
            await call("pulse")
        await link.hooks[CHANGED]({})
        await catalog.projection.wait_idle()
        assert events[-1][0] == "devices/changed"
        with pytest.raises(RuntimeError, match="catalog changed"):
            await call("pulse")
        remove()
        await catalog.refresh()
        (original,) = catalog.snapshot()["snapshot"]["devices"]
        assert {t["name"]: t["effect"] for t in original["tools"]} == {
            "get_state": "read_only",
            "set_power": "effectful",
        }
        revision = catalog.snapshot()["snapshot"]["revision"]
        install()
        # Even during the debounce window, the older default must not run.
        with pytest.raises(RuntimeError, match="capabilities changed"):
            await catalog.call(key, "set_power", {"state": "off"}, revision=revision)
        assert calls == [{}]
    finally:
        await catalog.projection.stop()
    assert not link.hooks


async def test_unknown_domain_requires_explicit_actions_and_checks_results(lab):
    link = lab("spectrometer")
    catalog = DeviceCatalog(link)
    await catalog.projection.start(lambda *args: None)
    try:
        assert catalog.snapshot()["snapshot"]["devices"] == []

        async def bad_result(args):
            return {"unexpected": 1}

        action = Action("Scan", "Scan once", bad_result, EMPTY, EMPTY)
        with pytest.raises(ValueError, match="effect"):
            Action("Scan", "Scan once", bad_result, EMPTY, EMPTY, effect="allow")
        with pytest.raises(ValueError, match="reserved"):
            register_capabilities(link.hass, link.entity, actions={"get_state": action})
        with pytest.raises(ValueError, match="inline"):
            register_capabilities(
                link.hass, link.entity, state_fields={"x": {"$ref": "file:///x"}}
            )
        register_capabilities(link.hass, link.entity, actions={"scan": action})
        await catalog.refresh()
        snapshot = catalog.snapshot()["snapshot"]
        (device,) = snapshot["devices"]
        with pytest.raises(ValueError, match="device tool result"):
            await catalog.call(device["id"], "scan", {}, revision=snapshot["revision"])
    finally:
        await catalog.projection.stop()
