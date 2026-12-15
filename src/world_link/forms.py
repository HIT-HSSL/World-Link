"""Public operator form descriptors. Never forward HA defaults or context."""

import re
from enum import StrEnum

import probatio
from homeassistant.helpers import config_validation as cv


class FieldType(StrEnum):
    TEXT = "text"
    PASSWORD = "password"
    NUMBER = "number"
    BOOLEAN = "boolean"
    SELECT = "select"
    MULTI_SELECT = "multi_select"
    QR_CODE = "qr_code"
    URL = "url"
    UNSUPPORTED = "unsupported"


def fields(schema):
    if schema is None:
        return []
    items = probatio.to_field_list(schema, custom_serializer=cv.custom_serializer)
    return [_field(item) for item in items]


def _field(item):
    key = item["name"]
    kind, spec = next(iter(item.get("selector", {}).items()), (item.get("type"), item))
    spec = spec or {}
    if kind == "text":
        kind = spec.get("type", "text")
    sensitive = bool(
        item.get("secret")
        or kind == "password"
        or re.search(
            r"password|passphrase|token|secret|api_key|(^|_)(pin|code)($|_)",
            key,
            re.IGNORECASE,
        )
    )
    field = {"key": key, "required": bool(item.get("required")), "sensitive": sensitive}
    if key == "ip_address" and item.get("default") == "auto":
        field["hint"] = "auto"
    if kind == "qr_code":
        field.update(type=FieldType.QR_CODE, data=spec["data"], sensitive=True)
    elif sensitive:
        field["type"] = FieldType.PASSWORD
    elif kind in ("select", "multi_select"):
        multi = kind == "multi_select" or spec.get("multiple")
        options = []
        for option in spec.get("options", []):
            if isinstance(option, dict):
                value = option["value"]
                label = option.get("label", value)
            elif isinstance(option, (tuple, list)):
                value, label = option
            else:
                value = label = option
            options.append({"value": value, "label": str(label)})
        field.update(
            type=FieldType.MULTI_SELECT if multi else FieldType.SELECT, options=options
        )
    elif kind in ("float", "integer", "number"):
        field.update(type=FieldType.NUMBER, integer=kind == "integer")
    elif kind == "boolean":
        field["type"] = FieldType.BOOLEAN
    elif kind == "url" or key == "url":
        field["type"] = FieldType.URL
    elif kind in ("text", "email", "string", "tel", "search"):
        field["type"] = FieldType.TEXT
    else:
        field["type"] = FieldType.UNSUPPORTED
    return field
