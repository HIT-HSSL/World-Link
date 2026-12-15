"""Install the pinned upstream release only on explicit request."""

import importlib
import json
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path

from .downloads import extract

DOMAIN = "xiaomi_home"
VERSION = "v0.5.0"
ASSET = "https://api.github.com/repos/XiaoMi/ha_xiaomi_home/releases/assets/594724157"
DIGEST = "fa093245846a1118c4b1d751dbe1e6298ceeccc66734ac830c062091e09496e3"
WHEELS = {
    "ha_ffmpeg-3.2.2-py3-none-any.whl": (
        "https://files.pythonhosted.org/packages/45/66/7863e5a3713bb71c02f050f14a751b02e7a2d50eaf2109c96a1202e65d8b/ha_ffmpeg-3.2.2-py3-none-any.whl",
        "4fd4a4f4cdaf3243d2737942f3f41f141e4437d2af1167655815dc03283b1652",
    ),
    "paho_mqtt-2.1.0-py3-none-any.whl": (
        "https://files.pythonhosted.org/packages/c4/cb/00451c3cf31790287768bb12c6bec834f5d292eaf3022afc88e14b8afc94/paho_mqtt-2.1.0-py3-none-any.whl",
        "6db9ba9b34ed5bc6b6e3812718c7e06e2fd7444540df2455d2c51bd58808feee",
    ),
    "construct-2.10.70-py3-none-any.whl": (
        "https://files.pythonhosted.org/packages/b2/fb/08b3f4bf05da99aba8ffea52a558758def16e8516bc75ca94ff73587e7d3/construct-2.10.70-py3-none-any.whl",
        "c80be81ef595a1a821ec69dc16099550ed22197615f4320b57cc9ce2a672cb30",
    ),
    "numpy-2.4.2-cp314-cp314-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl": (
        "https://files.pythonhosted.org/packages/09/63/c66418c2e0268a31a4cf8a8b512685748200f8e8e8ec6c507ce14e773529/numpy-2.4.2-cp314-cp314-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl",
        "d30291931c915b2ab5717c2974bb95ee891a1cf22ebc16a8006bd59cd210d40a",
    ),
    "numpy-2.4.2-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl": (
        "https://files.pythonhosted.org/packages/5d/6c/7f237821c9642fb2a04d2f1e88b4295677144ca93285fd76eff3bcba858d/numpy-2.4.2-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
        "bba37bc29d4d85761deed3954a1bc62be7cf462b9510b51d367b769a8c8df325",
    ),
    "numpy-2.4.2-cp314-cp314-win_amd64.whl": (
        "https://files.pythonhosted.org/packages/05/cb/eff72a91b2efdd1bc98b3b8759f6a1654aa87612fc86e3d87d6fe4f948c4/numpy-2.4.2-cp314-cp314-win_amd64.whl",
        "068cdb2d0d644cdb45670810894f6a0600797a69c05f1ac478e8d31670b8ee75",
    ),
}


def _install(target):
    platform = sysconfig.get_platform().replace("-", "_")
    if platform.startswith("linux_"):
        platform = platform.removeprefix("linux_")
    selected = [
        v
        for name, v in WHEELS.items()
        if name.endswith(("none-any.whl", platform + ".whl"))
    ]
    if len(selected) != 4 or sys.version_info[:2] != (3, 14):
        return "unsupported_platform"
    # HA scans custom_components. Stage beside it so partial downloads never load.
    with tempfile.TemporaryDirectory(dir=target.parent.parent) as tmp:
        stage = Path(tmp) / DOMAIN
        extract(ASSET, DIGEST, stage)
        manifest = json.loads((stage / "manifest.json").read_text(encoding="utf8"))
        if manifest["domain"] != DOMAIN or manifest["version"] != VERSION:
            raise ValueError("Unexpected component")
        for url, digest in selected:
            extract(url, digest, stage / "vendor")
        (stage / ".world-link").write_text(DIGEST)
        target.parent.mkdir(exist_ok=True)
        stage.rename(target)
    return "installed"


def expose_dependencies(target):
    vendor = str(target / "vendor")
    if vendor not in sys.path and (target / ".world-link").is_file():
        sys.path.append(vendor)
        importlib.invalidate_caches()


async def connect(hass, action, integration):
    from homeassistant import loader
    from homeassistant.config_entries import ConfigEntryState

    if integration != DOMAIN or action not in ("status", "install"):
        raise ValueError("Unsupported integration operation")
    target = Path(hass.config.path("custom_components", DOMAIN))
    entries = hass.config_entries.async_entries(DOMAIN)
    if entries:
        return {
            "status": "loaded"
            if any(e.state is ConfigEntryState.LOADED for e in entries)
            else "configured_offline"
        }
    if await hass.async_add_executor_job(target.exists):
        return {
            "status": "installed"
            if await hass.async_add_executor_job((target / "manifest.json").is_file)
            else "incomplete"
        }
    if action == "status":
        return {"status": "not_installed"}
    try:
        status = await hass.async_add_executor_job(_install, target)
    except ValueError, zipfile.BadZipFile, KeyError:
        return {"status": "verification_failed"}
    except OSError:
        return {"status": "download_or_storage_error"}
    if status == "installed":
        await hass.async_add_executor_job(expose_dependencies, target)
        loader.async_clear_custom_components_cache(hass)
    return {"status": status}
