"""Non-executing checks for single-file Home Assistant drafts."""

import ast


def diagnostics(tree):
    """Advisory findings only. Never import the draft or its dependencies."""
    imports = {
        item.asname or item.name: item.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("homeassistant.")
        for item in node.names
    }
    findings = []

    def warn(node, code, hint):
        if len(findings) < 12:
            findings.append({"line": node.lineno, "code": code, "hint": hint})

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = imports.get(node.func.id)
            if name == "DataUpdateCoordinator" and not any(
                kw.arg in (None, "config_entry") for kw in node.keywords
            ):
                warn(
                    node,
                    "config_entry",
                    "In async_setup without a config entry, pass config_entry=None explicitly.",
                )
            if name == "EntityComponent":
                warn(
                    node,
                    "platform_services",
                    "A private EntityComponent does not register platform services. Load the platform with async_setup_component and add entities to its registered component.",
                )
            if name == "async_track_time_interval" and len(node.args) >= 2:
                callback = node.args[1]
                if isinstance(callback, ast.Lambda) and any(
                    isinstance(part, ast.Attribute) and part.attr == "async_create_task"
                    for part in ast.walk(callback)
                ):
                    warn(
                        callback,
                        "poll_thread",
                        "Use an async callback accepting the timestamp and await the refresh on the event loop.",
                    )
        if not isinstance(node, ast.ClassDef) or not any(
            isinstance(b, ast.Name) and imports.get(b.id) == "FanEntity"
            for b in node.bases
        ):
            continue
        methods = {m.name: m for m in node.body if isinstance(m, ast.AsyncFunctionDef)}
        turn_on = methods.get("async_turn_on")
        if (
            turn_on
            and not turn_on.args.vararg
            and len(turn_on.args.posonlyargs + turn_on.args.args) < 3
        ):
            warn(
                turn_on,
                "service_signature",
                "Accept async_turn_on(self, percentage=None, preset_mode=None, **kwargs). HA passes both arguments positionally.",
            )
        for field in node.body:
            if not isinstance(field, ast.Assign) or not any(
                isinstance(t, ast.Name) and t.id == "_attr_supported_features"
                for t in field.targets
            ):
                continue
            flags = {
                a.attr for a in ast.walk(field.value) if isinstance(a, ast.Attribute)
            }
            for flag in ("TURN_ON", "TURN_OFF", "SET_SPEED"):
                method = (
                    "async_set_percentage"
                    if flag == "SET_SPEED"
                    else "async_" + flag.lower()
                )
                if flags and method in methods and flag not in flags:
                    warn(
                        field,
                        "service_feature",
                        f"Declare FanEntityFeature.{flag} to expose {method}.",
                    )
    return findings
