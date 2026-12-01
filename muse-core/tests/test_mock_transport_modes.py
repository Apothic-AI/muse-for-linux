"""The mock Link transport can fail, stall and answer in parts.

Every scripted mode is driven through the public ACP surface
(``session/prompt``) and asserted on what the client sees: the
``stop_reason``, the streamed ``session/update`` chunks, the elapsed time and
the chat history the ``link/history`` extension returns. Nothing here asserts
transport internals, so these tests stay honest if the transport is
reimplemented.

Mock transport only: no pairing, no token, no live Link.
"""

import time

import pytest

from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.link import LinkError, MockAsk, MockLinkTransport


class FakeConn:
    """An ACP client connection that records what the agent streams."""

    def __init__(self) -> None:
        self.updates: list[tuple[str, object]] = []

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append((session_id, update))

    def chunks(self, session_id: str) -> list[str]:
        """Agent-message chunks for one session, in arrival order."""
        out = []
        for sid, update in self.updates:
            if sid != session_id:
                continue
            if getattr(update, "session_update", "") != "agent_message_chunk":
                continue
            content = getattr(update, "content", None)
            out.append(getattr(content, "text", ""))
        return out


@pytest.fixture
def link() -> MockLinkTransport:
    return MockLinkTransport()


@pytest.fixture
def conn() -> FakeConn:
    return FakeConn()


@pytest.fixture
def agent(link, conn) -> MuseAgent:
    instance = MuseAgent(link=link, device=DeviceCommands())
    instance.on_connect(conn)
    return instance


async def new_chat(agent: MuseAgent) -> str:
    return (await agent.new_session(cwd="/tmp", mcp_servers=[])).session_id


def prompt_text(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


async def history(agent: MuseAgent, session_id: str) -> list[dict]:
    result = await agent.ext_method("ai.apothic/muse/link/history",
                                    {"session_id": session_id})
    return result["events"]


@pytest.mark.asyncio
async def test_unscripted_ask_is_unchanged(agent, link, conn):
    """The default mock ask is byte-identical: same reply, two logged events."""
    sid = await new_chat(agent)
    resp = await agent.prompt(prompt_text("hello Muse"), session_id=sid)
    assert resp.stop_reason == "end_turn"
    assert conn.chunks(sid) == [MockLinkTransport._mock_reply("hello Muse", sid)]
    assert [event["role"] for event in await history(agent, sid)] == [
        "user", "assistant"]


@pytest.mark.asyncio
async def test_scripted_reply_answers_immediately(agent, link, conn):
    sid = await new_chat(agent)
    link.script(MockAsk(mode="reply", message="scripted, immediately"),
                session_id=sid)
    started = time.monotonic()
    resp = await agent.prompt(prompt_text("hi"), session_id=sid)
    elapsed = time.monotonic() - started
    assert resp.stop_reason == "end_turn"
    assert conn.chunks(sid) == ["scripted, immediately"]
    assert elapsed < 0.2


@pytest.mark.asyncio
async def test_scripted_parts_answer_in_parts(agent, link, conn):
    sid = await new_chat(agent)
    link.script(MockAsk(mode="parts", delay_s=0.05,
                        parts=("part one. ", "part two. ", "part three.")),
                session_id=sid)
    started = time.monotonic()
    resp = await agent.prompt(prompt_text("hi"), session_id=sid)
    elapsed = time.monotonic() - started
    assert resp.stop_reason == "end_turn"
    # The client sees every part, in order, as one assembled reply.
    assert conn.chunks(sid) == ["part one. part two. part three."]
    # Two gaps of 0.05 s between three parts really elapsed.
    assert elapsed >= 0.1
    # And they arrived as three separate events, not one blob.
    parts = [event["text"] for event in await history(agent, sid)
             if event["role"] == "assistant"]
    assert parts == ["part one. ", "part two. ", "part three."]


@pytest.mark.asyncio
async def test_scripted_stall_delays_the_reply(agent, link, conn):
    sid = await new_chat(agent)
    link.script(MockAsk(mode="stall", delay_s=0.3, message="late reply"),
                session_id=sid)
    started = time.monotonic()
    resp = await agent.prompt(prompt_text("hi"), session_id=sid)
    elapsed = time.monotonic() - started
    assert resp.stop_reason == "end_turn"
    assert conn.chunks(sid) == ["late reply"]
    assert elapsed >= 0.3


@pytest.mark.asyncio
async def test_scripted_error_surfaces_from_prompt(agent, link):
    sid = await new_chat(agent)
    link.script(MockAsk(mode="error", message="mock link dropped"),
                session_id=sid)
    with pytest.raises(LinkError, match="mock link dropped"):
        await agent.prompt(prompt_text("hi"), session_id=sid)
    # A failed ask leaves no half-applied conversation behind.
    assert await history(agent, sid) == []


@pytest.mark.asyncio
async def test_scripted_not_paired_is_guidance_not_a_crash(agent, link, conn):
    sid = await new_chat(agent)
    link.script(MockAsk(mode="not_paired",
                        message="not paired; run `musegadget pair` first"),
                session_id=sid)
    resp = await agent.prompt(prompt_text("hi"), session_id=sid)
    assert resp.stop_reason == "end_turn"
    assert "musegadget pair" in conn.chunks(sid)[-1]
    assert await history(agent, sid) == []


@pytest.mark.asyncio
async def test_script_is_per_session(agent, link, conn):
    """A script written for one chat does not change another chat's ask."""
    scripted = await new_chat(agent)
    plain = await new_chat(agent)
    link.script(MockAsk(mode="reply", message="only for the scripted chat"),
                session_id=scripted)
    await agent.prompt(prompt_text("a"), session_id=scripted)
    await agent.prompt(prompt_text("b"), session_id=plain)
    assert conn.chunks(scripted) == ["only for the scripted chat"]
    assert conn.chunks(plain) == [
        MockLinkTransport._mock_reply("b", plain)]
