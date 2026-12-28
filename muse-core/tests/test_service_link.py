"""ServiceLinkTransport against a fake musegadget service socket.

No gadget, no pairing, no token: a real Unix socket in a temp directory speaks
the service's own protocol (``musegadget/service.py``: one JSON line in, one
out; ``{"op": "subscribe_chat"}`` NDJSON; ``{"op": "muse_name"}``), so the
transport's own code is what runs here.

The class this covers is the design's answer to pairing state
(``docs/design/provisioning.md`` §3): the credential is a socket connection,
so this file also grep-gates ``service_link.py`` for pairing/identity/token
names — the module that speaks to the service must not read the state the
service owns.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import json
import pathlib

import pytest

import muse_core.service_link as service_link_module
from muse_core.link import (LinkCancelled, LinkError, LinkNotPaired,
                            LinkUnavailable, MockLinkTransport,
                            RealLinkTransport, make_transport)
from muse_core.service_link import (CALL_GAP, MAX_WAIT_S, GAPS_NOTE,
                                    HISTORY_NOTE, VOICE_GAP,
                                    ServiceLinkTransport)


async def respond(writer, payload: dict) -> None:
    """Write one JSON line, as the service does."""
    writer.write(json.dumps(payload).encode() + b"\n")
    await writer.drain()


class FakeService:
    """The service's local socket API, scripted per test."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = path
        self.requests: list[dict] = []
        self.handler = None  # async (request, reader, writer) -> None
        self._server = None
        self._connections: set[asyncio.Task] = set()
        #: Set by stop(): a handler that holds a connection open waits on this
        #: instead of sleeping, so a test never pays for that wait in teardown.
        self.closed = asyncio.Event()

    async def start(self) -> None:
        if self.path.exists():
            self.path.unlink()
        self._server = await asyncio.start_unix_server(self._handle, str(self.path))

    async def stop(self) -> None:
        self.closed.set()          # release handlers holding a connection open
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        if self._connections:
            pending = set(self._connections)
            await asyncio.wait(pending, timeout=1.0)
            for task in pending:
                task.cancel()
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()

    async def _handle(self, reader, writer) -> None:
        task = asyncio.current_task()
        self._connections.add(task)
        try:
            line = await reader.readline()
            if not line:
                return
            request = json.loads(line)
            self.requests.append(request)
            await self.handler(request, reader, writer)
        except asyncio.CancelledError:
            raise
        finally:
            self._connections.discard(task)
            writer.close()


@pytest.fixture
async def service(tmp_path):
    fake = FakeService(tmp_path / "musegadget.sock")
    await fake.start()
    try:
        yield fake
    finally:
        await fake.stop()


def answering(payload: dict, *, muse_name: str | None = "Nova"):
    """A handler that answers every request with ``payload`` (and the name)."""
    async def handler(request, reader, writer):
        if request.get("op") == "muse_name":
            await respond(writer, {"ok": True, "muse_name": muse_name})
            return
        await respond(writer, payload)
    return handler


async def wait_for(predicate, timeout_s: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        assert loop.time() < deadline, "condition never became true"
        await asyncio.sleep(0.01)


# -- the protocol on the wire ---------------------------------------------

async def test_send_speaks_the_socket_protocol(service):
    service.handler = answering({"ok": True, "response": {"message_id": "m-1"}})
    link = ServiceLinkTransport(service.path)

    result = await link.send("hello", "chat-1")

    assert result["ok"] is True
    assert result["transport"] == "service"
    assert service.requests == [{"message": "hello", "session_id": "chat-1"}]


async def test_ask_sends_one_waiting_request_and_returns_the_reply(service):
    service.handler = answering({"ok": True, "reply": "Hello back, Tom"})
    link = ServiceLinkTransport(service.path)

    reply = await link.ask("hi", "chat-2", timeout_s=5)

    assert reply == "Hello back, Tom"
    assert service.requests == [
        {"message": "hi", "wait": 5, "session_id": "chat-2"}]


async def test_ask_with_no_caller_wait_uses_the_services_own_maximum(service):
    """No 120 s product deadline: the default wait is the protocol's cap.

    The old default cut off a queued turn whose Muse reply took longer than
    two minutes (swarm-olwfp). The service decides how long one request may
    stay open; muse-core asks for all of it and lets the user cancel instead
    of failing on an invented clock.
    """
    service.handler = answering({"ok": True, "reply": "eventually"})
    link = ServiceLinkTransport(service.path)

    reply = await link.ask("hi", "chat-2b")

    assert reply == "eventually"
    assert service.requests == [
        {"message": "hi", "wait": MAX_WAIT_S, "session_id": "chat-2b"}]
    assert MAX_WAIT_S > 120


async def test_the_wait_is_capped_at_the_services_own_limit(service):
    service.handler = answering({"ok": True, "reply": "fine"})
    link = ServiceLinkTransport(service.path)

    await link.ask("hi", "chat-3", timeout_s=10_000)

    assert service.requests[0]["wait"] == MAX_WAIT_S


async def test_a_waiting_request_with_no_answer_is_an_error_not_empty_text(service):
    """The service says why it stopped; that is a failure, not Muse's answer.

    It also says the message did reach Muse: send_and_wait only answers
    reply=None after the send was acknowledged, so a slow turn is not
    reported as a message that never arrived (swarm-olwfp).
    """
    service.handler = answering({"ok": True, "reply": None,
                                 "detail": "no answer within 5 seconds"})
    link = ServiceLinkTransport(service.path)

    with pytest.raises(LinkError) as raised:
        await link.ask("hi", "chat-4", timeout_s=5)

    message = str(raised.value)
    assert "no answer within 5 seconds" in message
    assert "message was sent" in message
    assert "may still be working" in message


async def test_a_partial_answer_is_returned_and_marked_in_status(service):
    service.handler = answering({"ok": True, "reply": "Got so far",
                                 "partial": True,
                                 "detail": "Muse was still answering"})
    link = ServiceLinkTransport(service.path)

    reply = await link.ask("hi", "chat-5", timeout_s=5)

    assert reply == "Got so far"
    assert "still answering" in (await link.status()).detail


async def test_an_unpaired_service_is_one_sentence_and_a_re_pair_action(service):
    service.handler = answering({"ok": False, "error": "not connected to the Muse"})
    link = ServiceLinkTransport(service.path)

    with pytest.raises(LinkNotPaired) as raised:
        await link.ask("hi", "chat-6", timeout_s=5)

    message = str(raised.value)
    assert "no longer paired" in message
    assert "pair this device again" in message
    assert "refresh" not in message.lower()


async def test_the_socket_never_exposes_a_token_and_ask_never_asks_for_one(service):
    service.handler = answering({"ok": True, "reply": "ok"})
    link = ServiceLinkTransport(service.path)

    await link.ask("hi", "chat-7", timeout_s=2)

    assert "token" not in json.dumps(service.requests).lower()


# -- the one honest state for a missing service ---------------------------

async def test_a_service_that_is_not_running_is_one_state_not_a_traceback(tmp_path):
    link = ServiceLinkTransport(tmp_path / "missing.sock")

    with pytest.raises(LinkUnavailable) as raised:
        await link.start()
    assert "not running" in str(raised.value)
    assert "musegadget.service" in str(raised.value)

    with pytest.raises(LinkUnavailable):
        await link.ask("hi", "chat-8", timeout_s=2)

    status = await link.status()  # reports, never raises
    assert "not running" in status.detail
    assert status.paired is False


async def test_a_dropped_subscription_reconnects_and_keeps_its_events(service):
    subscriptions = {"count": 0}

    async def handler(request, reader, writer):
        if request.get("op") != "subscribe_chat":
            await respond(writer, {"ok": True, "muse_name": "Nova"})
            return
        subscriptions["count"] += 1
        which = subscriptions["count"]
        await respond(writer, {"type": "ready"})
        await respond(writer, {"type": "chat_event",
                               "event": {"type": "event", "role": "assistant",
                                         "text": f"event {which}"}})
        if which == 1:
            return  # EOF: the service dropped the stream without a word
        await service.closed.wait()  # hold the second one open

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    events = await link.history("chat-9")
    await wait_for(lambda: len(link._buffers.get("chat-9", [])) == 2)

    texts = [event["text"] for event in link._buffers["chat-9"]]
    assert texts == ["event 1", "event 2"]
    assert len(events) >= 1
    assert "reconnected" in (await link.status()).detail
    await link.close()


async def test_a_terminal_error_record_ends_the_subscription_honestly(service):
    async def handler(request, reader, writer):
        if request.get("op") != "subscribe_chat":
            await respond(writer, {"ok": False, "error": "not connected to the Muse"})
            return
        await respond(writer, {"type": "ready"})
        await respond(writer, {"type": "chat_event",
                               "event": {"type": "event", "role": "assistant",
                                         "text": "kept"}})
        await respond(writer, {"type": "error",
                               "error": "not connected to the Muse"})
        await service.closed.wait()

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    await link.history("chat-10")
    sub = link._subs["chat-10"]
    await wait_for(lambda: sub.finished)

    assert isinstance(sub.error, LinkNotPaired)
    assert [event["text"] for event in link._buffers["chat-10"]] == ["kept"]
    assert "no longer paired" in (await link.status()).detail
    await link.close()


async def test_muse_name_reaches_status(service):
    service.handler = answering({"ok": True, "reply": "x"}, muse_name="Nova")
    link = ServiceLinkTransport(service.path)

    status = await link.status()

    assert status.transport == "service"
    assert status.muse_name == "Nova"
    assert status.paired is True
    assert status.registered is True


async def test_ask_stops_when_the_caller_cancels(service):
    """An Esc must not wait out the service's whole ``wait``."""
    async def handler(request, reader, writer):
        await service.closed.wait()  # hold the request open, answer never

    service.handler = handler
    link = ServiceLinkTransport(service.path)
    cancel = asyncio.Event()

    task = asyncio.create_task(
        link.ask("hi", "chat-11", timeout_s=30, cancel=cancel))
    await asyncio.sleep(0.1)
    cancel.set()

    with pytest.raises(LinkCancelled):
        await asyncio.wait_for(task, timeout=3)


# -- the gaps, said out loud ----------------------------------------------

# -- exists: answered from the service, never guessed --------------------

async def test_exists_is_true_when_muse_accepts_the_subscription(service):
    """The look-up and the subscription are the same request (open_side_chat)."""
    asked: list[dict] = []

    async def handler(request, reader, writer):
        asked.append(request)
        await respond(writer, {"type": "ready"})
        await service.closed.wait()

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    assert await link.exists("chat-12") is True
    assert asked[0] == {"op": "subscribe_chat", "session_id": "chat-12"}
    await link.close()


async def test_exists_is_false_only_when_the_service_says_404(service):
    async def handler(request, reader, writer):
        await respond(writer, {"type": "error",
                               "error": "Muse request /chat/subscribe failed: HTTP 404"})

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    assert await link.exists("no-such-chat") is False


async def test_exists_raises_other_refusals_instead_of_returning_false(service):
    """A 500 is not 'no such chat': False would be a claim we cannot make."""
    async def handler(request, reader, writer):
        await respond(writer, {"type": "error",
                               "error": "Muse request /chat/subscribe failed: HTTP 500"})

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    with pytest.raises(LinkError) as raised:
        await link.exists("chat-13")
    assert "HTTP 500" in str(raised.value)

async def test_exists_raises_on_http_400_instead_of_guessing(service):
    """A 400 is a refusal, not an answer (swarm-931, swarm-whqnp.2).

    The live edge answered HTTP 400 on /chat/subscribe for a fresh named
    side chat whose id form it refuses (measured on swarm-whqnp.2: slug ids
    refused, UUID-form ids take the canonical 404 fresh path). That is
    neither "the chat exists" (no ready record) nor "no such chat" (only a
    404 says that): exists() must raise, exactly as it does for a 500, so
    session/load reports an investigation instead of minting over a chat
    that may exist under a form the edge accepts.
    """
    async def handler(request, reader, writer):
        await respond(writer, {"type": "error",
                               "error": "Muse request /chat/subscribe failed: HTTP 400"})

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    with pytest.raises(LinkError) as raised:
        await link.exists("chat-13b")
    assert "HTTP 400" in str(raised.value)


async def test_exists_never_returns_true_for_a_chat_it_cannot_see(service, monkeypatch):
    """Silence, a closed socket, a missing service: never True."""
    monkeypatch.setattr(service_link_module, "EXISTS_TIMEOUT_S", 0.2)

    async def silent(request, reader, writer):
        await service.closed.wait()      # no record at all

    service.handler = silent
    quiet = ServiceLinkTransport(service.path)
    with pytest.raises(LinkError) as raised:
        await quiet.exists("chat-14")
    assert "did not answer" in str(raised.value)

    async def close(request, reader, writer):
        return                           # EOF, no answer

    service.handler = close
    shut = ServiceLinkTransport(service.path)
    with pytest.raises(LinkError) as raised:
        await shut.exists("chat-15")
    assert "closed the connection" in str(raised.value)

    missing = ServiceLinkTransport(service.path / "nope")
    with pytest.raises(LinkUnavailable):
        await missing.exists("chat-16")


async def test_exists_maps_an_unpaired_service_to_the_re_pair_sentence(service):
    async def handler(request, reader, writer):
        await respond(writer, {"type": "error", "error": "not connected to the Muse"})

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    with pytest.raises(LinkNotPaired) as raised:
        await link.exists("chat-17")
    assert "no longer paired" in str(raised.value)


async def test_history_is_empty_but_says_it_is_live_only(service):
    async def handler(request, reader, writer):
        await respond(writer, {"type": "ready"})
        await service.closed.wait()

    service.handler = handler
    link = ServiceLinkTransport(service.path)

    assert await link.history("chat-18") == []
    assert "live-only" in HISTORY_NOTE and "no backlog" in HISTORY_NOTE
    await link.close()


async def test_voice_is_a_sentence_not_an_acp_error(service):
    service.handler = answering({"ok": True, "reply": "x"})
    link = ServiceLinkTransport(service.path)

    answer = await link.voice("", "chat-19")

    assert answer == {"ok": False, "unsupported": True, "sentence": VOICE_GAP}
    assert "voice notes need the direct Link" in answer["sentence"]

async def test_voice_call_methods_answer_the_socket_gap(service):
    """Live calls need the direct Link; the socket answers CALL_GAP."""
    link = ServiceLinkTransport(service.path)

    start = await link.voice_call_start("chat-20")
    assert start["ok"] is False and start["unsupported"] is True
    assert start["sentence"] == CALL_GAP and start["state"] == "idle"
    assert (await link.voice_call_mute(True))["sentence"] == CALL_GAP
    assert (await link.voice_call_devices())["sentence"] == CALL_GAP
    state = await link.voice_call_state()
    assert state["ok"] is True and state["state"] == "idle"
    assert state["active"] is False and state["sentence"] == CALL_GAP
    end = await link.voice_call_end()
    assert end["ok"] is True and end["state"] == "idle"
    assert end["active"] is False


async def test_the_gaps_are_named_in_status(service):
    service.handler = answering({"ok": True, "reply": "x"})
    link = ServiceLinkTransport(service.path)

    status = await link.status()

    assert GAPS_NOTE in status.detail
    assert "exists" not in GAPS_NOTE      # it is answered now, not a gap


# -- the gates: additive selection, and no pairing/token state ------------

def test_the_service_transport_is_additive_and_selectable():
    assert isinstance(make_transport("service"), ServiceLinkTransport)
    # The direct Link keeps working: it is what passes live today.
    assert isinstance(make_transport("real"), RealLinkTransport)
    assert isinstance(make_transport("mock"), MockLinkTransport)


def code_words(source: pathlib.Path) -> set[str]:
    """Every identifier and non-docstring string literal in the module."""
    tree = ast.parse(source.read_text())
    words: set[str] = set()
    docstrings: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            words.add(node.id)
        elif isinstance(node, ast.Attribute):
            words.add(node.attr)
        elif isinstance(node, ast.alias):
            words.add(node.name)
        elif isinstance(node, ast.keyword) and node.arg:
            words.add(node.arg)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            words.add(node.value)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                docstrings.add(body[0].value.value)
    return words - docstrings


def test_the_service_transport_never_touches_pairing_or_token_state():
    """The socket is the credential: this module must not read pairing state."""
    forbidden = ("PAIRING_FILE", "IDENTITY_FILE", "pairing.json", "identity.json",
                 "access_token", "refresh_token", "sdk_token", "load_json",
                 "musegadget.identity", "RealLinkTransport")
    words = code_words(pathlib.Path(service_link_module.__file__))
    found = sorted({word for word in words
                    for name in forbidden if name.lower() in word.lower()})
    assert not found, (
        "the service transport must not read pairing or token state, but its "
        f"code mentions {found}")
