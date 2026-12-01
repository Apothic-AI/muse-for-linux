"""``session/cancel`` interrupts an in-flight ask.

The 10 s scripted stall is the whole point: before this fix ``prompt()``
awaited the ask to completion and only then looked at the cancel event, so an
Esc in the TUI left the session hung for the full wait and threw the reply
away. Mock transport only: no pairing, no token, no live Link.
"""

import asyncio
import time

import pytest

from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.link import LinkCancelled, MockAsk, MockLinkTransport


class FakeConn:
    """An ACP client connection that records what the agent streams."""

    def __init__(self) -> None:
        self.updates: list[tuple[str, object]] = []

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append((session_id, update))

    def chunks(self, session_id: str) -> list[str]:
        out = []
        for sid, update in self.updates:
            if sid != session_id:
                continue
            if getattr(update, "session_update", "") != "agent_message_chunk":
                continue
            content = getattr(update, "content", None)
            out.append(getattr(content, "text", ""))
        return out


async def new_chat(agent: MuseAgent) -> str:
    return (await agent.new_session(cwd="/tmp", mcp_servers=[])).session_id


def prompt_text(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


@pytest.mark.asyncio
async def test_cancel_interrupts_a_stalled_ask():
    link = MockLinkTransport()
    agent = MuseAgent(link=link, device=DeviceCommands())
    conn = FakeConn()
    agent.on_connect(conn)
    sid = await new_chat(agent)
    # A 10 s ask, cancelled at t=0.5 s must come back in well under 1 s.
    link.script(MockAsk(mode="stall", delay_s=10.0, message="too late"),
                session_id=sid)
    started = time.monotonic()
    task = asyncio.ensure_future(
        agent.prompt(prompt_text("long one"), session_id=sid))
    await asyncio.sleep(0.5)
    await agent.cancel(session_id=sid)
    resp = await asyncio.wait_for(task, timeout=2.0)  # must not hang
    elapsed = time.monotonic() - started

    assert resp.stop_reason == "cancelled"
    assert elapsed < 1.0, f"cancel took {elapsed:.2f}s"
    # No half-applied state: no assistant message reached the client, and the
    # session's own message list was not touched.
    assert conn.chunks(sid) == []
    assert agent._sessions[sid]["messages"] == []


@pytest.mark.asyncio
async def test_cancel_before_the_reply_appends_nothing():
    """The transport itself observes the event, not just the agent's race."""
    link = MockLinkTransport()
    sid = "chat-under-test"
    cancel = asyncio.Event()
    link.script(MockAsk(mode="stall", delay_s=10.0, message="too late"),
                session_id=sid)
    task = asyncio.ensure_future(link.ask("hi", sid, cancel=cancel))
    await asyncio.sleep(0.1)
    cancel.set()
    with pytest.raises(LinkCancelled):
        await asyncio.wait_for(task, timeout=2.0)
    # The user message is logged; the assistant reply never arrives.
    assert [event["role"] for event in await link.history(sid)] == ["user"]


@pytest.mark.asyncio
async def test_a_cancel_with_no_session_is_harmless():
    agent = MuseAgent(link=MockLinkTransport(), device=DeviceCommands())
    await agent.cancel(session_id="never-opened")  # no raise
