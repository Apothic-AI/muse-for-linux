"""The history seam: transport report -> session/load replay -> extension.

The deterministic read lives in muse_core.history and is exercised against
recorded shapes in test_history_reader.py.  These tests pin the WIRING: a
resumed ACP session replays the report's events in order, and the TUI can ask
what the replay's source was without triggering a second read.
"""

from __future__ import annotations

import pytest

from muse_core.agent import MuseAgent
from muse_core.history import SOURCE_BUFFER, SOURCE_CHAT_HISTORY
from muse_core.link import LinkTransport

SID = "6f1c2d4e-0b7a-4c3e-9f5d-2a8b1e0c7d93"


class FakeLink(LinkTransport):
    kind = "fake"

    def __init__(self, events, source=SOURCE_CHAT_HISTORY, authoritative=True,
                 note=None):
        self.events = events
        self.report_source = source
        self.authoritative = authoritative
        self.note = note
        self.started = False

    async def start(self):
        self.started = True

    async def exists(self, session_id):
        return session_id == SID

    async def history(self, session_id):
        return [dict(e) for e in self.events]

    async def history_report(self, session_id):
        from muse_core.history import HistoryReport
        return HistoryReport(events=[dict(e) for e in self.events],
                             source=self.report_source, note=self.note,
                             pages=1, messages=len(self.events),
                             truncated=False,
                             authoritative=self.authoritative)


def capture_updates(agent):
    seen = []

    async def capture(session_id, update):
        seen.append((session_id, update))

    agent._send_update = capture
    return seen


@pytest.mark.asyncio
async def test_load_session_replays_the_reports_events_in_order():
    link = FakeLink([
        {"role": "user", "text": "hello", "seq": 1},
        {"role": "assistant", "text": "hi Tom", "seq": 2},
        {"role": "user", "text": "again", "seq": 3},
    ])
    agent = MuseAgent(link=link)
    seen = capture_updates(agent)
    await agent.load_session(cwd="/tmp", session_id=SID, mcp_servers=[])
    assert [kind for _, kind in [(s, u.__class__.__name__) for s, u in seen]] == [
        "UserMessageChunk", "AgentMessageChunk", "UserMessageChunk"]
    assert [u.content.text for _, u in seen] == ["hello", "hi Tom", "again"]
    assert all(sid == SID for sid, _ in seen)
    # The conversation the next prompt continues is the replayed one.
    assert [m["text"] for m in agent._sessions[SID]["messages"]] == [
        "hello", "hi Tom", "again"]


@pytest.mark.asyncio
async def test_history_state_answers_without_reading_again():
    link = FakeLink([{"role": "user", "text": "hello", "seq": 1}])
    agent = MuseAgent(link=link)
    capture_updates(agent)
    await agent.load_session(cwd="/tmp", session_id=SID, mcp_servers=[])
    before = list(link.events)
    out = await agent.ext_method("ai.apothic/muse/link/history_state",
                                 {"session_id": SID})
    assert out["known"] is True
    assert out["source"] == SOURCE_CHAT_HISTORY
    assert out["messages"] == 1
    assert out["authoritative"] is True
    # No second read: the state is the stored report.
    assert link.events == before


@pytest.mark.asyncio
async def test_history_state_for_a_chat_never_loaded_says_unknown():
    agent = MuseAgent(link=FakeLink([]))
    out = await agent.ext_method("ai.apothic/muse/link/history_state",
                                 {"session_id": SID})
    assert out == {"session_id": SID, "known": False}


@pytest.mark.asyncio
async def test_history_extension_reports_the_source_and_note():
    link = FakeLink([], source=SOURCE_BUFFER, authoritative=False,
                    note="the pairing file is not readable")
    agent = MuseAgent(link=link)
    out = await agent.ext_method("ai.apothic/muse/link/history",
                                 {"session_id": SID})
    assert out["source"] == SOURCE_BUFFER
    assert out["authoritative"] is False
    assert "not readable" in out["note"]
    assert out["events"] == []


@pytest.mark.asyncio
async def test_service_transport_falls_back_to_the_buffer_with_its_reason(monkeypatch, tmp_path):
    from muse_core.history import HistoryUnavailable
    from muse_core.service_link import ServiceLinkTransport

    link = ServiceLinkTransport(socket_path=tmp_path / "sock")

    class RefusingReader:
        async def read(self, session_id, **kwargs):
            raise HistoryUnavailable("the pairing file is not readable by this process")

        async def close(self):
            pass

    link._history_reader = RefusingReader()

    async def live_buffer(session_id):
        return [{"role": "user", "text": "seen live", "seq": 1}]

    monkeypatch.setattr(link, "history", live_buffer)
    report = await link.history_report(SID)
    assert report.source == SOURCE_BUFFER
    assert report.authoritative is False
    assert report.events == [{"role": "user", "text": "seen live", "seq": 1}]
    assert "not readable" in report.note


@pytest.mark.asyncio
async def test_mock_history_is_its_own_authoritative_source():
    from muse_core.history import SOURCE_MOCK
    from muse_core.link import MockLinkTransport

    link = MockLinkTransport(state_dir=None)
    await link._log(SID, "user", "hello")
    await link._log(SID, "assistant", "hi")
    report = await link.history_report(SID)
    assert report.source == SOURCE_MOCK
    assert report.authoritative is True
    assert [e["text"] for e in report.events] == ["hello", "hi"]
