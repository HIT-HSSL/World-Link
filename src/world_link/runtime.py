"""Headless Home Assistant runtime and device API."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from homeassistant import bootstrap, core, loader
from homeassistant.helpers import area_registry, device_registry, entity_registry

from . import drivers, local_drivers
from .driver_index import BUILTIN
from .drivers import CONFIGURABLE
from .inventory import import_inventory


@asynccontextmanager
async def open_link(
    directory: Path, *, discovery: bool = False, name: str = "World-Link"
):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with drivers.exclusive_state(directory):
        async with _start(directory, discovery, name) as link:
            yield link


@asynccontextmanager
async def _start(directory, discovery, name):
    # HA mounts this import namespace once at bootstrap, before any driver downloads.
    (directory / "custom_components").mkdir(mode=0o700, exist_ok=True)
    await asyncio.to_thread(drivers.mount_wheels, directory)
    vendor = directory / "custom_components" / "xiaomi_home"
    if (vendor / ".world-link").is_file():
        from .xiaomi import expose_dependencies

        expose_dependencies(vendor)
    config = directory / "configuration.yaml"
    # This managed directory is separate from any external HA installation.
    # Zeroconf depends on HA's API. Never expose it on the LAN.
    if not name or not all(c.isalnum() or c in "- " for c in name):
        raise ValueError("Invalid instance name")
    settings = f"homeassistant:\n  name: {name}\n  unit_system: metric\n"
    if discovery:
        settings += (
            "http:\n  server_host: 127.0.0.1\n  server_port: 18673\nzeroconf:\nssdp:\n"
        )
    if config.exists():
        if config.read_text(encoding="utf-8") != settings:
            raise ValueError(
                "Use a separate managed state directory for this discovery mode"
            )
    else:
        config.write_text(settings, encoding="utf-8")
    # runner imports Unix-only fcntl. These startup defaults are internal to the
    # pinned HA release. Restrict the change to startup in this process.
    defaults, critical = bootstrap.DEFAULT_INTEGRATIONS, bootstrap.CRITICAL_INTEGRATIONS
    platforms = bootstrap.BASE_PLATFORMS
    # Resolve translations only for platform modules shipped in this worker.
    components = Path(bootstrap.__file__).parent / "components"
    preload = loader.BASE_PRELOAD_PLATFORMS
    # HA copies this list into each instance. Loading logbook or recorder
    # platforms would import the dashboard and SQL stack for every device.
    bootstrap.BASE_PLATFORMS = platforms.intersection(
        path.name for path in components.iterdir()
    )
    loader.BASE_PRELOAD_PLATFORMS = ["config_flow", "repairs"]
    bootstrap.DEFAULT_INTEGRATIONS = {"network"}
    # HA HTTP clients require the network registry even without discovery.
    bootstrap.CRITICAL_INTEGRATIONS = {"network"}
    try:
        hass = await bootstrap.async_setup_hass(
            SimpleNamespace(
                config_dir=str(directory.resolve()),
                verbose=False,
                log_rotate_days=None,
                log_file=None,
                log_no_color=True,
                debug=False,
                open_ui=False,
                safe_mode=False,
                recovery_mode=False,
                skip_pip=True,
                skip_pip_packages=[],
            )
        )
    finally:
        bootstrap.BASE_PLATFORMS = platforms
        loader.BASE_PRELOAD_PLATFORMS = preload
        bootstrap.DEFAULT_INTEGRATIONS, bootstrap.CRITICAL_INTEGRATIONS = (
            defaults,
            critical,
        )
    if hass is None:
        raise RuntimeError("Home Assistant initialization failed")
    try:
        await hass.async_start()
        if hass.config.recovery_mode or "frontend" in hass.config.components:
            raise RuntimeError("Home Assistant did not start in headless mode")
        yield WorldLink(hass)
    finally:
        await hass.async_stop()


def _rows(entries, fields):
    return [{name: getattr(entry, name) for name in fields} for entry in entries]


class WorldLink:
    def __init__(self, hass: core.HomeAssistant):
        self.hass = hass
        self._flows = Setup(hass)
        self._lock = asyncio.Lock()

    async def search(self, query=""):
        return await drivers.catalog(self.hass, query)

    async def load(self, domain):
        async with self._lock:
            return await drivers.load(self.hass, domain)

    async def stage_driver(self, domain: str, source: str):
        """Store a draft and, when configured, test it outside this instance."""
        async with self._lock:
            return await local_drivers.process(
                self.hass, "write", domain, source=source
            )

    async def review_driver(self, domain: str):
        """Return the files and installation digest for independent review."""
        async with self._lock:
            return await local_drivers.process(self.hass, "review", domain)

    async def install_driver(self, domain: str, digest: str):
        """Run the exact reviewed revision in this instance. Trusted callers only."""
        async with self._lock:
            return await local_drivers.process(
                self.hass, "insert", domain, digest=digest
            )

    async def restore_drivers(self):
        """Explicitly reload previously activated local integrations on startup."""
        async with self._lock:
            await local_drivers.restore(self.hass)

    async def configure(self, action, **params):
        """Scope setup to the requested integration when one is supplied."""
        async with self._lock:
            return await self._flows.configure({"action": action, **params})

    @asynccontextmanager
    async def open_devices(self, push):
        """Publish device contracts and dispatch only advertised actions."""
        from .catalog import DeviceCatalog

        devices = DeviceCatalog(self)
        await devices.projection.start(push)
        try:
            yield devices
        finally:
            await devices.projection.stop()

    async def fetch_inventory(self):
        return await import_inventory(self)

    async def get_config(self):
        return {"unit_system": {"temperature": self.hass.config.units.temperature_unit}}

    async def get_states(self):
        return [state.as_dict() for state in self.hass.states.async_all()]

    async def get_state(self, entity_id):
        state = self.hass.states.get(entity_id)
        if state is None:
            raise RuntimeError("Home Assistant entity was not found")
        return state.as_dict()

    async def get_entity_registry(self):
        return _rows(
            entity_registry.async_get(self.hass).entities.values(),
            (
                "entity_id",
                "platform",
                "unique_id",
                "device_id",
                "area_id",
                "name",
                "original_name",
                "disabled_by",
                "entity_category",
            ),
        )

    async def get_device_registry(self):
        return _rows(
            device_registry.async_get(self.hass).devices.values(),
            (
                "id",
                "name",
                "name_by_user",
                "area_id",
                "manufacturer",
                "model",
                "disabled_by",
            ),
        )

    async def get_area_registry(self):
        return [
            {"area_id": a.id, "name": a.name}
            for a in area_registry.async_get(self.hass).areas.values()
        ]

    async def call_service(self, domain, service, target, data):
        await self.hass.services.async_call(
            domain, service, data, target=target, blocking=True
        )

    async def subscribe_event(self, event_type, callback):
        async def receive(event):
            data = dict(event.data)
            for key in ("old_state", "new_state"):
                if isinstance(data.get(key), core.State):
                    data[key] = data[key].as_dict()
            await callback({"data": data, "context": {"id": event.context.id}})

        return self.hass.bus.async_listen(event_type, receive)


class Setup:
    """Only expose native setup through programmatic controls, never agent tools."""

    def __init__(self, hass, *, integrations=CONFIGURABLE):
        self.integrations = integrations
        self.hass = hass
        self.flows = hass.config_entries.flow

    async def configure(self, args):
        action = args["action"]
        allowed = self.integrations
        domain = args.get("integration")
        if (action == "start" or "integration" in args) and (
            not isinstance(domain, str) or domain not in allowed
        ):
            raise ValueError("Unsupported integration")
        if action == "list":
            return {
                "flows": [
                    {"flow_id": f["flow_id"], "integration": f["handler"]}
                    for f in self.flows.async_progress()
                    if f["handler"] in allowed
                    and (domain is None or f["handler"] == domain)
                ]
            }
        if action == "start":
            if domain in CONFIGURABLE and domain not in BUILTIN:
                status = await drivers.ensure_driver(self.hass, domain)
                if status["status"] != "installed":
                    return {
                        "type": "abort",
                        "reason": status["status"],
                        **{
                            k: status[k]
                            for k in ("missing", "extra", "components")
                            if k in status
                        },
                    }
            result = await self.flows.async_init(domain, context={"source": "user"})
        else:
            flow_id = args["flow_id"]
            result = self.flows.async_get(flow_id)
            if result["handler"] not in allowed:
                raise ValueError("Unsupported integration")
            if domain is not None and result["handler"] != domain:
                raise ValueError("Flow does not belong to this integration")
            if action == "cancel":
                self.flows.async_abort(flow_id)
                return {"type": "cancelled"}
            if action == "submit":
                result = await self.flows.async_configure(flow_id, args["input"])
            elif action == "get":
                result = await self.flows.async_configure(flow_id)
            else:
                raise ValueError("Invalid flow action")
        # ConfigEntry data, form defaults and context can carry credentials.
        output = {
            k: result[k]
            for k in ("flow_id", "type", "step_id", "menu_options", "errors", "reason")
            if k in result
        }
        if result.get("handler") == "xiaomi_home":
            if result.get("step_id") == "oauth" and result["type"] == "progress":
                from urllib.parse import urlsplit

                tag = result["description_placeholders"]["link_left"]
                url = tag.split('"')[1]
                if (
                    urlsplit(url).netloc != "account.xiaomi.com"
                    or urlsplit(url).scheme != "https"
                ):
                    raise ValueError("Invalid Xiaomi authorization URL")
                output["authorization_url"] = url
                output["port"] = self.hass.config.api.port
            if result.get("step_id") == "homes_select" and result["type"] == "form":
                for key, validator in result["data_schema"].schema.items():
                    if str(key) == "home_infos":
                        output["homes"] = validator.options
        if result["type"] == "external":
            from urllib.parse import urlsplit

            url = result["url"]
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
            ):
                raise ValueError("Invalid authorization URL")
            output["authorization_url"] = url
        if result["type"] in ("form", "menu"):
            from .forms import fields

            output["fields"] = fields(result.get("data_schema"))
        return output
