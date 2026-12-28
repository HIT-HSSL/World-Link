"""Exercise the public local-driver lifecycle against a private HA instance."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from world_link import open_link

ENTITY = "sensor.wa_local_test"


def test_local_driver_requires_review_of_current_source(tmp_path):
    # HA installs process-wide hooks. Use a fresh interpreter for each startup.
    env = {
        **os.environ,
        "WORLD_LINK_TRIAL_DIR": str(tmp_path / "no-profiles"),
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    for phase in ("install", "restart"):
        subprocess.run(
            [sys.executable, "-B", __file__, phase, str(tmp_path)],
            env=env,
            check=True,
            timeout=90,
        )


async def install(tmp_path):
    domain = "wa_local_test"
    source = (
        "async def async_setup(hass, config):\n"
        f"    hass.states.async_set({ENTITY!r}, 'ready')\n"
        "    return True\n"
    )
    async with open_link(tmp_path) as link:
        assert (await link.stage_driver("midea", source))["status"] == "invalid_domain"
        invalid = await link.stage_driver(domain, "if : # private draft")
        assert invalid["status"] == "invalid_source"
        assert invalid["diagnostics"][0]["line"] == 1
        assert "private draft" not in str(invalid)
        assert (await link.review_driver(domain))["status"] == "not_staged"

        draft = "raise RuntimeError('must not import a draft')\n" + source
        staged = await link.stage_driver(domain, draft)
        assert staged["status"] == "staged"
        assert staged["verified"] is False
        assert staged["trial"] == {"status": "unverified", "code": "no_profile"}
        assert (await link.search(domain))[domain]["status"] == "staged"
        assert domain not in await link.search("midea")
        assert (await link.load(domain))["status"] == "unsupported"
        first = await link.review_driver(domain)
        assert first["files"]["__init__.py"] == draft

        await link.stage_driver(domain, source)
        current = await link.review_driver(domain)
        assert current["files"]["__init__.py"] == source
        assert current["digest"] != first["digest"]
        stale = await link.install_driver(domain, first["digest"])
        assert stale["status"] == "review_required"
        assert all(row["entity_id"] != ENTITY for row in await link.get_states())

        result = await link.install_driver(domain, current["digest"])
        assert result["status"] == "loaded"
        assert (await link.search(domain))[domain]["status"] == "loaded"
        assert (await link.get_state(ENTITY))["state"] == "ready"
        assert (await link.stage_driver(domain, draft))["status"] == "already_installed"


async def restart(tmp_path):
    async with open_link(tmp_path) as restarted:
        assert all(row["entity_id"] != ENTITY for row in await restarted.get_states())
        await restarted.restore_drivers()
        assert (await restarted.get_state(ENTITY))["state"] == "ready"


if __name__ == "__main__":
    run_phase = {"install": install, "restart": restart}[sys.argv[1]]
    asyncio.run(run_phase(Path(sys.argv[2])))
