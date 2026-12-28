"""Local Home Assistant integrations staged for explicit review and installation."""

import ast
import hashlib
import importlib
import json
import re
import tempfile
from pathlib import Path

from homeassistant import loader, setup

from .preflight import diagnostics

DOMAIN = re.compile(r"wa_[a-z][a-z0-9_]{0,47}")


def staged_domains(root):
    return [
        path.stem
        for path in (root / "driver-drafts").glob("wa_*.py")
        if DOMAIN.fullmatch(path.stem)
    ]


def _files(domain, source):
    if not isinstance(source, str) or len(source.encode()) > 32768:
        raise ValueError("Driver too large")
    tree = ast.parse(source)
    if not any(
        isinstance(fn, ast.AsyncFunctionDef) and fn.name == "async_setup"
        for fn in tree.body
    ):
        raise ValueError("Expected async_setup")
    compile(tree, "__init__.py", "exec")
    manifest = {
        "domain": domain,
        "name": domain,
        "version": "1.0.0",
        "codeowners": [],
        "requirements": [],
        "iot_class": "local_push",
        "integration_type": "device",
    }
    return tree, {
        "manifest.json": json.dumps(manifest, sort_keys=True),
        "__init__.py": source,
    }


def _prepare(root, action, domain, source, digest):
    if not isinstance(domain, str) or not DOMAIN.fullmatch(domain):
        return {"status": "invalid_domain"}
    draft = root / "driver-drafts" / (domain + ".py")
    target = root / "custom_components" / domain
    if target.exists():
        return {"status": "already_installed"}
    if action == "write":
        tree, _ = _files(domain, source)
        findings = diagnostics(tree)
        draft.parent.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=draft.parent) as tmp:
            new = Path(tmp) / draft.name
            new.write_bytes(source.encode())
            new.replace(draft)
        return {
            "status": "staged",
            "diagnostics": findings,
            "verified": False,
        }
    if not draft.is_file():
        return {"status": "not_staged"}
    tree, files = _files(domain, draft.read_bytes().decode())
    actual = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    if action == "review":
        return {
            "status": "staged",
            "files": files,
            "digest": actual,
            "diagnostics": diagnostics(tree),
        }
    if action != "insert" or digest != actual:
        return {"status": "review_required"}
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / domain
        stage.mkdir()
        for name, text in files.items():
            (stage / name).write_bytes(text.encode())
        stage.rename(target)
    return {"status": "installed"}


async def process(hass, action, domain, *, source="", digest=""):
    root = Path(hass.config.config_dir)
    try:
        result = await hass.async_add_executor_job(
            _prepare, root, action, domain, source, digest
        )
    except (SyntaxError, ValueError, RecursionError) as exc:
        # Never echo source lines or exception text containing user input.
        hint = "Check source size (32 KiB), nesting and async_setup(hass, config)."
        if isinstance(exc, SyntaxError):
            hint = "Fix Python syntax at the indicated line."
        return {
            "status": "invalid_source",
            "diagnostics": [
                {
                    "line": getattr(exc, "lineno", None),
                    "code": type(exc).__name__,
                    "hint": hint,
                }
            ],
        }
    if action == "write" and result["status"] == "staged":
        from .trial import verify

        trial = await verify(domain, source)
        result["trial"] = trial
        result["verified"] = trial["status"] == "passed"
    if action != "insert" or result["status"] != "installed":
        return result
    importlib.invalidate_caches()
    loader.async_clear_custom_components_cache(hass)
    if not await setup.async_setup_component(hass, domain, {domain: {}}):
        return {"status": "setup_failed"}
    marker = root / "custom_components" / domain / ".wa_enabled"
    await hass.async_add_executor_job(marker.touch)
    return {"status": "loaded"}


async def restore(hass):
    root = Path(hass.config.config_dir) / "custom_components"

    def enabled():
        return [
            p.parent.name
            for p in root.glob("wa_*/.wa_enabled")
            if DOMAIN.fullmatch(p.parent.name)
        ]

    for domain in await hass.async_add_executor_job(enabled):
        await setup.async_setup_component(hass, domain, {domain: {}})
