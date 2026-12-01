"""One reply envelope for every device.* extension, whichever branch ran.

The defect: with the ``musegadget`` package importable the reply was the
executor's ``{"ok", "payload"}`` envelope, and without it a flat dict, so one
ACP client could not parse both — and ``uses_sdk`` is False under
``~/.venvs/muse-core``, so mock-mode answers were flat while the same
extension answered payload-nested on a host where the package imports.

Both branches are forced here with a stand-in SDK module that mirrors
``musegadget/executor.py`` and ``musegadget/fileops.py`` return shapes, and
every method is called through the public ACP extension surface.

Mock transport only: no pairing, no token, no live Link.
"""

import base64

import pytest

from muse_core import device as device_module
from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.link import MockLinkTransport

# -- a stand-in for the musegadget package, shaped like the real modules -----

FAKE_HEALTH = {
    "version": "9.9.9",
    "hostname": "fake-host",
    "uptime_s": 1,
    "load": [0.0, 0.0, 0.0],
    "memory_mb": {"total": 1024, "available": 512},
    "disk_gb": {"total": 1.0, "free": 1.0},
    "temperature_c": 40.0,
}


class FakeExecutor:
    """Mirrors musegadget.executor.Executor.run's return for system.run."""

    @staticmethod
    def run(executor, command, params, timeout_ms):
        return {"ok": True, "payload": {
            "stdout": "fake sdk\n", "stderr": "", "exit_code": 0,
            "timed_out": False, "truncated": False, "duration_ms": 1}}


class FakeExecutorModule:
    Executor = FakeExecutor

    @staticmethod
    def device_health():
        return dict(FAKE_HEALTH)


class FakeFileopsModule:
    """Mirrors musegadget.fileops.read / .write return shapes."""

    @staticmethod
    def read(request):
        data = b"fake sdk bytes"
        return {"path": request["path"], "size": len(data),
                "offset": 0, "next_offset": len(data), "eof": True,
                "data_b64": base64.b64encode(data).decode()}

    @staticmethod
    def write(request):
        if request.get("final"):
            return {"path": request["path"], "size": 3,
                    "sha256": "0" * 64, "complete": True}
        return {"path": request["path"], "received": 3, "complete": False}


def make_agent(monkeypatch, sdk: bool) -> MuseAgent:
    """An agent whose DeviceCommands uses the fake SDK branch, or the local one."""
    monkeypatch.setattr(
        device_module, "_try_import_musegadget",
        lambda: (FakeExecutorModule, FakeFileopsModule) if sdk else (None, None))
    monkeypatch.setattr(device_module, "_sdk_executor", lambda: object())
    # A deterministic CLI for info/doctor/unpair, installed here or not.
    monkeypatch.setattr(DeviceCommands, "_musegadget_bin",
                        staticmethod(lambda: "/bin/echo"))
    agent = MuseAgent(link=MockLinkTransport(), device=DeviceCommands())
    assert agent._device.uses_sdk is sdk  # the intended branch, really
    return agent


METHODS = ["health", "system_run", "file_read", "file_write", "info",
           "doctor", "run"]


def params_for(method: str, tmp_path) -> dict:
    if method == "system_run":
        return {"command": "echo hi"}
    if method == "file_read":
        path = tmp_path / "read-me.txt"
        path.write_text("hello\n")
        return {"path": str(path)}
    if method == "file_write":
        return {"path": str(tmp_path / "written.txt"), "offset": 0,
                "data_b64": base64.b64encode(b"abc").decode(), "final": True,
                "create_parents": True}
    return {}


async def call(agent: MuseAgent, method: str, params: dict) -> dict:
    return await agent.ext_method(f"ai.apothic/muse/device/{method}", params)


@pytest.mark.asyncio
@pytest.mark.parametrize("method", METHODS)
async def test_both_branches_reply_with_the_same_envelope(
        monkeypatch, tmp_path, method):
    params = params_for(method, tmp_path)
    local = await call(make_agent(monkeypatch, sdk=False), method, params)
    sdk = await call(make_agent(monkeypatch, sdk=True), method, params)

    assert set(local) == set(sdk), (
        method, "SDK-only", sorted(set(sdk) - set(local)),
        "local-only", sorted(set(local) - set(sdk)))
    for key in local:
        assert type(local[key]) is type(sdk[key]), (method, key)

    assert local["ok"] is True, local
    assert local["method"] == f"device.{method}"
    assert local["error"] is None
    assert isinstance(local["payload"], dict)
    for key in device_module.ENVELOPE_KEYS:
        assert key in local, key


@pytest.mark.asyncio
async def test_flat_compatibility_keys_survive(monkeypatch, tmp_path):
    """Today's clients read the fields at the top level; they still can."""
    agent = make_agent(monkeypatch, sdk=False)
    path = tmp_path / "flat.txt"

    write = await call(agent, "file_write", {
        "path": str(path), "offset": 0,
        "data_b64": base64.b64encode(b"abc").decode(), "final": True})
    assert write["complete"] is True
    assert write["final"] is True
    assert write["has_more"] is False
    assert write["sha256"]

    read = await call(agent, "file_read", {"path": str(path)})
    for key in ("path", "data_b64", "sha256", "final", "has_more"):
        assert key in read, key
    assert base64.b64decode(read["data_b64"]) == b"abc"
    assert read["eof"] is True and read["final"] is True
    assert read["has_more"] is False
    assert read["payload"]["data_b64"] == read["data_b64"]

    run = await call(agent, "system_run", {"command": "echo hello"})
    assert run["exit_code"] == 0
    assert "hello" in run["stdout"]
    assert run["payload"]["stdout"] == run["stdout"]
    assert run["payload"]["truncated"] is False


@pytest.mark.asyncio
async def test_failures_use_the_same_envelope(monkeypatch, tmp_path):
    agent = make_agent(monkeypatch, sdk=False)

    missing = await call(agent, "file_read", {"path": str(tmp_path / "nope")})
    assert missing["ok"] is False
    assert missing["payload"] == {}
    assert isinstance(missing["error"], str) and missing["error"]
    assert missing["method"] == "device.file_read"

    # info/doctor used to raise out of the extension when the CLI was absent.
    # The binary is looked up per call, so clear it on the agent already built.
    monkeypatch.setattr(DeviceCommands, "_musegadget_bin",
                        staticmethod(lambda: None))
    info = await call(agent, "info", {})
    assert info["ok"] is False
    assert "musegadget" in info["error"]
    assert info["payload"] == {}
    assert info["method"] == "device.info"
