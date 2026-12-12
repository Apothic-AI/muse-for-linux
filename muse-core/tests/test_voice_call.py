"""Live voice-call driver over fake transports (swarm-rcmc.1).

No gadget, no pairing, no device, no live call: the mock driver runs its
state machine over scripted fake audio, and the real path runs over a fake
Link session and a fake VoiceCall through the driver's own factory seams.
Mock, fake and live stay strictly separate here - nothing in this file is
evidence about a paired device (design docs/design/voice-calls.md section
13 keeps the live check, with Tom speaking, as the final tranche).

Rules pinned: ringing only on accept and live only on readiness; one active
call (D3); only Muse words become transcript events, caller side is
activity only (D2); user mute and provider hold are distinct labels; ends
carry the measured reason and monotonic duration; every failure is a named
sentence; OS-default devices only (D1); no wake word anywhere (D6).
"""

from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace

import pytest

from muse_core import voice
from muse_core.agent import MuseAgent
from muse_core.extensions import EXTENSIONS
from muse_core.link import MockLinkTransport
from muse_core.service_link import CALL_GAP
from muse_core.voice import (FRAME_BYTES, LIVE_AUDIO_MISSING, MemoryAudio,
                             VoiceCallDriver, _CountingSink, _MutedSource)

VOICE_CALL = "ai.apothic/muse/link/voice-call/"


async def wait_until(predicate, timeout: float = 2.0) -> None:
    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(poll(), timeout)


def kinds(events) -> list:
    return [event.get("kind") for event in events]


def mock_driver(**overrides) -> VoiceCallDriver:
    kwargs = {
        "transport_kind": "mock",
        "mock_source": MemoryAudio(end_when_exhausted=False),
        "mock_events": [
            {"kind": "delta", "text": "hello "},
            {"kind": "delta", "text": "from muse"},
            {"kind": "done", "text": "hello from muse"},
        ],
    }
    kwargs.update(overrides)
    return VoiceCallDriver(**kwargs)


# -- mock lifecycle ------------------------------------------------------------


async def test_mock_call_lifecycle_and_transcript_order():
    loud = b"\x01\x00" * (FRAME_BYTES // 2)
    driver = mock_driver(
        mock_source=MemoryAudio([loud], end_when_exhausted=False))

    started = await driver.start("sess-1")

    assert started["ok"] is True
    assert started["state"] == "ringing"
    assert started["session_id"] == "sess-1"
    assert started["call_id"]
    await wait_until(lambda: driver.state()["state"] == "live")

    events = driver.events
    phases = [e["call_phase"] for e in events if e["kind"] == "voice_state"
              and "call_phase" in e]
    assert phases[:3] == ["ringing", "connecting", "live"]
    transcript = [e for e in events
                  if e["kind"].startswith("voice_transcript")]
    assert [e["text"] for e in transcript] == [
        "hello ", "from muse", "hello from muse"]
    assert kinds(transcript) == [
        "voice_transcript_delta", "voice_transcript_delta",
        "voice_transcript_done"]
    assert all(e.get("mock") is True for e in transcript)
    assert transcript[0]["call_id"] == started["call_id"]
    assert transcript[0]["session_id"] == "sess-1"
    # Caller side is activity only (D2): voiced frames may say "speaking",
    # never words.
    activity = [e for e in events if e["kind"] == "voice_caller_activity"]
    assert activity and activity[0]["speaking"] is True
    assert all("text" not in e for e in activity)

    ended = await driver.end()

    assert ended["state"] == "ended"
    assert ended["reason"] == "local_stop"
    assert isinstance(ended["elapsed_ms"], int)
    assert driver.events[-1]["kind"] == "voice_state"


async def test_second_start_is_refused_naming_the_active_call():
    driver = mock_driver()
    started = await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "live")

    second = await driver.start("sess-2")

    assert second["ok"] is False
    assert second["call_id"] == started["call_id"]
    assert "already active" in second["sentence"]
    assert started["call_id"] in second["sentence"]
    assert driver.state()["call_id"] == started["call_id"]
    await driver.end()


async def test_user_mute_and_provider_hold_are_distinct_labels():
    driver = mock_driver()
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "live")

    muted = await driver.set_muted(True)
    assert muted["muted_user"] is True
    assert muted["provider_held"] is False
    assert muted["state"] == "muted"
    assert driver._source.muted is True

    live = await driver.set_muted(False)
    assert live["muted_user"] is False
    assert live["state"] == "live"

    driver.note_provider_held(True)
    held = driver.state()
    assert held["provider_held"] is True
    assert held["muted_user"] is False
    assert held["muted"] is True
    assert held["state"] == "muted"
    held_events = [e for e in driver.events
                   if e["kind"] == "voice_state"
                   and e.get("provider_held") is True]
    assert held_events

    driver.note_provider_held(False)
    assert driver.state()["state"] == "live"
    await driver.end()


async def test_remote_stop_mock_event_ends_the_call():
    driver = mock_driver(mock_events=[{"kind": "remote_stop"}])
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "ended")
    assert driver.state()["reason"] == "remote_stop"


async def test_exhausted_mock_source_ends_remote():
    driver = mock_driver(
        mock_source=MemoryAudio([b"\x00" * FRAME_BYTES],
                                end_when_exhausted=True),
        mock_events=[])
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "ended")
    assert driver.state()["reason"] == "remote_end"


async def test_readiness_gate_timeout_is_a_named_error():
    driver = mock_driver(ready_gate=asyncio.Event(), ready_timeout=0.05)
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "error")
    state = driver.state()
    assert "did not become ready" in state["sentence"]
    assert "voice_error" in kinds(driver.events)
    assert state["state"] != "live"


async def test_elapsed_comes_from_the_monotonic_counter():
    clock = [10.0]
    driver = mock_driver(monotonic=lambda: clock[0])
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "live")
    clock[0] = 12.25
    ended = await driver.end()
    assert ended["elapsed_ms"] == 2250


# -- audio wrappers --------------------------------------------------------------


async def test_muted_source_discards_capture_and_counts_honestly():
    loud = b"\x01\x00" * (FRAME_BYTES // 2)
    spoke: list = []
    wrapper = _MutedSource(MemoryAudio([loud, loud],
                                       end_when_exhausted=True))
    wrapper.on_speaking = spoke.append
    wrapper.muted = True

    heard = [frame async for frame in wrapper.frames()]

    assert heard == [b"\x00" * FRAME_BYTES] * 2
    assert wrapper.captured_frames == 2
    assert wrapper.voiced_frames == 0
    assert spoke == []

    wrapper = _MutedSource(MemoryAudio([loud], end_when_exhausted=True))
    wrapper.on_speaking = spoke.append
    heard = [frame async for frame in wrapper.frames()]
    assert heard == [loud]
    assert wrapper.voiced_frames == 1
    assert spoke == [True]


def test_counting_sink_counts_what_the_device_accepted():
    sink = MemoryAudio()
    counting = _CountingSink(sink)
    counting.write(b"abc")
    counting.write(b"de")
    assert counting.played_chunks == 2
    assert counting.played_bytes == 5
    assert sink.written == [b"abc", b"de"]


# -- service transport: the gap is a sentence -------------------------------------


async def test_service_driver_answers_the_call_gap():
    driver = VoiceCallDriver(transport_kind="service")

    started = await driver.start("sess-1")

    assert started["ok"] is False
    assert started["unsupported"] is True
    assert started["sentence"] == CALL_GAP
    assert started["state"] == "idle"
    assert driver.devices()["sentence"] == CALL_GAP
    ok, detail = driver.capability()
    assert ok is False and detail == CALL_GAP


def test_mock_capability_and_devices_are_labelled_mock():
    driver = VoiceCallDriver(transport_kind="mock")
    ok, detail = driver.capability()
    assert ok is True and "mock" in detail
    devices = driver.devices()
    assert devices["ok"] is True and devices["mock"] is True
    assert "OS defaults only" in devices["selection"]


# -- real path over fakes (never a gadget) -----------------------------------------


class TranscriptDelta:
    """Named exactly as the SDK event: the driver dispatches on type name."""

    def __init__(self, text, response_id="resp-1"):
        self.text = text
        self.response_id = response_id


class TranscriptDone:
    def __init__(self, text, response_id="resp-1"):
        self.text = text
        self.response_id = response_id


class AudioChunk:
    pass


class FakeSession:
    def __init__(self, transport_ready: bool = True):
        self.device_id = "fake-device"
        self._transport_ready = transport_ready
        self.ready_calls: list = []

    async def wait_transport_ready(self, timeout=None):
        self.ready_calls.append(timeout)
        if not self._transport_ready:
            await asyncio.sleep(30)


class FakeVoiceCall:
    """A VoiceCall-shaped fake: ready in run(), Muse words via on_event."""

    def __init__(self, session, device_id=None, thread_id="unset",
                 half_duplex=None, idle_timeout=None, overall_timeout=None,
                 ready_timeout=None, cleanup_timeout=None, on_event=None):
        self.session = session
        self.device_id = device_id
        self.thread_id = thread_id
        self.half_duplex = half_duplex
        self.idle_timeout = idle_timeout
        self.overall_timeout = overall_timeout
        self.ready_timeout = ready_timeout
        self.cleanup_timeout = cleanup_timeout
        self.on_event = on_event
        self.ready = asyncio.Event()
        self.held = False
        self.reason = ""
        self.cleanup_error = None
        self.never_ready = False
        self.run_realtime_input = None

    async def run(self, source, sink, realtime_input=False):
        self.run_realtime_input = realtime_input
        if self.never_ready:
            await asyncio.sleep(30)
            return "never"
        self.ready.set()
        async for _frame in source.frames():
            break
        if self.on_event is not None:
            self.on_event(TranscriptDelta("fake muse words"))
            self.on_event(AudioChunk())
            self.on_event(TranscriptDone("fake muse words"))
        sink.write(b"pcm-payload")
        return "remote_end"


def real_driver(monkeypatch, *, session=None, calls=None, audio=None,
                **overrides) -> VoiceCallDriver:
    """A real-kind driver over fakes; capability is patched, never live."""
    monkeypatch.setattr(voice, "_real_capability",
                        lambda: (True, "fake capability for tests"))
    session = session if session is not None else FakeSession()
    audio = audio if audio is not None else MemoryAudio(
        [b"\x01\x00" * (FRAME_BYTES // 2)], end_when_exhausted=False)
    calls = calls if calls is not None else []

    def factory(sess, **kwargs):
        call = FakeVoiceCall(sess, **kwargs)
        calls.append(call)
        return call

    async def opener(sdk):
        return session, asyncio.Event(), asyncio.create_task(
            asyncio.sleep(60)), None

    kwargs = {
        "transport_kind": "real",
        "sdk_names_factory": lambda: SimpleNamespace(),
        "link_opener": opener,
        "voice_call_factory": factory,
        "audio_factory": lambda: audio,
        "transport_ready_timeout": 1.0,
        "ready_timeout": 1.0,
        "cleanup_timeout": 1.0,
    }
    kwargs.update(overrides)
    return VoiceCallDriver(**kwargs)


async def test_real_fake_call_goes_live_and_ends_remote(monkeypatch):
    calls: list = []
    audio = MemoryAudio([b"\x01\x00" * (FRAME_BYTES // 2)],
                        end_when_exhausted=False)
    driver = real_driver(monkeypatch, calls=calls, audio=audio)

    started = await driver.start("sess-1")
    assert started["ok"] is True and started["state"] == "ringing"
    await wait_until(lambda: driver.state()["state"] == "ended")

    state = driver.state()
    assert state["reason"] == "remote_end"
    assert state["transport"] == "real"
    assert "mock" not in state
    transcript = [e for e in driver.events
                  if e["kind"].startswith("voice_transcript")]
    assert [e["text"] for e in transcript] == [
        "fake muse words", "fake muse words"]
    assert kinds(transcript) == [
        "voice_transcript_delta", "voice_transcript_done"]
    assert len(calls) == 1
    call = calls[0]
    # D4: the call leg resolves its own default VM; the chat session id is
    # never passed as the SDK thread, so nothing is pinned to a chat.
    assert call.thread_id is None
    assert call.half_duplex is True
    assert call.run_realtime_input is True
    assert audio.written == [b"pcm-payload"]


async def test_real_fake_call_reports_provider_hold(monkeypatch):
    calls: list = []

    def factory(sess, **kwargs):
        call = FakeVoiceCall(sess, **kwargs)
        call.held = True
        calls.append(call)
        return call

    driver = real_driver(monkeypatch, voice_call_factory=factory)
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "ended")

    state = driver.state()
    assert state["provider_held"] is True
    assert state["muted_user"] is False
    assert state["muted"] is True
    assert calls and calls[0].held is True


async def test_real_transport_ready_timeout_is_named(monkeypatch):
    driver = real_driver(
        monkeypatch, session=FakeSession(transport_ready=False),
        transport_ready_timeout=0.05)
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "error")
    assert "transport did not become ready" in driver.state()["sentence"]


async def test_real_ready_timeout_is_named(monkeypatch):
    calls: list = []

    def factory(sess, **kwargs):
        call = FakeVoiceCall(sess, **kwargs)
        call.never_ready = True
        calls.append(call)
        return call

    driver = real_driver(monkeypatch, voice_call_factory=factory,
                         ready_timeout=0.05)
    await driver.start("sess-1")
    await wait_until(lambda: driver.state()["state"] == "error")
    assert "did not become ready" in driver.state()["sentence"]
    assert driver.state()["state"] != "live"


def test_real_devices_via_query_seam_say_os_defaults_only(monkeypatch):
    devices = [
        {"name": "USB Mic", "max_input_channels": 2,
         "default_samplerate": 48000.0, "max_output_channels": 0},
        {"name": "Speakers", "max_input_channels": 0,
         "default_samplerate": 48000.0, "max_output_channels": 2},
    ]
    driver = VoiceCallDriver(
        transport_kind="real",
        devices_query=lambda: (devices, (0, 1)))
    payload = driver.devices()
    assert payload["ok"] is True
    assert payload["devices"]["input"][0]["name"] == "USB Mic"
    assert payload["devices"]["output"][0]["name"] == "Speakers"
    assert payload["default_input"] == 0
    assert payload["default_output"] == 1
    assert "OS defaults only in v1" in payload["selection"]


def test_real_devices_missing_sounddevice_is_the_capability_sentence():
    def missing():
        raise ModuleNotFoundError("No module named 'sounddevice'")

    driver = VoiceCallDriver(transport_kind="real",
                             devices_query=missing)
    payload = driver.devices()
    assert payload["ok"] is False
    assert payload["sentence"] == LIVE_AUDIO_MISSING


def test_real_capability_matches_what_this_interpreter_can_import():
    try:
        importlib.import_module("sounddevice")
    except Exception:
        try:
            voice._default_sdk_names()
        except Exception as exc:
            ok, detail = voice.capability()
            assert ok is False
            assert "voice stack cannot import" in detail
        else:
            ok, detail = voice.capability()
            assert ok is False
            assert detail == LIVE_AUDIO_MISSING
    else:
        ok, detail = voice.capability()
        assert ok is True
        assert "sounddevice is installed" in detail


async def test_real_start_without_sounddevice_never_claims_live():
    try:
        importlib.import_module("sounddevice")
    except Exception:
        pass
    else:
        pytest.skip("sounddevice is installed in this interpreter")
    driver = VoiceCallDriver(transport_kind="real")
    started = await driver.start("sess-1")
    assert started["ok"] is False
    assert started["state"] == "error"
    assert started["sentence"] == LIVE_AUDIO_MISSING
    await wait_until(lambda: driver.state()["state"] == "error")


# -- agent routing and ACP forwarding ----------------------------------------------


class FakeConn:
    def __init__(self):
        self.updates: list = []

    async def session_update(self, session_id=None, update=None, **kwargs):
        self.updates.append((session_id, update))


def agent_with_mock_driver(agent: MuseAgent) -> VoiceCallDriver:
    driver = VoiceCallDriver(
        transport_kind="mock",
        on_event=agent._on_voice_event,
        mock_source=MemoryAudio(end_when_exhausted=False),
        mock_events=[
            {"kind": "delta", "text": "hi there"},
            {"kind": "done", "text": "hi there"},
        ],
    )
    agent._voice_driver = driver
    return driver


async def test_agent_voice_call_extensions_and_forwarding():
    agent = MuseAgent(link=MockLinkTransport())
    driver = agent_with_mock_driver(agent)
    conn = FakeConn()
    agent.on_connect(conn)

    started = await agent.ext_method(
        VOICE_CALL + "start", {"session_id": "sess-9"})
    assert started["ok"] is True and started["state"] == "ringing"
    await wait_until(lambda: driver.state()["state"] == "live")

    metas = [getattr(update, "field_meta", None)
             for _sid, update in conn.updates]
    forwarded = [m["voice"]["kind"] for m in metas if m and "voice" in m]
    assert "voice_transcript_delta" in forwarded
    assert "voice_transcript_done" in forwarded

    devices = await agent.ext_method(VOICE_CALL + "devices", {})
    assert devices["ok"] is True and devices["mock"] is True

    muted = await agent.ext_method(VOICE_CALL + "mute", {})
    assert muted["muted_user"] is True
    unmuted = await agent.ext_method(VOICE_CALL + "unmute", {})
    assert unmuted["muted_user"] is False

    state = await agent.ext_method(VOICE_CALL + "state", {})
    assert state["state"] == "live"
    ended = await agent.ext_method(VOICE_CALL + "end", {})
    assert ended["state"] == "ended"
    assert ended["reason"] == "local_stop"


async def test_new_session_ends_the_active_call(tmp_path):
    agent = MuseAgent(link=MockLinkTransport())
    driver = agent_with_mock_driver(agent)
    await driver.start("old-sess")
    await wait_until(lambda: driver.state()["state"] == "live")

    response = await agent.new_session(str(tmp_path))

    assert response.session_id != "old-sess"
    state = driver.state()
    assert state["state"] == "ended"
    assert state["reason"] == "new_session"


def test_every_voice_call_method_is_registered():
    for suffix in ("start", "end", "mute", "unmute", "devices", "state"):
        method = VOICE_CALL + suffix
        assert method in EXTENSIONS, method
        assert EXTENSIONS[method]["params"] == []
