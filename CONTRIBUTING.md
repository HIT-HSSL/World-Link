# Contributing to World-Link

World-Link connects applications to devices through headless Home Assistant.
Keep device discovery, configuration flows, dependency resolution and device
events here. WorldAgent owns VRES permissions and user interfaces.

## Run the checks

Use a dedicated Python 3.14 environment. From the repository root, run

```sh
python -m pip install -e ".[im,cn,wled]" pytest pytest-asyncio ruff
python -m pytest -q
python -m ruff check src tests
```

The extras prepare offline fixtures for CI. For changes to dependency loading,
also install the base package in a fresh environment. Verify that search works
offline and that only explicitly loading or configuring a driver fetches
packages. Run pruning checks in a temporary state directory.

## Propose a driver

1. Search the catalog and existing issues for the domain. Link the upstream
   integration, its license and the supported hardware in the driver request.
2. Prefer an existing HA integration. Keep optional packages out of the base
   install. Document exact requirements and the source of downloaded code.
3. Exercise setup and cancellation using simulated vendor responses. Include
   a failure case and check that one flow cannot expose another user's data.
4. Document which stages you tested. Distinguish catalog discovery, component
   loading, account authorization, state reads and physical control. Use only
   your own authorized test hardware and restore its original state.

## Submit changes

Open a focused pull request with the commands you ran and the results.
Describe any change to public API fields, dependencies or stored data.
Include a regression test for a bug fix. Never publish QR codes, credentials,
private device identifiers, messages or unredacted logs in issues or fixtures.
See [LICENSE](LICENSE) for the project terms. Preserve third-party notices.
