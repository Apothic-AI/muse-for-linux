"""Link transports: how muse-core reaches Muse.

Two implementations of the same interface:

* :class:`MockLinkTransport` — in-memory, deterministic, no pairing/token/
  Bluetooth. The ACP handshake and prompt loop work end to end; every reply
  is labelled as mock.
* :class:`RealLinkTransport` — the real ``musegadget`` package, mirroring
  ``service.py`` in ``facebookincubator/muse-gadget-sdk`` (``linux/``):
  pairing from ``config.load_json(config.PAIRING_FILE)``, VM lookup via
  ``muse_api.fetch_vms_with_status``, ``LinkSession`` built exactly the way
  ``Service._session`` builds it, ``send_chat`` / ``open_side_chat`` /
  ``subscribe_chat`` / ``send_voice`` / ``stream_tts`` as the primitives.

The doc's gap notes apply: the Link exposes no turn-state signal ("done" =
a reply arrived), history is the newest 50 events per call, event
subscription is live-only with no backlog, and one pairing driving many
side chats concurrently is unverified — the mock transport models the
documented behaviour, the real one reports what it actually observes.

A third transport, :class:`muse_core.service_link.ServiceLinkTransport`, is
selected with ``MUSE_LINK_TRANSPORT=service``: it speaks to the running
``musegadget`` service's socket and reads no pairing or token state at all
(``docs/design/provisioning.md`` §3). It is additive while the direct
transport above is still what passes live; ``swarm-erj.45`` removes the
workaround.

No token is ever requested, stored, or printed by this module. Pairing is
done with the official ``musegadget`` CLI/installer, by Tom.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import time
import uuid
from dataclasses import dataclass, field

from . import sdk as sdk_seam
from .config import DEFAULT_TRANSPORT, TRANSPORT_ENV, deprecated
from .history import (SOURCE_BUFFER, SOURCE_MOCK, HistoryReader,
                      HistoryReport, HistoryUnavailable)
from .mockstore import MockChatStore

MAX_HISTORY_EVENTS = 50  # SDK: history returns at most the newest 50 events
SUBSCRIBE_PATH = "/chat/subscribe"  # SDK: LinkSession.subscribe_chat's path

# Muse's live event kinds, measured on the Link 2026-12-01 (model Muse Spark).
# A reply is delta.message_start, one delta.text_append per fragment sharing
# payload.message_id with increasing payload.seq, then delta.message_done.
DELTA_START = "delta.message_start"
DELTA_TEXT = "delta.text_append"
DELTA_DONE = "delta.message_done"
AGENT_STATUS = "agent.status"          # payload.activity_text: progress, not a reply

#: Widest seq range worth scanning for a gap; beyond it, say nothing rather
#: than enumerate thousands of numbers.
MAX_SEQ_GAP_SCAN = 200
MAX_STREAM_RECONNECTS = 2  # bounded: a dropped chat stream gets two more tries
STREAM_RECONNECT_DELAY_S = 0.25

#: How a chat subscription's end has to be treated.
RECOVERABLE = "recoverable"      # the stream dropped; another subscribe may open
UNRECOVERABLE = "unrecoverable"  # Muse answered, or the protocol broke


class LinkError(Exception):
    """Base class for Link transport failures."""


class LinkNotPaired(LinkError):
    """No pairing exists. Pair with the official CLI first."""


class LinkUnavailable(LinkError):
    """The real Link cannot be used right now (no service, no SDK, ...)."""


class LinkCancelled(LinkError):
    """The caller cancelled the ask; no reply was consumed."""


def _check_cancel(cancel: "asyncio.Event | None") -> None:
    """Raise :class:`LinkCancelled` if the caller has given up on this ask."""
    if cancel is not None and cancel.is_set():
        raise LinkCancelled("ask cancelled before Muse replied")


async def _await_or_cancel(delay_s: float,
                           cancel: "asyncio.Event | None" = None) -> None:
    """Sleep `delay_s`, but abandon the wait the moment `cancel` is set.

    A polling loop uses this instead of a bare sleep so a cancel does not have
    to wait out the poll interval — the same reason it is used between the
    parts of a multi-part reply.
    """
    _check_cancel(cancel)
    if delay_s <= 0:
        return
    if cancel is None:
        await asyncio.sleep(delay_s)
        return
    waiter = asyncio.ensure_future(cancel.wait())
    try:
        await asyncio.wait({waiter}, timeout=delay_s)
    finally:
        waiter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await waiter
    _check_cancel(cancel)


@dataclass
class LinkStatus:
    transport: str
    paired: bool
    registered: bool = False
    muse_name: str | None = None
    node_id: str | None = None
    detail: str = ""
    #: The musegadget service socket this transport was configured with
    #: (``--endpoint``). Reported so the flag is observable; the real transport
    #: uses it once it goes through the service (swarm-erj.44).
    endpoint: str | None = None


class LinkTransport:
    """The Link primitives muse-core needs, transport-independent."""

    kind = "base"

    async def start(self) -> None:
        """Connect / verify. No-op for transports that need nothing."""

    async def close(self) -> None:
        """Release the transport."""

    async def send(self, message: str, session_id: str | None = None) -> dict:
        """Send a user message to Muse (``send`` primitive)."""
        raise NotImplementedError

    async def ask(self, message: str, session_id: str,
                  timeout_s: float | None = None,
                  cancel: asyncio.Event | None = None) -> str:
        """Send and wait for Muse's reply (``ask`` primitive).

        ``timeout_s`` is the caller's own bound on the wait. ``None`` (the
        default) sets no product deadline: the direct Link waits until Muse
        replies or ``cancel`` is set, and the service socket waits as long as
        one request can (its own ``MAX_WAIT_S``). A turn has no 120 s product
        deadline: a slow answer is a state the UI shows, not a failure
        (swarm-olwfp).

        ``cancel``, when given, is observed while the reply is awaited: a set
        event abandons the wait by raising :class:`LinkCancelled`, so a
        cancelled session never waits out an explicit timeout.
        """
        raise NotImplementedError

    async def ensure(self, session_id: str, cwd: str = "") -> None:
        """Record that a chat was minted, if this transport can pre-create one.

        ``session/new`` mints the id, but over Link a chat comes into being
        with its first send to a fresh UUID. A transport whose chats outlive
        the process records the mint here so ``exists`` answers True before
        that first send; one that cannot pre-create a chat does nothing, which
        is exactly the real transport's behaviour.
        """
        return None

    async def known_chats(self) -> list[dict]:
        """Chats this transport can still see, as ``{session_id, cwd, updated_at}``.

        Empty by default: a transport that only knows the chats of this process
        (real Link) enumerates nothing, so ``session/list`` stays as it was.
        """
        return []

    async def exists(self, session_id: str) -> bool:
        """True if Muse has seen this side chat (``exists`` primitive)."""
        raise NotImplementedError

    async def history(self, session_id: str) -> list[dict]:
        """Newest <=50 events for the chat (``history`` primitive)."""
        raise NotImplementedError

    async def history_report(self, session_id: str) -> HistoryReport:
        """The chat's history *and* where it came from.

        The default is the transport's own live buffer: honest about being a
        fallback, never presented as the chat's stored history.  Transports
        with an authoritative source (mock's store, the deterministic Link
        read) override this.
        """
        events = await self.history(session_id)
        return HistoryReport(events=events, source=SOURCE_BUFFER,
                             note=getattr(self, "history_note", None),
                             pages=0, messages=len(events), truncated=False,
                             authoritative=False)

    async def events(self, session_id: str) -> list[dict]:
        """Live-subscription events buffered for the chat (``events``)."""
        raise NotImplementedError

    async def voice(self, wav_b64: str, session_id: str | None, message: str = "") -> dict:
        """Post a WAV voice note (``voice`` primitive, <= 2 MiB)."""
        raise NotImplementedError

    # -- live voice calls (swarm-rcmc.1) ----------------------------------
    # The defaults answer unsupported, the same shape as the service socket
    # voice-note gap: a gap is a sentence, never an exception a client must
    # decode. Transports that can carry a call delegate to a VoiceCallDriver
    # (see muse_core.voice); the agent attaches its own driver so call events
    # reach the client as session updates.

    def attach_voice_driver(self, driver) -> None:
        # Attach the call driver notifications should flow through.
        self._voice_driver = driver

    async def voice_call_start(self, session_id: str | None = None) -> dict:
        return {"ok": False, "unsupported": True,
                "sentence": "voice calls are not available on this transport",
                "transport": self.kind}

    async def voice_call_end(self, reason: str = "local_stop") -> dict:
        return {"ok": False, "unsupported": True,
                "sentence": "voice calls are not available on this transport",
                "transport": self.kind}

    async def voice_call_mute(self, muted: bool = True) -> dict:
        return {"ok": False, "unsupported": True,
                "sentence": "voice calls are not available on this transport",
                "transport": self.kind}

    async def voice_call_devices(self) -> dict:
        return {"ok": False, "unsupported": True,
                "sentence": "voice calls are not available on this transport",
                "transport": self.kind}

    async def voice_call_state(self) -> dict:
        return {"ok": True, "transport": self.kind, "state": "idle",
                "active": False}

    async def status(self) -> LinkStatus:
        raise NotImplementedError


# ---------------------------------------------------------------- mock ---

@dataclass
class _MockSession:
    """One mock chat: its events, plus what the store needs to keep it."""

    session_id: str
    events: list[dict] = field(default_factory=list)
    cwd: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def log(self, role: str, text: str) -> dict:
        event = {
            "type": "event",
            "role": role,
            "text": text,
            "session_id": self.session_id,
            "ts": time.time(),
        }
        self.events.append(event)
        self.updated_at = event["ts"]
        return event

    def to_record(self) -> dict:
        from .mockstore import RECORD_VERSION

        return {
            "version": RECORD_VERSION,
            "session_id": self.session_id,
            "cwd": self.cwd,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "events": [dict(e) for e in self.events],
        }

    @classmethod
    def from_record(cls, record: dict) -> "_MockSession":
        events = [dict(e) for e in record.get("events") or []
                  if isinstance(e, dict)]
        return cls(
            session_id=record["session_id"],
            events=events,
            cwd=record.get("cwd") or "",
            created_at=float(record.get("created_at") or 0.0),
            updated_at=float(record.get("updated_at") or 0.0),
        )


@dataclass
class MockAsk:
    """One scripted behaviour for the mock ``ask`` primitive.

    ``mode`` selects what the next ask does:

    ``reply``       answer at once with ``message`` (the ordinary mock reply
                    when ``message`` is None) — the default behaviour;
    ``parts``       stream ``parts`` with ``delay_s`` between them, then
                    return them joined (a multi-part reply);
    ``stall``       wait ``delay_s``, then answer with ``message``;
    ``error``       raise :class:`LinkError` with ``message``;
    ``not_paired``  raise :class:`LinkNotPaired` with ``message``.

    A scripted behaviour is consumed by one ask, so a mode written for one
    test never leaks into the next one.
    """

    MODES = ("reply", "parts", "stall", "error", "not_paired")

    mode: str = "reply"
    delay_s: float = 0.0
    parts: tuple[str, ...] = ()
    message: str | None = None

    def __post_init__(self) -> None:
        if self.mode not in self.MODES:
            raise ValueError(f"unknown mock ask mode {self.mode!r}"
                             f" (want one of {', '.join(self.MODES)})")
        if self.mode == "parts" and not self.parts:
            raise ValueError("parts mode needs at least one part")
        if self.delay_s < 0:
            raise ValueError("delay_s must be >= 0")


class MockLinkTransport(LinkTransport):
    """Deterministic Link with durable chats. No network, no pairing, no token.

    By default every ask answers immediately with the labelled mock reply.
    Tests can script the next ask(s) with :meth:`script` — success, a
    multi-part reply, a stall, a ``LinkError`` or a ``LinkNotPaired`` — so
    the transport's failure and timing branches are reachable from the suite.

    Chats are **not** process-local: identity and history live in
    :class:`~muse_core.mockstore.MockChatStore`, so a chat minted by one
    process is still there — same id, same history, in order — for the next
    one. ``state_dir`` selects where; the default is
    ``$MUSE_MOCK_STATE_DIR``, else ``$XDG_STATE_HOME/muse-core/mock``
    (``~/.local/state/muse-core/mock``).
    """

    kind = "mock"

    def __init__(self, state_dir: str | os.PathLike | None = None) -> None:
        self._sessions: dict[str, _MockSession] = {}
        self._lock = asyncio.Lock()
        self._script: dict[str | None, list[MockAsk]] = {}
        self._store = MockChatStore(state_dir)
        self._voice_driver = None
        self.voice_events: list[dict] = []

    @property
    def state_dir(self) -> "os.PathLike[str]":
        """Where this transport's chats are kept on disk."""
        return self._store.root

    def _stored(self, session_id: str) -> _MockSession | None:
        """The in-memory chat, or one hydrated from disk. Never creates."""
        session = self._sessions.get(session_id)
        if session is not None:
            return session
        record = self._store.load(session_id)
        if record is None:
            return None
        session = _MockSession.from_record(record)
        self._sessions[session_id] = session
        return session

    def _session(self, session_id: str) -> _MockSession:
        """The chat, created in memory and on disk if this is its first event."""
        session = self._stored(session_id)
        if session is None:
            session = _MockSession(session_id)
            self._sessions[session_id] = session
        return session

    def _persist(self, session: _MockSession) -> None:
        self._store.save(session.to_record())

    def script(self, behaviour: MockAsk, session_id: str | None = None) -> "MockLinkTransport":
        """Queue one scripted ``ask`` behaviour.

        With ``session_id`` the behaviour applies to that chat only; without
        it, to the next ask on any chat. Returns ``self`` so a test can chain.
        """
        self._script.setdefault(session_id, []).append(behaviour)
        return self

    def _next_ask(self, session_id: str) -> MockAsk | None:
        """Pop the next scripted behaviour: per-chat first, then per-transport."""
        for key in (session_id, None):
            queue = self._script.get(key)
            if queue:
                return queue.pop(0)
        return None

    async def _log(self, session_id: str, role: str, text: str) -> None:
        async with self._lock:
            session = self._session(session_id)
            session.log(role, text)
            self._persist(session)

    async def _play(self, behaviour: MockAsk, message: str,
                    session_id: str, cancel: asyncio.Event | None = None) -> str:
        """Carry out a scripted ask and record what Muse would have said."""
        if behaviour.mode == "parts":
            chunks = []
            for part in behaviour.parts:
                await _await_or_cancel(behaviour.delay_s, cancel)
                await self._log(session_id, "assistant", part)
                chunks.append(part)
            return "".join(chunks)
        await _await_or_cancel(behaviour.delay_s, cancel)
        reply = (behaviour.message if behaviour.message is not None
                 else self._mock_reply(message, session_id))
        await self._log(session_id, "assistant", reply)
        return reply

    @staticmethod
    def _mock_reply(message: str, session_id: str) -> str:
        return (
            "[mock link] Muse heard: "
            f"{message!r} (chat {session_id[:8]}…). "
            "This is the mock Link transport — pair a gadget "
            "(`musegadget pair`) for a live Muse reply."
        )

    async def send(self, message: str, session_id: str | None = None) -> dict:
        session_id = session_id or str(uuid.uuid4())
        async with self._lock:
            session = self._session(session_id)
            session.log("user", message)
            session.log("assistant", self._mock_reply(message, session_id))
            self._persist(session)
        return {"ok": True, "sent": True, "session_id": session_id,
                "transport": "mock"}

    async def ask(self, message: str, session_id: str,
                  timeout_s: float | None = None,
                  cancel: asyncio.Event | None = None) -> str:
        _check_cancel(cancel)
        behaviour = self._next_ask(session_id)
        if behaviour is None:
            # Default path: unchanged, byte for byte.
            await self.send(message, session_id)
            _check_cancel(cancel)
            return self._mock_reply(message, session_id)
        # The unusable-Link modes raise before the message is logged, exactly
        # as the real transport raises from start() before send_chat.
        if behaviour.mode == "not_paired":
            raise LinkNotPaired(behaviour.message or (
                "not paired; run `musegadget pair` in the Muse app first "
                "(Developer mode on, Settings > Devices)"))
        if behaviour.mode == "error":
            raise LinkError(behaviour.message or "mock Link failure")
        await self._log(session_id, "user", message)
        return await self._play(behaviour, message, session_id, cancel)

    async def ensure(self, session_id: str, cwd: str = "") -> None:
        """Record a minted chat so ``exists`` is True before its first send."""
        async with self._lock:
            session = self._session(session_id)
            if cwd and not session.cwd:
                session.cwd = cwd
            self._persist(session)

    async def known_chats(self) -> list[dict]:
        return [
            {"session_id": record["session_id"],
             "cwd": record.get("cwd") or "",
             "updated_at": record.get("updated_at")}
            for record in self._store.records()
        ]

    async def exists(self, session_id: str) -> bool:
        # Read-only on purpose: asking about an id must not mint it, or a load
        # of a chat nobody created would start existing by being asked about.
        return self._stored(session_id) is not None

    async def history(self, session_id: str) -> list[dict]:
        session = self._stored(session_id)
        if session is None:
            return []
        return [dict(e) for e in session.events[-MAX_HISTORY_EVENTS:]]

    async def history_report(self, session_id: str) -> HistoryReport:
        events = await self.history(session_id)
        # The mock store is the chat: this is a stored history, not a buffer.
        return HistoryReport(events=events, source=SOURCE_MOCK, note=None,
                             pages=1, messages=len(events), truncated=False,
                             authoritative=True)

    async def events(self, session_id: str) -> list[dict]:
        return await self.history(session_id)

    async def voice(self, wav_b64: str, session_id: str | None, message: str = "") -> dict:
        raw = base64.b64decode(wav_b64 or "", validate=True) if wav_b64 else b""
        if len(raw) > 2 * 1024 * 1024:
            raise LinkError("voice note must contain at most 2 MiB of WAV audio")
        session_id = session_id or str(uuid.uuid4())
        reply = self._mock_reply(message or "[voice note]", session_id)
        async with self._lock:
            session = self._session(session_id)
            session.log("assistant", reply)
            self._persist(session)
        return {"ok": True, "session_id": session_id, "reply": reply,
                "transport": "mock"}

    def _own_voice_driver(self):
        if self._voice_driver is None:
            from .voice import VoiceCallDriver
            self._voice_driver = VoiceCallDriver(
                transport_kind="mock", on_event=self.voice_events.append)
        return self._voice_driver

    async def voice_call_start(self, session_id: str | None = None) -> dict:
        return await self._own_voice_driver().start(session_id)

    async def voice_call_end(self, reason: str = "local_stop") -> dict:
        return await self._own_voice_driver().end(reason)

    async def voice_call_mute(self, muted: bool = True) -> dict:
        return await self._own_voice_driver().set_muted(muted)

    async def voice_call_devices(self) -> dict:
        return self._own_voice_driver().devices()

    async def voice_call_state(self) -> dict:
        return self._own_voice_driver().state()

    async def status(self) -> LinkStatus:
        return LinkStatus(transport="mock", paired=False,
                          detail="mock transport: no pairing, no live Muse")


# ---------------------------------------------------------------- real ---

def gadget_available() -> bool:
    """True if the Link client module this transport needs can be imported.

    Delegates to :mod:`muse_core.sdk`, the one place that answers SDK
    availability for the device/identity surface as well. The artifact ships
    ``musegadget.fileops`` only (swarm-erj.43), so this is the *direct* transport's
    question - ``musegadget.link_client`` - and a bundle on its own answers False.
    """
    return sdk_seam.available()


def _event_payload(event: dict) -> dict:
    """An event's ``payload`` object, or an empty one."""
    payload = event.get("payload") if isinstance(event, dict) else None
    return payload if isinstance(payload, dict) else {}


def _event_kind(event: dict) -> str:
    """Muse's event kind. The measured live shape names it ``event``."""
    for key in ("event", "type"):
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _event_seq(event: dict) -> int | None:
    """The event's ordering number: ``payload.seq`` first, then the top level."""
    for source in (_event_payload(event), event):
        seq = source.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            return seq
    return None


def _http_status(exc: BaseException | None) -> int | None:
    """The HTTP status an SDK stream error carries, if it carries one."""
    status = getattr(exc, "status", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return status
    return None


def _stream_path(exc: BaseException | None) -> str:
    """The request an SDK stream error names, defaulting to the chat stream."""
    path = getattr(exc, "path", None)
    return path if isinstance(path, str) and path else SUBSCRIBE_PATH


def _is_unknown_chat(exc: BaseException | None) -> bool:
    """True for the one expected refusal: HTTP 404 on ``/chat/subscribe``.

    A side chat Muse has never seen does not exist to subscribe to — it comes
    into being with its first message. The SDK treats that same 404 the same
    way (``service.send_and_wait`` marks the chat ``fresh``).
    """
    return (isinstance(exc, ConnectionError)
            and _http_status(exc) == 404
            and _stream_path(exc) == SUBSCRIBE_PATH)


def _stream_problem(exc: BaseException | None) -> str:
    """Why a chat subscription ended, in words the caller can act on.

    Never Muse's words: this explains the transport, and it is never a reply.
    """
    if exc is None:
        return "Muse closed the reply stream"
    status = _http_status(exc)
    if status is not None:
        return f"{_stream_path(exc)} failed: HTTP {status}"
    if isinstance(exc, ValueError):  # the SDK's own size/protocol bounds
        return str(exc)
    return f"the reply stream failed ({type(exc).__name__})"


def _classify_stream_failure(exc: BaseException) -> str:
    """Whether a chat subscription's end can be recovered by subscribing again.

    Read from the SDK, not guessed:

    * ``subscribe_chat`` raises out of its ``async with stream_http(...)``
      block, so that generator's ``finally`` resets and closes the HTTP
      stream. The read loop is abandoned whole — there is never a
      half-consumed stream left buffered to resume.
    * ``chat_subscribed`` is cleared, but the ``opened`` event a caller passed
      in is **not**: it stays set for the stream that produced it.
    * ``/chat/subscribe`` is live-only with no backlog, so a fresh subscribe
      starts at Muse's present, never at the event that was dropped.

    An HTTP refusal (:class:`HttpStreamError`) and the SDK's own bounds
    (``ValueError``: an event over 256 KiB, a protocol bound) are definite
    answers about this stream — subscribing again cannot recover the event
    that broke it, so they are unrecoverable. A dropped connection is the one
    case where another subscribe can open a working stream.
    """
    if _http_status(exc) is not None:
        return UNRECOVERABLE      # Muse answered the subscribe; retrying is a lie
    if isinstance(exc, ValueError):
        return UNRECOVERABLE      # oversized event / protocol bound
    if isinstance(exc, (ConnectionError, OSError, TimeoutError,
                        asyncio.IncompleteReadError)):
        return RECOVERABLE        # the stream dropped under us
    return UNRECOVERABLE          # unknown: do not guess in Muse's favour


class _Subscription:
    """One chat's live subscription: did it open, and why did it end.

    The pump that fills this records events it *received* and nothing else, so
    a transport failure is never readable as Muse's reply: it lands here (and
    in :meth:`RealLinkTransport.status`) instead of in the reply buffer.
    """

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.opened = asyncio.Event()  # the SDK's opened=Event, set on accept
        self.task: asyncio.Task | None = None
        self.error: BaseException | None = None

    @property
    def finished(self) -> bool:
        """True once the stream is over, cleanly or not."""
        return self.task is not None and self.task.done()

    @property
    def failure(self) -> BaseException | None:
        """The error that ended the stream, if it ended because of one."""
        return self.error if self.finished else None

    def problem(self) -> str:
        """The ended stream's reason, for a message or a status detail."""
        return _stream_problem(self.failure)


class _ReplyTurn:
    """The text Muse streams for one message, assembled in payload.seq order.

    Measured on the live Link: delta.message_start, one delta.text_append per
    fragment with payload.text set and payload.message_id / increasing
    payload.seq shared, then delta.message_done with no text. A fragment is
    not an answer - the first one measured was "Got" - so nothing is returned
    until message_done, and no other message's fragments join this turn.

    seq is the stream's own numbering, shared with events that are not reply
    text (agent.status and others), so a gap is reported only when the missing
    number never arrived at all: then text really was dropped.
    """

    def __init__(self) -> None:
        self.message_id: str | None = None
        self.fragments: dict[int, str] = {}   # seq -> fragment, byte-exact
        self.unsequenced: list[str] = []      # fragments with no seq, arrival order
        self.direct: str | None = None        # an older shape names a whole reply
        self.done = False
        self.seen_seqs: set[int] = set()      # every seq the stream delivered

    # -- ingestion ------------------------------------------------------
    def note_seq(self, event: dict) -> None:
        """Remember a seq the stream delivered, reply text or not."""
        seq = _event_seq(event)
        if seq is not None:
            self.seen_seqs.add(seq)

    def take(self, event: dict) -> None:
        """Absorb one event. Deltas accumulate; other shapes finish the turn."""
        if not isinstance(event, dict):
            return
        kind = _event_kind(event)
        payload = _event_payload(event)
        self.note_seq(event)
        if kind in (DELTA_START, DELTA_TEXT, DELTA_DONE):
            message_id = payload.get("message_id")
            if not isinstance(message_id, str) or not message_id:
                return  # cannot be correlated with a message, so never text
            if self.message_id is None:
                self.message_id = message_id
            elif message_id != self.message_id:
                return  # another message's fragments never join this reply
            if kind == DELTA_TEXT:
                text = payload.get("text")
                if not isinstance(text, str) or not text:
                    return
                seq = _event_seq(event)
                if seq is None:
                    self.unsequenced.append(text)
                else:
                    self.fragments[seq] = text
            elif kind == DELTA_DONE:
                self.done = True
            return
        # An older shape (and the mock's) names a whole reply in one event.
        text = _event_text(event)
        if text:
            self.direct = text
            self.done = True

    # -- result ---------------------------------------------------------
    @property
    def text(self) -> str:
        """The reply: fragments joined in seq order, byte-exact (never padded)."""
        if self.direct is not None:
            return self.direct
        return ("".join(self.fragments[seq] for seq in sorted(self.fragments))
                + "".join(self.unsequenced))

    @property
    def empty(self) -> bool:
        """True when nothing of a reply has arrived."""
        return (self.direct is None and not self.fragments
                and not self.unsequenced)

    def gaps(self) -> list[int]:
        """Seq numbers in the reply's range that never arrived at all."""
        seqs = sorted(self.fragments)
        if len(seqs) < 2 or seqs[-1] - seqs[0] > MAX_SEQ_GAP_SCAN:
            return []
        return [seq for seq in range(seqs[0], seqs[-1] + 1)
                if seq not in self.fragments and seq not in self.seen_seqs]


class RealLinkTransport(LinkTransport):
    """Live Link via the official musegadget package.

    Mirrors ``Service._session`` in the SDK's ``service.py``: pairing from
    ``pairing.json``, VM lookup with the pairing's access token, default VM,
    then ``LinkSession(noise_host=..., vm_id=..., vm_auth_token=...,
    device=describe(), run_command=executor.run,
    invoke_slots=Semaphore(MAX_CONCURRENT_INVOKES))``.

    ``ask`` correlation is best-effort: Muse's replies do not name the
    message they answer, so one waiting request at a time per chat (the SDK
    service keeps the same rule — see its ``_reply_waits`` comment).
    """

    kind = "real"

    def __init__(self, device_commands=None, endpoint=None) -> None:
        self._device_commands = device_commands  # DeviceCommands, for run_command
        # The musegadget service socket --endpoint selects. Recorded and
        # reported now; the service transport (swarm-erj.44) consumes it.
        self.endpoint = str(endpoint) if endpoint else None
        self._session = None          # musegadget.link_client.LinkSession
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._buffers: dict[str, list[dict]] = {}
        self._subs: dict[str, _Subscription] = {}
        self._ask_locks: dict[str, asyncio.Lock] = {}
        self._sent: set[str] = set()       # chats a message has been sent to
        self._received: dict[str, int] = {}  # events appended per chat, ever
        self._trimmed: dict[str, int] = {}   # events the history cap dropped
        self._muse_activity: str | None = None  # agent.status activity_text
        self._stream_ended: str | None = None  # last terminal stream failure
        self._stream_note: str | None = None   # last reconnect, for status
        # The deterministic read opens its OWN unregistered Link session; it
        # never rides this transport's registered one (swarm-okq9).
        self._history_reader = HistoryReader()
        self._voice_driver = None
        self.voice_events: list[dict] = []
        self._started = False

    # -- lifecycle ------------------------------------------------------
    async def start(self) -> None:
        if self._started:
            return
        if not gadget_available():
            raise LinkUnavailable(
                "musegadget.link_client not found at "
                f"{sdk_seam.source_path()}: the direct (real) transport opens "
                "the Link itself, so it needs the full SDK, which ships with the "
                "musegadget service rather than inside this app. Use "
                "--transport service to reach Muse through the running service, "
                "or pass --sdk-src PATH to an SDK checkout"
            )
        from musegadget import config

        pairing = config.load_json(config.PAIRING_FILE)
        if not pairing or not pairing.get("access_token"):
            raise LinkNotPaired(
                "not paired; run `musegadget pair` in the Muse app first "
                "(Developer mode on, Settings > Devices). muse-core never "
                "asks for or stores an SDK token."
            )
        self._pairing = pairing
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._run_session())
        # Wait until the session registers (or fail fast on pairing errors).
        for _ in range(100):
            if self._session is not None and self._session.registered.is_set():
                break
            if self._task.done():
                raise LinkUnavailable(f"Link session ended: {self._task.result()!r}")
            await asyncio.sleep(0.1)
        else:
            raise LinkUnavailable("timed out waiting for the Link session to register")
        self._started = True

    async def _run_session(self):
        """Build and run one LinkSession, as Service._session does."""
        from musegadget import config, muse_api, server_hosts, tls
        from musegadget.executor import Account, Executor
        from musegadget import commands as gadget_commands
        from musegadget.identity import Identity, load_or_create
        from musegadget.link_client import LinkSession

        tls.client_context()
        pairing = self._pairing
        api = muse_api.api_root(pairing.get("api_url_v2", ""))
        vms, status = await asyncio.to_thread(
            muse_api.fetch_vms_with_status, pairing["access_token"], api)
        if status != 200 or not vms:
            raise LinkUnavailable(f"VM lookup failed (status {status}); "
                                  "refresh the paired device credentials")
        vm = next((v for v in vms if v.get("is_default")), vms[0])
        identity: Identity = load_or_create()
        identity = identity.for_pairing(pairing)
        executor = Executor(Account.current(),
                            gadget_commands.load(config.commands_dir()))
        device = self._describe(identity, executor)
        session = LinkSession(
            noise_host=server_hosts.noise_host(pairing.get("noise_host")),
            vm_id=vm["vm_id"] or vm["vm_name"],
            vm_auth_token=pairing["access_token"],
            device=device,
            run_command=executor.run,
            invoke_slots=asyncio.Semaphore(4),  # MAX_CONCURRENT_INVOKES
        )
        self._session = session
        return await session.run(self._stop)

    @staticmethod
    def _describe(identity, executor):
        """The registration description: our own identity and guide."""
        from .identity import describe

        return describe(
            node_id=identity.node_id,
            display_name=identity.ble_name,
            commands=executor.specs(node_id=identity.node_id,
                                    display_name=identity.ble_name),
        )

    async def close(self) -> None:
        if self._stop is not None:
            self._stop.set()
        for sub in list(self._subs.values()):
            if sub.task is not None:
                sub.task.cancel()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
        await self._history_reader.close()
        self._started = False

    def _require_session(self):
        if self._session is None or not self._started:
            raise LinkUnavailable("real Link session is not running; call start() first")
        return self._session

    # -- primitives -----------------------------------------------------
    async def send(self, message: str, session_id: str | None = None) -> dict:
        session = self._require_session()
        result = await session.send_chat(message, session_id=session_id)
        return {"ok": True, "sent": True,
                "session_id": session_id, "transport": "real",
                "result": result}

    async def ask(self, message: str, session_id: str,
                  timeout_s: float | None = None,
                  cancel: asyncio.Event | None = None) -> str:
        session = self._require_session()
        lock = self._ask_locks.setdefault(session_id, asyncio.Lock())
        _check_cancel(cancel)
        # One waiter per chat: replies do not name the message they answer.
        async with lock:
            # No caller bound means no deadline: the Link has no reply-state
            # signal, and a turn that is still thinking is not a failure.
            deadline = (None if timeout_s is None
                        else time.monotonic() + timeout_s)
            # The SDK's own order (service.send_and_wait): follow first, so no
            # reply can arrive before we are listening.
            sub = await self._open_subscription(session_id, deadline, cancel)
            fresh = False
            if not sub.opened.is_set():
                # Muse does not know a chat it has never been sent to: the
                # message creates it, so this 404 is expected, not a failure.
                if _is_unknown_chat(sub.failure) and session_id not in self._sent:
                    fresh = True
                else:
                    raise LinkError(
                        "could not follow Muse's replies "
                        f"({sub.problem()}); the message was not sent")
            # Where this ask starts in the chat's events. Counted on the
            # transport, not by buffer index: the pump trims the buffer to
            # MAX_HISTORY_EVENTS, which would drift an index under us.
            cursor = self._received.get(session_id, 0)
            await session.send_chat(message, session_id=session_id)
            self._sent.add(session_id)
            if fresh:
                # The chat exists now, so this subscribe must succeed.
                sub = await self._open_subscription(session_id, deadline, cancel)
                if not sub.opened.is_set():
                    raise LinkError(
                        "sent the message, but could not follow Muse's replies "
                        f"({sub.problem()})")
            turn = _ReplyTurn()
            while deadline is None or time.monotonic() < deadline:
                # The cancel event is observed while the ask is in flight, not
                # only after it returns: that is what made an Esc in the TUI
                # hang the session for the whole wait.
                _check_cancel(cancel)
                cursor = self._consume(session_id, cursor, turn)
                if turn.done:
                    # The reply is every fragment joined - never the first one,
                    # which is all a single delta.text_append carries.
                    self._finish_turn(session_id, turn)
                    return turn.text
                if sub.finished:
                    # A reply that already arrived wins over the stream's end;
                    # with no reply, the failure is a failure, not an answer.
                    raise LinkError(
                        "the reply stream ended before Muse answered "
                        f"({sub.problem()})")
                await _await_or_cancel(0.2, cancel)
            # A deadline can land mid-reply. What arrived is returned and marked
            # partial in status(), never presented as the whole answer. The
            # deadline only exists when the caller asked for one.
            if not turn.empty:
                self._note(f"chat {session_id}: reply incomplete at the deadline "
                           "(no delta.message_done); returning what arrived")
                return turn.text
            if timeout_s is not None:
                raise LinkError(
                    f"timed out after {timeout_s:g}s waiting for Muse's reply")
            raise LinkError("the wait ended without Muse's reply")

    def _ensure_subscriber(self, session_id: str) -> _Subscription:
        """Start the chat's subscriber unless it is running; return it.

        Returns as soon as the stream task exists: the caller waits on
        ``sub.opened`` (or on the task ending) with
        :meth:`_open_subscription`. ``subscribe_chat``'s ``opened=Event`` is
        the SDK's own signal that Muse accepted the subscription — muse-core
        reads it rather than guessing with a sleep.
        """
        session = self._require_session()
        sub = self._subs.get(session_id)
        if sub is not None and not sub.finished:
            return sub
        self._buffers.setdefault(session_id, [])
        sub = _Subscription(session_id)
        sub.task = asyncio.create_task(self._pump(sub, session))
        self._subs[session_id] = sub
        return sub

    async def _pump(self, sub: _Subscription, session) -> None:
        """Buffer the chat's events. A stream failure is never an event.

        A failure is classified (:func:`_classify_stream_failure`): a dropped
        stream is re-opened a bounded number of times, and everything else
        ends the subscription with its reason recorded on it and in
        :meth:`status` — while every event already received stays buffered.
        """
        attempts = 0
        while True:
            try:
                async for event in session.subscribe_chat(sub.session_id,
                                                          opened=sub.opened):
                    if attempts:
                        self._stream_note = (
                            f"chat {sub.session_id}: reply stream reconnected "
                            f"after {attempts} attempt(s)")
                        self._stream_ended = None  # this stream works again
                        attempts = 0
                    buf = self._buffers.setdefault(sub.session_id, [])
                    buf.append(event)
                    # Counted on the transport, so an ask's cursor survives the
                    # history cap trimming the front of this buffer.
                    self._received[sub.session_id] = (
                        self._received.get(sub.session_id, 0) + 1)
                    if len(buf) > MAX_HISTORY_EVENTS:
                        drop = len(buf) - MAX_HISTORY_EVENTS
                        del buf[:drop]
                        self._trimmed[sub.session_id] = (
                            self._trimmed.get(sub.session_id, 0) + drop)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Recorded on the subscription and in status — never appended
                # to the reply buffer, where the reply loop would read it as
                # Muse's answer. That lie is what this bead removes.
                why = _stream_problem(exc)
                if (_classify_stream_failure(exc) == RECOVERABLE
                        and attempts < MAX_STREAM_RECONNECTS):
                    attempts += 1
                    self._stream_note = (
                        f"chat {sub.session_id}: reply stream dropped ({why}); "
                        f"reconnect {attempts}/{MAX_STREAM_RECONNECTS}")
                    await asyncio.sleep(STREAM_RECONNECT_DELAY_S)
                    continue
                sub.error = exc
                self._stream_ended = f"{why} (chat {sub.session_id})"
                return
            # Muse ended the stream itself: nothing to reuse, nothing to retry.
            self._stream_ended = (f"Muse closed the reply stream "
                                  f"(chat {sub.session_id})")
            return

    async def _open_subscription(self, session_id: str, deadline: float | None,
                                 cancel: "asyncio.Event | None" = None,
                                 ) -> _Subscription:
        """Return the chat's subscription once it opened, ended, or timed out.

        ``deadline`` of ``None`` means the caller set no bound: wait until the
        subscription opens or ends, or ``cancel`` is set.
        """
        sub = self._ensure_subscriber(session_id)
        while not sub.opened.is_set() and not sub.finished:
            if deadline is None:
                step = 0.05
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                step = min(0.05, remaining)
            _check_cancel(cancel)
            await _await_or_cancel(step, cancel)
        return sub

    def _note(self, text: str) -> None:
        """A transport fact for status().detail: never a reply, never buffered."""
        self._stream_note = text

    def _consume(self, session_id: str, cursor: int, turn: "_ReplyTurn") -> int:
        """Feed the turn every event this ask has not seen; return the cursor."""
        buf = self._buffers.get(session_id, [])
        trimmed = self._trimmed.get(session_id, 0)
        if cursor < trimmed:
            self._note(f"chat {session_id}: reply events outran the "
                       f"{MAX_HISTORY_EVENTS}-event buffer; text may be incomplete")
            cursor = trimmed
        while cursor - trimmed < len(buf):
            event = buf[cursor - trimmed]
            if _event_kind(event) == AGENT_STATUS:
                # Progress for the status line - never the reply, never text.
                activity = _event_payload(event).get("activity_text")
                if isinstance(activity, str) and activity.strip():
                    self._muse_activity = activity.strip()
                turn.note_seq(event)
            else:
                turn.take(event)
            cursor += 1
            if turn.done:
                break
        return cursor

    def _finish_turn(self, session_id: str, turn: "_ReplyTurn") -> None:
        """Record what the caller should know about the reply, in status detail."""
        gaps = turn.gaps()
        if gaps:
            missing = ", ".join(str(seq) for seq in gaps)
            self._note(f"chat {session_id}: reply seq gap (seq {missing} "
                       "never arrived); text may be incomplete")
        if turn.unsequenced:
            self._note(f"chat {session_id}: reply fragments came without seq; "
                       "joined in arrival order")


    async def exists(self, session_id: str) -> bool:
        session = self._require_session()
        side_chat = await session.open_side_chat(session_id)
        return bool(side_chat.exists)

    async def history(self, session_id: str) -> list[dict]:
        # Link has no backlog: history is what the live subscription saw.
        self._ensure_subscriber(session_id)
        await asyncio.sleep(0.1)
        return [dict(e) for e in self._buffers.get(session_id, [])[-MAX_HISTORY_EVENTS:]]

    async def history_report(self, session_id: str) -> HistoryReport:
        """Read the chat's stored history over a private direct Link.

        The ordinary path (this registered session) is untouched.  When the
        private read is unavailable, the live buffer is returned WITH the
        reason, so an empty list is never mistaken for an empty chat.
        """
        try:
            return await self._history_reader.read(session_id)
        except HistoryUnavailable as exc:
            events = await self.history(session_id)
            return HistoryReport(events=events, source=SOURCE_BUFFER,
                                 note=str(exc), pages=0,
                                 messages=len(events), truncated=False,
                                 authoritative=False)

    async def events(self, session_id: str) -> list[dict]:
        return await self.history(session_id)

    async def voice(self, wav_b64: str, session_id: str | None, message: str = "") -> dict:
        session = self._require_session()
        raw = base64.b64decode(wav_b64 or "", validate=True) if wav_b64 else b""
        result = await session.send_voice(raw, session_id=session_id, message=message)
        return {"ok": True, "session_id": session_id,
                "transport": "real", "result": result}

    def _own_voice_driver(self):
        if self._voice_driver is None:
            from .voice import VoiceCallDriver
            self._voice_driver = VoiceCallDriver(
                transport_kind="real", on_event=self.voice_events.append)
        return self._voice_driver

    async def voice_call_start(self, session_id: str | None = None) -> dict:
        return await self._own_voice_driver().start(session_id)

    async def voice_call_end(self, reason: str = "local_stop") -> dict:
        return await self._own_voice_driver().end(reason)

    async def voice_call_mute(self, muted: bool = True) -> dict:
        return await self._own_voice_driver().set_muted(muted)

    async def voice_call_devices(self) -> dict:
        return self._own_voice_driver().devices()

    async def voice_call_state(self) -> dict:
        return self._own_voice_driver().state()

    async def status(self) -> LinkStatus:
        paired = False
        node_id = None
        try:
            from musegadget import config
            pairing = config.load_json(config.PAIRING_FILE)
            paired = bool(pairing and pairing.get("access_token"))
            ident = config.load_json(config.IDENTITY_FILE) or {}
            node_id = ident.get("node_id")
        except Exception:
            pass
        session = self._session
        detail = "live Link" if self._started else "real transport, not started"
        if self._muse_activity:
            # agent.status is progress, never a reply: it belongs here, where
            # the TUI status line can show it instead of a bare spinner.
            detail = f"{detail}; Muse: {self._muse_activity}"
        if self._stream_note:
            detail = f"{detail}; {self._stream_note}"
        if self._stream_ended:
            # A terminal stream failure is a transport fact the caller reads
            # here, not a buffer entry it mistakes for a reply.
            detail = f"{detail}; reply stream ended: {self._stream_ended}"
        return LinkStatus(
            transport="real", paired=paired,
            registered=bool(session and session.registered.is_set()),
            muse_name=getattr(session, "muse_name", None),
            node_id=node_id,
            endpoint=self.endpoint,
            detail=detail,
        )


def _event_text(event: dict) -> str | None:
    """One event's own text, payload first - a fragment, never a whole reply.

    muse-core read top-level keys only, so a live reply (payload.text on
    delta.text_append) was never seen and every ask timed out. A single
    fragment is still not an answer: _ReplyTurn joins them all.
    """
    if not isinstance(event, dict):
        return None
    kind = _event_kind(event)
    if kind == AGENT_STATUS:
        return None  # payload.activity_text is progress, not a reply
    payload = _event_payload(event)
    if kind == DELTA_TEXT:
        text = payload.get("text")
        return text if isinstance(text, str) and text else None
    for source in (payload, event):
        for key in ("text", "reply", "message", "content"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, dict):
                text = value.get("text")
                if isinstance(text, str) and text.strip():
                    return text
    return None


def make_transport(
    kind: str | None = None,
    *,
    state_dir: str | os.PathLike[str] | None = None,
    endpoint: str | os.PathLike[str] | None = None,
) -> LinkTransport:
    """Build the Link transport from an explicit choice.

    ``kind`` is the ``--transport`` flag. When it is ``None`` the deprecated
    ``MUSE_LINK_TRANSPORT`` is consulted (with one stderr warning), and failing
    that the answer is **service**, the ordinary live path - a missing flag must
    not quietly hand a user a mock conversation. ``real`` is the direct-Link
    fallback, still selectable and tested; mock is selected explicitly.

    ``state_dir`` is the ``--state-dir`` flag (mock chats) and ``endpoint`` is
    the ``--endpoint`` flag (the musegadget service socket); neither is read
    from the environment here.
    """
    if kind is None:
        kind = deprecated(TRANSPORT_ENV) or DEFAULT_TRANSPORT
    kind = kind.lower()
    if kind == "real":
        return RealLinkTransport(endpoint=endpoint)
    if kind == "mock":
        return MockLinkTransport(state_dir=state_dir)
    if kind == "service":
        # Additive: the direct transport above still passes live traffic and
        # stays selectable as "real" until swarm-erj.45 removes the workaround.
        from .service_link import ServiceLinkTransport

        return ServiceLinkTransport(socket_path=endpoint)
    raise ValueError(f"unknown transport {kind!r} (want mock|real|service)")
