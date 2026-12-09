"""Deterministic chat-history reads for a Muse side chat.

Measured on vici, 2026-12-09 (swarm-okq9; probe evidence
``docs/audit/2026-12-09-probe-gadget-api.md`` plus the build-time re-check):

The **gadget** mount the probe read (``GET /api/gadget/chat/history``) serves
the *main* chat only: a side-chat ``session_id`` is rejected with
``400 invalid_params`` even for a chat that demonstrably exists and has just
received a reply.  The **daemon** mount, ``GET /chat/history``, is the one
that is keyed by the side-chat id::

    GET /chat/history?limit=50&session_id=<uuid>[&before_seq=<seq>]
    200 {ok: true, result: {channel, chat_events: [...], has_more,
                            transcript_revision}}

Each ``chat_events`` item carries ``event_name`` (``message.user`` /
``message.assistant``), ``role``, ``seq``, ``display_text``,
``display_text_ready``, ``message_id``, ``occurred_at_ms``,
``reply_to_message_id`` and ``chat_context`` (whose ``chat_id`` equals the
side-chat id).  The page is the newest ``limit`` events in ascending ``seq``
order; ``has_more`` means older events exist and ``before_seq=<oldest seq>``
fetches the previous page.  The server caps ``limit`` at 200.

This module opens its **own** direct-Link session with
``register_device=False``: a read-only, bounded, unregistered side session
that exists only for the read.  The ordinary path (send/subscribe) is
untouched and stays on whichever transport the app selected -- the musegadget
service socket by default.  The alternative -- moving the ordinary path onto
direct Link, or waiting for a socket history op (swarm-931) -- is rejected in
``docs/design/chat-history.md`` with its reasons.

No token, pairing value or message body is ever printed by this module.  A
failure carries a status code or a sentence about the *capability*, never the
upstream body.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import pathlib
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Awaitable, Callable
from urllib.parse import quote

#: Newest messages kept for one resume.  Big enough for a real conversation,
#: small enough that resume is bounded: the server caps one page at 200, so
#: this is at most two requests at the page size below.
HISTORY_CAP = 200

#: One request's page size.  Well under the server's 200 cap, and large enough
#: that the 200-message cap is two requests.
HISTORY_PAGE_SIZE = 100

#: A hard page bound for the loop guard: even a server that always says
#: ``has_more`` cannot make one resume read forever.
HISTORY_MAX_PAGES = 20

#: The whole read, including opening the private Link session.
HISTORY_READ_TIMEOUT_S = 20.0
HISTORY_CONNECT_TIMEOUT_S = 10.0
HISTORY_REQUEST_TIMEOUT_S = 10.0
HISTORY_VM_TIMEOUT_S = 10.0

HISTORY_PATH = "/chat/history"

#: The direct-Link service that serves the per-side-chat route.  The gadget
#: mount (``/api/gadget/chat/history``) is a different service and shape; see
#: the module docstring.
HISTORY_SERVICE = "daemon"

SOURCE_CHAT_HISTORY = "chat-history"
SOURCE_BUFFER = "buffer"
SOURCE_MOCK = "mock"


class HistoryUnavailable(Exception):
    """The deterministic read cannot run; the caller degrades and says why."""


#: One sentence, one definition: the reader's refusal and the build gate's
#: failure mean the same thing, so their wording cannot drift apart.
LINK_UNAVAILABLE = (
    "the deterministic history read needs the full musegadget SDK "
    "(musegadget.link_client), which this core cannot import; the ordinary "
    "chat path is unaffected and history falls back to what this process "
    "observed")


def sdk_names() -> SimpleNamespace:
    """The SDK names the deterministic history read needs, imported once.

    One definition, used by :meth:`_DirectLink._ensure` and by
    :func:`capability`, so the release gate imports exactly the modules the
    reader imports. A second copy of this list is how a gate goes green on a
    tree whose reader still fails - the fixture that copies its subject stops
    modelling it the moment the subject gains a dependency.

    Raises whatever the import raised; each caller decides whether that is a
    degradation (:class:`HistoryUnavailable`) or a gate failure.
    """
    import musegadget
    from musegadget import config, muse_api, server_hosts, tls
    from musegadget.identity import load_or_create
    from musegadget.link_client import DeviceDescription, LinkSession

    return SimpleNamespace(
        version=getattr(musegadget, "__version__", "unknown"),
        config=config, muse_api=muse_api, server_hosts=server_hosts, tls=tls,
        load_or_create=load_or_create,
        DeviceDescription=DeviceDescription, LinkSession=LinkSession,
    )


#: A chat id that cannot exist upstream. The dry read never leaves the process:
#: it is answered by the injected fetch below, so no pairing file is opened and
#: no socket is dialled.
DRY_SESSION_ID = "00000000-0000-0000-0000-000000000000"


async def _dry_fetch(path: str, session_id: str) -> tuple[int, Any]:
    """One synthetic page in the shape :func:`_page` reads (no I/O)."""
    return 200, {"ok": True, "result": {"chat_events": [{
        "event_name": "message.user", "role": "user", "seq": 1,
        "display_text": "dry read", "display_text_ready": True,
        "message_id": "dry-read", "chat_context": {"chat_id": session_id},
    }], "has_more": False}}


def capability() -> tuple[bool, str]:
    """(can this build read history, one line of evidence).

    The artifact-level proof the release gate requires (swarm-q9vd): the SDK
    imports the reader performs, the modules the Link client needs when it
    connects, the reader constructed, and one dry paged read through an injected
    fetch. No pairing file is read, no socket is dialled, and nothing is printed
    here - so the answer is the same on a build host, in a user's home, and
    under ``/usr/bin/python3``.

    ``musegadget.link_client`` imports ``websockets`` lazily, inside the connect
    path, so importing the client alone would pass on a tree that cannot
    connect. Both wheels are imported explicitly here for that reason.
    """
    try:
        sdk = sdk_names()
        import cryptography
        import websockets
    except Exception as exc:
        return False, f"{LINK_UNAVAILABLE} ({type(exc).__name__}: {exc})"

    module = sys.modules.get("musegadget.link_client")
    link_path = getattr(module, "__file__", "?")

    try:
        HistoryReader()               # the real one: the Link resolves lazily
        dry = HistoryReader(fetch=_dry_fetch)
        report = asyncio.run(dry.read(DRY_SESSION_ID, cap=4, page_size=4))
    except Exception as exc:
        return False, (f"the SDK imported but the reader cannot run "
                       f"({type(exc).__name__}: {exc})")

    return True, (
        f"musegadget.link_client={link_path} reader=constructed "
        f"crypto=cryptography-{cryptography.__version__},"
        f"websockets-{websockets.__version__} "
        f"dry_read=pages={report.pages},events={len(report.events)}")


@dataclass(frozen=True)
class HistoryReport:
    """What one history read found, and how it found it.

    ``authoritative`` is true only when the source *is* the chat's stored
    history (the upstream read, or the mock store).  A live-buffer fallback is
    never authoritative: it is what this process happened to observe, not what
    the chat contains.
    """

    events: list[dict] = field(default_factory=list)
    source: str = SOURCE_BUFFER
    note: str | None = None
    pages: int = 0
    messages: int = 0
    truncated: bool = False
    authoritative: bool = False


def _event_role(event: dict) -> str | None:
    role = event.get("role")
    if role in ("user", "assistant"):
        return role
    name = event.get("event_name")
    if isinstance(name, str):
        if name.endswith(".user"):
            return "user"
        if name.endswith(".assistant"):
            return "assistant"
    return None


def _map_event(event: dict) -> dict | None:
    """One upstream chat event as a transport-neutral history event.

    Only complete message text is replayed: an event whose
    ``display_text_ready`` is false is still being written, and an event with
    no text is a presentation delta, not a message.
    """
    if not isinstance(event, dict):
        return None
    if event.get("display_text_ready") is not True:
        return None
    text = event.get("display_text")
    if not isinstance(text, str) or not text.strip():
        return None
    name = event.get("event_name")
    if isinstance(name, str) and name:
        # The measured stream carries presentation deltas and browse events
        # with a role field too; only a message name is a message.
        if not (name.endswith(".user") or name.endswith(".assistant")):
            return None
    role = _event_role(event)
    if role is None:
        return None
    seq = event.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        seq = None
    mapped: dict[str, Any] = {"role": role, "text": text}
    if seq is not None:
        mapped["seq"] = seq
    for key in ("message_id", "reply_to_message_id", "occurred_at_ms"):
        value = event.get(key)
        if value is not None:
            mapped[key] = value
    context = event.get("chat_context")
    if isinstance(context, dict) and isinstance(context.get("chat_id"), str):
        mapped["chat_id"] = context["chat_id"]
    return mapped


def _page(body: Any) -> tuple[list[dict], bool, int | None]:
    """(events, has_more, oldest_seq) from one upstream page.

    Raises :class:`HistoryUnavailable` for a shape this build does not
    understand.  The upstream body is never quoted in the sentence.
    """
    if not isinstance(body, dict):
        raise HistoryUnavailable(
            "Muse answered the history read with a body that is not an object")
    if body.get("ok") is False:
        error = body.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        raise HistoryUnavailable(
            f"Muse refused the history read ({code or 'ok: false'})")
    result = body.get("result")
    if not isinstance(result, dict):
        raise HistoryUnavailable(
            "Muse answered the history read without a result object")
    raw = result.get("chat_events")
    if raw is None:
        raw = result.get("messages")  # the gadget mount's shape, if ever used
    if not isinstance(raw, list):
        raise HistoryUnavailable(
            "Muse answered the history read without an event list")
    events = []
    for item in raw:
        mapped = _map_event(item)
        if mapped is not None:
            events.append(mapped)
    has_more = bool(result.get("has_more"))
    seqs = [e["seq"] for e in events if isinstance(e.get("seq"), int)]
    return events, has_more, (min(seqs) if seqs else None)


class _DirectLink:
    """A private, unregistered direct-Link session used only for history reads."""

    def __init__(self) -> None:
        self._session = None
        self._task: asyncio.Task | None = None
        self._stop: asyncio.Event | None = None
        self._identity_dir: str | None = None
        self._lock = asyncio.Lock()

    async def _ensure(self):
        if (self._session is not None and self._task is not None
                and not self._task.done()):
            return self._session
        try:
            sdk = sdk_names()
        except Exception:
            raise HistoryUnavailable(LINK_UNAVAILABLE) from None
        # Local names so the rest of this method reads as it did; the import
        # closure itself lives in sdk_names(), which the build gate also runs.
        config, muse_api = sdk.config, sdk.muse_api
        server_hosts, tls = sdk.server_hosts, sdk.tls
        load_or_create = sdk.load_or_create
        DeviceDescription, LinkSession = sdk.DeviceDescription, sdk.LinkSession

        try:
            pairing = config.load_json(config.PAIRING_FILE)
        except PermissionError:
            # The repair is named here because this reader cannot perform it:
            # the file is the SDK service's, root-owned, and only Muse's launch
            # path holds the elevation to change that (swarm-okq9).
            raise HistoryUnavailable(
                f"the pairing file in {config.state_dir()} is not readable by "
                "this process; Muse offers a one-time permission change at "
                "launch - approve it and relaunch to replay earlier messages. "
                "History falls back to what this process observed") from None
        except OSError as exc:
            raise HistoryUnavailable(
                f"the pairing state could not be read ({type(exc).__name__}); "
                "history falls back to what this process observed") from None
        if not isinstance(pairing, dict) or not pairing.get("access_token"):
            raise HistoryUnavailable(
                "not paired; run `musegadget pair` in the Muse app first, then "
                "relaunch - history falls back to what this process observed")

        api = muse_api.api_root(pairing.get("api_url_v2", ""))
        tls.client_context()
        try:
            vms, status = await asyncio.wait_for(
                asyncio.to_thread(muse_api.fetch_vms_with_status,
                                  pairing["access_token"], api),
                timeout=HISTORY_VM_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise HistoryUnavailable(
                f"Muse's device lookup did not answer within "
                f"{HISTORY_VM_TIMEOUT_S:g}s; history falls back to what this "
                "process observed") from None
        except Exception as exc:
            raise HistoryUnavailable(
                f"Muse's device lookup failed ({type(exc).__name__}); history "
                "falls back to what this process observed") from None
        if status != 200 or not vms:
            raise HistoryUnavailable(
                f"Muse's device lookup failed (HTTP {status}); refresh the "
                "paired device credentials - history falls back to what this "
                "process observed")
        vm = next((v for v in vms if v.get("is_default")), vms[0])

        # A private identity directory: never the service's state, never a
        # registered node.  Unregistered reads do not displace the running
        # service (probe evidence, 2026-12-09).
        self._identity_dir = tempfile.mkdtemp(prefix="muse-core-history-")
        os.chmod(self._identity_dir, 0o700)
        identity = load_or_create(pathlib.Path(self._identity_dir))
        for_pairing = getattr(identity, "for_pairing", None)
        if callable(for_pairing):
            identity = for_pairing(pairing)

        device = DeviceDescription(
            node_id=identity.node_id,
            display_name="muse-core history",
            version=sdk.version,
            commands={},
        )

        def run_command(name, params, timeout_ms=None):
            return {"ok": False,
                    "error": "muse-core history reader: no commands offered"}

        session = LinkSession(
            noise_host=server_hosts.noise_host(pairing.get("noise_host")),
            vm_id=vm.get("vm_id") or vm.get("vm_name"),
            vm_auth_token=vm.get("vm_auth_token") or pairing["access_token"],
            device=device,
            run_command=run_command,
            invoke_slots=asyncio.Semaphore(1),
            register_device=False,
        )
        self._stop = asyncio.Event()
        self._session = session
        self._task = asyncio.create_task(session.run(self._stop))
        ready = getattr(session, "_transport_ready", None)
        if ready is None:
            await self.close()
            raise HistoryUnavailable(
                "this musegadget SDK has no transport-ready signal for an "
                "unregistered session; history falls back to what this "
                "process observed")
        deadline = time.monotonic() + HISTORY_CONNECT_TIMEOUT_S
        while not ready.is_set():
            if self._task.done():
                await self.close()
                raise HistoryUnavailable(
                    "the private Link session ended before it was ready; "
                    "history falls back to what this process observed")
            if time.monotonic() >= deadline:
                await self.close()
                raise HistoryUnavailable(
                    f"the private Link session was not ready within "
                    f"{HISTORY_CONNECT_TIMEOUT_S:g}s; history falls back to "
                    "what this process observed")
            await asyncio.sleep(0.05)
        return session

    async def get(self, path: str, session_id: str) -> tuple[int, Any]:
        async with self._lock:
            session = await self._ensure()
            reply = await session.request(
                "GET", path, headers=session._http_headers(),
                service=HISTORY_SERVICE, timeout=HISTORY_REQUEST_TIMEOUT_S)
        return int(reply.get("status") or 0), reply.get("response")

    async def close(self) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
                with contextlib.suppress(BaseException):
                    await self._task
            self._task = None
        self._session = None
        if self._identity_dir:
            shutil.rmtree(self._identity_dir, ignore_errors=True)
            self._identity_dir = None


class HistoryReader:
    """Read a side chat's stored history, paged backwards, bounded by a cap.

    ``fetch`` is injectable for tests: it takes ``(path, session_id)`` and
    returns ``(status, body)``.  The default opens the private direct Link.
    """

    def __init__(self,
                 fetch: Callable[[str, str], Awaitable[tuple[int, Any]]] | None = None,
                 close: Callable[[], Awaitable[None]] | None = None,
                 timeout_s: float = HISTORY_READ_TIMEOUT_S) -> None:
        link = _DirectLink() if fetch is None else None
        self._fetch = fetch or (link.get if link else None)
        self._close_link = close or (link.close if link else None)
        self._timeout_s = timeout_s

    async def close(self) -> None:
        if self._close_link is not None:
            await self._close_link()

    async def read(self, session_id: str, *,
                   cap: int = HISTORY_CAP,
                   page_size: int = HISTORY_PAGE_SIZE) -> HistoryReport:
        if not session_id:
            raise HistoryUnavailable("no chat id to read history for")
        if self._fetch is None:
            raise HistoryUnavailable("no history source is configured")
        try:
            return await asyncio.wait_for(
                self._read(session_id, cap=cap, page_size=page_size),
                timeout=self._timeout_s)
        except asyncio.TimeoutError:
            raise HistoryUnavailable(
                f"the history read did not finish within {self._timeout_s:g}s")
        except HistoryUnavailable:
            raise
        except Exception as exc:
            raise HistoryUnavailable(
                f"the history read failed ({type(exc).__name__})") from None

    async def _read(self, session_id: str, *, cap: int,
                    page_size: int) -> HistoryReport:
        cap = max(1, int(cap))
        page_size = max(1, min(int(page_size), cap))
        pages = 0
        collected: list[dict] = []
        cursor: int | None = None
        has_more = False
        while pages < HISTORY_MAX_PAGES:
            path = (f"{HISTORY_PATH}?limit={page_size}"
                    f"&session_id={quote(session_id, safe='')}")
            if cursor is not None:
                path += f"&before_seq={cursor}"
            status, body = await self._fetch(path, session_id)
            pages += 1
            if status == 400:
                note = ("Muse reports no upstream history for this chat yet "
                        "(HTTP 400 invalid_params)")
                error = body.get("error") if isinstance(body, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                if isinstance(code, str) and code:
                    note = (f"Muse reports no upstream history for this chat "
                            f"yet ({code})")
                return HistoryReport([], SOURCE_CHAT_HISTORY, note, pages, 0,
                                     False, authoritative=False)
            if status != 200:
                raise HistoryUnavailable(
                    f"Muse refused the history read (HTTP {status})")
            events, has_more, oldest = _page(body)
            collected = events + collected
            if not has_more or len(collected) >= cap:
                break
            if oldest is None:
                # has_more with no usable cursor: stop rather than loop.
                break
            if cursor is not None and oldest >= cursor:
                break
            cursor = oldest

        # Dedupe by seq (message_id when an event has no seq), oldest first.
        seen: set[Any] = set()
        deduped: list[dict] = []
        for event in sorted(collected, key=lambda e: (e.get("seq") is None,
                                                      e.get("seq") or 0)):
            key = (event.get("seq") if isinstance(event.get("seq"), int)
                   else event.get("message_id"))
            if key is not None and key in seen:
                continue
            if key is not None:
                seen.add(key)
            deduped.append(event)
        truncated = len(deduped) > cap or has_more
        if len(deduped) > cap:
            deduped = deduped[-cap:]
        note = None
        if truncated:
            note = (f"Muse has older messages than these {len(deduped)}; the "
                    f"resume read is capped at {cap}")
        return HistoryReport(deduped, SOURCE_CHAT_HISTORY, note, pages,
                             len(deduped), truncated, authoritative=True)
