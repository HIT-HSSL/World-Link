import asyncio

import pytest
from homeassistant import core
from homeassistant.helpers import entity_registry

from world_link import open_link


@pytest.mark.asyncio
async def test_headless_device_lifecycle(tmp_path):
    async with open_link(tmp_path) as link:
        assert not {"http", "frontend"} & link.hass.config.components
        assert "midea" in await link.search("美的")
        assert (await link.search("石头"))["roborock"]["loadable"] is False
        assert "zha" in await link.search("zha")
        assert (await link.search("米家"))["xiaomi_home"]["status"] == "not_installed"
        assert (await link.load("roborock"))["status"] == "unsupported"
        assert (await link.load("wled"))["status"] == "loaded"
        assert not (await link.configure("list"))["flows"]
        for domain, kind in [("wled", "form"), ("midea", "menu")]:
            flow = await link.configure("start", integration=domain)
            assert flow["type"] == kind
            await link.configure("cancel", flow_id=flow["flow_id"])

        registry = entity_registry.async_get(link.hass)
        entry = registry.async_get_or_create("light", "demo", "test")
        link.hass.states.async_set(entry.entity_id, "off")
        assert (await link.fetch_inventory()).counts["entities"] >= 1
        changed = asyncio.Event()

        async def receive(event):
            if (
                event["data"]["entity_id"] == entry.entity_id
                and event["data"]["new_state"]["state"] == "on"
            ):
                changed.set()

        @core.callback
        def turn_on(call):
            link.hass.states.async_set(call.data["entity_id"][0], "on")

        link.hass.services.async_register("demo", "turn_on", turn_on)
        unsubscribe = await link.subscribe_event("state_changed", receive)
        try:
            await link.call_service(
                "demo", "turn_on", {"entity_id": [entry.entity_id]}, {}
            )
            await asyncio.wait_for(changed.wait(), 3)
            assert (await link.get_state(entry.entity_id))["state"] == "on"
        finally:
            unsubscribe()


@pytest.mark.asyncio
async def test_empty_messaging_directory_does_not_start_login(tmp_path):
    from world_link.im import messaging

    async def receive(event):
        pytest.fail("Unexpected inbound message")

    accounts = messaging(tmp_path)
    await accounts.start(receive)
    try:
        assert not (await accounts.pending_auth({}))["authentications"]
    finally:
        await accounts.close()
