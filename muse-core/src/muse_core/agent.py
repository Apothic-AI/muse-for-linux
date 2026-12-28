"""MuseAgent: an ACP agent whose model is your Muse, over Link.

Session identity is a Muse side-chat ID (the bridge technique from
``muse-lanes-in-herdr.md`` §3):

* ``session/new`` mints a fresh UUID — sending to a fresh UUID creates a
  new side chat, so minting a chat is spawning a session;
* ``session/load`` resumes the same chat ID (``link.exists`` first);
* ``session/prompt`` sends the prompt over Link (``ask``) and streams the
  reply back as ACP ``session/update`` agent-message chunks;
* ``session/cancel`` cancels an in-flight prompt.

State reporting (``herdr pane report-agent``) follows the same shape:
``working`` on ask, ``done`` (reported as ``idle``) on reply, ``blocked``
on error. Best-effort only.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from acp import (
    Agent,
    InitializeResponse,
    LoadSessionResponse,
    NewSessionResponse,
    PromptResponse,
)
from acp.exceptions import RequestError
from acp.interfaces import Client
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentThoughtChunk,
    ClientCapabilities,
    Implementation,
    PromptCapabilities,
    TextContentBlock,
    UserMessageChunk,
)

from . import herdr, legacy, surfaces
from .device import DeviceCommands, envelope
from .extensions import EXTENSIONS, capability_meta
from .history import HistoryReport
from .identity import GUIDE
from .link import (LinkCancelled, LinkError, LinkNotPaired,
                   LinkTransport, make_transport)
from .version import CORE_PROTOCOL, __version__
from .voice import VoiceCallDriver

# Process start, for core/ping's uptime. Module import happens once, when the
# interpreter starts, so this is how long this core process has been alive.
_STARTED_MONOTONIC = time.monotonic()
_STARTED_AT = datetime.now(timezone.utc)


class MuseAgent(Agent):
    """ACP agent fronting Muse over a Link transport."""

    def __init__(self, link: LinkTransport | None = None,
                 device: DeviceCommands | None = None) -> None:
        self._link = link or make_transport()
        # The kind is a constant, so capture it once. `initialize` advertises it
        # and core/ping reports it, and neither should have to touch a transport
        # that may be unpaired, unreachable or missing its SDK.
        self._transport = self._link.kind
        self._device = device or DeviceCommands()
        self._conn: Client | None = None
        self._sessions: dict[str, dict[str, Any]] = {}
        self._cancel: dict[str, asyncio.Event] = {}
        # Where a chat's replay came from, kept so the TUI can word its resume
        # banner from the measured source instead of guessing (swarm-okq9).
        self._history_reports: dict[str, HistoryReport] = {}
        self._started = False
        # One voice-call driver for the process (swarm-rcmc.1). Created
        # without touching the transport: a ping must never start, send or
        # subscribe, and constructing the driver opens no device.
        self._voice_driver = VoiceCallDriver(
            transport_kind=self._transport,
            on_event=self._on_voice_event)
        attach = getattr(self._link, "attach_voice_driver", None)
        if callable(attach):
            attach(self._voice_driver)

    # -- connection -------------------------------------------------------
    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    async def _ensure_link(self) -> None:
        if not self._started:
            await self._link.start()
            self._started = True

    # -- ACP core ---------------------------------------------------------
    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        return InitializeResponse(
            protocol_version=protocol_version,
            agent_capabilities=AgentCapabilities(
                load_session=True,
                prompt_capabilities=PromptCapabilities(
                    embedded_context=False, image=False),
                field_meta=capability_meta(self._transport),
            ),
            agent_info=Implementation(name="muse-core", version=__version__),
        )

    async def new_session(self, cwd: str, mcp_servers: list | None = None,
                          **kwargs: Any) -> NewSessionResponse:
        # Transcripts belong to a session: minting a new one ends any
        # active call first (design section 10), never moves it across.
        await self._voice_driver.end("new_session")
        # Minting a fresh UUID chat is spawning a session. Recording the mint is
        # what makes session/load possible at all: a transport that can keep a
        # chat (mock) stores it now, so exists() answers True after a restart
        # even if no prompt was sent. A transport that cannot pre-create a chat
        # (real Link — a side chat is created by the first send) does nothing.
        session_id = str(uuid.uuid4())
        self._sessions[session_id] = {"cwd": cwd, "messages": []}
        self._cancel[session_id] = asyncio.Event()
        await self._link.ensure(session_id, cwd=cwd)
        return NewSessionResponse(session_id=session_id)

    async def load_session(self, cwd: str, session_id: str,
                           mcp_servers: list | None = None,
                           **kwargs: Any) -> LoadSessionResponse:
        # Resuming a chat ends any active call first (design section 10).
        await self._voice_driver.end("load_session")
        await self._ensure_link()
        if not await self._link.exists(session_id):
            # A saved id that Muse no longer has is a REQUEST the client can act
            # on - mint a fresh chat - not an internal fault. This used to be a
            # bare ValueError, which the ACP layer logged as an unhandled error
            # and answered as -32603 internal_error: a resume failure that read
            # like a crash in the core's log and told the client nothing it could
            # branch on (swarm-c8b4).
            raise RequestError(
                -32002,  # resource not found: the chat this id names
                f"no Muse side chat with id {session_id}",
                {"sessionId": session_id})
        session = self._sessions.setdefault(
            session_id, {"cwd": cwd, "messages": []})
        self._cancel.setdefault(session_id, asyncio.Event())
        # Resuming is a replay. The client that just relaunched has no history
        # of its own, so the agent asks the transport for the chat's stored
        # history (a deterministic direct-Link read where available, else the
        # live buffer WITH its reason), streams it back in arrival order — the
        # ACP shape for session/load — and keeps it as the conversation the
        # next prompt continues rather than starts over.
        if not session["messages"]:
            report = await self._link.history_report(session_id)
            self._history_reports[session_id] = report
            replayed = []
            for event in report.events:
                role, text = event.get("role"), event.get("text") or ""
                if not text:
                    continue
                if role == "user":
                    await self._send_update(
                        session_id, update_user_message(text_block(text)))
                elif role == "assistant":
                    await self._send_update(
                        session_id, update_agent_message(text_block(text)))
                else:
                    continue
                replayed.append({"role": role, "text": text})
            session["messages"] = replayed
        return LoadSessionResponse()

    async def list_sessions(self, cursor: str | None = None,
                            cwd: str | None = None, **kwargs: Any):
        from acp.schema import ListSessionsResponse, SessionInfo
        infos: dict[str, SessionInfo] = {}
        # Chats this process has open win: their cwd is the live one.
        for sid, session in self._sessions.items():
            infos[sid] = SessionInfo(session_id=sid,
                                     cwd=session.get("cwd", ""),
                                     title=f"Muse chat {sid[:8]}",
                                     updated_at=None)
        # Then the chats the transport still remembers from earlier runs. The
        # real transport enumerates nothing, so this is a no-op there.
        for record in await self._link.known_chats():
            sid = record["session_id"]
            if sid in infos:
                continue
            if cwd and record.get("cwd") and record["cwd"] != cwd:
                continue
            infos[sid] = SessionInfo(
                session_id=sid, cwd=record.get("cwd") or "",
                title=f"Muse chat {sid[:8]}",
                updated_at=_iso(record.get("updated_at")))
        return ListSessionsResponse(sessions=list(infos.values()))

    async def prompt(self, prompt: list, session_id: str,
                     **kwargs: Any) -> PromptResponse:
        session = self._sessions.get(session_id)
        if session is None:
            raise RequestError(
                -32002,
                f"unknown session {session_id}; call session/new first",
                {"sessionId": session_id})
        text = _prompt_text(prompt)
        cancel = self._cancel.setdefault(session_id, asyncio.Event())
        cancel.clear()
        await herdr.report("working", session_id, "asking Muse")
        try:
            await self._ensure_link()
            # No thought block here (swarm-wwad): the transcript is conversation
            # only. The wait is reported through herdr.report above and drawn by
            # the client's own status line, animated, cleared when the reply
            # arrives - it is not a message line.
            reply = await self._ask_with_cancel(text, session_id, cancel)
            if reply is None or cancel.is_set():
                # Belt and braces: the post-ask check stays, but the race in
                # _ask_with_cancel is what makes a cancel prompt.
                await herdr.report("done", session_id, "cancelled")
                return PromptResponse(stop_reason="cancelled")
            session["messages"].append({"role": "user", "text": text})
            session["messages"].append({"role": "assistant", "text": reply})
            await self._send_update(
                session_id, update_agent_message(text_block(reply)))
            await herdr.report("done", session_id, "Muse replied")
            return PromptResponse(stop_reason="end_turn")
        except LinkNotPaired as exc:
            await self._send_update(
                session_id, update_agent_message(text_block(str(exc))))
            await herdr.report("blocked", session_id, "not paired")
            return PromptResponse(stop_reason="end_turn")
        except LinkCancelled as exc:
            # A cancelled ask is not a failure: nothing is appended to the
            # conversation and the session goes back to idle.
            await herdr.report("done", session_id, str(exc)[:200])
            return PromptResponse(stop_reason="cancelled")
        except (LinkError, asyncio.CancelledError) as exc:
            await herdr.report("blocked", session_id, str(exc)[:200])
            raise

    async def _ask_with_cancel(self, text: str, session_id: str,
                               cancel: asyncio.Event) -> str | None:
        """Ask Muse, abandoning the wait the moment ``cancel`` is set.

        The event goes to the transport too, so the real ask's polling loop
        stops of its own accord; the race below is the belt-and-braces that
        keeps a transport which cannot observe it — or a long await already in
        flight — from hanging the session. ``None`` means cancelled.
        """
        ask = asyncio.ensure_future(
            self._link.ask(text, session_id, cancel=cancel))
        cancelled = asyncio.ensure_future(cancel.wait())
        try:
            done, _pending = await asyncio.wait(
                {ask, cancelled}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            cancelled.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cancelled
        if ask in done:
            return ask.result()  # re-raises LinkNotPaired / LinkError here
        ask.cancel()
        # Let the transport unwind, so no task outlives the prompt.
        await asyncio.gather(ask, return_exceptions=True)
        return None

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        event = self._cancel.get(session_id)
        if event is not None:
            event.set()

    # -- ACP extensions ---------------------------------------------------
    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a ``_``-prefixed extension (router strips the ``_``)."""
        spec = EXTENSIONS.get(method)
        if spec is None:
            from acp.exceptions import RequestError
            raise RequestError.method_not_found(f"_{method}")
        missing = [p for p in spec["params"] if p not in params]
        if missing:
            raise ValueError(f"{method}: missing params: {', '.join(missing)}")
        if method.startswith("ai.apothic/muse/link/voice-call/"):
            handler = getattr(
                self, "_ext_voice_call_" + method.rsplit("/", 1)[-1], None)
        else:
            handler = getattr(self, "_ext_" + method.split("/")[-1], None)
        if handler is None:
            raise ValueError(f"{method}: not implemented")
        return await handler(params)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None

    # -- extension handlers: core ------------------------------------------
    async def _ext_ping(self, p: dict) -> dict:
        """Liveness without spending a Muse turn, the Link, the SDK or the disk.

        A supervisor uses this to tell "alive" from "hung". Every field comes
        from this process: the transport *kind* was captured at construction,
        so a ping never starts, sends or subscribes on the transport and never
        reads pairing state. That is what makes it answer while the gadget is
        unpaired and the SDK is absent - exactly when liveness matters.
        """
        return {
            "ok": True,
            "name": "muse-core",
            "version": __version__,
            "pid": os.getpid(),
            "uptime_s": round(time.monotonic() - _STARTED_MONOTONIC, 3),
            "started_at": _STARTED_AT.isoformat(),
            "transport": self._transport,
            "protocol": CORE_PROTOCOL,
            "started": self._started,
        }

    async def _ext_surfaces(self, p: dict) -> dict:
        """What this channel can read, and why not where it cannot.

        Read from the SDK, not guessed: no Link path, chat event or service
        socket op carries a feed, an idea, a goal, the library or a space, so
        those panels get a reason instead of a fabricated empty list.
        """
        return {"ok": True, **surfaces.capability_map(self._transport)}

    async def _ext_forget_state_copy(self, p: dict) -> dict:
        """Remove the retired pairing copy - only on request, only that path.

        It holds credentials, so nothing here is automatic: the app must name
        the exact path this process offered and pass ``confirm: true``. A
        different path, a missing confirmation or a symlink is refused, and the
        offer itself never deletes anything.
        """
        current = legacy.stale_state_copy()
        if current is None:
            return {"ok": False, "error": "there is no retired pairing copy to remove"}
        if p.get("path") != str(current):
            return {"ok": False, "path": str(current),
                    "error": f"refusing: the retired copy is {current}; "
                             "pass that exact path"}
        return legacy.forget(current, confirmed=p.get("confirm") is True)

    # -- extension handlers: link ----------------------------------------
    async def _ext_send(self, p: dict) -> dict:
        await self._ensure_link()
        return await self._link.send(p["message"], p.get("session_id"))

    async def _ext_ask(self, p: dict) -> dict:
        await self._ensure_link()
        wait_s = p.get("wait_s")
        reply = await self._link.ask(
            p["message"], p["session_id"],
            timeout_s=None if wait_s is None else float(wait_s))
        return {"ok": True, "session_id": p["session_id"], "reply": reply}

    async def _ext_exists(self, p: dict) -> dict:
        await self._ensure_link()
        return {"exists": await self._link.exists(p["session_id"])}

    async def _ext_history(self, p: dict) -> dict:
        await self._ensure_link()
        report = await self._link.history_report(p["session_id"])
        self._history_reports[p["session_id"]] = report
        return _history_payload(p["session_id"], report)

    async def _ext_history_state(self, p: dict) -> dict:
        """The last read's provenance, WITHOUT reading again.

        A launch asks this after session/load so its resume banner can name the
        real source and reason.  No report means no load happened in this
        process (a freshly minted chat): say so rather than inventing a state.
        """
        report = self._history_reports.get(p["session_id"])
        if report is None:
            return {"session_id": p["session_id"], "known": False}
        payload = _history_payload(p["session_id"], report)
        payload["known"] = True
        return payload

    async def _ext_events(self, p: dict) -> dict:
        await self._ensure_link()
        return {"session_id": p["session_id"],
                "events": await self._link.events(p["session_id"])}

    async def _ext_voice(self, p: dict) -> dict:
        await self._ensure_link()
        return await self._link.voice(p.get("wav_b64", ""),
                                      p.get("session_id"), p.get("message", ""))

    # Voice-call handlers delegate to the driver directly, without
    # _ensure_link: the call leg owns its pairing, VM and device sentences,
    # and a capability gap must stay a sentence, never a chat-start error.
    async def _ext_voice_call_start(self, p: dict) -> dict:
        return await self._voice_driver.start(p.get("session_id"))

    async def _ext_voice_call_end(self, p: dict) -> dict:
        return await self._voice_driver.end(
            str(p.get("reason") or "local_stop"))

    async def _ext_voice_call_mute(self, p: dict) -> dict:
        return await self._voice_driver.set_muted(True)

    async def _ext_voice_call_unmute(self, p: dict) -> dict:
        return await self._voice_driver.set_muted(False)

    async def _ext_voice_call_devices(self, p: dict) -> dict:
        return self._voice_driver.devices()

    async def _ext_voice_call_state(self, p: dict) -> dict:
        return self._voice_driver.state()

    async def _ext_status(self, p: dict) -> dict:
        status = await self._link.status()
        return {"transport": status.transport, "paired": status.paired,
                "registered": status.registered, "muse_name": status.muse_name,
                "node_id": status.node_id, "detail": status.detail,
                "endpoint": status.endpoint,
                # The retired pairing copy is offered here, with its exact path.
                # Nothing deletes it: the app shows the offer and calls
                # core/forget-state-copy only when the user agrees.
                "stale_state_copy": legacy.offer()}

    # -- extension handlers: device ---------------------------------------
    async def _device_result(self, method: str, call) -> dict:
        """Run one device command and always answer with the one envelope."""
        try:
            result = await call()
        except Exception as exc:  # DeviceError, OSError, CLI trouble, ...
            return envelope(method, error=str(exc))
        return envelope(method, result)

    async def _ext_guide(self, p: dict) -> dict:
        # Like pair/run, this is a constant answer, not a command to run.
        return envelope("device.guide", {"format": "markdown", "guide": GUIDE})

    async def _ext_health(self, p: dict) -> dict:
        return await self._device_result("device.health",
                                         self._device.device_health)

    async def _ext_system_run(self, p: dict) -> dict:
        return await self._device_result(
            "device.system_run",
            lambda: self._device.system_run(
                p["command"], cwd=p.get("cwd"),
                timeout_ms=p.get("timeout_ms")))

    async def _ext_file_read(self, p: dict) -> dict:
        return await self._device_result(
            "device.file_read",
            lambda: self._device.file_read(
                p["path"], offset=int(p.get("offset", 0)),
                limit=p.get("limit")))

    async def _ext_file_write(self, p: dict) -> dict:
        return await self._device_result(
            "device.file_write",
            lambda: self._device.file_write(
                p["path"], offset=int(p.get("offset", 0)),
                data_b64=p.get("data_b64", ""),
                final=bool(p.get("final", False)),
                sha256=p.get("sha256"),
                create_parents=bool(p.get("create_parents", False)),
                overwrite=bool(p.get("overwrite", True))))

    async def _ext_info(self, p: dict) -> dict:
        return await self._device_result("device.info",
                                         lambda: self._device.cli("info"))

    async def _ext_doctor(self, p: dict) -> dict:
        return await self._device_result("device.doctor",
                                         lambda: self._device.cli("doctor"))

    async def _ext_pair(self, p: dict) -> dict:
        # Pairing opens a 10-minute BLE setup window and waits in the Muse
        # app — it must not block the ACP server. Report how to do it.
        return envelope("device.pair", {
            "ok": False,
            "error": "pairing is interactive: run `musegadget pair` "
                     "in a terminal, then add the device in the Muse "
                     "app (Developer mode on, Settings > Devices). "
                     "muse-core never handles the SDK token.",
            "command": "musegadget pair"})

    async def _ext_unpair(self, p: dict) -> dict:
        return await self._device_result("device.unpair",
                                         lambda: self._device.cli("unpair"))

    async def _ext_run(self, p: dict) -> dict:
        # `musegadget run` is a daemon (stay connected, serve commands), not
        # a request/response call. Return how to start it; never block ACP.
        return envelope("device.run", {
            "ok": True, "running": False,
            "how_to": "musegadget run   (or: sudo systemctl start musegadget)",
            "note": "The service stays connected to Muse and serves "
                    "system.run / file.read / file.write / device.health."})

    # -- helpers ------------------------------------------------------------
    def _on_voice_event(self, event: dict) -> None:
        # Driver callback (sync): mirror into the transport event list and
        # forward onto the ACP loop as a session update. No loop, no send:
        # a call observed before connect simply has no client yet.
        events = getattr(self._link, "voice_events", None)
        if isinstance(events, list):
            events.append(event)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if loop.is_running():
            loop.create_task(self._forward_voice_event(event))

    async def _forward_voice_event(self, event: dict) -> None:
        session_id = event.get("session_id") or (
            self._voice_driver.state().get("session_id"))
        if not session_id or self._conn is None:
            return
        kind = event.get("kind", "")
        meta = {"voice": event}
        if kind in ("voice_transcript_delta", "voice_transcript_done"):
            update = AgentMessageChunk(
                content=text_block(event.get("text", "")),
                session_update="agent_message_chunk", field_meta=meta)
        elif kind == "voice_error":
            update = AgentMessageChunk(
                content=text_block(event.get("sentence", "")),
                session_update="agent_message_chunk", field_meta=meta)
        else:
            update = AgentThoughtChunk(
                content=text_block(""),
                session_update="agent_thought_chunk", field_meta=meta)
        await self._send_update(session_id, update)

    async def _send_update(self, session_id: str, update) -> None:
        if self._conn is not None:
            await self._conn.session_update(session_id=session_id, update=update)


# -- the four chunk constructors the SDK used to ship ---------------------
# `acp.helpers` held these until it was deleted in 1.0.0 (the one break this
# migration had to absorb). Each was a one-line wrapper over a schema model,
# and the models did not move or change shape: `text_block` made a
# `TextContentBlock(type="text", text=...)`, and each `update_*` helper made a
# chunk whose `session_update` literal is fixed. Measured against both SDK
# versions, the wire JSON these produce is byte-identical (1.1.0 adds only an
# optional `message_id`, which we do not send), so they live here rather than
# in a vendored copy of a module upstream chose to remove.
def _history_payload(session_id: str, report: HistoryReport) -> dict:
    """One answer shape for link/history and link/history_state."""
    return {
        "session_id": session_id,
        "events": [dict(event) for event in report.events],
        "source": report.source,
        "note": report.note,
        "pages": report.pages,
        "messages": report.messages,
        "truncated": report.truncated,
        "authoritative": report.authoritative,
    }


def text_block(text: str) -> TextContentBlock:
    return TextContentBlock(type="text", text=text)


def update_agent_message(content) -> AgentMessageChunk:
    return AgentMessageChunk(content=content,
                             session_update="agent_message_chunk")


def update_agent_thought(content) -> AgentThoughtChunk:
    return AgentThoughtChunk(content=content,
                             session_update="agent_thought_chunk")


def update_user_message(content) -> UserMessageChunk:
    return UserMessageChunk(content=content,
                            session_update="user_message_chunk")


def _iso(ts: Any) -> str | None:
    """A stored epoch timestamp as the ISO 8601 string ACP's SessionInfo wants."""
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _prompt_text(prompt: list) -> str:
    parts = []
    for block in prompt:
        if isinstance(block, dict):
            text = block.get("text", "")
        else:
            text = getattr(block, "text", "") or ""
        if text:
            parts.append(text)
    return "\n".join(parts)
