# World-Link

A headless connectivity layer for AI agents to discover and control physical devices.

World-Link embeds Home Assistant Core in a Python process. You can search the
integration catalog, run configuration flows, inspect device and entity registries,
call services and subscribe to state changes without opening the HA dashboard.

## Device capabilities

Use `async with link.open_devices(push) as catalog` to receive a versioned
device catalog. The callback receives `devices/changed` and `devices/event`.
After a change, read `catalog.snapshot()` again. Its `snapshot` contains the
revision and device contracts, and `integrations` maps IDs to their sources.
Invoke an advertised action with
`await catalog.call(device_id, name, args, revision=snapshot["revision"])`.
Each tool advertises its `effect`, independently of the `fastPath` hint.
The caller enforces its own authorization and approval policy before dispatch.

An installed integration can declare capabilities for a registered HA entity
of any domain. For example, inside setup, given an entity registry entry
`entry` and a device client `meter`:

```python
from world_link import Action, register_capabilities

async def sample(args):
    value = await meter.measure(args["nm"])
    hass.states.async_set(entry.entity_id, "ready", {"reading": value})
    return {"reading": value}

def fields(name, schema):
    return {"type": "object", "properties": {name: schema},
            "required": [name], "additionalProperties": False}

number = {"type": "number"}
unregister = register_capabilities(
    hass, entry,
    state_fields={"reading": number},
    actions={"sample": Action(
        "Sample", "Measure at a wavelength in nm", sample,
        fields("nm", {"type": "integer", "minimum": 1}), fields("reading", number),
    )},
)
```

Publish initial state with HA and call `unregister()` on unload. Declarations
replace the entity's built-in HA defaults. The primary entity supplies
`get_state` and `state_changed`, exposing the state string and only listed
attributes. The `get_state` tool has effect `read_only`. Every custom action
defaults to `effectful`. Set `effect="read_only"` on an `Action` only when
it has no side effects. For example, reading a cached value qualifies, while
starting a new measurement changes device state. Each async handler receives
a single dictionary. Use closed, inline JSON object schemas for its arguments
and result. Handlers stay in the integration process.
World-Link rejects stale revisions and checks input and output. A driver
must register again at setup after restart.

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
Use `config_flow` to decide whether to offer configuration. The `setup`
hint distinguishes host entry, OAuth and standard configuration flows.

### Operator configuration API

Use `await link.configure("start", integration="wled")` to open a flow.
When operating on a specific integration, pass its domain on every request.
For example, `await link.configure("list", integration="wled")` returns only
WLED flows. Calls to `get`, `submit` and `cancel` with `integration="wled"`
and a `flow_id` from another integration are rejected before the flow changes.
An operator managing all allowed integrations can omit `integration` after
starting the flow.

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

## Local driver trials

Use the public API on the object returned by `open_link`. The host application
controls who may stage, inspect or activate a local integration. No agent
runtime is required.

| Call | Result |
| --- | --- |
| `await link.stage_driver(domain, source)` | Store a valid single Python module and report diagnostics, trial status and verification. |
| `await link.search(domain)` | Find a staged, installed or loaded integration without running a draft. |
| `await link.review_driver(domain)` | Read the generated manifest, exact source and installation digest. |
| `await link.install_driver(domain, reviewed_digest)` | Activate the reviewed files. An obsolete digest returns `review_required`. |
| `await link.restore_drivers()` | Explicitly restore successfully activated local integrations after restart. |

Use a domain starting with `wa_` followed by a lowercase letter and up to 47
lowercase letters, digits or underscores. The UTF-8 source must fit in 32 KiB
and define `async def async_setup(hass, config)`. No dependencies are installed.
Installed components are never overwritten. Keep the managed state private.
Existing `driver-drafts` and `custom_components` directories retain their format.

Staging never executes a draft in the live runtime. Without a trusted profile,
`trial.code` is `no_profile` and `verified` is false. On an appropriately
configured Linux host, staging automatically runs an isolated functional test.
The trial reports `passed`, `failed` or `unverified`. A failed check can include
`phase`, `failed_check`, an exception category and an operator-supplied hint.
The trial's `source_sha256` identifies the tested source. The separate digest
from review covers both files.

### Operator profiles

Use a dedicated self-contained Python environment and a Linux system manager
with systemd. The launcher must already have root privileges. The test service
uses a dynamic unprivileged user, a separate root and private devices and
network. Only use a runtime tree free of sensitive data. A 150-second deadline
applies. Isolation or startup errors leave the source unverified.

Use `/etc/world-link/driver-trials` or set `WORLD_LINK_TRIAL_DIR` to an absolute
operator-controlled directory. The directory and both profile files must be
root-owned, non-symlinks and not writable by other users. Keep ancestors
protected. The mounted Python module and runtime files must be readable by
the service user. Keep credentials and production addresses out of profiles.

For a domain such as `wa_lab_sensor`, supply these two files.

* `wa_lab_sensor.json` holds an ordered object of check names and hints, starting
  with `install`. For example, use
  `{"install":"Check async_setup","read":"Publish sensor.lab with value 21"}`.
* `wa_lab_sensor.py` supplies an async context manager and the functional test.
  The disposable guest stages, reviews and installs the draft in a fresh
  directory before calling the test. A minimal profile follows.

```python
from contextlib import asynccontextmanager


@asynccontextmanager
async def simulator():
    yield "21"


async def exercise(link, expected, step, passed):
    step("readback", "read")
    if (await link.get_state("sensor.lab"))["state"] != expected:
        raise AssertionError
    passed()
```

The driver and the assertions share an interpreter. A pass provides functional
evidence only. Review the actual files independently before installation.
Installation runs code in the live host with its privileges. Keep installation
and restoration restricted to trusted operators.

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
