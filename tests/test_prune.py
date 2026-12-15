import json
import sys

import pytest
from homeassistant.const import __version__ as version

from world_link.prune import prune


def test_prune_preserves_configured_shared_and_requested_drivers(tmp_path):
    (tmp_path / "configuration.yaml").touch()
    storage = tmp_path / ".storage"
    storage.mkdir()
    config = storage / "core.config_entries"
    config.write_text(json.dumps({"data": {"entries": [{"domain": "wiz"}]}}))
    base = tmp_path / "driver-packages" / f"ha-{version}-{sys.implementation.cache_tag}"
    for domain in ("wiz", "tuya", "wled", "roborock"):
        info = base / domain / f"{domain}-1.dist-info"
        info.mkdir(parents=True)
        requires = "Requires-Dist: tuya\n" if domain == "wiz" else ""
        (info / "METADATA").write_text(f"Name: {domain}\nVersion: 1\n{requires}")
    preview = prune(tmp_path, keep=["roborock"])
    assert preview["drivers"] == ["wled"] and preview["bytes"] > 0
    assert (base / "wled").exists()
    with pytest.raises(ValueError):
        prune(tmp_path, keep=["typo"], apply=True)
    assert prune(tmp_path, keep=["roborock"], apply=True)["drivers"] == ["wled"]
    assert {p.name for p in base.iterdir()} == {"wiz", "tuya", "roborock"}
    assert not prune(tmp_path, keep=["roborock"])["drivers"]
