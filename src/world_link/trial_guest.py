"""Disposable guest. Run only inside the operator's trial boundary."""

import asyncio
import json
import os
import sys
from pathlib import Path


async def run(report):
    if os.geteuid() == 0 or not Path("/trial/fixture.py").is_file():
        raise RuntimeError("Missing isolation")
    sys.path.insert(0, "/trial")
    import fixture

    from world_link import open_link

    domain, source, expected = json.load(sys.stdin)

    def step(phase, name):
        report["phase"] = phase
        if expected[report["passed"]] != name:
            raise ValueError("Unexpected check")

    def passed():
        report["passed"] += 1

    report["phase"] = "fixture"
    async with fixture.simulator() as device:  # noqa: SIM117 - fixture startup precedes HA
        async with open_link(Path("/tmp/HA"), discovery=False, name="Trial") as link:
            step("install", "install")
            staged = await link.stage_driver(domain, source)
            reviewed = await link.review_driver(domain)
            if (
                staged["status"] != "staged"
                or reviewed["files"]["__init__.py"] != source
            ):
                raise ValueError
            inserted = await link.install_driver(domain, reviewed["digest"])
            if inserted["status"] != "loaded":
                raise RuntimeError
            passed()
            await fixture.exercise(link, device, step, passed)
            report["phase"] = "cleanup"
    if report["passed"] != len(expected):
        raise ValueError
    report["phase"] = "complete"


if __name__ == "__main__":
    result = {"phase": "boot", "passed": 0}
    output = os.dup(1)
    os.dup2(2, 1)
    try:
        asyncio.run(run(result))
    except Exception as exc:  # noqa: BLE001 - limit guest exceptions to named categories
        from world_link.trial import _ERRORS

        kind = type(exc).__name__
        result["error"] = kind if kind in _ERRORS else "Exception"
    os.write(output, (json.dumps(result) + "\n").encode())
