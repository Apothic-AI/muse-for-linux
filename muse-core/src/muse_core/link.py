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

No token is ever requested, stored, or printed by this module. Pairing is
done with the official ``musegadget`` CLI/installer, by Tom.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import sys
import time
import uuid
from dataclasses import dataclass, field

MAX_HISTORY_EVENTS = 50  # SDK: history returns at most the newest 50 events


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

    async def ask(self, message: str, session_id: str, timeout_s: float = 120,
                  cancel: asyncio.Event | None = None) -> str:
        """Send and wait for Muse's reply (``ask`` primitive).

        ``cancel``, when given, is observed while the reply is awaited: a set
        event abandons the wait by raising :class:`LinkCancelled`, so a
        cancelled session never waits out the full timeout.
        """
        raise NotImplementedError

    async def exists(self, session_id: str) -> bool:
        """True if Muse has seen this side chat (``exists`` primitive)."""
        raise NotImplementedError

    async def history(self, session_id: str) -> list[dict]:
        """Newest <=50 events for the chat (``history`` primitive)."""
        raise NotImplementedError

    async def events(self, session_id: str) -> list[dict]:
        """Live-subscription events buffered for the chat (``events``)."""
        raise NotImplementedError

    async def voice(self, wav_b64: str, session_id: str | None, message: str = "") -> dict:
        """Post a WAV voice note (``voice`` primitive, <= 2 MiB)."""
        raise NotImplementedError

    async def status(self) -> LinkStatus:
        raise NotImplementedError


# ---------------------------------------------------------------- mock ---

@dataclass
class _MockSession:
    session_id: str
    events: list[dict] = field(default_factory=list)

    def log(self, role: str, text: str) -> dict:
        event = {
            "type": "event",
            "role": role,
            "text": text,
            "session_id": self.session_id,
            "ts": time.time(),
        }
        self.events.append(event)
        return event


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
    """Deterministic in-memory Link. No network, no pairing, no token.

    By default every ask answers immediately with the labelled mock reply.
    Tests can script the next ask(s) with :meth:`script` — success, a
    multi-part reply, a stall, a ``LinkError`` or a ``LinkNotPaired`` — so
    the transport's failure and timing branches are reachable from the suite.
    """

    kind = "mock"

    def __init__(self) -> None:
        self._sessions: dict[str, _MockSession] = {}
        self._lock = asyncio.Lock()
        self._script: dict[str | None, list[MockAsk]] = {}

    def _session(self, session_id: str) -> _MockSession:
        return self._sessions.setdefault(session_id, _MockSession(session_id))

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
            self._session(session_id).log(role, text)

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
        return {"ok": True, "sent": True, "session_id": session_id,
                "transport": "mock"}

    async def ask(self, message: str, session_id: str, timeout_s: float = 120,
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

    async def exists(self, session_id: str) -> bool:
        return session_id in self._sessions

    async def history(self, session_id: str) -> list[dict]:
        session = self._sessions.get(session_id)
        if session is None:
            return []
        return [dict(e) for e in session.events[-MAX_HISTORY_EVENTS:]]

    async def events(self, session_id: str) -> list[dict]:
        return await self.history(session_id)

    async def voice(self, wav_b64: str, session_id: str | None, message: str = "") -> dict:
        raw = base64.b64decode(wav_b64 or "", validate=True) if wav_b64 else b""
        if len(raw) > 2 * 1024 * 1024:
            raise LinkError("voice note must contain at most 2 MiB of WAV audio")
        session_id = session_id or str(uuid.uuid4())
        reply = self._mock_reply(message or "[voice note]", session_id)
        async with self._lock:
            self._session(session_id).log("assistant", reply)
        return {"ok": True, "session_id": session_id, "reply": reply,
                "transport": "mock"}

    async def status(self) -> LinkStatus:
        return LinkStatus(transport="mock", paired=False,
                          detail="mock transport: no pairing, no live Muse")


# ---------------------------------------------------------------- real ---

def _gadget_src() -> str:
    return os.environ.get(
        "MUSE_GADGET_SDK_SRC",
        os.path.expanduser("~/Code/muse-gadget-sdk/linux/src"),
    )


def gadget_available() -> bool:
    """True if the musegadget package can be imported from its clone."""
    src = _gadget_src()
    if src not in sys.path and os.path.isdir(os.path.join(src, "musegadget")):
        sys.path.insert(0, src)
    try:
        import musegadget  # noqa: F401
        return True
    except ImportError:
        return False


class RealLinkTransport(LinkTransport):
    """Live Link via the official ``musegadget`` package.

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

    def __init__(self, device_commands=None) -> None:
        self._device_commands = device_commands  # DeviceCommands, for run_command
        self._session = None          # musegadget.link_client.LinkSession
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._buffers: dict[str, list[dict]] = {}
        self._sub_tasks: dict[str, asyncio.Task] = {}
        self._ask_locks: dict[str, asyncio.Lock] = {}
        self._started = False

    # -- lifecycle ------------------------------------------------------
    async def start(self) -> None:
        if self._started:
            return
        if not gadget_available():
            raise LinkUnavailable(
                "musegadget package not found at "
                f"{_gadget_src()}; clone facebookincubator/muse-gadget-sdk "
                "or set MUSE_GADGET_SDK_SRC"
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
        from musegadget.identity import Identity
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
        identity: Identity = Identity.load_or_create()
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
        from musegadget.link_client import DeviceDescription
        from musegadget import __version__ as version
        return DeviceDescription(
            node_id=identity.node_id,
            display_name=identity.ble_name,
            version=version,
            commands=executor.specs(node_id=identity.node_id,
                                    display_name=identity.ble_name,
                                    version=version),
        )

    async def close(self) -> None:
        if self._stop is not None:
            self._stop.set()
        for task in list(self._sub_tasks.values()):
            task.cancel()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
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

    async def ask(self, message: str, session_id: str, timeout_s: float = 120,
                  cancel: asyncio.Event | None = None) -> str:
        session = self._require_session()
        lock = self._ask_locks.setdefault(session_id, asyncio.Lock())
        _check_cancel(cancel)
        # One waiter per chat: replies do not name the message they answer.
        async with lock:
            seen = len(self._buffers.get(session_id, []))
            await self._ensure_subscriber(session_id)
            await session.send_chat(message, session_id=session_id)
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                # The cancel event is observed while the ask is in flight, not
                # only after it returns: that is what made an Esc in the TUI
                # hang the session for the whole wait.
                _check_cancel(cancel)
                for event in self._buffers.get(session_id, [])[seen:]:
                    text = _event_text(event)
                    if text:
                        return text
                await _await_or_cancel(0.2, cancel)
            raise LinkError(f"timed out after {timeout_s:g}s waiting for Muse's reply")

    async def _ensure_subscriber(self, session_id: str) -> None:
        if session_id in self._sub_tasks:
            return
        session = self._require_session()
        self._buffers.setdefault(session_id, [])

        async def _pump():
            try:
                async for event in session.subscribe_chat(session_id):
                    buf = self._buffers.setdefault(session_id, [])
                    buf.append(event)
                    del buf[: -MAX_HISTORY_EVENTS:]
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # keep the buffer; report via status
                self._buffers.setdefault(session_id, []).append(
                    {"type": "event", "role": "system",
                     "text": f"subscription ended: {exc}"})

        self._sub_tasks[session_id] = asyncio.create_task(_pump())

    async def exists(self, session_id: str) -> bool:
        session = self._require_session()
        side_chat = await session.open_side_chat(session_id)
        return bool(side_chat.exists)

    async def history(self, session_id: str) -> list[dict]:
        # Link has no backlog: history is what the live subscription saw.
        await self._ensure_subscriber(session_id)
        await asyncio.sleep(0.1)
        return [dict(e) for e in self._buffers.get(session_id, [])[-MAX_HISTORY_EVENTS:]]

    async def events(self, session_id: str) -> list[dict]:
        return await self.history(session_id)

    async def voice(self, wav_b64: str, session_id: str | None, message: str = "") -> dict:
        session = self._require_session()
        raw = base64.b64decode(wav_b64 or "", validate=True) if wav_b64 else b""
        result = await session.send_voice(raw, session_id=session_id, message=message)
        return {"ok": True, "session_id": session_id,
                "transport": "real", "result": result}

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
        return LinkStatus(
            transport="real", paired=paired,
            registered=bool(session and session.registered.is_set()),
            muse_name=getattr(session, "muse_name", None),
            node_id=node_id,
            detail="live Link" if self._started else "real transport, not started",
        )


def _event_text(event: dict) -> str | None:
    """Best-effort extraction of assistant text from a chat event."""
    if not isinstance(event, dict):
        return None
    for key in ("text", "reply", "message", "content"):
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, dict):
            text = value.get("text")
            if isinstance(text, str) and text.strip():
                return text
    return None


def make_transport(kind: str | None = None) -> LinkTransport:
    """Select a transport. ``MUSE_LINK_TRANSPORT`` env, default ``mock``."""
    kind = (kind or os.environ.get("MUSE_LINK_TRANSPORT", "mock")).lower()
    if kind == "real":
        return RealLinkTransport()
    if kind == "mock":
        return MockLinkTransport()
    raise ValueError(f"unknown MUSE_LINK_TRANSPORT={kind!r} (want mock|real)")
