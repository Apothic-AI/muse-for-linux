"""Tests for muse-core (mock transport only — no pairing, no token)."""

import asyncio
import base64
import json
import os
import uuid

import pytest
from acp.exceptions import RequestError

from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.extensions import EXTENSIONS, capability_meta, method_names
from muse_core.link import MockLinkTransport, make_transport


@pytest.fixture
def agent():
    return MuseAgent(link=MockLinkTransport(), device=DeviceCommands())


def test_transport_selection_defaults_to_service_and_mock_is_explicit(monkeypatch):
    """``--transport`` is the selector; absence means service (swarm-erj.45).

    The mock default made a forgotten flag silently give a mock conversation;
    the real default then made the core own the Link session. The service
    socket is now the ordinary path, and "real" is the explicit fallback.
    """
    monkeypatch.delenv("MUSE_LINK_TRANSPORT", raising=False)
    assert make_transport().kind == "service"
    assert make_transport("mock").kind == "mock"
    assert make_transport("real").kind == "real"


def test_extensions_advertised_in_capabilities():
    meta = capability_meta("mock")
    advertised = meta["ai.apothic/muse"]["extensions"]
    assert set(advertised) == set(method_names())
    assert len(advertised) == len(EXTENSIONS)
    # Every method starts with "_" on the wire and uses our reverse-DNS prefix.
    assert all(name.startswith("_ai.apothic/muse/") for name in advertised)
    # No custom fields at the root of a spec type: advertisement lives in _meta.
    assert "ai.apothic/muse" in meta


@pytest.mark.asyncio
async def test_initialize_advertises_muse_extensions(agent):
    resp = await agent.initialize(protocol_version=1)
    assert resp.protocol_version == 1
    assert resp.agent_info.name == "muse-core"
    caps = resp.agent_capabilities
    assert caps.load_session is True
    meta = caps.field_meta["ai.apothic/muse"]
    assert meta["transport"] == "mock"
    assert "_ai.apothic/muse/link/ask" in meta["extensions"]
    assert "_ai.apothic/muse/device/health" in meta["extensions"]


@pytest.mark.asyncio
async def test_new_session_mints_uuid_chat_id(agent):
    resp = await agent.new_session(cwd="/tmp", mcp_servers=[])
    uuid.UUID(resp.session_id)  # must parse as a UUID (Link chat identity)
    assert resp.session_id not in ("", None)


@pytest.mark.asyncio
async def test_load_session_resumes_a_minted_chat_and_refuses_an_unknown_id(agent):
    """Replaces the old stub, which only asserted that loading fails.

    One ACP session is one Muse side chat: a chat this agent minted is
    resumable, and an id nothing ever minted is still refused. Durability
    across a process restart is covered in test_mock_persistence.py — a
    same-process assertion here would not prove it.
    """
    minted = (await agent.new_session(cwd="/tmp", mcp_servers=[])).session_id
    # A typed JSON-RPC error, not a bare ValueError: the client has to be able
    # to tell "Muse does not have this chat" (mint a new one) from a fault, and
    # the core's log must not read like a crash (swarm-c8b4).
    with pytest.raises(RequestError) as missing:
        await agent.load_session(cwd="/tmp", session_id=str(uuid.uuid4()),
                                 mcp_servers=[])
    assert missing.value.code == -32002
    assert "no Muse side chat" in str(missing.value)
    resumed = await agent.load_session(cwd="/tmp", session_id=minted,
                                       mcp_servers=[])
    assert resumed is not None


@pytest.mark.asyncio
async def test_prompt_streams_mock_reply(agent):
    seen = []

    class FakeConn:
        async def session_update(self, session_id, update, **kw):
            seen.append(update)

    agent.on_connect(FakeConn())
    new = await agent.new_session(cwd="/tmp", mcp_servers=[])
    resp = await agent.prompt(
        [{"type": "text", "text": "hello Muse"}], session_id=new.session_id)
    assert resp.stop_reason == "end_turn"
    texts = []
    for update in seen:
        content = getattr(update, "content", None)
        if content is not None:
            texts.append(getattr(content, "text", ""))
    assert any("[mock link]" in t for t in texts), texts


@pytest.mark.asyncio
async def test_prompt_unknown_session_fails(agent):
    with pytest.raises(RequestError) as missing:
        await agent.prompt([{"type": "text", "text": "hi"}],
                           session_id=str(uuid.uuid4()))
    assert missing.value.code == -32002
    assert "unknown session" in str(missing.value)


@pytest.mark.asyncio
async def test_link_extensions_roundtrip(agent):
    sid = (await agent.new_session(cwd="/tmp", mcp_servers=[])).session_id
    # A chat nothing minted does not exist — asking must not create it.
    assert (await agent.ext_method(
        "ai.apothic/muse/link/exists",
        {"session_id": str(uuid.uuid4())})) == {"exists": False}
    # A minted chat exists before its first send: minting is durable now, and
    # that is what makes session/load able to resume an untouched session.
    assert (await agent.ext_method("ai.apothic/muse/link/exists",
                                   {"session_id": sid})) == {"exists": True}
    sent = await agent.ext_method("ai.apothic/muse/link/send",
                                  {"session_id": sid, "message": "ping"})
    assert sent["ok"] is True
    assert (await agent.ext_method("ai.apothic/muse/link/exists",
                                   {"session_id": sid})) == {"exists": True}
    asked = await agent.ext_method("ai.apothic/muse/link/ask",
                                   {"session_id": sid, "message": "ping"})
    assert "[mock link]" in asked["reply"]
    history = await agent.ext_method("ai.apothic/muse/link/history",
                                     {"session_id": sid})
    assert len(history["events"]) >= 2
    assert len(history["events"]) <= 50
    status = await agent.ext_method("ai.apothic/muse/link/status", {})
    assert status["transport"] == "mock" and status["paired"] is False


@pytest.mark.asyncio
async def test_unknown_extension_is_method_not_found(agent):
    from acp.exceptions import RequestError
    with pytest.raises(RequestError):
        await agent.ext_method("ai.apothic/muse/nope", {})


@pytest.mark.asyncio
async def test_device_health_and_system_run(agent):
    health = await agent.ext_method("ai.apothic/muse/device/health", {})
    assert health["payload"]["hostname"]
    assert "memory_mb" in health["payload"] and "disk_gb" in health["payload"]
    run = await agent.ext_method("ai.apothic/muse/device/system_run",
                                 {"command": "echo hello-muse"})
    assert run["payload"]["exit_code"] == 0
    assert "hello-muse" in run["payload"]["stdout"]


@pytest.mark.asyncio
async def test_device_file_roundtrip_64k_chunks(agent, tmp_path):
    path = str(tmp_path / "note.txt")
    data = b"muse-core file test\n" * 100
    b64 = base64.b64encode(data).decode()
    first = await agent.ext_method("ai.apothic/muse/device/file_write",
                                   {"path": path, "offset": 0,
                                    "data_b64": b64, "final": True})
    assert first["payload"]["complete"] is True
    read = await agent.ext_method("ai.apothic/muse/device/file_read",
                                  {"path": path, "offset": 0})
    assert base64.b64decode(read["payload"]["data_b64"]) == data
    assert read["payload"]["eof"] is True
    # Oversize chunk is refused (SDK rule: 64 KiB max).
    big = await agent.ext_method(
        "ai.apothic/muse/device/file_write",
        {"path": path, "offset": 0,
         "data_b64": base64.b64encode(b"x" * (64 * 1024 + 1)).decode(),
         "final": False})
    assert big["ok"] is False


@pytest.mark.asyncio
async def test_device_run_does_not_block(agent):
    run = await agent.ext_method("ai.apothic/muse/device/run", {})
    assert run["ok"] is True
    assert "musegadget run" in run["payload"]["how_to"]


@pytest.mark.asyncio
async def test_device_pair_is_guidance_not_blocking(agent):
    pair = await agent.ext_method("ai.apothic/muse/device/pair", {})
    assert pair["ok"] is False
    assert "musegadget pair" in pair["payload"]["command"]
