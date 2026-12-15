# World-Link

A headless connectivity layer for AI agents to discover and control physical devices.

World-Link embeds Home Assistant Core in a Python process. You can search the
integration catalog, run configuration flows, inspect device and entity registries,
call services and subscribe to state changes without opening the HA dashboard.

## Driver footprint

Midea remains built in. WLED is fetched on first load. Install
`python -m pip install ".[wled]"` to prepare it offline.

Stop the worker and pass the state directory used by `open_link`.
Preview the driver names and estimated bytes before applying changes.

```sh
python -m world_link.prune ./state
python -m world_link.prune ./state --keep wled
python -m world_link.prune ./state --keep wled --apply
```

Repeat `--keep` for additional drivers. Pruning preserves configured entries,
including disabled devices, and shared dependencies declared by retained
drivers. It only removes managed driver package directories for the current
runtime. The HA distribution, custom components, credentials and virtual
environment stay intact. The catalog remains searchable and a subsequent
load can download the missing packages again.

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
| airgradient, elgato, nanoleaf, broadlink, openrgb, hyperion, govee_light_local, lifx, fully_kiosk, heos, squeezebox, adguard | SHA-256 verified dependency download, component load and initial configuration flow |
| xiaomi_home | Optional external integration. Review the [upstream license](https://github.com/XiaoMi/ha_xiaomi_home/tree/v0.5.0) before downloading. Pairing has not been verified here. |

The `loadable` field identifies integrations enabled for loading. HA's generated configuration flow index enables explicit setup without
importing every component on startup. For an `unverified` entry with
`config_flow=true`, an explicit load checks bundled manifests and their
required dependencies. World-Link automatically installs missing, pinned requirements when
loading a driver or starting configuration. Startup and search stay offline.
The installer uses the worker's uv, constrains existing packages and stages
wheels under the managed state directory before activation. Huawei LTE has
one explicitly hash-pinned source distribution. Unpinned dependencies,
version conflicts and unsupported platform services return distinct statuses.
Callers supply only the integration domain. Loading does not pair a device.
Use `await link.configure("start", integration="wled")` to open a flow,
then pass its `flow_id` to `configure("submit", flow_id=..., input=...)`
or `configure("cancel", flow_id=...)`. Keep authorization responses private.

### Operator configuration API

Render the current step, then submit only the operator's answers. Menus
take `next_step_id`. Forms carry `fields` with `key`, `type`, `required` and
`sensitive`. Choices have `options` with typed values and display labels.
QR fields contain private `data` and take no input. Never log forms or answers.
For external steps open `authorization_url` privately. Poll progress via
`get` until the next step. Stop on `abort` or `create_entry` and cancel any
unfinished flow when leaving. Unknown selectors require a capable client.
The presence of a flow does not certify pairing or device control.

## Optional device integrations

Use `python -m pip install ".[cn]"` for offline preparation if desired.
Otherwise, the first load resolves the selected integration on demand.

| Domain | Configuration via `configure` |
| --- | --- |
| huawei_lte | Supply the local router URL and router credentials. Coverage is limited to compatible Huawei LTE routers and excludes Huawei Smart Life home automation. |
| roborock | Choose from the region field options (including `cn`), submit the account email as `username` and the selected `region`, then submit `code`. |
| tuya | Submit the app's `user_code`, render the returned `qr_code` field privately for scanning, then submit an empty form after confirmation. Never log the QR payload. |

Tests load all three HA components and exercise setup with simulated vendor
responses for verification codes and QR issuance.

## Messaging

Install with `python -m pip install ".[im]"` for QQ Bot and personal Weixin iLink.
These native World-Link connectors run in the same process and have their own
account lifecycle. They do not require a running Home Assistant instance.

```python
from pathlib import Path
from world_link.im import messaging

async def start_qq(directory: Path, on_message):
    accounts = messaging(directory)
    await accounts.start(on_message)
    try:
        challenge = await accounts.begin_auth({"platform": "qq"})
        return accounts, challenge
    except BaseException:
        await accounts.close()
        raise
```

Use `weixin` for Weixin. Poll `await accounts.auth_status(challenge)` and show
any QR challenge only to the account owner. The async message callback returns
a `DeviceEventReceipt` with the corresponding event ID after durable delivery.
Use `await accounts.close()` on shutdown. Never share account storage or
run two managers against the same directory. Automated tests use fake gateways.

## Development

Install both extras (`.[im,cn]`), `pytest` and `pytest-asyncio` alongside the package and run
`python -I -m pytest -q`. The test uses HA registries and a simulated light.
Physical device control requires separate hardware validation.

World-Link is derived from the headless device provider in
[World-Agent](https://github.com/HIT-HSSL/World-Agent). The SDK runs independently
of the agent, its resource namespace and its session infrastructure.
See [LICENSE](LICENSE) for the Apache License 2.0. Third-party integrations
retain their own licenses.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, driver requests and testing.
