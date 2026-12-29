import asyncio
import subprocess
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import core
from homeassistant.helpers import entity_registry

from world_link import open_link
from world_link.driver_index import BUILTIN, INSTALLABLE
from world_link.prune import prune


async def check_scoped_setup(link):
    with pytest.raises(ValueError, match="Unsupported integration"):
        await link.configure("start", integration="unknown_integration")
    flow = await link.configure("start", integration="midea")
    flow_id = flow["flow_id"]
    expected = {"flows": [{"flow_id": flow_id, "integration": "midea"}]}
    assert await link.configure("list", integration="midea") == expected
    assert await link.configure("list", integration="wled") == {"flows": []}
    with pytest.raises(ValueError, match="Unsupported integration"):
        await link.configure("list", integration="")
    for action in ("get", "submit", "cancel"):
        with pytest.raises(ValueError, match="Flow does not belong"):
            await link.configure(action, integration="wled", flow_id=flow_id, input={})
    assert await link.configure("list") == expected
    current = await link.configure("get", integration="midea", flow_id=flow_id)
    assert current["type"] == "menu"
    step = await link.configure(
        "submit",
        integration="midea",
        flow_id=flow_id,
        input={"next_step_id": "search"},
    )
    assert step["type"] == "form"
    cancelled = await link.configure("cancel", integration="midea", flow_id=flow_id)
    assert cancelled == {"type": "cancelled"}
    assert await link.configure("list") == {"flows": []}


@pytest.mark.asyncio
async def test_headless_device_lifecycle(tmp_path):
    async with open_link(tmp_path) as link:
        with pytest.raises(RuntimeError):
            await asyncio.to_thread(prune, tmp_path, apply=True)
        assert not {"http", "frontend"} & link.hass.config.components
        assert "midea" in await link.search("美的")
        before = set(link.hass.config.components)
        catalog = await link.search()
        assert catalog["sun"]["config_flow"]
        assert all(catalog[key]["config_flow"] for key in (*BUILTIN, *INSTALLABLE))
        assert catalog["xiaomi_home"]["setup"] == "oauth"
        assert catalog["nanoleaf"]["setup"] == "host"
        assert set(link.hass.config.components) == before
        assert "roborock" in await link.search("石头")
        assert "zha" in await link.search("zha")
        assert (await link.search("米家"))["xiaomi_home"]["status"] == "not_installed"
        assert (await link.load("zha"))["status"] in (
            "requires_dependencies",
            "requires_platform",
        )
        assert (await link.load("../"))["status"] == "unsupported"
        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("uv", 90)
        ) as installer:
            await link.search("wiz")
            installer.assert_not_called()
            assert (await link.load("wiz"))["status"] == "download_timeout"
            installer.side_effect = subprocess.CalledProcessError(1, "uv")
            assert (await link.load("wiz"))["status"] == "dependency_install_failed"
        assert "wiz" not in link.hass.config.components
        assert "sun" not in link.hass.config.components
        assert (await link.load("sun"))["status"] == "loaded"
        assert (await link.load("wled"))["status"] == "loaded"
        assert not (await link.configure("list"))["flows"]
        await check_scoped_setup(link)
        for domain, kind in [("wled", "form"), ("midea", "menu")]:
            flow = await link.configure("start", integration=domain)
            assert flow["type"] == kind
            if kind == "menu":
                flow = await link.configure(
                    "submit", flow_id=flow["flow_id"], input={"next_step_id": "search"}
                )
                assert flow["fields"][0]["key"] == "ip_address"
                assert flow["fields"][0]["type"] == "text"
            await link.configure("cancel", flow_id=flow["flow_id"])

        for domain in ("huawei_lte", "roborock", "tuya"):
            assert (await link.load(domain))["status"] == "loaded"
            flow = await link.configure("start", integration=domain)
            assert flow["type"] == "form"
            if domain == "huawei_lte":
                assert {"url", "username", "password"} <= {
                    f["key"] for f in flow["fields"]
                }
                assert next(f for f in flow["fields"] if f["key"] == "password")[
                    "sensitive"
                ]
            elif domain == "roborock":
                region = next(f for f in flow["fields"] if f["key"] == "region")
                assert "cn" in {o["value"] for o in region["options"]}
                with patch(
                    "homeassistant.components.roborock.config_flow.RoborockApiClient.request_code_v4",
                    new_callable=AsyncMock,
                ):
                    flow = await link.configure(
                        "submit",
                        flow_id=flow["flow_id"],
                        input={"username": "test@example.invalid", "region": "cn"},
                    )
                assert flow["fields"][0]["type"] == "password"
            else:
                with patch(
                    "homeassistant.components.tuya.config_flow.LoginControl.qr_code",
                    return_value={"success": True, "result": {"qrcode": "test-qr"}},
                ):
                    flow = await link.configure(
                        "submit",
                        flow_id=flow["flow_id"],
                        input={"user_code": "test-user"},
                    )
                assert flow["fields"][0]["data"] == "tuyaSmart--qrLogin?token=test-qr"
            await link.configure("cancel", flow_id=flow["flow_id"])

        assert "frontend" not in link.hass.config.components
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
