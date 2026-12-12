"""Live voice-call driver: one SDK VoiceCall over a private direct Link.

Design: docs/design/voice-calls.md (swarm-rcmc). The ordinary chat path is
untouched; a call opens its own unregistered direct-Link session exactly the
way the history reader does (history._DirectLink), because the service
socket has no voice op (facebookincubator/muse-gadget-sdk#673).

Honesty rules, enforced here rather than by callers:

* a start is answered ringing only after this driver accepts the call, and
  live only when the SDK readiness event is observed -- never optimistically;
* one active call per driver (D3): a second start is refused with a sentence
  naming the active call;
* only Muse words become transcript events. The SDK emits no caller
  transcript (gap G2), so caller side is activity and voiced duration from
  frame counters, never invented text (D2);
* user mute discards capture frames while playback continues; provider hold
  (half-duplex gating) is reported distinctly and never as failure;
* durations and ends come from monotonic counters and the SDK run reason,
  and every failure is a sentence naming its stage.

Transport kinds: mock runs the same state machine over scripted fake audio
and labels every payload mock; service never reaches this driver (the
service transport answers the CALL_GAP sentence itself); real runs the
vendored SDK VoiceCall and LiveAudio. Device selection is OS defaults only
in v1 (D1): LiveAudio takes no device arguments, and devices() says so.
Wake word is out of scope (D6): imported nowhere, listened for never.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import shutil
import tempfile
import time
import uuid
from types import SimpleNamespace

SAMPLE_RATE = 24000
FRAME_SAMPLES = 960
FRAME_BYTES = FRAME_SAMPLES * 2
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE

TRANSPORT_READY_TIMEOUT_S = 35.0
READY_TIMEOUT_S = 35.0
VM_TIMEOUT_S = 10.0
CLEANUP_TIMEOUT_S = 10.0
IDLE_TIMEOUT_S = 45.0
OVERALL_TIMEOUT_S = 300.0

ACTIVE_STATES = ("ringing", "connecting", "live")

LIVE_AUDIO_MISSING = (
    "live audio requires musegadget[voice] and PortAudio: sounddevice is "
    "not installed for this interpreter; install the voice extra "
    "(sounddevice>=0.5,<1) and a PortAudio system library, then relaunch")


class VoiceUnavailable(Exception):
    """A named stage refused; the sentence is the whole answer."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def _default_sdk_names():
    """The SDK names a real call needs, imported once, at call time only.

    history.sdk_names owns the shared plain-Link list; this list extends it
    with VoiceCall and LiveAudio, which history never imports, so voice.py
    owns its extension rather than making the history gate depend on the
    voice stack (design section 11). Nothing imports musegadget at module
    load: importing this package must stay free of the Noise and PortAudio
    stacks.
    """
    import musegadget
    from musegadget import config, muse_api, server_hosts, tls
    from musegadget.identity import load_or_create
    from musegadget.link_client import DeviceDescription, LinkSession
    from musegadget.voice_audio import LiveAudio, WavAudio
    from musegadget.voice_call import TRANSPORT_READY_TIMEOUT_S as SDK_TRANSPORT_READY_TIMEOUT_S
    from musegadget.voice_call import VoiceCall

    return SimpleNamespace(
        version=getattr(musegadget, "__version__", "unknown"),
        config=config, muse_api=muse_api, server_hosts=server_hosts, tls=tls,
        load_or_create=load_or_create,
        DeviceDescription=DeviceDescription, LinkSession=LinkSession,
        VoiceCall=VoiceCall, LiveAudio=LiveAudio, WavAudio=WavAudio,
        transport_ready_timeout_s=SDK_TRANSPORT_READY_TIMEOUT_S)


def _real_capability() -> tuple[bool, str]:
    try:
        _default_sdk_names()
    except Exception as exc:
        return False, (
            "voice unavailable: the SDK voice stack cannot import in this "
            f"build ({type(exc).__name__}: {exc})")
    try:
        importlib.import_module("sounddevice")
    except Exception:
        return False, LIVE_AUDIO_MISSING
    return True, (
        "the SDK voice stack imports and sounddevice is installed; audio "
        "device availability is checked when a call starts")


def capability() -> tuple[bool, str]:
    """The --voice-check answer for a real call, with no pairing read."""
    return _real_capability()


class MemoryAudio:
    """In-memory fake audio for tests and the mock transport.

    frames() yields the scripted PCM frames, then either ends (so a fake
    VoiceCall-style consumer finishes) or keeps yielding silence until
    closed. write() records played chunks; flush() counts discarded chunks
    without erasing the record a test may inspect.
    """

    def __init__(self, frames=(), *, end_when_exhausted: bool = True,
                 frame_sleep: float = 0.0) -> None:
        self._frames = list(frames)
        self._end_when_exhausted = end_when_exhausted
        self._frame_sleep = frame_sleep
        self.written: list[bytes] = []
        self.flushed_chunks = 0
        self.closed = False
        self.exhausted = False
        self.end_when_exhausted = end_when_exhausted

    async def frames(self):
        for frame in self._frames:
            if self.closed:
                return
            if self._frame_sleep:
                await asyncio.sleep(self._frame_sleep)
            yield frame
        self.exhausted = True
        if self._end_when_exhausted:
            return
        silence = b"\0" * FRAME_BYTES
        while not self.closed:
            await asyncio.sleep(self._frame_sleep or 0.001)
            yield silence

    def write(self, pcm: bytes):
        self.written.append(bytes(pcm))
        return None

    def flush(self):
        self.flushed_chunks += len(self.written)
        return None

    def close(self) -> None:
        self.closed = True


class _MutedSource:
    """Capture wrapper: user mute substitutes silence, counts stay honest."""

    def __init__(self, source) -> None:
        self._source = source
        self.muted = False
        self.captured_frames = 0
        self.voiced_frames = 0
        self.speaking = False
        self.on_speaking = None

    @property
    def backlog_bytes(self) -> int:
        return int(getattr(self._source, "backlog_bytes", 0) or 0)

    async def frames(self):
        async for frame in self._source.frames():
            self.captured_frames += 1
            voiced = (not self.muted) and any(frame)
            if voiced:
                self.voiced_frames += 1
            if voiced != self.speaking:
                self.speaking = voiced
                if self.on_speaking is not None:
                    self.on_speaking(voiced)
            if self.muted:
                yield b"\0" * len(frame)
            else:
                yield frame


class _CountingSink:
    """Playback wrapper counting chunks and bytes the device accepted."""

    def __init__(self, sink) -> None:
        self._sink = sink
        self.played_chunks = 0
        self.played_bytes = 0

    def write(self, pcm: bytes):
        result = self._sink.write(pcm)
        self.played_chunks += 1
        self.played_bytes += len(pcm)
        return result

    def flush(self):
        return self._sink.flush()

    def close(self) -> None:
        close = getattr(self._sink, "close", None)
        if callable(close):
            close()


class VoiceCallDriver:
    """Owns at most one call; every transition is observed, never assumed."""

    def __init__(self, *, transport_kind: str = "real", on_event=None,
                 session_id: str | None = None,
                 sdk_names_factory=None, link_session_factory=None,
                 link_opener=None,
                 voice_call_factory=None, audio_factory=None,
                 devices_query=None, monotonic=None,
                 transport_ready_timeout: float = TRANSPORT_READY_TIMEOUT_S,
                 ready_timeout: float = READY_TIMEOUT_S,
                 vm_timeout: float = VM_TIMEOUT_S,
                 cleanup_timeout: float = CLEANUP_TIMEOUT_S,
                 idle_timeout: float = IDLE_TIMEOUT_S,
                 overall_timeout: float = OVERALL_TIMEOUT_S,
                 mock_events=(), mock_source=None, ready_gate=None,
                 frame_sleep: float = 0.0) -> None:
        self.transport_kind = transport_kind
        self._on_event = on_event
        self._session_id = session_id
        self._sdk_names_factory = sdk_names_factory
        self._link_session_factory = link_session_factory
        self._link_opener = link_opener
        self._voice_call_factory = voice_call_factory
        self._audio_factory = audio_factory
        self._devices_query = devices_query
        self._monotonic = monotonic or time.monotonic
        self.transport_ready_timeout = transport_ready_timeout
        self.ready_timeout = ready_timeout
        self.vm_timeout = vm_timeout
        self.cleanup_timeout = cleanup_timeout
        self.idle_timeout = idle_timeout
        self.overall_timeout = overall_timeout
        self._mock_events = list(mock_events)
        self._mock_source = mock_source
        self._ready_gate = ready_gate
        self._frame_sleep = frame_sleep

        self._state = "idle"
        self._call_id: str | None = None
        self._started_mono: float | None = None
        self._ended_mono: float | None = None
        self._reason = ""
        self._sentence = ""
        self._cleanup_error = ""
        self._user_muted = False
        self._provider_held = False
        self._task: asyncio.Task | None = None
        self._run_task: asyncio.Task | None = None
        self._call = None
        self._source: _MutedSource | None = None
        self._sink: _CountingSink | None = None
        self._end_event = asyncio.Event()
        self._end_reason = "local_stop"
        self._finished = False
        self._pending_node_id: str | None = None
        self._lock = asyncio.Lock()
        self.events: list[dict] = []

    def _effective_state(self) -> str:
        if self._state == "live" and (self._user_muted or self._provider_held):
            return "muted"
        return self._state

    def _elapsed_ms(self) -> int:
        if self._started_mono is None:
            return 0
        stop = self._ended_mono if self._ended_mono is not None else self._monotonic()
        return max(0, int((stop - self._started_mono) * 1000))

    def state(self) -> dict:
        source = self._source
        sink = self._sink
        payload = {
            "ok": True,
            "transport": self.transport_kind,
            "state": self._effective_state(),
            "call_phase": self._state,
            "active": self._state in ACTIVE_STATES,
            "call_id": self._call_id,
            "session_id": self._session_id,
            "elapsed_ms": self._elapsed_ms(),
            "muted": bool(self._user_muted or self._provider_held),
            "muted_user": bool(self._user_muted),
            "provider_held": bool(self._provider_held),
            "reason": self._reason,
            "captured_frames": source.captured_frames if source else 0,
            "voiced_frames": source.voiced_frames if source else 0,
            "played_chunks": sink.played_chunks if sink else 0,
            "played_bytes": sink.played_bytes if sink else 0,
        }
        if self.transport_kind == "mock":
            payload["mock"] = True
        if self._sentence:
            payload["sentence"] = self._sentence
        if self._cleanup_error:
            payload["cleanup_error"] = self._cleanup_error
        return payload

    def _emit(self, event: dict) -> None:
        event = dict(event)
        event.setdefault("call_id", self._call_id)
        event.setdefault("session_id", self._session_id)
        event.setdefault("transport", self.transport_kind)
        if self.transport_kind == "mock":
            event["mock"] = True
        self.events.append(event)
        if self._on_event is not None:
            with contextlib.suppress(Exception):
                self._on_event(event)

    def _set_state(self, state: str, **extra) -> None:
        self._state = state
        event = {"kind": "voice_state", "state": self._effective_state(),
                 "call_phase": state, "elapsed_ms": self._elapsed_ms()}
        event.update(extra)
        self._emit(event)

    def _finish(self, state: str, reason: str, sentence: str = "") -> None:
        if self._finished:
            return
        self._finished = True
        self._ended_mono = self._monotonic()
        self._state = state
        self._reason = reason
        self._sentence = sentence
        if state == "error":
            event = {"kind": "voice_error", "state": "error",
                     "reason": reason, "sentence": sentence,
                     "elapsed_ms": self._elapsed_ms()}
            if self._cleanup_error:
                event["cleanup_error"] = self._cleanup_error
            self._emit(event)
        else:
            event = {"kind": "voice_state", "state": state,
                     "reason": reason, "elapsed_ms": self._elapsed_ms()}
            if sentence:
                event["sentence"] = sentence
            if self._cleanup_error:
                event["cleanup_error"] = self._cleanup_error
            self._emit(event)

    def note_provider_held(self, held: bool) -> None:
        held = bool(held)
        if held == self._provider_held:
            return
        self._provider_held = held
        self._emit({"kind": "voice_state",
                    "state": self._effective_state(),
                    "provider_held": held,
                    "elapsed_ms": self._elapsed_ms()})

    def capability(self) -> tuple[bool, str]:
        if self.transport_kind == "mock":
            return True, "mock voice driver over scripted fake audio (no device, no gadget)"
        if self.transport_kind == "service":
            from .service_link import CALL_GAP
            return False, CALL_GAP
        return _real_capability()

    async def start(self, session_id: str | None = None) -> dict:
        async with self._lock:
            if self._state in ACTIVE_STATES:
                return {"ok": False, "transport": self.transport_kind,
                        "state": self._effective_state(),
                        "call_id": self._call_id,
                        "session_id": self._session_id,
                        "sentence": (
                            "a voice call is already active "
                            f"({self._call_id}, {self._effective_state()}); "
                            "end it before starting another")}
            if self.transport_kind == "service":
                from .service_link import CALL_GAP
                return {"ok": False, "unsupported": True,
                        "sentence": CALL_GAP, "transport": "service",
                        "state": "idle"}
            if self.transport_kind == "real":
                ok, detail = _real_capability()
                if not ok:
                    self._call_id = str(uuid.uuid4())
                    self._session_id = session_id
                    self._started_mono = self._monotonic()
                    self._ended_mono = None
                    self._finished = False
                    self._finish("error", "capability", detail)
                    return {"ok": False, "transport": "real",
                            "state": "error", "call_id": self._call_id,
                            "session_id": session_id, "sentence": detail}
            self._call_id = str(uuid.uuid4())
            self._session_id = session_id if session_id is not None else self._session_id
            self._started_mono = self._monotonic()
            self._ended_mono = None
            self._reason = ""
            self._sentence = ""
            self._cleanup_error = ""
            self._user_muted = False
            self._provider_held = False
            self._finished = False
            self._call = None
            self._source = None
            self._sink = None
            self._run_task = None
            self._pending_node_id = None
            self._end_event = asyncio.Event()
            self._end_reason = "local_stop"
            self._set_state("ringing")
            self._task = asyncio.create_task(self._run())
            return {"ok": True, "transport": self.transport_kind,
                    "state": "ringing", "call_id": self._call_id,
                    "session_id": self._session_id}

    async def end(self, reason: str = "local_stop") -> dict:
        if self._state == "idle" and self._task is None:
            return self.state()
        if self._state in ACTIVE_STATES:
            self._end_reason = reason or "local_stop"
            self._end_event.set()
        if self._run_task is not None and not self._run_task.done():
            self._run_task.cancel()
        task = self._task
        if task is not None and not task.done():
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(
                    asyncio.shield(task),
                    timeout=max(self.cleanup_timeout, 1.0) + 5.0)
        return self.state()

    async def set_muted(self, muted: bool = True) -> dict:
        if self._state not in ACTIVE_STATES:
            return {"ok": False, "transport": self.transport_kind,
                    "state": self._effective_state(),
                    "call_id": self._call_id, "session_id": self._session_id,
                    "sentence": "no active voice call to mute"}
        self._user_muted = bool(muted)
        if self._source is not None:
            self._source.muted = self._user_muted
        self._emit({"kind": "voice_state", "state": self._effective_state(),
                    "muted_user": self._user_muted,
                    "provider_held": self._provider_held,
                    "elapsed_ms": self._elapsed_ms()})
        return self.state()

    def devices(self) -> dict:
        if self.transport_kind == "mock":
            return {"ok": True, "transport": "mock", "mock": True,
                    "devices": {
                        "input": [{"index": 0, "name": "mock microphone",
                                   "max_input_channels": 1,
                                   "default_samplerate": 24000.0}],
                        "output": [{"index": 0, "name": "mock speaker",
                                    "max_output_channels": 1,
                                    "default_samplerate": 24000.0}]},
                    "default_input": 0, "default_output": 0,
                    "selection": "OS defaults only in v1 (mock device)"}
        if self.transport_kind == "service":
            from .service_link import CALL_GAP
            return {"ok": False, "unsupported": True, "sentence": CALL_GAP,
                    "transport": "service"}
        try:
            if self._devices_query is not None:
                devices, default = self._devices_query()
            else:
                sounddevice = importlib.import_module("sounddevice")
                devices = sounddevice.query_devices()
                default = sounddevice.default.device
        except Exception as exc:
            if exc.__class__.__name__ in ("ModuleNotFoundError", "ImportError"):
                return {"ok": False, "transport": "real",
                        "sentence": LIVE_AUDIO_MISSING}
            return {"ok": False, "transport": "real",
                    "sentence": (f"audio devices could not be enumerated "
                                 f"({type(exc).__name__}: {exc})")}
        inputs, outputs = [], []
        for index, device in enumerate(devices):
            try:
                name = str(device.get("name", f"device {index}"))
                rate = float(device.get("default_samplerate", 0) or 0)
                in_ch = int(device.get("max_input_channels", 0) or 0)
                out_ch = int(device.get("max_output_channels", 0) or 0)
            except Exception:
                continue
            if in_ch > 0:
                inputs.append({"index": index, "name": name,
                               "max_input_channels": in_ch,
                               "default_samplerate": rate})
            if out_ch > 0:
                outputs.append({"index": index, "name": name,
                                "max_output_channels": out_ch,
                                "default_samplerate": rate})
        try:
            default_in, default_out = default[0], default[1]
        except Exception:
            default_in = default_out = None
        payload = {"ok": True, "transport": "real",
                   "devices": {"input": inputs, "output": outputs},
                   "default_input": default_in,
                   "default_output": default_out,
                   "selection": ("OS defaults only in v1: LiveAudio takes "
                                 "no device arguments")}
        if not inputs or not outputs:
            missing = []
            if not inputs:
                missing.append("no microphone is enumerated")
            if not outputs:
                missing.append("no speaker is enumerated")
            payload["ok"] = False
            payload["sentence"] = "; ".join(missing)
        return payload

    def _handle_sdk_event(self, event) -> None:
        call = self._call
        if call is not None and hasattr(call, "held"):
            self.note_provider_held(bool(call.held))
        name = type(event).__name__
        if name == "TranscriptDelta":
            self._emit({"kind": "voice_transcript_delta",
                        "response_id": getattr(event, "response_id", None),
                        "text": getattr(event, "text", "")})
        elif name == "TranscriptDone":
            self._emit({"kind": "voice_transcript_done",
                        "response_id": getattr(event, "response_id", None),
                        "text": getattr(event, "text", "")})
        elif name == "Working":
            self._emit({"kind": "voice_state",
                        "state": self._effective_state(),
                        "working": bool(getattr(event, "working", False)),
                        "elapsed_ms": self._elapsed_ms()})
        elif name == "ResponseStarted":
            self._emit({"kind": "voice_state",
                        "state": self._effective_state(),
                        "response_id": getattr(event, "response_id", None),
                        "elapsed_ms": self._elapsed_ms()})
        elif name == "ResponseDone":
            self._emit({"kind": "voice_state",
                        "state": self._effective_state(),
                        "response_id": getattr(event, "response_id", None),
                        "response_status": getattr(event, "status", None),
                        "elapsed_ms": self._elapsed_ms()})
        elif name == "PlaybackFlushed":
            ids = getattr(event, "response_ids", ()) or ()
            self._emit({"kind": "voice_state",
                        "state": self._effective_state(),
                        "flushed_response_ids": list(ids),
                        "elapsed_ms": self._elapsed_ms()})
        elif name == "AudioChunk":
            return
        else:
            self._emit({"kind": "voice_state",
                        "state": self._effective_state(),
                        "event_type": name,
                        "elapsed_ms": self._elapsed_ms()})

    def _emit_mock_event(self, spec) -> None:
        if isinstance(spec, dict):
            kind = spec.get("kind") or spec.get("type") or ""
            text = spec.get("text", "")
            if kind in ("delta", "transcript_delta", "voice_transcript_delta"):
                self._emit({"kind": "voice_transcript_delta",
                            "response_id": spec.get("response_id"),
                            "text": text})
            elif kind in ("done", "transcript_done", "voice_transcript_done"):
                self._emit({"kind": "voice_transcript_done",
                            "response_id": spec.get("response_id"),
                            "text": text})
            elif kind == "working":
                self._emit({"kind": "voice_state",
                            "state": self._effective_state(),
                            "working": bool(spec.get("working", True)),
                            "elapsed_ms": self._elapsed_ms()})
            elif kind == "provider_held":
                self.note_provider_held(bool(spec.get("held", True)))
            elif kind == "remote_stop":
                self._end_reason = "remote_stop"
                self._end_event.set()
            elif kind:
                event = dict(spec)
                event.setdefault("kind", kind)
                self._emit(event)
            return
        self._handle_sdk_event(spec)

    def _on_speaking(self, speaking: bool) -> None:
        self._emit({"kind": "voice_caller_activity",
                    "speaking": bool(speaking),
                    "elapsed_ms": self._elapsed_ms()})

    async def _run(self) -> None:
        if self.transport_kind == "mock":
            await self._run_mock()
        else:
            await self._run_real()

    async def _consume(self, source: _MutedSource) -> None:
        async for _frame in source.frames():
            pass

    async def _run_mock(self) -> None:
        source = self._mock_source
        if source is None:
            source = MemoryAudio([b"\0" * FRAME_BYTES] * 3,
                                 end_when_exhausted=True,
                                 frame_sleep=self._frame_sleep)
        sink = MemoryAudio(frame_sleep=self._frame_sleep)
        wrapper = _MutedSource(source)
        wrapper.on_speaking = self._on_speaking
        self._source = wrapper
        self._sink = _CountingSink(sink)
        consume = asyncio.create_task(self._consume(wrapper))
        reason = "remote_end"
        try:
            self._set_state("connecting")
            if self._ready_gate is not None:
                try:
                    await asyncio.wait_for(self._ready_gate.wait(),
                                           timeout=self.ready_timeout)
                except asyncio.TimeoutError:
                    raise VoiceUnavailable(
                        f"voice call did not become ready within "
                        f"{self.ready_timeout:g}s (readiness stage)")
            if self._end_event.is_set():
                self._finish("ended", self._end_reason)
                return
            self._set_state("live")
            for spec in self._mock_events:
                if self._end_event.is_set():
                    break
                self._emit_mock_event(spec)
                await asyncio.sleep(0)
            ended_by_remote = False
            while not self._end_event.is_set():
                if getattr(source, "exhausted", False) and getattr(
                        source, "end_when_exhausted", True):
                    reason = "remote_end"
                    ended_by_remote = True
                    break
                try:
                    await asyncio.wait_for(self._end_event.wait(),
                                           timeout=self._frame_sleep or 0.01)
                except asyncio.TimeoutError:
                    continue
            if not ended_by_remote:
                reason = self._end_reason
            self._finish("ended", reason)
        except VoiceUnavailable as exc:
            self._finish("error", "unavailable", exc.sentence)
        except asyncio.CancelledError:
            self._finish("ended", self._end_reason or "cancelled")
        finally:
            with contextlib.suppress(Exception):
                source.close()
            consume.cancel()
            with contextlib.suppress(BaseException):
                await consume

    def _sdk_names(self):
        if self._sdk_names_factory is not None:
            return self._sdk_names_factory()
        return _default_sdk_names()

    def _audio_sentence(self, exc: BaseException) -> str:
        text = str(exc)
        if "microphone" in text:
            return f"no microphone: {text}"
        if "speaker" in text:
            return f"no speaker: {text}"
        if isinstance(exc, RuntimeError) and "sounddevice" in text:
            return text
        return f"audio devices could not be opened ({type(exc).__name__}: {text})"

    async def _open_link(self, sdk):
        config = sdk.config
        try:
            pairing = config.load_json(config.PAIRING_FILE)
        except PermissionError:
            raise VoiceUnavailable(
                f"the pairing file in {config.state_dir()} is not readable "
                "by this process; Muse offers a one-time permission "
                "change at launch - approve it and relaunch to start a "
                "voice call")
        except OSError as exc:
            raise VoiceUnavailable(
                f"the pairing state could not be read ({type(exc).__name__}); "
                "voice calls fall back to no call, with this reason")
        if not isinstance(pairing, dict) or not pairing.get("access_token"):
            raise VoiceUnavailable(
                "not paired; run musegadget pair in the Muse app first, "
                "then relaunch to start a voice call")
        api = sdk.muse_api.api_root(pairing.get("api_url_v2", ""))
        sdk.tls.client_context()
        try:
            vms, status = await asyncio.wait_for(
                asyncio.to_thread(sdk.muse_api.fetch_vms_with_status,
                                  pairing["access_token"], api),
                timeout=self.vm_timeout)
        except asyncio.TimeoutError:
            raise VoiceUnavailable(
                f"Muse device lookup did not answer within "
                f"{self.vm_timeout:g}s; voice calls need the direct Link, "
                "which resolves the default VM the way chat does (D4)")
        if status != 200 or not vms:
            raise VoiceUnavailable(
                f"Muse device lookup failed (HTTP {status}); refresh the "
                "paired device credentials")
        vm = next((v for v in vms if v.get("is_default")), vms[0])
        identity_dir = tempfile.mkdtemp(prefix="muse-core-voice-")
        os.chmod(identity_dir, 0o700)
        identity = sdk.load_or_create(identity_dir)
        for_pairing = getattr(identity, "for_pairing", None)
        if callable(for_pairing):
            identity = for_pairing(pairing)
        self._pending_node_id = getattr(identity, "node_id", None)
        if self._link_session_factory is not None:
            session, stop, task = self._link_session_factory(
                sdk=sdk, pairing=pairing, vm=vm, identity=identity,
                identity_dir=identity_dir)
            return session, stop, task, identity_dir
        device = sdk.DeviceDescription(
            identity.node_id, "Muse voice call", sdk.version, {})

        def refuse(name, params, timeout_ms=None):
            return {"ok": False,
                    "error": "muse-core voice call: no commands offered"}

        session = sdk.LinkSession(
            noise_host=sdk.server_hosts.noise_host(pairing.get("noise_host")),
            vm_id=vm.get("vm_id") or "",
            vm_auth_token=vm.get("vm_auth_token") or pairing["access_token"],
            device=device, run_command=refuse,
            invoke_slots=asyncio.Semaphore(1), register_device=False)
        stop = asyncio.Event()
        task = asyncio.create_task(session.run(stop))
        return session, stop, task, identity_dir

    async def _run_real(self) -> None:
        session = None
        stop = None
        link_task = None
        identity_dir = None
        audio = None
        try:
            self._set_state("connecting")
            try:
                sdk = self._sdk_names()
            except Exception as exc:
                raise VoiceUnavailable(
                    f"voice unavailable: the SDK voice stack cannot import "
                    f"in this build ({type(exc).__name__}: {exc})")
            if self._link_opener is not None:
                session, stop, link_task, identity_dir = await self._link_opener(sdk)
            else:
                session, stop, link_task, identity_dir = await self._open_link(sdk)
            try:
                await asyncio.wait_for(
                    session.wait_transport_ready(self.transport_ready_timeout),
                    timeout=self.transport_ready_timeout)
            except asyncio.TimeoutError:
                raise VoiceUnavailable(
                    f"voice call transport did not become ready within "
                    f"{self.transport_ready_timeout:g}s")
            try:
                if self._audio_factory is not None:
                    audio = self._audio_factory()
                else:
                    audio = sdk.LiveAudio()
            except (ImportError, RuntimeError, OSError) as exc:
                raise VoiceUnavailable(self._audio_sentence(exc))
            wrapper = _MutedSource(audio)
            wrapper.on_speaking = self._on_speaking
            sink = _CountingSink(audio)
            self._source = wrapper
            self._sink = sink
            device_id = (self._pending_node_id
                         or getattr(session, "device_id", None)
                         or getattr(getattr(session, "device", None), "node_id", None)
                         or "muse-core-voice")
            if self._voice_call_factory is not None:
                call = self._voice_call_factory(
                    session, device_id=device_id, thread_id=None,
                    half_duplex=True, idle_timeout=self.idle_timeout,
                    overall_timeout=self.overall_timeout,
                    ready_timeout=self.ready_timeout,
                    cleanup_timeout=self.cleanup_timeout,
                    on_event=self._handle_sdk_event)
            else:
                call = sdk.VoiceCall(
                    session, device_id=device_id, thread_id=None,
                    half_duplex=True, idle_timeout=self.idle_timeout,
                    overall_timeout=self.overall_timeout,
                    ready_timeout=self.ready_timeout,
                    cleanup_timeout=self.cleanup_timeout,
                    on_event=self._handle_sdk_event)
            self._call = call
            self._run_task = asyncio.create_task(
                call.run(wrapper, sink, realtime_input=True))
            try:
                await asyncio.wait_for(call.ready.wait(),
                                       timeout=self.ready_timeout)
            except asyncio.TimeoutError:
                raise VoiceUnavailable(
                    f"voice call did not become ready within "
                    f"{self.ready_timeout:g}s after the transport connected")
            if self._end_event.is_set():
                self._finish("ended", self._end_reason)
                return
            self._set_state("live")
            reason = await self._run_task
            cleanup_error = getattr(call, "cleanup_error", None)
            if cleanup_error is not None:
                self._cleanup_error = f"{type(cleanup_error).__name__}: {cleanup_error}"
            self._finish("ended", reason or getattr(call, "reason", "") or "remote_end")
        except VoiceUnavailable as exc:
            self._finish("error", "unavailable", exc.sentence)
        except asyncio.CancelledError:
            self._finish("ended", self._end_reason or "cancelled")
        except Exception as exc:
            self._finish("error", "failed",
                         f"voice call failed ({type(exc).__name__}); "
                         "no call was claimed live")
        finally:
            if self._run_task is not None and not self._run_task.done():
                self._run_task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.wait_for(
                        asyncio.shield(self._run_task),
                        timeout=max(self.cleanup_timeout, 1.0))
            if audio is not None:
                with contextlib.suppress(Exception):
                    audio.close()
            if stop is not None:
                stop.set()
            if link_task is not None and not link_task.done():
                link_task.cancel()
                with contextlib.suppress(BaseException):
                    await link_task
            if identity_dir:
                shutil.rmtree(identity_dir, ignore_errors=True)
