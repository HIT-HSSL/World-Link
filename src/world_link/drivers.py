"""Catalog and dependency management for headless Home Assistant."""

import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from functools import cache
from importlib import metadata
from importlib.resources import files
from pathlib import Path
from threading import Lock

from homeassistant import loader, setup
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.generated.config_flows import FLOWS
from homeassistant.util.package import is_installed
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from uv import find_uv_bin

from .downloads import extract
from .driver_index import BUILTIN, CN, INSTALLABLE, NAMES, WHEELS
from .local_drivers import staged_domains

FLOW_DOMAINS = frozenset(FLOWS["integration"])


def _target(root, domain):
    return root / "driver-packages" / domain / WHEELS[domain][1]


# Upstream publishes only a source distribution for this exact HA pin.
_SOURCE = {
    "huawei-lte-api==1.11.0": (
        "huawei-lte-api @ https://files.pythonhosted.org/packages/"
        "8f/ce/5b97c866656fa0d706e69acf6a79635837538599f98761756590c65e4a37/"
        "huawei-lte-api-1.11.0.tar.gz#sha256=955f9f658a5ed117c20b4b94c32afc058d06f66f6e55cc1b58939531858e3ff9"
    )
}

_install_lock = Lock()


def _package_root(root):
    return root / "driver-packages" / f"ha-{HA_VERSION}-{sys.implementation.cache_tag}"


def _mount(path):
    if path.is_dir() and str(path) not in sys.path:
        sys.path.append(str(path))
        importlib.invalidate_caches()


def mount_wheels(root):
    for domain in WHEELS:
        _mount(_target(root, domain))
    for path in sorted(_package_root(root).glob("*")):
        if path.name in FLOW_DOMAINS:
            _mount(path)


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
        return {"status": "requires_dependencies", "missing": missing}
    return {"status": "installed"}


def _resolve(root, domain):
    # Only the bundled manifests choose package names. A model or custom
    # integration cannot supply requirements, indexes, or installer arguments.
    with _install_lock:
        result = plan(domain)
        if not (missing := result.get("missing")):
            return result
        for raw in missing:
            requirement = Requirement(raw)
            if requirement.url or not re.fullmatch(
                r"==[a-zA-Z0-9.+!_-]+", str(requirement.specifier)
            ):
                return {"status": "unpinned_dependency"}
        installed = {
            canonicalize_name(d.name): d.version
            for d in metadata.distributions()
            if d.name
        }
        if any(canonicalize_name(Requirement(r).name) in installed for r in missing):
            return {"status": "dependency_conflict"}
        target = _package_root(root) / domain
        if target.exists():
            return {"status": "dependency_conflict"}
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                dir=target.parent, prefix=".stage-"
            ) as tmp:
                stage = Path(tmp) / "packages"
                constraints = Path(tmp) / "constraints.txt"
                constraints.write_text(
                    "".join(f"{name}=={v}\n" for name, v in sorted(installed.items())),
                    encoding="utf-8",
                )
                builds = [
                    arg
                    for pin in missing
                    if pin in _SOURCE
                    for arg in ("--no-binary", Requirement(pin).name)
                ]
                subprocess.run(
                    [
                        find_uv_bin(),
                        "pip",
                        "install",
                        "--no-config",
                        "--python",
                        sys.executable,
                        "--target",
                        str(stage),
                        "--constraints",
                        str(constraints),
                        "--only-binary",
                        ":all:",
                        "--default-index",
                        "https://pypi.org/simple",
                        *builds,
                        *(_SOURCE.get(pin, pin) for pin in missing),
                    ],
                    env={
                        k: v for k, v in os.environ.items() if not k.startswith("UV_")
                    },
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=90,
                    check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                staged = {
                    canonicalize_name(d.name): d.version
                    for d in metadata.distributions(path=[str(stage)])
                }
                for raw in missing:
                    req = Requirement(raw)
                    v = staged.get(canonicalize_name(req.name))
                    if not v or v not in req.specifier:
                        return {"status": "verification_failed"}
                stage.rename(target)
        except subprocess.TimeoutExpired:
            return {"status": "download_timeout"}
        except subprocess.CalledProcessError:
            return {"status": "dependency_install_failed"}
        except OSError:
            return {"status": "download_or_storage_error"}
        _mount(target)
        return plan(domain)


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
        row["loadable"] = status not in ("requires_platform", "unsupported")
    if key in CN:
        row["loadable"] = status in ("installed", "loaded", "not_installed")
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
    for domain in (*CN, "wled"):
        status = plan(domain)["status"]
        catalog[domain] = (
            "not_installed" if status == "requires_dependencies" else status
        )
    for path in _package_root(root).glob("*"):
        if path.name in FLOW_DOMAINS and path.is_dir():
            catalog[path.name] = "installed"
    for key in WHEELS:
        if _target(root, key).is_dir():
            catalog[key] = "installed"
    for path in custom.glob("*/manifest.json"):
        domain = path.parent.name
        if re.fullmatch("[a-z][a-z0-9_]{0,63}", domain):
            catalog[domain] = "installed"
    for domain in staged_domains(root):
        catalog.setdefault(domain, "staged")
    return catalog


async def ensure_driver(hass, domain):
    """Resolve dependencies without starting a user configuration flow."""
    root = Path(hass.config.config_dir)
    if domain in FLOW_DOMAINS and domain not in WHEELS:
        if (root / "custom_components" / domain).exists():
            return {"status": "custom_override"}
        return await hass.async_add_executor_job(_resolve, root, domain)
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


@contextmanager
def exclusive_state(root):
    # The OS releases the lock even if a worker exits unexpectedly.
    with (root / ".world-link.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Cannot lock World-Link state. Stop its worker first.") from exc
        yield
