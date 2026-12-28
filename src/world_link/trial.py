"""Run operator-defined device checks away from the live HA instance."""

import asyncio
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

_PHASES = (
    "boot",
    "fixture",
    "install",
    "inventory",
    "service",
    "readback",
    "offline",
    "reconnect",
    "cleanup",
)
_ERRORS = (
    "TypeError",
    "ValueError",
    "TimeoutError",
    "ServiceNotFound",
    "HomeAssistantError",
    "AssertionError",
    "RuntimeError",
    "ImportError",
    "KeyError",
    "OSError",
    "Exception",
)
_TIMEOUT = 150


def _failure(code):
    return {"status": "unverified", "code": code}


def _decode(raw, checks):
    # The guest is untrusted. Only reflect labels and hints from the operator.
    try:
        data = json.loads(raw)
        phase = data["phase"]
        count = data["passed"]
        if type(count) is not int or not 0 <= count <= len(checks):
            raise ValueError
        if phase == "complete" and count == len(checks) and "error" not in data:
            return {"status": "passed", "checks": list(checks)}
        if phase not in _PHASES or data["error"] not in _ERRORS:
            raise ValueError
        if phase in ("boot", "fixture", "cleanup"):
            return _failure(phase + "_failed")
        failure = {
            "status": "failed",
            "phase": phase,
            "error": data["error"],
            "checks": list(checks)[:count],
        }
        if count < len(checks):
            key = list(checks)[count]
            failure.update(failed_check=key, hint=checks[key])
        return failure
    except KeyError, TypeError, ValueError, RecursionError:
        return _failure("invalid_guest_response")


def _profile(domain):
    # Never take a runner, profile or path from the model or device arguments.
    root = Path(os.environ.get("WORLD_LINK_TRIAL_DIR", "/etc/world-link/driver-trials"))
    spec = root / (domain + ".json")
    fixture = root / (domain + ".py")
    if not spec.is_file():
        return None
    # Permit a root-owned sticky /tmp above a private lab, never a mutable parent.
    for parent in root.parents:
        st = parent.stat()
        if (
            parent.is_symlink()
            or st.st_uid
            or (st.st_mode & 0o022 and not st.st_mode & 0o1000)
        ):
            raise ValueError("Unsafe profile parent")
    if not fixture.is_file():
        raise ValueError("Missing fixture")
    for item in (root, spec, fixture):
        if (
            not item.is_absolute()
            or item.is_symlink()
            or item.stat().st_uid != 0
            or item.stat().st_mode & 0o022
        ):
            raise ValueError("Unsafe trial profile")
    checks = json.loads(spec.read_bytes())
    if (
        not isinstance(checks, dict)
        or not 1 <= len(checks) <= 64
        or next(iter(checks)) != "install"
        or not all(
            re.fullmatch("[a-z0-9_]{1,48}", key)
            and isinstance(hint, str)
            and len(hint) <= 256
            for key, hint in checks.items()
        )
    ):
        raise ValueError("Invalid trial profile")
    return fixture, checks


async def verify(domain, source):
    if not re.fullmatch("wa_[a-z][a-z0-9_]{0,47}", domain):
        return _failure("invalid_domain")
    try:
        profile = await asyncio.to_thread(_profile, domain)
        if profile is None:
            return _failure("no_profile")
        if sys.platform != "linux" or os.geteuid() != 0:
            return _failure("isolation_unavailable")
        fixture, checks = profile
        directory = await asyncio.to_thread(
            tempfile.TemporaryDirectory, prefix="wl-trial-"
        )
        try:
            await asyncio.to_thread(os.chmod, directory.name, 0o755)
            result = await _isolated(directory.name, fixture, checks, domain, source)
        finally:
            await asyncio.to_thread(directory.cleanup)
    except ValueError, OSError, RecursionError:
        return _failure("trial_unavailable")
    result["source_sha256"] = hashlib.sha256(source.encode()).hexdigest()
    return result


async def _isolated(root, fixture, checks, domain, source):
    python = Path(sys.executable).absolute()
    runtime = python.parent.parent
    package = Path(__file__).resolve().parent
    mounts = [
        "/usr/bin/env",
        "/usr/lib",
        "/usr/share/zoneinfo",
        "/usr/lib:/lib",
        "-/usr/lib64:/lib64",
        f"{runtime}/bin:/runtime/bin",
        f"{runtime}/lib:/runtime/lib",
        f"{package}:/trial/world_link",
        f"{fixture}:/trial/fixture.py",
    ]
    if any(any(c.isspace() or c in "%\\" for c in m) for m in mounts) or any(
        ":" in str(path) for path in (runtime, package, fixture, root)
    ):
        return _failure("invalid_mount")
    properties = [
        f"RootDirectory={root}",
        "MountAPIVFS=yes",
        "DynamicUser=yes",
        "ProtectProc=invisible",
        "PrivateNetwork=yes",
        "PrivateDevices=yes",
        "PrivateIPC=yes",
        "NoNewPrivileges=yes",
        "CapabilityBoundingSet=",
        "ProtectHome=yes",
        "ProtectSystem=strict",
        "ProtectKernelTunables=yes",
        "ProtectControlGroups=yes",
        "RestrictNamespaces=yes",
        "RestrictSUIDSGID=yes",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK",
        "TemporaryFileSystem=/tmp:size=96M,mode=1777",
        "MemoryMax=640M",
        "TasksMax=48",
        "LimitCORE=0",
        "CPUQuota=100%",
        "TimeoutStopSec=3",
        f"RuntimeMaxSec={_TIMEOUT + 5}",
        "BindReadOnlyPaths=" + " ".join(mounts),
    ]
    unit = "wl-trial-" + os.urandom(12).hex()
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/systemd-run",
        "--pipe",
        "--wait",
        "--quiet",
        "--collect",
        "--unit=" + unit,
        *("--property=" + prop for prop in properties),
        "/usr/bin/env",
        "HOME=/tmp",
        "/runtime/bin/" + python.name,
        "-I",
        "-B",
        "/trial/world_link/trial_guest.py",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=8192,
    )
    try:
        async with asyncio.timeout(_TIMEOUT):
            proc.stdin.write(json.dumps([domain, source, list(checks)]).encode())
            await proc.stdin.drain()
            proc.stdin.close()
            line = await proc.stdout.readline()
            if await proc.stdout.read(1) or await proc.wait():
                return _failure("isolation_failed")
            return _decode(line, checks)
    except TimeoutError:
        return _failure("trial_timeout")
    except ValueError, BrokenPipeError, ConnectionResetError:
        return _failure("invalid_guest_response")
    finally:
        if proc.returncode is None:
            # Bound cleanup even for malformed output or a stalled service manager.
            # RuntimeMaxSec still applies if this process is cancelled or lost.
            try:
                stop = await asyncio.create_subprocess_exec(
                    "/usr/bin/systemctl",
                    "stop",
                    unit,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=8)
                except TimeoutError:
                    stop.kill()
                    await stop.wait()
            finally:
                if proc.returncode is None:
                    proc.kill()
                # A full StreamReader pauses the pipe and would stall wait().
                async with asyncio.timeout(5):
                    while await proc.stdout.read(8192):
                        pass
                    await proc.wait()
