"""Which Muse-app surfaces the Link can actually supply — and which it cannot.

Discovery, read from the SDK on 2026-12-01 rather than assumed:

* the Linux SDK's Link client knows these HTTP paths only —
  ``/v1/noise``, ``/api/gadget/control``, ``/chat/stream``,
  ``/chat/subscribe``, ``/api/gadget/me``, ``/voice/tts-stream`` (with the
  legacy ``/api/voice/tts-stream`` alias), ``/voice/calls/media-endpoint``,
  ``/voice/calls/join``, ``/voice/realtime``, ``/voice/end-call``
  (``link_client.py``, ``voice_call.py``, ``video_call.py``);
* its chat events are ``agent.status``, ``task.status`` and
  ``delta.message_start`` / ``delta.text_append`` / ``delta.message_done``
  (``muse_turn.py``);
* the service socket's operations are the message op, ``subscribe_chat`` and
  ``muse_name`` (``service.py``).

**None of those names a feed, an idea, a goal, the library or a space.** So the
five panels the replica draws cannot be filled from the Link today: no method is
missing from muse-core — the *sender* has nothing to read. ``LinkSession.request``
would carry a path if Muse had one; inventing a path would be exactly the
fabrication this repo refuses.

This module is the one place that answers the client's question, so the five
gap sentences do not have to be re-guessed per panel: a capability map with a
boolean, the reason, the evidence that was checked, and what would close it.
It carries **no content** for an unsupported surface — no empty list dressed as
an answer — which ``tests/test_surfaces.py`` enforces.
"""

from __future__ import annotations

#: When this map was last checked against the SDK.
CHECKED = "musegadget Linux SDK Link paths/events, service socket ops and voice-call capability, checked 2026-12-12"

#: The Link paths the SDK uses. Kept here as evidence a reader can re-check.
LINK_PATHS = (
    "/v1/noise",
    "/api/gadget/control",
    "/chat/stream",
    "/chat/subscribe",
    "/api/gadget/me",
    "/voice/tts-stream",
    "/api/voice/tts-stream",
    "/voice/calls/media-endpoint",
    "/voice/calls/join",
    "/voice/realtime",
    "/voice/end-call",
)

#: The socket operations the musegadget service exposes (no other op exists).
SOCKET_OPS = ("message", "subscribe_chat", "muse_name")

#: The chat event kinds Muse sends (no surface events among them).
EVENT_KINDS = ("agent.status", "task.status", "delta.message_start",
               "delta.text_append", "delta.message_done")

_SURFACE_EVIDENCE = (
    "checked the SDK's Link paths (" + ", ".join(LINK_PATHS) + "), its chat "
    "events (" + ", ".join(EVENT_KINDS) + ") and the service socket's ops ("
    + ", ".join(SOCKET_OPS) + "): none names this surface"
)

_WOULD_CLOSE = (
    "Muse would have to expose the surface over the gadget Link (an upstream "
    "ask on the SDK's protocol), or the app would need a sanctioned app-side "
    "source; a plausible-looking empty list is not a substitute"
)


def _unsupported(why: str) -> dict:
    return {
        "supported": False,
        "reason": why,
        "evidence": _SURFACE_EVIDENCE,
        "would_close_it": _WOULD_CLOSE,
    }


#: The replica's rail, answered as far as the channel can answer it. Supported
#: entries name the extension methods that really supply them (full method
#: names, as they appear at initialize); unsupported entries carry no content.
SURFACES: dict[str, dict] = {
    "chats": {
        "supported": True,
        "via": ["ai.apothic/muse/link/send", "ai.apothic/muse/link/ask",
                "ai.apothic/muse/link/exists", "ai.apothic/muse/link/history",
                "ai.apothic/muse/link/events"],
    },
    "devices": {
        "supported": True,
        "via": ["ai.apothic/muse/link/status",
                "ai.apothic/muse/device/health",
                "ai.apothic/muse/device/info",
                "ai.apothic/muse/device/doctor",
                "ai.apothic/muse/device/pair",
                "ai.apothic/muse/device/unpair",
                "ai.apothic/muse/device/run",
                "ai.apothic/muse/device/system_run",
                "ai.apothic/muse/device/file_read",
                "ai.apothic/muse/device/file_write",
                "ai.apothic/muse/device/guide"],
    },
    "settings": {
        "supported": True,
        "via": ["ai.apothic/muse/link/status", "ai.apothic/muse/core/ping",
                "ai.apothic/muse/core/surfaces"],
    },
    "feed": _unsupported(
        "the Link has no feed read: the daily briefing is a Muse-app surface, "
        "not a chat the gadget can subscribe to or a path the Link client calls"),
    "ideas": _unsupported(
        "the Link has no ideas read: nothing in the chat event stream carries "
        "a captured idea, and no Link path lists them"),
    "goals": _unsupported(
        "the Link has no goals read: goal state and progress are not in the "
        "chat events and not on a path the Link client knows"),
    "library": _unsupported(
        "the Link has no library read: files and artifacts Muse keeps are not "
        "exposed by any path the Link client uses"),
    "spaces": _unsupported(
        "the Link has no spaces read and no pinned-space state: a chat is "
        "addressed by session id, and nothing lists a space or its pinning"),
}

#: The live voice-call extension methods, answered when the direct-Link
#: voice capability imports in this build (swarm-rcmc.1). Mock always
#: answers them over scripted fake audio; the service socket never can
#: (no voice op, facebookincubator/muse-gadget-sdk#673).
VOICE_METHODS = (
    "ai.apothic/muse/link/voice-call/start",
    "ai.apothic/muse/link/voice-call/end",
    "ai.apothic/muse/link/voice-call/mute",
    "ai.apothic/muse/link/voice-call/unmute",
    "ai.apothic/muse/link/voice-call/devices",
    "ai.apothic/muse/link/voice-call/state",
)


def _voice_entry(transport: str | None) -> dict:
    if transport == "mock":
        return {"supported": True, "via": list(VOICE_METHODS),
                "transport": "mock",
                "note": "mock voice driver over scripted fake audio; "
                        "no device and no gadget"}
    if transport == "service":
        from .service_link import CALL_GAP
        entry = _unsupported(CALL_GAP)
        entry["transport"] = "service"
        return entry
    from .voice import capability
    ok, detail = capability()
    if ok:
        return {"supported": True, "via": list(VOICE_METHODS),
                "note": detail}
    return _unsupported(detail)


def capability_map(transport: str | None = None) -> dict:
    """The answer to "can this channel read that panel?" — never content.

    Voice is the one dynamic entry: it is supported only when this build
    can really run a call on the named transport (the mock driver always
    can; the service socket never can; real needs the SDK voice stack and
    sounddevice). transport=None prices the real direct-Link leg.
    """
    mapped = {name: dict(entry) for name, entry in SURFACES.items()}
    mapped["voice"] = _voice_entry(transport)
    return {"checked": CHECKED, "surfaces": mapped}
