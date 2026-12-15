"""Offline cleanup of World-Link-managed driver packages."""

import argparse
import json
import shutil
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from . import drivers


def _caches(root):
    paths = {key: drivers._target(root, key) for key in drivers.WHEELS}
    base = drivers._package_root(root)
    for path in base.glob("*"):
        if path.name in drivers.FLOW_DOMAINS:
            paths[path.name] = path
    for domain, path in paths.items():
        if not path.is_dir():
            continue
        if path.resolve() != path or any(
            child.is_symlink() or child.is_junction() for child in path.rglob("*")
        ):
            raise ValueError(f"Unexpected link in driver cache for {domain}")
        packages = list(metadata.distributions(path=[str(path)]))
        if not packages or any(not package.name for package in packages):
            raise ValueError(f"Incomplete package metadata for {domain}")
        yield domain, (path, packages)


def _protected(root, keep, caches):
    domains = set(keep) | set(drivers.BUILTIN)
    config = root / ".storage" / "core.config_entries"
    if config.exists():
        entries = json.loads(config.read_bytes())["data"]["entries"]
        domains.update(entry["domain"] for entry in entries)
    requirements = []
    for file in (root / "custom_components").glob("*/manifest.json"):
        manifest = json.loads(file.read_bytes())
        domains.update(manifest.get("dependencies", []))
        requirements.extend(manifest.get("requirements", []))
    for domain in list(domains):
        if domain not in drivers.FLOW_DOMAINS:
            continue
        deps = drivers._requirements(domain)
        if deps is None:
            raise ValueError(f"Incomplete integration metadata for {domain}")
        packages, components = deps
        requirements.extend(packages)
        domains.update(components)

    # uv can reuse a package provided by a previously mounted driver.
    owners = {}
    for domain, (_, packages) in caches.items():
        for package in packages:
            owners.setdefault(canonicalize_name(package.name), set()).add(domain)
    pending = list(domains.intersection(caches))
    while pending or requirements:
        if pending:
            for package in caches[pending.pop()][1]:
                requirements.extend(package.requires or ())
        else:
            name = canonicalize_name(Requirement(requirements.pop()).name)
            for owner in owners.get(name, set()) - domains:
                domains.add(owner)
                pending.append(owner)
    return domains


def prune(directory: Path, *, keep=(), apply=False):
    """Preview or remove unused driver caches while the worker is stopped."""
    root = directory.resolve(strict=True)
    if not (root / "configuration.yaml").is_file():
        raise ValueError("Expected a World-Link state directory")
    unknown = set(keep) - drivers.FLOW_DOMAINS - drivers.WHEELS.keys() - {"xiaomi_home"}
    if unknown:
        raise ValueError(f"Unknown drivers: {sorted(unknown)}")
    with drivers.exclusive_state(root):
        caches = dict(_caches(root))
        protected = _protected(root, keep, caches)
        candidates = sorted(caches.keys() - protected)
        size = sum(
            f.stat().st_size
            for domain in candidates
            for f in caches[domain][0].rglob("*")
            if f.is_file()
        )
        if apply:
            for domain in candidates:
                shutil.rmtree(caches[domain][0])
        return {"applied": apply, "drivers": candidates, "bytes": size}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--keep", action="append", default=[])
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    try:
        print(json.dumps(prune(**vars(options))))
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.error(str(exc))
