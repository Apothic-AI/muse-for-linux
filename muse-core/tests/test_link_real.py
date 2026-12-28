"""The real transport's reply path, against a scripted LinkSession.

No socket, no pairing, no token, no gadget: these tests script
``subscribe_chat`` / ``send_chat`` and run the transport's own logic. The
defect they cover is the one the leader hit on the live Link — a chat Muse has
never seen answers the subscription with HTTP 404, and the transport reported
that 404 as if it were Muse's reply.
"""

from __future__ import annotations

import asyncio
import types

import pytest

import muse_core.link as link_module
from stub_musegadget import install as install_stub_musegadget

from muse_core.link import (AGENT_STATUS, DELTA_DONE, DELTA_START,
                            DELTA_TEXT, MAX_STREAM_RECONNECTS, LinkError,
                            RealLinkTransport)


class HttpStreamError(ConnectionError):
    """Mirrors ``musegadget.link_client.HttpStreamError``'s shape.

    The local class is deliberate: the transport classifies a refused stream
    by its status and path, so this test does not need the SDK to import.
    """

    def __init__(self, status: int, path: str = "/chat/subscribe") -> None:
        super().__init__(f"Muse request {path} failed: HTTP {status}")
        self.status = status
        self.path = path


class StreamScript:
    """One scripted ``subscribe_chat`` call.

    ``refuse``     raise this before the stream opens (a refused subscription);
    ``events``     yield these once it opens;
    ``fail_after`` raise this after the events (the stream broke);
    ``live``       keep it open, yielding whatever the test publishes.
    """

    def __init__(self, events=(), *, refuse=None, fail_after=None, live=False):
        self.events = list(events)
        self.refuse = refuse
        self.fail_after = fail_after
        self.live = live


class _Break:
    """A queued instruction to raise, so a live stream can break on demand."""

    def __init__(self, exc: BaseException) -> None:
        self.exc = exc


class StubLinkSession:
    """The LinkSession primitives the transport uses, without a transport."""

    def __init__(self, scripts=(), *, on_send=None) -> None:
        self.scripts = list(scripts)
        self.on_send = on_send
        self.sent: list[tuple[str, str | None]] = []
        self.subscribe_calls = 0
        self.registered = asyncio.Event()
        self.muse_name = "stub muse"
        self._queue: asyncio.Queue | None = None

    async def subscribe_chat(self, session_id=None, *, opened=None):
        index = self.subscribe_calls
        self.subscribe_calls += 1
        script = (self.scripts[index] if index < len(self.scripts)
                  else StreamScript(live=True))
        if script.refuse is not None:
            raise script.refuse
        # The queue exists before ``opened`` is set, so a publish that follows
        # an accepted subscription can never be dropped on the floor.
        queue: asyncio.Queue = asyncio.Queue()
        self._queue = queue
        if opened is not None:
            opened.set()
        for event in script.events:
            yield event
        if script.fail_after is not None:
            raise script.fail_after
        if not script.live:
            return
        while True:
            item = await queue.get()
            if isinstance(item, _Break):
                raise item.exc
            yield item

    async def send_chat(self, message, session_id=None):
        self.sent.append((message, session_id))
        if self.on_send is not None:
            self.on_send(self, session_id)
        return {"ok": True, "response": {"message_id": "stub-message"}}

    def publish(self, event: dict) -> None:
        assert self._queue is not None, "no live subscription to publish to"
        self._queue.put_nowait(event)

    def break_stream(self, exc: BaseException) -> None:
        assert self._queue is not None, "no live subscription to break"
        self._queue.put_nowait(_Break(exc))


def real_transport(session) -> RealLinkTransport:
    """A transport wired to the stub session, started as ``start()`` would."""
    link = RealLinkTransport()
    link._session = session
    link._started = True
    return link


def buffered(link: RealLinkTransport, session_id: str) -> list[str]:
    """Every text the reply buffer holds for a chat."""
    return [event.get("text") for event in link._buffers.get(session_id, [])]



# --- the measured live shape (2026-12-01 ~03:11 EST, model Muse Spark,
# device homelink-b6d2af): a reply is one delta.text_append per fragment,
# sharing payload.message_id with increasing payload.seq -------------------

MEASURED_FRAGMENTS = ["Got", " payload probe two loud and clear.",
                      "Received at 03:11 EST via homelink-b6d2af. If",
                      " you can see this reply, the round-trip works."]
MEASURED_REPLY = "".join(MEASURED_FRAGMENTS)


def delta(kind, *, seq, message_id="m-1", text=None, **extra):
    """One event in the measured shape: kind, payload, seq, ts_ms."""
    payload = {"message_id": message_id, "seq": seq}
    if text is not None:
        payload["text"] = text
    payload.update(extra)
    return {"type": "chat_event", "event": kind, "payload": payload,
            "seq": seq, "ts_ms": 1764573000000 + seq}


def measured_reply(*, message_id="m-1", start_seq=1):
    """start, four text_append fragments, then done with no text."""
    events = [delta(DELTA_START, seq=start_seq, message_id=message_id)]
    for index, fragment in enumerate(MEASURED_FRAGMENTS, start=1):
        events.append(delta(DELTA_TEXT, seq=start_seq + index,
                            message_id=message_id, text=fragment))
    events.append(delta(DELTA_DONE, seq=start_seq + len(MEASURED_FRAGMENTS) + 1,
                        message_id=message_id))
    return events


def streaming(events=None):
    """A stub session whose send publishes these events, and its transport."""
    queue: list[dict] = list(events or [])

    def answer(session, session_id):
        for event in queue:
            session.publish(event)

    session = StubLinkSession([StreamScript(live=True)], on_send=answer)
    return session, real_transport(session)


async def test_a_reply_split_across_text_appends_returns_the_joined_text_once():
    """The leader-measured shape: four fragments are one answer, not four."""
    session, link = streaming(measured_reply())

    reply = await link.ask("hello", "chat-delta", timeout_s=2)

    assert reply == MEASURED_REPLY
    assert reply not in MEASURED_FRAGMENTS  # never one fragment as the answer
    assert session.subscribe_calls == 1
    assert session.sent == [("hello", "chat-delta")]


async def test_a_second_message_id_never_leaks_into_the_reply():
    """Fragments of another message do not join this one, even interleaved."""
    events = measured_reply(message_id="m-1")
    # Another message streams in the middle of ours.
    events.insert(3, delta(DELTA_START, seq=90, message_id="other"))
    events.insert(4, delta(DELTA_TEXT, seq=91, message_id="other",
                           text="NOT MINE"))
    events.insert(5, delta(DELTA_DONE, seq=92, message_id="other"))
    session, link = streaming(events)

    reply = await link.ask("hello", "chat-ids", timeout_s=2)

    assert reply == MEASURED_REPLY
    assert "NOT MINE" not in reply


async def test_message_done_without_text_completes_the_turn():
    """Muse finished without text: the turn is over, the answer is empty."""
    session, link = streaming([delta(DELTA_START, seq=1),
                               delta(DELTA_DONE, seq=2)])

    reply = await link.ask("hello", "chat-done", timeout_s=2)

    assert reply == ""


async def test_a_seq_gap_is_reported_rather_than_silently_joined():
    """seq 3 never arrived anywhere, so text was dropped: say so."""
    session, link = streaming([
        delta(DELTA_START, seq=1),
        delta(DELTA_TEXT, seq=2, text="Got"),
        delta(DELTA_TEXT, seq=4, text=" world"),
        delta(DELTA_DONE, seq=5),
    ])

    reply = await link.ask("hello", "chat-gap", timeout_s=2)

    assert reply == "Got world"
    status = await link.status()
    assert "seq gap" in status.detail
    assert "seq 3" in status.detail


async def test_a_seq_used_by_a_non_reply_event_is_not_a_gap():
    """seq is the stream\'s numbering: agent.status takes one, text did not drop."""
    session, link = streaming([
        delta(DELTA_START, seq=1),
        delta(DELTA_TEXT, seq=2, text="Got"),
        delta(AGENT_STATUS, seq=3, activity_text="Checking gadget capabilities"),
        delta(DELTA_TEXT, seq=4, text=" world"),
        delta(DELTA_DONE, seq=5),
    ])

    reply = await link.ask("hello", "chat-nogap", timeout_s=2)

    assert reply == "Got world"
    assert "seq gap" not in (await link.status()).detail


async def test_agent_status_is_progress_never_the_reply():
    """activity_text belongs on the status line, not in Muse\'s answer."""
    events = ([delta(AGENT_STATUS, seq=1, activity_text="Answering hello")]
              + measured_reply(start_seq=2))
    session, link = streaming(events)

    reply = await link.ask("hello", "chat-status", timeout_s=2)

    assert reply == MEASURED_REPLY
    assert "Answering hello" not in reply
    assert "Answering hello" in (await link.status()).detail


async def test_activity_text_alone_is_never_returned_as_the_reply():
    """Progress with no reply is a timeout, not a fabricated answer."""
    session, link = streaming([
        delta(AGENT_STATUS, seq=1, activity_text="Answering hello"),
        delta(AGENT_STATUS, seq=2, activity_text="Checking gadget capabilities"),
    ])

    with pytest.raises(LinkError) as raised:
        await link.ask("hello", "chat-idle", timeout_s=0.4)

    assert "timed out" in str(raised.value)
    assert "Answering" not in str(raised.value)


async def test_a_deadline_mid_reply_returns_what_arrived_marked_partial():
    """No message_done before the deadline: the fragments are returned, and
    status says the reply is incomplete rather than presenting it as whole."""
    session, link = streaming([
        delta(DELTA_START, seq=1),
        delta(DELTA_TEXT, seq=2, text=MEASURED_FRAGMENTS[0]),
        delta(DELTA_TEXT, seq=3, text=MEASURED_FRAGMENTS[1]),
    ])

    reply = await link.ask("hello", "chat-partial", timeout_s=0.5)

    assert reply == MEASURED_FRAGMENTS[0] + MEASURED_FRAGMENTS[1]
    assert "incomplete" in (await link.status()).detail


async def test_ask_with_no_timeout_waits_past_the_old_120s_default(monkeypatch):
    """No product deadline: with no timeout_s a slow reply is still awaited.

    A fake clock advances 61 s per read, so by the second poll more than the old
    timeout_s=120 default would have passed. The reply lands 0.25 s later in
    real time; with the old default the ask raised "timed out after 120s"
    before it arrived (swarm-olwfp).
    """
    clock = {"now": 1000.0}

    def fast_clock():
        clock["now"] += 61.0
        return clock["now"]

    monkeypatch.setattr(link_module, "time",
                        types.SimpleNamespace(monotonic=fast_clock))
    session = StubLinkSession([StreamScript(live=True)])
    link = real_transport(session)
    loop = asyncio.get_running_loop()

    def slow_answer(_session, _session_id):
        def publish():
            session.publish(delta(DELTA_START, seq=1))
            session.publish(delta(DELTA_TEXT, seq=2, text="late but here"))
            session.publish(delta(DELTA_DONE, seq=3))
        loop.call_later(0.25, publish)

    session.on_send = slow_answer

    reply = await link.ask("hello", "chat-slow")

    assert reply == "late but here"


async def wait_for(predicate, timeout_s: float = 2.0) -> None:
    """Wait for a condition the transport reaches on its own task."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        assert loop.time() < deadline, "condition never became true"
        await asyncio.sleep(0.01)


async def test_a_fresh_chat_404_does_not_become_the_reply():
    """The reported bug: the 404 was returned as Muse's own answer."""
    reply_event = {"type": "event", "role": "assistant",
                   "text": "hello from Muse"}
    session = StubLinkSession([
        StreamScript(refuse=HttpStreamError(404)),
        # The chat exists after the message, so the second subscription opens
        # and Muse's answer arrives on it.
        StreamScript(events=[reply_event], live=True),
    ])
    link = real_transport(session)

    reply = await link.ask("hi", "fresh-chat", timeout_s=2)

    assert reply == "hello from Muse"
    assert session.sent == [("hi", "fresh-chat")]
    # Follow, 404, send, follow again — the SDK's send_and_wait order.
    assert session.subscribe_calls == 2
    for text in buffered(link, "fresh-chat"):
        assert "subscription ended" not in (text or "")
        assert "HTTP 404" not in (text or "")


async def test_a_second_subscribe_failure_raises_and_names_the_call():
    """After the message, a refused subscription is a LinkError, not a reply."""
    session = StubLinkSession([StreamScript(refuse=HttpStreamError(404)),
                               StreamScript(refuse=HttpStreamError(503))])
    link = real_transport(session)

    with pytest.raises(LinkError) as raised:
        await link.ask("hi", "fresh-chat", timeout_s=2)

    message = str(raised.value)
    assert "/chat/subscribe" in message
    assert "HTTP 503" in message
    assert "subscription ended" not in message
    assert session.sent == [("hi", "fresh-chat")]  # the message did go


async def test_a_404_on_a_chat_already_sent_to_does_not_send_again():
    """Only a chat this transport never sent to may 404 once."""
    session = StubLinkSession([StreamScript(refuse=HttpStreamError(404))])
    link = real_transport(session)
    link._sent.add("known-chat")

    with pytest.raises(LinkError) as raised:
        await link.ask("hi", "known-chat", timeout_s=2)

    assert "the message was not sent" in str(raised.value)
    assert "HTTP 404" in str(raised.value)
    assert session.sent == []


async def test_a_stream_failure_after_the_reply_keeps_the_reply():
    """A broken stream must not replace what Muse already said."""
    def answer(session, session_id):
        session.publish({"type": "event", "role": "assistant",
                         "text": "first half"})
        session.break_stream(ValueError("Muse chat event exceeds 256 KiB"))

    session = StubLinkSession([StreamScript(live=True)], on_send=answer)
    link = real_transport(session)

    reply = await link.ask("hi", "chat-2", timeout_s=2)

    assert reply == "first half"
    await wait_for(lambda: link._subs["chat-2"].finished)
    assert buffered(link, "chat-2") == ["first half"]
    status = await link.status()
    assert "reply stream ended" in status.detail
    assert "256 KiB" in status.detail


async def test_a_stream_failure_with_no_reply_is_an_error_not_an_answer():
    """With nothing received, the failure is the failure."""
    def break_it(session, session_id):
        session.break_stream(ValueError("Muse chat event exceeds 256 KiB"))

    session = StubLinkSession([StreamScript(live=True)], on_send=break_it)
    link = real_transport(session)

    with pytest.raises(LinkError) as raised:
        await link.ask("hi", "chat-3", timeout_s=2)

    assert "256 KiB" in str(raised.value)
    assert "subscription ended" not in str(raised.value)
    assert buffered(link, "chat-3") == []
    assert session.subscribe_calls == 1  # an oversized event is not retried


async def test_an_oversized_event_ends_the_stream_without_retrying():
    """Read from the SDK: the failing stream is closed whole, so a retry
    cannot recover the event that broke it — and the reply already read stays."""
    def answer(session, session_id):
        session.publish({"type": "event", "role": "assistant",
                         "text": "first half"})
        session.break_stream(ValueError("Muse chat event exceeds 256 KiB"))

    session = StubLinkSession([StreamScript(live=True)], on_send=answer)
    link = real_transport(session)

    reply = await link.ask("hi", "chat-4", timeout_s=2)

    assert reply == "first half"
    await wait_for(lambda: link._subs["chat-4"].finished)
    assert session.subscribe_calls == 1
    assert "256 KiB" in str(link._subs["chat-4"].failure)
    assert buffered(link, "chat-4") == ["first half"]
    assert "256 KiB" in (await link.status()).detail


async def test_a_refused_stream_with_no_reply_raises_and_is_not_retried():
    """An HTTP refusal is a definite answer: LinkError, never a retry."""
    def break_it(session, session_id):
        session.break_stream(HttpStreamError(500))

    session = StubLinkSession([StreamScript(live=True)], on_send=break_it)
    link = real_transport(session)

    with pytest.raises(LinkError) as raised:
        await link.ask("hi", "chat-5", timeout_s=2)

    assert "HTTP 500" in str(raised.value)
    assert session.subscribe_calls == 1


async def test_a_dropped_stream_reconnects_and_the_reply_arrives():
    """A dropped connection is the one recoverable case: subscribe again."""
    reply_event = {"type": "event", "role": "assistant",
                   "text": "after the drop"}
    session = StubLinkSession([
        StreamScript(fail_after=ConnectionError("Muse connection ended")),
        StreamScript(events=[reply_event], live=True),
    ])
    link = real_transport(session)

    reply = await link.ask("hi", "chat-6", timeout_s=2)

    assert reply == "after the drop"
    assert session.subscribe_calls == 2
    assert session.sent == [("hi", "chat-6")]
    status = await link.status()
    assert "reconnected" in status.detail
    assert "reply stream ended" not in status.detail


async def test_a_reply_received_before_a_drop_survives_the_reconnect():
    """The caller gets the text it already has, not a replacement error."""
    def answer(session, session_id):
        session.publish({"type": "event", "role": "assistant",
                         "text": "first half"})
        session.break_stream(ConnectionError("Muse connection ended"))

    session = StubLinkSession([StreamScript(live=True)], on_send=answer)
    link = real_transport(session)

    reply = await link.ask("hi", "chat-7", timeout_s=2)

    assert reply == "first half"
    await wait_for(lambda: session.subscribe_calls == 2)
    assert buffered(link, "chat-7") == ["first half"]


async def test_reconnects_are_bounded_and_then_the_reason_is_raised():
    """Two more tries, then the caller is told why, never given a fake reply."""
    session = StubLinkSession([
        StreamScript(fail_after=ConnectionError("Muse connection ended"))
        for _ in range(MAX_STREAM_RECONNECTS + 1)
    ])
    link = real_transport(session)

    with pytest.raises(LinkError) as raised:
        await link.ask("hi", "chat-8", timeout_s=5)

    assert "ConnectionError" in str(raised.value)
    assert "subscription ended" not in str(raised.value)
    assert session.subscribe_calls == MAX_STREAM_RECONNECTS + 1


async def test_the_construction_path_calls_the_module_level_load_or_create(
        monkeypatch):
    """``Identity.load_or_create()`` does not exist in the SDK.

    It is an AttributeError on every real start, so this test builds the real
    transport's session against a stubbed SDK and asserts the module-level
    function is what ran. A future rename in link.py fails here instead.
    """
    stub = install_stub_musegadget(monkeypatch)
    link = RealLinkTransport()
    link._pairing = {"access_token": "stub-token", "api_url_v2": ""}
    link._stop = asyncio.Event()

    await link._run_session()

    assert stub["loaded"] is True
    assert stub["paired_with"] == link._pairing
    assert stub["specs"] == ("stub-node-id", "stub-muse-core")
    assert stub["session_kwargs"]["device"].node_id == "stub-node-id"
    assert stub["ran"] is True
