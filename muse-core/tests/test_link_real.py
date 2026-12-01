"""The real transport's reply path, against a scripted LinkSession.

No socket, no pairing, no token, no gadget: these tests script
``subscribe_chat`` / ``send_chat`` and run the transport's own logic. The
defect they cover is the one the leader hit on the live Link — a chat Muse has
never seen answers the subscription with HTTP 404, and the transport reported
that 404 as if it were Muse's reply.
"""

from __future__ import annotations

import asyncio
import sys
import types

import pytest

from muse_core.link import (MAX_STREAM_RECONNECTS, LinkError,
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


class StubIdentity:
    """What the SDK's ``musegadget.identity.Identity`` offers.

    ``load_or_create`` is deliberately *not* here: the SDK keeps it at module
    level, which is the fix this stub proves link.py calls.
    """

    node_id = "stub-node-id"
    ble_name = "stub-muse-core"

    def for_pairing(self, pairing):
        built["paired_with"] = pairing
        return self


class StubExecutor:
    def __init__(self, account, commands):
        built["executor_args"] = (account, commands)

    def run(self, command, params, timeout_ms=None):
        return {"ok": True, "payload": {"stdout": "stub\n", "exit_code": 0}}

    def specs(self, node_id=None, display_name=None):
        built["specs"] = (node_id, display_name)
        return {"device.health": {"description": "stub"}}


class StubSession:
    def __init__(self, **kwargs):
        built["session_kwargs"] = kwargs

    async def run(self, stop):
        built["ran"] = True
        return None


built: dict = {}


def stub_musegadget(monkeypatch) -> dict:
    """A ``musegadget`` package whose identity lives at module level."""
    built.clear()

    def load_or_create(directory=None, random_bytes=None):
        built["loaded"] = True
        return StubIdentity()

    class Account:
        @staticmethod
        def current():
            return "stub-account"

    def fetch_vms_with_status(token, api):
        built["token"] = token
        return ([{"vm_id": "vm-1", "vm_name": "stub", "is_default": True}], 200)

    package = types.ModuleType("musegadget")
    config = types.ModuleType("musegadget.config")
    config.commands_dir = lambda: "/tmp/stub-commands"
    muse_api = types.ModuleType("musegadget.muse_api")
    muse_api.api_root = lambda url: "https://stub.invalid/"
    muse_api.fetch_vms_with_status = fetch_vms_with_status
    server_hosts = types.ModuleType("musegadget.server_hosts")
    server_hosts.noise_host = lambda host: "stub.noise.invalid"
    tls = types.ModuleType("musegadget.tls")
    tls.client_context = lambda: object()
    identity = types.ModuleType("musegadget.identity")
    identity.Identity = StubIdentity
    identity.load_or_create = load_or_create
    executor = types.ModuleType("musegadget.executor")
    executor.Executor = StubExecutor
    executor.Account = Account
    commands = types.ModuleType("musegadget.commands")
    commands.load = lambda directory: {"directory": directory}
    link_client = types.ModuleType("musegadget.link_client")
    link_client.LinkSession = StubSession

    package.config = config
    package.muse_api = muse_api
    package.server_hosts = server_hosts
    package.tls = tls
    package.identity = identity
    package.executor = executor
    package.commands = commands
    package.link_client = link_client
    for name, module in (("musegadget", package),
                         ("musegadget.config", config),
                         ("musegadget.muse_api", muse_api),
                         ("musegadget.server_hosts", server_hosts),
                         ("musegadget.tls", tls),
                         ("musegadget.identity", identity),
                         ("musegadget.executor", executor),
                         ("musegadget.commands", commands),
                         ("musegadget.link_client", link_client)):
        monkeypatch.setitem(sys.modules, name, module)
    return built


async def test_the_construction_path_calls_the_module_level_load_or_create(
        monkeypatch):
    """``Identity.load_or_create()`` does not exist in the SDK.

    It is an AttributeError on every real start, so this test builds the real
    transport's session against a stubbed SDK and asserts the module-level
    function is what ran. A future rename in link.py fails here instead.
    """
    stub = stub_musegadget(monkeypatch)
    link = RealLinkTransport()
    link._pairing = {"access_token": "stub-token", "api_url_v2": ""}
    link._stop = asyncio.Event()

    await link._run_session()

    assert stub["loaded"] is True
    assert stub["paired_with"] == link._pairing
    assert stub["specs"] == ("stub-node-id", "stub-muse-core")
    assert stub["session_kwargs"]["device"].node_id == "stub-node-id"
    assert stub["ran"] is True
