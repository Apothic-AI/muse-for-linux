"""The deterministic chat-history reader against RECORDED shapes.

Every fixture here is transcribed from the measured daemon response on
2026-12-09 (swarm-okq9 re-check of probe swarm-2i4t): same keys, same types,
same page semantics.  The message text is synthetic - the probe and this test
carry shapes, never Tom's conversation.

Measured semantics these tests pin:
  * GET /chat/history?limit=N&session_id=<uuid> on the daemon service;
  * one page is the newest N events, ascending by seq;
  * has_more means older events exist; before_seq=<oldest seq> fetches them;
  * a side-chat id that route does not know answers 400 invalid_params;
  * the gadget mount's /api/gadget/chat/history is a different route and only
    serves the main chat, so it is not the reader's source.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from muse_core import history as history_mod
from muse_core.history import (SOURCE_CHAT_HISTORY, HistoryReader,
                               HistoryUnavailable)

FIXTURES = Path(__file__).parent / "fixtures"
SID = "6f1c2d4e-0b7a-4c3e-9f5d-2a8b1e0c7d93"


def page(name: str) -> dict:
    """One measured page, wrapped in the daemon response envelope."""
    body = json.loads((FIXTURES / name).read_text())
    return {"ok": True, "result": body}


class Fetcher:
    """A scripted transport: returns the queued answers and records paths."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.paths: list[str] = []

    async def __call__(self, path: str, session_id: str):
        self.paths.append(path)
        assert session_id == SID
        if not self.answers:
            raise AssertionError("the reader asked for more pages than scripted")
        answer = self.answers.pop(0)
        if callable(answer):
            return await answer()
        return answer


async def read(answers, timeout_s=1.0, **kwargs):
    fetcher = Fetcher(answers)
    report = await HistoryReader(fetch=fetcher, timeout_s=timeout_s).read(SID, **kwargs)
    return report, fetcher


@pytest.mark.asyncio
async def test_maps_the_measured_daemon_shape():
    body = page("chat_history_daemon_page1.json")
    body["result"]["has_more"] = False
    report, fetcher = await read([(200, body)])
    assert report.source == SOURCE_CHAT_HISTORY
    assert report.authoritative is True
    assert report.pages == 1
    assert report.messages == 3
    assert [e["role"] for e in report.events] == ["user", "assistant", "user"]
    assert [e["text"] for e in report.events] == [
        "first question", "first answer", "second question"]
    assert [e["seq"] for e in report.events] == [904, 905, 906]
    # The chat id the send used is the one the events name.
    assert {e["chat_id"] for e in report.events} == {SID}
    # The measured route: the daemon mount, and the side-chat id in the query.
    assert fetcher.paths == [
        "/chat/history?limit=100&session_id=" + SID]


@pytest.mark.asyncio
async def test_pages_backwards_until_muse_says_no_more():
    report, fetcher = await read([
        (200, page("chat_history_daemon_page1.json")),
        (200, page("chat_history_daemon_page2.json")),
    ])
    assert len(fetcher.paths) == 2
    assert "before_seq=904" in fetcher.paths[1]
    # Older page first, then the newer one: arrival order for the replay.
    assert [e["seq"] for e in report.events] == [902, 903, 904, 905, 906]
    assert report.pages == 2
    assert report.messages == 5
    assert report.truncated is False
    assert report.authoritative is True


@pytest.mark.asyncio
async def test_cap_keeps_the_newest_and_marks_truncated():
    body = page("chat_history_daemon_page1.json")
    body["result"]["has_more"] = True
    report, _ = await read([(200, body)], cap=2)
    assert [e["seq"] for e in report.events] == [905, 906]
    assert report.messages == 2
    assert report.truncated is True
    assert "capped at 2" in (report.note or "")


@pytest.mark.asyncio
async def test_has_more_without_a_cursor_stops_instead_of_looping():
    body = {"ok": True, "result": {"has_more": True, "chat_events": []}}
    report, fetcher = await read([(200, body)])
    assert len(fetcher.paths) == 1
    assert report.events == []
    assert report.truncated is True


@pytest.mark.asyncio
async def test_page_bound_stops_a_server_that_always_says_more(monkeypatch):
    monkeypatch.setattr(history_mod, "HISTORY_MAX_PAGES", 3)
    pages = []

    def make(seq):
        return (200, {"ok": True, "result": {
            "has_more": True,
            "chat_events": [{
                "event_name": "message.user", "role": "user",
                "display_text": "m" + str(seq), "display_text_ready": True,
                "seq": seq,
            }],
        }})

    for i in range(3):
        pages.append(make(100 - i))
    report, fetcher = await read(pages)
    assert len(fetcher.paths) == 3
    assert report.truncated is True


@pytest.mark.asyncio
async def test_400_is_no_upstream_history_not_an_error():
    body = json.loads((FIXTURES / "chat_history_daemon_invalid_params.json").read_text())
    report, _ = await read([(400, body)])
    assert report.events == []
    assert report.source == SOURCE_CHAT_HISTORY
    assert report.authoritative is False
    assert "no upstream history" in (report.note or "")


@pytest.mark.asyncio
async def test_refusal_is_a_sentence_with_the_status_and_no_body():
    secret = "a body this build must not repeat"
    with pytest.raises(HistoryUnavailable) as raised:
        await read([(500, {"ok": False, "error": {"code": "boom",
                                                  "message": secret}})])
    assert "HTTP 500" in str(raised.value)
    assert secret not in str(raised.value)


@pytest.mark.asyncio
async def test_filters_presentation_and_incomplete_text():
    report, _ = await read([(200, page("chat_history_daemon_filters.json"))])
    assert [e["seq"] for e in report.events] == [1002, 1003]
    assert [e["text"] for e in report.events] == [
        "a complete question", "a complete answer"]


@pytest.mark.asyncio
async def test_dedupe_by_seq_keeps_one_copy():
    second = page("chat_history_daemon_page2.json")
    # A server repeating the cursor's own event must not replay it twice.
    second["result"]["chat_events"].append(
        dict(second["result"]["chat_events"][-1], seq=904,
             message_id="duplicate-904"))
    report, _ = await read([
        (200, page("chat_history_daemon_page1.json")),
        (200, second),
    ])
    seqs = [e["seq"] for e in report.events]
    assert seqs.count(904) == 1


@pytest.mark.asyncio
async def test_a_timeout_is_a_named_failure():
    async def slow():
        await asyncio.sleep(0.2)
        return 200, page("chat_history_daemon_page1.json")

    with pytest.raises(HistoryUnavailable) as raised:
        await read([slow], cap=5, timeout_s=0.01)
    assert "did not finish" in str(raised.value)


@pytest.mark.asyncio
async def test_a_read_without_a_chat_id_is_refused():
    with pytest.raises(HistoryUnavailable):
        await HistoryReader(fetch=Fetcher([])).read("")
