"""Catalog and dependency management for headless Home Assistant."""

import importlib
import json
import re
import sys
import tempfile
import zipfile
from functools import cache
from importlib.resources import files
from pathlib import Path

from homeassistant import loader, setup
from homeassistant.generated.config_flows import FLOWS
from homeassistant.util.package import is_installed

from .downloads import extract
from .driver_index import BUILTIN, CN, INSTALLABLE, NAMES, WHEELS

FLOW_DOMAINS = frozenset(FLOWS["integration"])


def _target(root, domain):
    return root / "driver-packages" / domain / WHEELS[domain][1]


def mount_wheels(root):
    for domain in WHEELS:
        target = _target(root, domain)
        if target.is_dir() and str(target) not in sys.path:
            sys.path.append(str(target))
            importlib.invalidate_caches()


def _install(root, domain):
    target = _target(root, domain)
    if not target.is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "package"
            extract(*WHEELS[domain], stage)
            stage.rename(target)
    mount_wheels(root)


@cache
def _upstream():
    index = files("homeassistant").joinpath("generated", "integrations.json")
    rows = json.loads(index.read_bytes())["integration"]
    for domain in FLOW_DOMAINS:
        rows.setdefault(domain, {})
    return rows


@cache
def _requirements(domain):
    pending = [domain]
    seen = set()
    packages = set()
    while pending:
        component = pending.pop()
        if component in seen:
            continue
        seen.add(component)
        path = files("homeassistant").joinpath("components", component, "manifest.json")
        if not path.is_file():
            return None
        manifest = json.loads(path.read_bytes())
        packages.update(manifest.get("requirements", []))
        pending.extend(manifest.get("dependencies", []))
    return sorted(packages), seen


def plan(domain):
    """Check bundled manifests without importing or initializing the integration."""
    if domain not in FLOW_DOMAINS or not (deps := _requirements(domain)):
        return {"status": "unsupported"}
    packages, components = deps
    blocked = sorted(components & {"http", "frontend", "hassio", "onboarding"})
    if blocked:
        return {"status": "requires_platform", "components": blocked}
    missing = [r for r in packages if not is_installed(r)]
    if missing:
        if domain in CN:
            return {"status": "requires_extra", "extra": "cn", "missing": missing}
        return {"status": "requires_dependencies", "missing": missing}
    return {"status": "installed"}


def _metadata(key, status):
    info = {} if key in NAMES else _upstream().get(key, {})
    row = {
        "name": NAMES.get(key, info.get("name", key)),
        "status": status,
        "loadable": key in INSTALLABLE or key in BUILTIN,
    }
    if key in FLOW_DOMAINS:
        row["config_flow"] = True
        row["setup"] = "config_flow"
        if status == "loaded":
            row["loadable"] = True
    if key in CN:
        row["loadable"] = status in ("installed", "loaded")
        row["extra"] = "cn"
    elif key in WHEELS:
        row["setup"] = (
            "host"
            if key in {"airgradient", "elgato", "nanoleaf", "heos"}
            else "config_flow"
        )
        row["package"] = WHEELS[key][0].split("/")[-1]
    elif key == "xiaomi_home":
        row["setup"] = "oauth"
    if key in FLOW_DOMAINS or key in BUILTIN or key in WHEELS or key in _upstream():
        row["source"] = "https://www.home-assistant.io/integrations/" + key + "/"
    return row


def _inventory(root):
    custom = root / "custom_components"
    catalog = dict.fromkeys(_upstream(), "unverified")
    catalog.update(dict.fromkeys(BUILTIN, "builtin"))
    catalog.update(dict.fromkeys(INSTALLABLE, "not_installed"))
    for domain in CN:
        catalog[domain] = plan(domain)["status"]
    for key in WHEELS:
        if _target(root, key).is_dir():
            catalog[key] = "installed"
    for path in custom.glob("*/manifest.json"):
        domain = path.parent.name
        if re.fullmatch("[a-z][a-z0-9_]{0,63}", domain):
            catalog[domain] = "installed"
    return catalog


async def ensure_driver(hass, domain):
    """Resolve dependencies without starting a user configuration flow."""
    root = Path(hass.config.config_dir)
    if domain in FLOW_DOMAINS and domain not in WHEELS:
        if (root / "custom_components" / domain).exists():
            return {"status": "custom_override"}
        return await hass.async_add_executor_job(plan, domain)
    if domain in WHEELS:
        try:
            integration = await loader.async_get_integration(hass, domain)
        except loader.IntegrationNotFound:
            return {"status": "adapter_missing"}
        # Only use a pinned wheel matching the adapter shipped with this HA build.
        package, version, *_ = WHEELS[domain][0].split("/")[-1].split("-")
        if [r.lower().replace("-", "_") for r in integration.requirements] != [
            f"{package.lower()}=={version}"
        ]:
            return {"status": "adapter_version_mismatch"}
        try:
            await hass.async_add_executor_job(_install, root, domain)
        except ValueError, zipfile.BadZipFile:
            return {"status": "verification_failed"}
        except OSError:
            return {"status": "download_or_storage_error"}
        return _metadata(domain, "installed")
    if domain == "xiaomi_home":
        from .xiaomi import connect

        return await connect(hass, "install", domain)
    return {"status": "unsupported"}


async def catalog(hass, query):
    rows = await hass.async_add_executor_job(_inventory, Path(hass.config.config_dir))
    return {
        key: _metadata(key, "loaded" if key in hass.config.components else status)
        for key, status in rows.items()
        if all(
            word
            in (
                key
                + " "
                + NAMES.get(key, "")
                + " "
                + _upstream().get(key, {}).get("name", "")
            ).casefold()
            for word in query.casefold().split()
        )
    }


async def load(hass, domain):
    if domain not in FLOW_DOMAINS and domain not in INSTALLABLE:
        return {"status": "unsupported"}
    if domain not in hass.config.components:
        if domain not in BUILTIN:
            result = await ensure_driver(hass, domain)
            if result["status"] != "installed":
                return result
        if not await setup.async_setup_component(hass, domain, {}):
            return {"status": "setup_failed"}
    return _metadata(domain, "loaded")
