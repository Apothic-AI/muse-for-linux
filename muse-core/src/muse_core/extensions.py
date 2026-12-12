"""The Muse ACP extensions: names, shapes, and capability advertisement.

Per the official ACP extensibility spec
(``agentclientprotocol.com/protocol/extensibility``):

* custom methods start with ``_`` and use a reverse-DNS prefix the
  implementer controls — here ``ai.apothic/muse``;
* extensions are advertised in ``capabilities._meta`` at ``initialize``;
* unknown custom requests get ``-32601 Method not found`` (the ACP Python
  SDK's router does this), unknown notifications are ignored;
* no custom fields are added at the root of any spec type.

The ACP Python SDK's router strips the leading ``_`` before calling
``Agent.ext_method`` (``router.py``: ``method[1:]``), so the dispatch table
below is keyed WITHOUT the leading underscore.
"""

from __future__ import annotations

from .version import CORE_PROTOCOL, __version__

EXTENSION_PREFIX = "ai.apothic/muse"

# method (without leading "_") -> (group, description, required params)
EXTENSIONS: dict[str, dict] = {
    # Lifecycle. Answers from this process alone: no Link, no SDK, no disk.
    "ai.apothic/muse/core/ping": {
        "group": "core",
        "description": "Liveness: pid, uptime, transport, protocol and version. "
                       "Reads nothing outside this process, so it answers "
                       "while the gadget is unpaired or the SDK is absent.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/core/surfaces": {
        "group": "core",
        "description": "Which Muse-app surfaces this channel can read: a "
                       "capability map with the reason and evidence for each, "
                       "never invented content. Feed, Ideas, Goals, Library "
                       "and Spaces are unsupported: the Link has no read for "
                       "them (swarm-72k).",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/core/forget_state_copy": {
        "group": "core",
        "description": "Remove the retired ~/.musegadget-state pairing copy. "
                       "Requires the exact path from link/status and "
                       "confirm: true; nothing deletes it without that.",
        "params": ["path"],
        "optional": ["confirm"],
    },
    # Link chat primitives (device -> Muse)
    "ai.apothic/muse/link/send": {
        "group": "link",
        "description": "Send a user message to Muse (LinkSession.send_chat). "
                       "session_id targets a side chat; a new id starts one.",
        "params": ["message"],
        "optional": ["session_id"],
    },
    "ai.apothic/muse/link/ask": {
        "group": "link",
        "description": "Send a message and wait for Muse's reply, correlated "
                       "over the chat's live event stream.",
        "params": ["message", "session_id"],
        "optional": ["wait_s"],
    },
    "ai.apothic/muse/link/exists": {
        "group": "link",
        "description": "True if Muse has seen this side chat "
                       "(LinkSession.open_side_chat).",
        "params": ["session_id"],
        "optional": [],
    },
    "ai.apothic/muse/link/history": {
        "group": "link",
        "description": "The chat's history, read deterministically over a "
                       "private unregistered direct Link (paged, capped at 200) "
                       "when that capability is available; otherwise the live "
                       "buffer WITH the reason it fell back. Includes source, "
                       "note, pages and message count.",
        "params": ["session_id"],
        "optional": [],
    },
    "ai.apothic/muse/link/history_state": {
        "group": "link",
        "description": "Provenance of the history session/load replayed: "
                       "source, note, pages, message count and truncation, "
                       "WITHOUT reading again. known:false when no load has "
                       "happened in this process.",
        "params": ["session_id"],
        "optional": [],
    },
    "ai.apothic/muse/link/events": {
        "group": "link",
        "description": "Live-subscription events buffered for the chat.",
        "params": ["session_id"],
        "optional": [],
    },
    "ai.apothic/muse/link/voice": {
        "group": "link",
        "description": "Post a WAV voice note (<= 2 MiB, base64) to Muse.",
        "params": [],
        "optional": ["wav_b64", "session_id", "message"],
    },
    "ai.apothic/muse/link/voice-call/start": {
        "group": "link",
        "description": "Start a live voice call (ringing only once the "
                       "driver accepts it; live only on SDK readiness). "
                       "One active call at a time.",
        "params": [],
        "optional": ["session_id"],
    },
    "ai.apothic/muse/link/voice-call/end": {
        "group": "link",
        "description": "End the active voice call; answers the final "
                       "state with the measured reason and duration.",
        "params": [],
        "optional": ["reason"],
    },
    "ai.apothic/muse/link/voice-call/mute": {
        "group": "link",
        "description": "Mute the microphone for the active call; "
                       "playback continues. Distinct from provider hold.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/link/voice-call/unmute": {
        "group": "link",
        "description": "Unmute the microphone for the active call.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/link/voice-call/devices": {
        "group": "link",
        "description": "Enumerated audio devices and OS defaults. "
                       "Selection is OS defaults only in v1.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/link/voice-call/state": {
        "group": "link",
        "description": "Current voice-call state and counters; idle "
                       "when no call exists, never an invented live.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/link/status": {
        "group": "link",
        "description": "Link transport, pairing and registration state.",
        "params": [],
        "optional": [],
    },
    # Muse -> machine device commands (what a paired gadget serves)
    "ai.apothic/muse/device/health": {
        "group": "device",
        "description": "device.health: uptime, load, memory, disk, temperature.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/device/guide": {
        "group": "device",
        "description": "device.guide: this host's usage guide (Markdown).",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/device/system_run": {
        "group": "device",
        "description": "system.run: run a shell command (/bin/bash -c).",
        "params": ["command"],
        "optional": ["cwd", "timeout_ms"],
    },
    "ai.apothic/muse/device/file_read": {
        "group": "device",
        "description": "file.read: read a file in 64 KiB chunks (data_b64).",
        "params": ["path"],
        "optional": ["offset", "limit"],
    },
    "ai.apothic/muse/device/file_write": {
        "group": "device",
        "description": "file.write: write a 64 KiB chunk (data_b64); a chunk "
                       "with final=true publishes the file (sha256 checked).",
        "params": ["path"],
        "optional": ["offset", "data_b64", "final", "sha256",
                     "create_parents", "overwrite"],
    },
    # musegadget CLI surface
    "ai.apothic/muse/device/info": {
        "group": "device",
        "description": "musegadget info: device identity and pairing state.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/device/doctor": {
        "group": "device",
        "description": "musegadget doctor: setup checks and troubleshooting.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/device/pair": {
        "group": "device",
        "description": "musegadget pair: open the Bluetooth setup window so "
                       "the Muse app can pair (10-minute window). Interactive "
                       "and long-running; use from a terminal, not a prompt.",
        "params": [],
        "optional": ["force"],
    },
    "ai.apothic/muse/device/unpair": {
        "group": "device",
        "description": "musegadget unpair: forget the saved pairing.",
        "params": [],
        "optional": [],
    },
    "ai.apothic/muse/device/run": {
        "group": "device",
        "description": "musegadget run: stay connected and serve Muse's "
                       "commands. This is a daemon, not a request/response "
                       "call — returns how to start it instead of blocking.",
        "params": [],
        "optional": [],
    },
}


def method_names() -> list[str]:
    """Full wire names, WITH the leading underscore."""
    return ["_" + name for name in EXTENSIONS]


def capability_meta(transport: str) -> dict:
    """The ``_meta`` payload advertised in AgentCapabilities at initialize.

    ``protocol`` is the only compatibility gate: an integer that changes only
    when the extension surface changes incompatibly. ``core_version`` is
    diagnostic - a client may show it, and must not refuse to talk over a
    difference in it. See :mod:`muse_core.version`.
    """
    return {
        "ai.apothic/muse": {
            "transport": transport,
            "protocol": CORE_PROTOCOL,
            "core_version": __version__,
            "extensions": method_names(),
            "core": sorted(m for m, v in EXTENSIONS.items()
                           if v["group"] == "core"),
            "link": sorted(m for m, v in EXTENSIONS.items()
                           if v["group"] == "link"),
            "device": sorted(m for m, v in EXTENSIONS.items()
                            if v["group"] == "device"),
        }
    }
