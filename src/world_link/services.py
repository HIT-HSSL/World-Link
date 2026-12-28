"""Execute reviewed physical-device tools through Home Assistant services."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from . import ha_defaults as defaults
from .mapping import CompiledMapping
from .models import MappedTool


class HAServiceClient(Protocol):
    async def get_state(self, entity_id: str) -> Mapping[str, Any]: ...

    async def call_service(
        self,
        domain: str,
        service: str,
        target: dict[str, str],
        data: dict[str, object],
    ) -> None: ...


class HAServiceDispatcher:
    def __init__(
        self,
        client: HAServiceClient,
        mapping: Callable[[], CompiledMapping],
        *,
        capabilities=None,
    ) -> None:
        self._client = client
        self._capabilities = capabilities
        self._mapping = mapping

    async def call(
        self, device_id: str, tool_name: str, arguments: Mapping[str, object]
    ) -> Mapping[str, object]:
        try:
            tool = self._mapping().devices[device_id].tools[tool_name]
        except KeyError as error:
            raise LookupError(
                f"unknown device tool: {device_id}:{tool_name}"
            ) from error
        _validate(tool.input_schema, arguments, "device tool arguments")
        state = await self._client.get_state(tool.entity_id)
        if state.get("state") in {None, "unknown", "unavailable"}:
            raise RuntimeError("device is unavailable")
        key = (tool.domain, tool.source.platform, tool.source.unique_id)
        spec = (self._capabilities or {}).get(key)
        if tool.generation != (spec.generation if spec else None):
            raise RuntimeError("device capabilities changed")
        if spec is not None and tool.operation != "get_state":
            result = await spec.actions[tool.operation].handler(_plain(arguments))
            _validate(tool.output_schema, result, "device tool result")
            return _plain(result)
        if tool.operation == "get_state":
            return read_device_state(tool, state)
        service, data = defaults.service_call(tool, arguments)
        await self._client.call_service(
            tool.domain, service, {"entity_id": tool.entity_id}, data
        )
        result = {"accepted": True}
        _validate(tool.output_schema, result, "device tool result")
        return result


def read_device_state(tool: MappedTool, state: Mapping[str, Any]) -> dict[str, object]:
    fields = tool.output_schema["properties"]
    if tool.generation is None:
        observed = defaults.read_state(tool, state)
    else:
        attrs = state.get("attributes")
        observed = dict(attrs) if isinstance(attrs, Mapping) else {}
        observed["state"] = str(state.get("state"))
    result = {key: value for key, value in observed.items() if key in fields}
    _validate(tool.output_schema, result, "device state")
    return result


def _validate(schema: Mapping[str, object], value: object, label: str) -> None:
    errors = sorted(
        Draft202012Validator(_plain(schema)).iter_errors(_plain(value)),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        raise ValueError(f"invalid {label}: {errors[0].message}")


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


__all__ = ("HAServiceClient", "HAServiceDispatcher", "read_device_state")
