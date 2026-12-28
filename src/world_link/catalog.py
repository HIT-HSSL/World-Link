"""Device catalog and versioned dispatch for World-Link clients."""

from collections.abc import Mapping
from typing import Any

from .capabilities import registry
from .projection import LiveProjection
from .services import HAServiceDispatcher


class DeviceCatalog:
    def __init__(self, link):
        capabilities = registry(link.hass)
        self.projection = LiveProjection(link, capabilities=capabilities)
        self._dispatcher = HAServiceDispatcher(
            link, self.projection.mapping, capabilities=capabilities
        )

    async def refresh(self):
        await self.projection.refresh()

    def snapshot(self):
        snapshot = self.projection.snapshot()
        return {
            "snapshot": snapshot_payload(snapshot),
            "integrations": {
                key: device.integration for key, device in snapshot.devices.items()
            },
        }

    async def call(self, device_id, tool_name, arguments, *, revision):
        if revision != self.projection.snapshot().revision:
            raise RuntimeError("device catalog changed")
        return await self._dispatcher.call(device_id, tool_name, arguments)


def snapshot_payload(snapshot: Any) -> Mapping[str, object]:
    devices = []
    for device_id, device in sorted(snapshot.devices.items()):
        if not (device.tools or device.events):
            continue
        tools = []
        for name, tool in sorted(device.tools.items()):
            tools.append(
                {
                    "name": name,
                    "title": tool.title,
                    "description": tool.description,
                    "inputSchema": plain(tool.input_schema),
                    "outputSchema": plain(tool.output_schema),
                    "requiredGrants": sorted(tool.required_grants),
                    "fastPath": tool.fast_path,
                }
            )
        events = []
        for name, event in sorted(device.events.items()):
            events.append(
                {
                    "name": name,
                    "title": event.title,
                    "description": event.description,
                    "payloadSchema": plain(event.payload_schema),
                }
            )
        devices.append(
            {
                "id": device_id,
                "name": device.name,
                "description": device.description,
                "kind": device.kind,
                "availability": device.availability,
                "tools": tools,
                "events": events,
                "controls": [],
            }
        )
    return {"revision": snapshot.revision, "devices": devices}


def plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [plain(item) for item in value]
    return value
