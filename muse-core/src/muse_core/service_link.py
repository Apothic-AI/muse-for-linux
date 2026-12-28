"""The Link through the running ``musegadget`` service's local socket.

``docs/design/provisioning.md`` §3: the service already holds the single live
Link session and is the only thing that refreshes the device token, so
muse-core's credential on this path is a **socket connection**, never a copy of
pairing state. This module is the transport for that, and it reads no
``pairing.json``, no ``identity.json`` and no token of any kind —
``tests/test_service_link.py`` grep-gates this file for exactly those names.

What the SDK's socket actually carries, checked against ``service.py``:

``ask``
    ``{"message": ..., "session_id": ..., "wait": N}`` — the service runs the
    SDK's own ``send_and_wait`` (fresh-chat 404 handling, fragment
    accumulation, ``message_done``) and answers with one JSON line carrying
    ``reply``/``detail``/``partial``. No reply is assembled here and none is
    invented: a missing ``reply`` is an error, never ``""`` and never a
    fragment. Without a caller timeout the request asks for the service's
    own maximum wait (``MAX_WAIT_S``, 600 s); there is no 120 s product
    deadline (swarm-olwfp).
``send``
    ``{"message": ..., "session_id": ...}`` with no ``wait``.
live events
    ``{"op": "subscribe_chat", "session_id": ...}`` → NDJSON ``ready`` /
    ``chat_event`` / terminal ``error``.
Muse's name
    ``{"op": "muse_name"}``.

``exists`` is answered from the same request: the service sends ``ready``
when Muse accepts a subscription and an ``error`` record carrying the HTTP
status when it refuses, which is what the SDK's ``open_side_chat`` reads
(``/chat/subscribe``: 2xx exists, 404 not) - see :meth:`ServiceLinkTransport.exists`.

What the socket does **not** carry is stated rather than faked (see
:data:`GAPS_NOTE`): voice notes, and any replayable history backlog. Neither is
invented here; ``swarm-erj.46`` records the upstream ask.

Since ``swarm-erj.45`` this is the ordinary live path (``--transport``
defaults to ``service``). The direct transport
(:class:`muse_core.link.RealLinkTransport`) is kept as the explicit
``--transport real`` fallback: it still passes live traffic, and it is the
only path with voice notes until ``swarm-erj.46`` closes the socket gaps.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib

from .history import (SOURCE_BUFFER, HistoryReader, HistoryReport,
                      HistoryUnavailable)
from .link import (
    MAX_HISTORY_EVENTS,
    LinkError,
    LinkNotPaired,
    LinkStatus,
    LinkTransport,
    LinkUnavailable,
    _Subscription,
    _await_or_cancel,
    _check_cancel,
    _event_kind,
    _event_payload,
)

#: The service's socket; the SDK's own default (``musegadget/config.py``).
DEFAULT_SOCKET_PATH = "/run/musegadget/musegadget.sock"

#: The SDK's env override for that path (``musegadget.config.SOCKET_ENV``).
SOCKET_ENV = "MUSEGADGET_SOCKET"

CONNECT_TIMEOUT_S = 5.0
#: A request that does not wait for a reply (``send``, ``muse_name``).
READ_TIMEOUT_S = 30.0
#: Read grace past ``wait``, as the CLI uses: the service answers after its wait.
READ_GRACE_S = 30.0
#: The service's own cap on a waiting request (``service.MAX_WAIT_S``).
MAX_WAIT_S = 600
MAX_RECONNECTS = 3
RECONNECT_BACKOFF_S = 0.25
STATUS_TIMEOUT_S = 2.0

#: The one sentence the service uses for a revoked/unmade pairing.
UNPAIRED = "not connected to the Muse"

#: What this transport cannot do yet, said in ``status().detail`` rather than
#: silently degrading to a False/empty answer. ``exists`` is answered now (a
#: probe subscription reads the status), so it is off this list.
GAPS_NOTE = "socket gaps: voice notes, history backlog (swarm-erj.46)"

#: Voice notes: the socket's message op carries text and an image
#: (service.py, ``_local_request``), not audio. Not a muse-core gap - the ask is
#: on the service socket protocol.
VOICE_GAP = ("voice notes need the direct Link and are not available on the "
             "service socket yet: its message op carries text and an image, not "
             "audio (swarm-erj.46)")

#: Live voice calls: the socket has no voice op at all (upstream
#: facebookincubator/muse-gadget-sdk#673). Same shape as VOICE_GAP above: a
#: sentence the client renders, never an exception, and no call is drawn.
CALL_GAP = ("voice calls need the direct Link and are not available on the "
            "service socket yet: it has no voice op "
            "(facebookincubator/muse-gadget-sdk#673, swarm-erj.46)")

#: History: subscribe_chat is live-only and Link keeps no backlog
#: (provisioning.md §3.6). The list is what this process observed; the note says
#: so, so an empty list is never mistaken for "the chat had no past".
HISTORY_NOTE = ("the service socket is live-only: Link keeps no backlog, so this "
                "is what this process observed (swarm-erj.46)")

#: How long one existence probe waits for the service's first record.
EXISTS_TIMEOUT_S = 5.0


class ServiceLinkTransport(LinkTransport):
    """Link over the musegadget service socket. No pairing file, no token."""

    kind = "service"

    #: The sentence the client shows for a capability the socket lacks.
    history_note = HISTORY_NOTE

    def __init__(self, socket_path: str | os.PathLike | None = None) -> None:
        self._path = pathlib.Path(
            socket_path or os.environ.get(SOCKET_ENV) or DEFAULT_SOCKET_PATH)
        self._started = False
        self._buffers: dict[str, list[dict]] = {}
        self._subs: dict[str, _Subscription] = {}
        self._ask_locks: dict[str, asyncio.Lock] = {}
        self._muse_name: str | None = None
        self._activity: str | None = None   # agent.status activity_text
        self._note: str | None = None       # last honest note, for status
        self._state = "not started"         # reachable|unpaired|down|denied
        # The deterministic read opens its OWN unregistered Link session; the
        # service still owns every send and subscription (swarm-okq9).
        self._history_reader = HistoryReader()

    @property
    def socket_path(self) -> pathlib.Path:
        """Where this transport looks for the service."""
        return self._path

    # -- lifecycle ------------------------------------------------------
    async def start(self) -> None:
        """Probe the service. Raises LinkUnavailable/LinkNotPaired, no traceback."""
        if self._started:
            return
        reply = await self._request({"op": "muse_name"}, timeout_s=CONNECT_TIMEOUT_S)
        if not reply.get("ok"):
            raise self._refused(reply)
        name = reply.get("muse_name")
        self._muse_name = name if isinstance(name, str) and name else None
        self._state = "reachable"
        self._started = True

    async def close(self) -> None:
        tasks = [sub.task for sub in self._subs.values()
                 if sub.task is not None and not sub.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._history_reader.close()
        self._started = False

    # -- socket ---------------------------------------------------------
    async def _connect(self):
        """Open one connection, or raise the one honest sentence for why not."""
        try:
            return await asyncio.wait_for(
                asyncio.open_unix_connection(str(self._path)),
                timeout=CONNECT_TIMEOUT_S)
        except (FileNotFoundError, ConnectionRefusedError, NotADirectoryError) as exc:
            self._state = "down"
            raise LinkUnavailable(self._not_running()) from exc
        except PermissionError as exc:
            self._state = "denied"
            raise LinkUnavailable(
                f"cannot open {self._path}: this account is not in the "
                "musegadget command group; add the account to that group and "
                "log in again") from exc
        except asyncio.TimeoutError:
            self._state = "down"
            raise LinkUnavailable(self._not_running()) from None
        except OSError as exc:
            self._state = "down"
            raise LinkUnavailable(
                f"could not reach the musegadget service at {self._path}: {exc}"
            ) from exc

    def _not_running(self) -> str:
        return (f"the musegadget service is not running at {self._path}; start "
                "musegadget.service (systemctl start musegadget) and try again")

    async def _read_line(self, reader, timeout_s: float,
                         cancel: "asyncio.Event | None" = None) -> bytes:
        """One line, a timeout, or the caller's cancel — never a hung Esc."""
        read = asyncio.ensure_future(reader.readline())
        waiter = None if cancel is None else asyncio.ensure_future(cancel.wait())
        try:
            pending = {read} if waiter is None else {read, waiter}
            done, _ = await asyncio.wait(pending, timeout=timeout_s,
                                         return_when=asyncio.FIRST_COMPLETED)
            if read in done:
                return read.result()
            _check_cancel(cancel)  # a set cancel raises LinkCancelled
            raise LinkError(
                f"the musegadget service at {self._path} did not answer within "
                f"{timeout_s:g}s")
        finally:
            for task in (read, waiter):
                if task is not None and not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

    async def _request(self, payload: dict, *, timeout_s: float,
                       cancel: "asyncio.Event | None" = None) -> dict:
        """Send one request line, read one reply line."""
        reader, writer = await self._connect()
        try:
            writer.write(json.dumps(payload).encode() + b"\n")
            await writer.drain()
            line = await self._read_line(reader, timeout_s, cancel)
            if not line:
                raise LinkError(
                    f"the musegadget service at {self._path} closed the "
                    "connection without answering")
            try:
                reply = json.loads(line)
            except ValueError:
                raise LinkError(
                    "the musegadget service sent an answer that is not JSON"
                ) from None
            if not isinstance(reply, dict):
                raise LinkError(
                    "the musegadget service sent an answer that is not an object")
            return reply
        finally:
            writer.close()

    def _refused(self, reply: dict) -> LinkError:
        """The error one refused request maps to: a sentence, not a code."""
        error = str(reply.get("error") or "the musegadget service refused the request")
        if UNPAIRED in error:
            self._state = "unpaired"
            self._note = (
                "this device is no longer paired with Muse; open the Muse app's "
                "Settings > Devices and pair this device again (musegadget pair)")
            return LinkNotPaired(self._note)
        if reply.get("sent") == "unknown":
            return LinkError(f"Muse may not have received the message: {error}")
        return LinkError(error)

    # -- primitives -----------------------------------------------------
    async def send(self, message: str, session_id: str | None = None) -> dict:
        payload: dict = {"message": message}
        if session_id:
            payload["session_id"] = session_id
        reply = await self._request(payload, timeout_s=READ_TIMEOUT_S)
        if not reply.get("ok"):
            raise self._refused(reply)
        self._state = "reachable"
        return {"ok": True, "sent": True, "session_id": session_id,
                "transport": "service", "result": reply}

    async def ask(self, message: str, session_id: str,
                  timeout_s: float | None = None,
                  cancel: asyncio.Event | None = None) -> str:
        """Send and wait, in one request: the service joins the fragments.

        The service runs the SDK's own ``send_and_wait``, so the reply that
        comes back is the whole answer Muse gave — not one ``delta.text_append``
        fragment, and not a failure string dressed up as text.

        ``timeout_s`` is the caller's own bound on the wait, clamped to the
        service's protocol limit (1..``MAX_WAIT_S`` seconds). ``None`` (the
        default) asks for that maximum: the service cannot hold one request
        open longer, and muse-core no longer cuts a turn off at 120 s
        (swarm-olwfp).
        """
        lock = self._ask_locks.setdefault(session_id, asyncio.Lock())
        _check_cancel(cancel)
        # One waiter per chat: Muse's replies do not name their message.
        async with lock:
            _check_cancel(cancel)
            requested = MAX_WAIT_S if timeout_s is None else timeout_s
            wait = max(1, min(int(round(requested)), MAX_WAIT_S))
            payload: dict = {"message": message, "wait": wait}
            if session_id:
                payload["session_id"] = session_id
            reply = await self._request(payload, timeout_s=wait + READ_GRACE_S,
                                        cancel=cancel)
            if not reply.get("ok"):
                raise self._refused(reply)
            text = reply.get("reply")
            if not isinstance(text, str):
                detail = reply.get("detail") or "the service gave no reason"
                # send_and_wait only reports reply=None after the send was
                # acknowledged: the message is with Muse, it just has not
                # answered within the service's own wait yet.
                raise LinkError(
                    f"Muse has not answered on chat {session_id} after {wait}s "
                    f"({detail}); the message was sent, and Muse may still be "
                    "working on it")
            self._state = "reachable"
            if reply.get("partial"):
                self._note = (f"chat {session_id}: Muse was still answering after "
                              f"{wait}s; returned the text it had")
            return text

    # -- live events ----------------------------------------------------
    def _buffer(self, session_id: str, event: dict) -> None:
        buf = self._buffers.setdefault(session_id, [])
        buf.append(event)
        del buf[: -MAX_HISTORY_EVENTS:]
        if _event_kind(event) == "agent.status":
            activity = _event_payload(event).get("activity_text")
            if isinstance(activity, str) and activity.strip():
                self._activity = activity.strip()

    def _ensure_subscriber(self, session_id: str) -> _Subscription:
        """Start the chat's socket subscription unless it is running."""
        sub = self._subs.get(session_id)
        if sub is not None and not sub.finished:
            return sub
        self._buffers.setdefault(session_id, [])
        sub = _Subscription(session_id)
        sub.task = asyncio.create_task(self._pump(sub))
        self._subs[session_id] = sub
        return sub

    async def _pump(self, sub: _Subscription) -> None:
        """Stream one chat's events, reconnecting with backoff on a dropped socket.

        Three outcomes, each with its own honest state: ``ready`` (the Link is
        open), a bounded reconnect while the service is unreachable, and a
        terminal record recorded on the subscription and in ``status``.
        """
        attempts = 0
        while True:
            writer = None
            try:
                reader, writer = await self._connect()
                request: dict = {"op": "subscribe_chat"}
                if sub.session_id:
                    request["session_id"] = sub.session_id
                writer.write(json.dumps(request).encode() + b"\n")
                await writer.drain()
                while True:
                    line = await reader.readline()
                    if not line:
                        raise ConnectionError(
                            "the musegadget service closed the chat subscription")
                    record = json.loads(line)
                    kind = record.get("type") if isinstance(record, dict) else None
                    if kind == "ready":
                        if attempts:
                            self._note = (f"chat {sub.session_id}: Link reconnected "
                                          f"after {attempts} attempt(s)")
                        attempts = 0
                        sub.opened.set()
                        continue
                    if kind == "chat_event":
                        event = record.get("event")
                        if isinstance(event, dict):
                            self._buffer(sub.session_id, event)
                        continue
                    if kind == "error":
                        error = str(record.get("error")
                                    or "the service ended the chat subscription")
                        if UNPAIRED in error:
                            sub.error = LinkNotPaired(
                                "this device is no longer paired with Muse; open the "
                                "Muse app's Settings > Devices and pair this device "
                                "again (musegadget pair)")
                        else:
                            sub.error = LinkError(error)
                        self._note = (f"chat {sub.session_id}: subscription ended: "
                                      f"{_stream_sentence(sub.error)}")
                        return
                    # An unknown record type is not an event and not a reply.
                    self._note = (f"chat {sub.session_id}: ignored a socket record of "
                                  f"type {kind!r}")
            except asyncio.CancelledError:
                raise
            except (LinkError, OSError, ConnectionError, ValueError) as exc:
                if attempts < MAX_RECONNECTS:
                    attempts += 1
                    self._note = (f"chat {sub.session_id}: {_stream_sentence(exc)}; "
                                  f"reconnecting ({attempts}/{MAX_RECONNECTS})")
                    await _await_or_cancel(RECONNECT_BACKOFF_S * attempts)
                    continue
                sub.error = exc
                self._note = (f"chat {sub.session_id}: {_stream_sentence(exc)}; "
                              "gave up after "
                              f"{MAX_RECONNECTS} reconnect attempt(s)")
                return
            finally:
                if writer is not None:
                    writer.close()

    # -- the rest of the interface --------------------------------------
    async def exists(self, session_id: str) -> bool:
        """True only when Muse accepted a live subscription for this chat.

        The socket has no look-up op, and does not need one: in the SDK the
        look-up and the subscription are the same request. ``open_side_chat``
        POSTs /chat/subscribe and reads the status (2xx -> exists, 404 -> not);
        ``subscribe_chat`` POSTs the same path, and the service sends
        "ready" on 2xx or an error record carrying the SDK exception's own
        sentence on anything else (service.py, ``_local_subscribe``). So the
        first record of a probe subscription is the existence answer.

        A chat this process cannot see answers False, never True: the only
        True is the service saying "ready" for that exact id. Any other answer
        is a LinkError - we do not know, and we say so rather than guess.

        True means "Muse has this chat", not "this process can restore it":
        the socket replays no backlog (see HISTORY_NOTE).
        """
        reader, writer = await self._connect()
        try:
            request: dict = {"op": "subscribe_chat"}
            if session_id:
                request["session_id"] = session_id
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            try:
                line = await asyncio.wait_for(reader.readline(),
                                             timeout=EXISTS_TIMEOUT_S)
            except asyncio.TimeoutError:
                raise LinkError(
                    f"the musegadget service did not answer the existence probe "
                    f"for chat {session_id!r} within {EXISTS_TIMEOUT_S:g}s") from None
            if not line:
                raise LinkError(
                    "the musegadget service closed the connection without "
                    f"answering the existence probe for chat {session_id!r}")
            try:
                record = json.loads(line)
            except ValueError:
                raise LinkError(
                    "the musegadget service answered the existence probe with "
                    "a line that is not JSON") from None
            if not isinstance(record, dict):
                raise LinkError(
                    "the musegadget service answered the existence probe with "
                    "a record that is not an object")
            kind = record.get("type")
            if kind == "ready":
                return True
            if kind == "error":
                error = str(record.get("error") or "")
                if UNPAIRED in error:
                    raise self._refused({"error": error})
                if "HTTP 404" in error:
                    return False
                raise LinkError(
                    f"the musegadget service could not look up chat "
                    f"{session_id!r}: {error}")
            raise LinkError(
                "the musegadget service answered the existence probe with "
                f"record type {kind!r}")
        finally:
            writer.close()

    async def history(self, session_id: str) -> list[dict]:
        """Live events observed on this process's subscription — no backlog.

        The socket is live-only, like the direct Link, so nothing is replayed.
        HISTORY_NOTE travels with the answer so an empty list is not read as
        "this chat had no past".
        """
        self._ensure_subscriber(session_id)
        await asyncio.sleep(0.1)
        return [dict(e) for e in self._buffers.get(session_id, [])[-MAX_HISTORY_EVENTS:]]

    async def history_report(self, session_id: str) -> HistoryReport:
        """Read the chat's stored history over a private direct Link.

        The service socket keeps owning the live session (send/subscribe); this
        read is a separate, unregistered, read-only side session.  When it is
        unavailable the live buffer is returned WITH the reason, so an empty
        list is never mistaken for an empty chat.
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

    async def voice(self, wav_b64: str, session_id: str | None,
                    message: str = "") -> dict:
        # A gap is an answer, not an exception: no ACP error code, no traceback
        # in the TUI. The service socket has no audio field to send it in.
        return {"ok": False, "unsupported": True, "sentence": VOICE_GAP}

    async def voice_call_start(self, session_id: str | None = None) -> dict:
        return {"ok": False, "unsupported": True, "sentence": CALL_GAP,
                "transport": "service", "state": "idle"}

    async def voice_call_end(self, reason: str = "local_stop") -> dict:
        return {"ok": True, "transport": "service", "state": "idle",
                "active": False}

    async def voice_call_mute(self, muted: bool = True) -> dict:
        return {"ok": False, "unsupported": True, "sentence": CALL_GAP,
                "transport": "service", "state": "idle"}

    async def voice_call_devices(self) -> dict:
        return {"ok": False, "unsupported": True, "sentence": CALL_GAP,
                "transport": "service"}

    async def voice_call_state(self) -> dict:
        return {"ok": True, "transport": "service", "state": "idle",
                "active": False, "sentence": CALL_GAP}

    async def status(self) -> LinkStatus:
        paired = False
        registered = False
        state = self._state
        notes: list[str] = []
        try:
            reply = await self._request({"op": "muse_name"},
                                        timeout_s=STATUS_TIMEOUT_S)
            if reply.get("ok"):
                # The service holds the pairing and is connected to Muse.
                state, paired, registered = "reachable", True, True
                name = reply.get("muse_name")
                if isinstance(name, str) and name:
                    self._muse_name = name
            elif UNPAIRED in str(reply.get("error") or ""):
                state = "unpaired"
                notes.append(self._refused(reply).args[0])
            else:
                state = "error"
                notes.append(str(reply.get("error") or "the service refused the probe"))
        except LinkError as exc:
            state = "down"
            notes.append(str(exc))
        if self._activity:
            notes.append(f"Muse: {self._activity}")
        if self._note and self._note not in notes:
            notes.append(self._note)
        notes.append(GAPS_NOTE)
        detail = f"musegadget service at {self._path} ({state}); " + "; ".join(notes)
        return LinkStatus(
            transport="service",
            paired=paired,
            registered=registered,
            muse_name=self._muse_name,
            node_id=None,  # the socket never exposes the device identity
            endpoint=str(self._path),
            detail=detail,
        )


def _stream_sentence(exc: BaseException) -> str:
    """One sentence for a stream's end — the same wording in logs and status."""
    if isinstance(exc, LinkError):
        return str(exc)
    return f"the chat subscription ended ({type(exc).__name__})"
