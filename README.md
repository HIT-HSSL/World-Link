# World-Link

A headless connectivity layer for AI agents to discover and control physical devices.

World-Link embeds Home Assistant Core in a Python process. You can search the
integration catalog, run configuration flows, inspect device and entity registries,
call services and subscribe to state changes without opening the HA dashboard.

## Quick start

Use Python 3.14 in a dedicated virtual environment. From a checkout, run
`python -m pip install .` and save the following as `example.py`.

```python
import asyncio
from pathlib import Path
from world_link import open_link


async def main():
    async with open_link(Path(".world-link")) as link:
        print(await link.search("Midea"))
        print(await link.load("wled"))
        print((await link.fetch_inventory()).counts)


asyncio.run(main())
```

Run `python example.py`. Use one runtime per process. Core installs process-wide
hooks. Use a private, trusted state directory since it can contain credentials
and executable custom components. Run with `discovery=True` in a separate
directory to enable Zeroconf, SSDP and a loopback HTTP listener on port 18673.

## Integration coverage

Search reads the generated index in the installed Home Assistant release.
The initial release uses Core 2026.12.2 with its full Python package and a
reduced startup configuration. Weekly dependency checks propose upstream
updates for review. Check the pinned wheels and repeat the tests before merging.

| Domain | Local verification on Windows with Python 3.14 |
| --- | --- |
| midea, wled | Component loading and opening and cancelling setup |
| airgradient, elgato, nanoleaf | Download, SHA-256 verification and component loading |
| xiaomi_home | Optional external integration. Review the [upstream license](https://github.com/XiaoMi/ha_xiaomi_home/tree/v0.5.0) before downloading. Pairing has not been verified here. |

The `loadable` field identifies integrations enabled for loading. An
`unverified` result is searchable only. Loading does not pair a device.
Use `await link.configure("start", integration="wled")` to open a flow,
then pass its `flow_id` to `configure("submit", flow_id=..., input=...)`
or `configure("cancel", flow_id=...)`. Keep authorization responses private.

## Development

Install `pytest` and `pytest-asyncio` alongside the package and run
`python -I -m pytest -q`. The test uses HA registries and a simulated light.
Physical device control requires separate hardware validation.

World-Link is derived from the headless device provider in
[World-Agent](https://github.com/HIT-HSSL/World-Agent). The SDK runs independently
of the agent, its resource namespace and its session infrastructure.
See [LICENSE](LICENSE) for the Apache License 2.0. Third-party integrations
retain their own licenses.
