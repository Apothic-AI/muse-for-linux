"""Muse -> machine device commands, mirroring the gadget SDK.

When Muse drives a paired gadget it may invoke ``system.run``,
``file.read``, ``file.write`` and ``device.health`` on that machine
(``Executor.run`` in ``musegadget/executor.py``, ``fileops`` in
``musegadget/fileops.py``). muse-core exposes the same four commands as ACP
extensions so the TUI — and Muse itself, via the Link — can invoke them on
this machine.

Where the real ``musegadget`` package is importable its implementation is
used verbatim (``Executor`` / ``fileops`` / ``device_health``); otherwise a
local implementation with identical semantics is used, so the mock
transport still exercises the real rules:

* ``file.read`` / ``file.write`` work in 64 KiB chunks (``MAX_CHUNK_BYTES``).
  Writes are partial until a ``final`` chunk arrives, then verified against
  an optional sha256 and published atomically.
* ``system.run`` runs ``/bin/bash -c <command>`` with a timeout.
* At most 4 commands run at once (SDK ``MAX_CONCURRENT_INVOKES = 4``).
* ``device.health`` reports uptime, load, memory, disk and temperature.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import shutil
import socket
import stat
import subprocess
import sys
import time

MAX_CHUNK_BYTES = 64 * 1024
MAX_CONCURRENT_COMMANDS = 4


class DeviceError(Exception):
    """A device command failed (bad params, missing file, ...)."""


#: Keys every device.* extension reply carries, whichever branch ran.
ENVELOPE_KEYS = ("ok", "method", "payload", "error")


def _compat(method: str, payload: dict) -> dict:
    """The extra flat keys today's ACP clients read from a reply.

    Computed from the payload, so the SDK branch and the local fallback answer
    with the same keys. Removed once the TUI tranche against the normalised
    shape lands (the follow-up bead filed with swarm-erj.10).
    """
    if method == "device.file_read":
        eof = bool(payload.get("eof", True))
        return {"has_more": not eof, "final": eof,
                "sha256": payload.get("sha256")}
    if method == "device.file_write":
        complete = bool(payload.get("complete", False))
        return {"has_more": not complete, "final": complete,
                "sha256": payload.get("sha256")}
    if method == "device.system_run":
        return {"stdout": payload.get("stdout", ""),
                "exit_code": payload.get("exit_code")}
    return {}


def envelope(method: str, result: dict | None = None, *,
             error: str | None = None) -> dict:
    """One schema for every device.* extension reply.

    ``{"ok": bool, "method": str, "payload": dict, "error": str | None}``

    ``ok``       the command succeeded;
    ``method``   the SDK-style command name, e.g. ``device.file_read``;
    ``payload``  the command's own fields, always an object (empty on
                 failure), the same shape whichever branch ran;
    ``error``    a human-readable failure string, or None.

    The SDK branch already answers ``{"ok", "payload" | "error"}`` and the
    local fallback answers a flat dict, so both are normalised here — in one
    wrapper, not by repeating dict literals per branch — and the local
    fallback emits exactly the SDK's key set.

    The payload's fields are also hoisted to the top level, plus the per-method
    keys in :func:`_compat`, because today's clients read them there. That
    hoist is compatibility scaffolding and goes away with the flat keys.
    """
    result = dict(result or {})
    if "payload" in result:  # SDK executor envelope: {"ok", "payload"|"error"}
        payload = dict(result.get("payload") or {})
    else:                    # local fallback: a flat dict of the fields
        payload = {k: v for k, v in result.items() if k not in ENVELOPE_KEYS}
    ok = bool(result.get("ok", True))
    failure = result.get("error")
    if error is not None:
        ok, failure = False, error
    reply = {
        "ok": ok,
        "method": method,
        "payload": payload,
        "error": None if ok else str(failure or f"{method} failed"),
    }
    # Compatibility hoist: payload fields flat, then the older per-method keys.
    reply.update(payload)
    reply.update(_compat(method, payload))
    return reply


def _gadget_src() -> str:
    return os.environ.get(
        "MUSE_GADGET_SDK_SRC",
        os.path.expanduser("~/Code/muse-gadget-sdk/linux/src"),
    )


def _try_import_musegadget():
    src = _gadget_src()
    if src not in sys.path and os.path.isdir(os.path.join(src, "musegadget")):
        sys.path.insert(0, src)
    try:
        from musegadget import executor as _executor  # noqa: F401
        from musegadget import fileops as _fileops  # noqa: F401
        return _executor, _fileops
    except ImportError:
        return None, None


class DeviceCommands:
    """The four gadget commands, plus local CLI passthroughs."""

    def __init__(self) -> None:
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_COMMANDS)
        self._executor, self._fileops = _try_import_musegadget()
        self._sdk = self._executor is not None

    @property
    def uses_sdk(self) -> bool:
        """True when the real musegadget implementation is in use."""
        return self._sdk

    # -- the four gadget commands ----------------------------------------
    async def system_run(self, command: str, cwd: str | None = None,
                         timeout_ms: int | None = None) -> dict:
        if not isinstance(command, str) or not command.strip():
            raise DeviceError("command is required")
        timeout_s = min((timeout_ms or 30_000) / 1000, 600)
        async with self._slots:
            if self._sdk:
                result = await asyncio.to_thread(
                    self._executor.Executor.run,
                    _sdk_executor(), "system.run",
                    {"command": command, "cwd": cwd or os.path.expanduser("~"),
                     "timeout_ms": timeout_ms}, timeout_ms)
                return result
            started = time.monotonic()
            try:
                proc = await asyncio.create_subprocess_exec(
                    "/bin/bash", "-c", command,
                    cwd=cwd or os.path.expanduser("~"),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout_s)
                timed_out = False
            except asyncio.TimeoutError:
                proc.kill()
                stdout, stderr = await proc.communicate()
                timed_out = True
            # Same key set as Executor.system_run in the SDK.
            return {"ok": not timed_out and proc.returncode == 0,
                    "stdout": _clip(stdout), "stderr": _clip(stderr),
                    "exit_code": proc.returncode, "timed_out": timed_out,
                    "truncated": len(stdout) > 65536 or len(stderr) > 65536,
                    "duration_ms": int((time.monotonic() - started) * 1000)}

    async def file_read(self, path: str, offset: int = 0,
                        limit: int | None = None) -> dict:
        if not os.path.isabs(path):
            raise DeviceError("path must be absolute")
        limit = min(limit or MAX_CHUNK_BYTES, MAX_CHUNK_BYTES)
        async with self._slots:
            if self._fileops is not None:
                return await asyncio.to_thread(
                    self._fileops.read,
                    {"path": path, "offset": offset, "limit": limit})
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                f.seek(offset)
                data = f.read(limit + 1)
            eof = len(data) <= limit
            data = data[:limit]
            return {"path": path, "size": size, "offset": offset,
                    "next_offset": offset + len(data), "eof": eof,
                    "data_b64": base64.b64encode(data).decode()}

    async def file_write(self, path: str, offset: int = 0, data_b64: str = "",
                         final: bool = False, sha256: str | None = None,
                         create_parents: bool = False,
                         overwrite: bool = True) -> dict:
        if not os.path.isabs(path):
            raise DeviceError("path must be absolute")
        raw = base64.b64decode(data_b64 or "", validate=True)
        if len(raw) > MAX_CHUNK_BYTES:
            raise DeviceError("chunk larger than 65536 bytes")
        async with self._slots:
            if self._fileops is not None:
                return await asyncio.to_thread(
                    self._fileops.write,
                    {"path": path, "offset": offset, "data_b64": data_b64,
                     "final": final, "sha256": sha256,
                     "create_parents": create_parents, "overwrite": overwrite})
            return _local_file_write(path, offset, raw, final, sha256,
                                     create_parents, overwrite)

    async def device_health(self) -> dict:
        async with self._slots:
            if self._executor is not None:
                return await asyncio.to_thread(self._executor.device_health)
            return _local_device_health()

    # -- local CLI passthroughs (musegadget info/doctor/pair/unpair) -----
    @staticmethod
    def _musegadget_bin() -> str | None:
        return shutil.which("musegadget")

    def cli_available(self) -> bool:
        return self._musegadget_bin() is not None

    async def cli(self, *args: str, timeout_s: float = 30) -> dict:
        """Run a `musegadget` CLI subcommand and capture its output."""
        exe = self._musegadget_bin()
        if exe is None:
            raise DeviceError(
                "musegadget CLI not installed; install the Linux Device SDK "
                "(`bash install.sh --sdk-token mgst_…` from gadgets.muse.ai)")
        proc = await asyncio.create_subprocess_exec(
            exe, *args, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE)
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(),
                                                     timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            raise DeviceError(f"musegadget {' '.join(args)} timed out")
        return {"ok": proc.returncode == 0, "exit_code": proc.returncode,
                "stdout": stdout.decode(errors="replace"),
                "stderr": stderr.decode(errors="replace")}


_sdk_executor_instance = None


def _sdk_executor():
    """A musegadget Executor for the current account (SDK path only)."""
    global _sdk_executor_instance
    if _sdk_executor_instance is None:
        from musegadget import commands as gadget_commands
        from musegadget import config as gadget_config
        from musegadget.executor import Account, Executor
        _sdk_executor_instance = Executor(
            Account.current(),
            gadget_commands.load(gadget_config.commands_dir()))
    return _sdk_executor_instance


def _local_file_write(path, offset, raw, final, sha256, create_parents, overwrite):
    """Partial-write protocol, same rules as musegadget/fileops.write."""
    partial = path + ".partial-muse-core"
    if offset == 0:
        if create_parents:
            os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    else:
        try:
            fd = os.open(partial, os.O_WRONLY)
        except FileNotFoundError:
            raise DeviceError("no write in progress; start at offset 0") from None
    with os.fdopen(fd, "wb") as f:
        size = f.seek(0, os.SEEK_END)
        if offset != size:
            raise DeviceError(f"expected offset {size}, got {offset}")
        f.write(raw)
        written = f.tell()
    if not final:
        return {"path": path, "received": written, "complete": False}
    digest = hashlib.sha256()
    with open(partial, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if sha256 and sha256.lower() != digest.hexdigest():
        os.unlink(partial)
        raise DeviceError("sha256 mismatch; write discarded")
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode) & 0o777
    except OSError:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o644 & ~umask
    os.chmod(partial, mode)
    if overwrite:
        os.replace(partial, path)
    elif os.path.exists(path):
        os.unlink(partial)
        raise DeviceError("file exists and overwrite is false")
    else:
        os.link(partial, path)
        os.unlink(partial)
    return {"path": path, "size": written,
            "sha256": digest.hexdigest(), "complete": True}


def _local_device_health() -> dict:
    # ``version`` mirrors Executor.device_health's key: the SDK branch reports
    # musegadget's version, so the local fallback reports muse-core's.
    from . import __version__

    health: dict = {"version": f"muse-core/{__version__}",
                    "hostname": socket.gethostname()}
    try:
        health["uptime_s"] = int(float(open("/proc/uptime").read().split()[0]))
    except OSError:
        pass
    try:
        health["load"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        pass
    try:
        meminfo = dict(line.split(":", 1) for line in open("/proc/meminfo"))
        health["memory_mb"] = {
            "total": int(meminfo["MemTotal"].split()[0]) // 1024,
            "available": int(meminfo["MemAvailable"].split()[0]) // 1024,
        }
    except (OSError, KeyError, ValueError):
        pass
    disk = shutil.disk_usage("/")
    health["disk_gb"] = {"total": round(disk.total / 1e9, 1),
                         "free": round(disk.free / 1e9, 1)}
    try:
        health["temperature_c"] = int(
            open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000
    except (OSError, ValueError):
        pass
    return health


def _clip(data: bytes, limit: int = 65536) -> str:
    text = data.decode(errors="replace")
    return text[:limit]
