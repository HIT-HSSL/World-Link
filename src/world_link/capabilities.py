"""Explicit device contracts supplied by installed integrations, never by state data."""

import re
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from uuid import uuid4

from homeassistant.helpers import entity_registry
from jsonschema import Draft202012Validator

from .models import ToolEffect, validate_effect

CHANGED = "world_link_capabilities_changed"
_REGISTRY = "world_link.entity_capabilities"


@dataclass(frozen=True, slots=True)
class Action:
    """An integration operation. Mark it read_only only if it has no side effects."""

    title: str
    description: str
    handler: Callable[[dict], Awaitable[Mapping]]
    input_schema: dict
    output_schema: dict
    effect: ToolEffect = field(default="effectful", kw_only=True)

    def __post_init__(self):
        validate_effect(self.effect)


@dataclass(frozen=True, slots=True)
class Capabilities:
    state_fields: dict
    actions: dict[str, Action]
    generation: str


def registry(hass):
    return hass.data.setdefault(_REGISTRY, {})


def _check_schema(schema):
    def check(value):
        if isinstance(value, dict):
            if {"$ref", "$dynamicRef", "$recursiveRef"} & value.keys():
                raise ValueError("capability schemas must be self-contained and inline")
            for item in value.values():
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)

    check(schema)
    Draft202012Validator.check_schema(schema)


def register_capabilities(hass, entity, *, state_fields=None, actions=None):
    """Replace built-in defaults for this registry identity. Return an unload hook."""
    if entity_registry.async_get(hass).async_get(entity.entity_id) != entity:
        raise ValueError("expected a registered entity")
    key = (entity.domain, entity.platform, entity.unique_id)
    fields = deepcopy(dict(state_fields or {}))
    if "state" in fields:
        raise ValueError("state is reserved")
    _check_schema({"type": "object", "properties": fields})
    declared = {}
    for name, action in (actions or {}).items():
        if name == "get_state" or not re.fullmatch("[a-z][a-z0-9_]{0,63}", name):
            raise ValueError("invalid or reserved action name")
        if not (
            action.title.strip()
            and action.description.strip()
            and callable(action.handler)
        ):
            raise ValueError("action needs a title, description and handler")
        for schema in (action.input_schema, action.output_schema):
            _check_schema(schema)
            if (
                schema.get("type") != "object"
                or schema.get("additionalProperties") is not False
            ):
                raise ValueError("action needs closed object schemas")
        declared[name] = replace(
            action,
            input_schema=deepcopy(action.input_schema),
            output_schema=deepcopy(action.output_schema),
        )

    entries = registry(hass)
    spec = entries[key] = Capabilities(fields, declared, uuid4().hex)
    hass.bus.async_fire(CHANGED)

    def unregister():
        if entries.get(key) is spec:
            del entries[key]
            hass.bus.async_fire(CHANGED)

    return unregister
