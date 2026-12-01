"""One reply envelope for every device.* extension, whichever code path ran.

The defect: with the ``musegadget`` package importable the reply was the
executor's ``{"ok", "payload"}`` envelope, and without it a flat dict, so one
ACP client could not parse both.

Both code paths are forced here — the SDK's, against the stand-in module that
mirrors ``musegadget/executor.py`` and ``musegadget/fileops.py``, and the
local one — and every method is called through the public ACP extension
surface. Which *module branch* backed the SDK path is the seam's answer, not
this file's: ``tests/conftest.py`` prints it in the pytest terminal summary,
and every test id carries :data:`stand_in_sdk.BRANCH_LABEL`.

Mock transport only: no pairing, no token, no live Link.
"""

import base64

import pytest

import stand_in_sdk
from muse_core import device as device_module
from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.link import MockLinkTransport


def make_agent(monkeypatch, seam, sdk_path: bool) -> MuseAgent:
    """An agent on the SDK code path (stand-in modules), or the local one."""
    resolved = seam(executor=sdk_path, fileops=sdk_path)
    # A deterministic CLI for info/doctor/unpair, installed here or not.
    monkeypatch.setattr(DeviceCommands, "_musegadget_bin",
                        staticmethod(lambda: "/bin/echo"))
    agent = MuseAgent(link=MockLinkTransport(), device=DeviceCommands())
    # The intended code path, read from the seam rather than assumed.
    assert agent._device.sdk is resolved
    assert agent._device.sdk.executor.present is sdk_path
    assert agent._device.sdk.fileops.present is sdk_path
    return agent


METHODS = ["health", "system_run", "file_read", "file_write", "info",
           "doctor", "run"]
CASES = [pytest.param(method,
                      id=f"{method}[local+sdk-path, {stand_in_sdk.BRANCH_LABEL}]")
         for method in METHODS]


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


@pytest.mark.parametrize("method", CASES)
async def test_both_branches_reply_with_the_same_envelope(
        monkeypatch, seam, tmp_path, method):
    params = params_for(method, tmp_path)
    local = await call(make_agent(monkeypatch, seam, sdk_path=False),
                       method, params)
    sdk = await call(make_agent(monkeypatch, seam, sdk_path=True),
                     method, params)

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
async def test_flat_compatibility_keys_survive(monkeypatch, seam, tmp_path):
    """Today's clients read the fields at the top level; they still can."""
    agent = make_agent(monkeypatch, seam, sdk_path=False)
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
async def test_failures_use_the_same_envelope(monkeypatch, seam, tmp_path):
    agent = make_agent(monkeypatch, seam, sdk_path=False)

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
