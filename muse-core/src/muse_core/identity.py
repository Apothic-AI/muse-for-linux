"""Who muse-core is when it registers with Muse.

``link.register`` carries device identity — ``device_family``, ``model_id``,
``metadata.model_name`` — and an optional ``device.guide`` command, per
``muse-gadget-sdk/protocols/DEVICE.md`` ("Identity in `link.register`" and
"`device.guide`"). A stock ``DeviceDescription`` describes a generic Linux
gadget; muse-core is an ACP agent host, so it registers its own identity and
serves its own guide.

The SDK's ``DeviceDescription`` is used when ``musegadget.link_client``
imports (it validates the fields and builds ``register_params``). Under
``~/.venvs/muse-core`` it does not — ``link_client`` needs ``cryptography`` —
so :class:`MuseDeviceDescription` mirrors the same fields and the same
``link.register`` payload, exactly as ``device.DeviceCommands`` falls back
locally. Both classes expose ``register_params()``, so callers do not branch.

Honesty rule: a field this host cannot know is left empty rather than
invented. In mock mode there is no pairing identity, so ``node_id`` and
``display_name`` are empty strings; ``device_family``, ``model_id``,
``model_name`` and the guide describe this software and are always set.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass

DEVICE_FAMILY = "gadget"          # every device built with this SDK (DEVICE.md)
MODEL_ID = "apothic-muse-core"    # our own prefix: muse-* and esp-link are Muse's
MODEL_NAME = "Apothic Muse Core"
MAX_MODEL_NAME_BYTES = 128
MAX_GUIDE_BYTES = 4096

GUIDE_COMMAND = "device.guide"
GUIDE_SPEC = {
    "description": "This device's usage guide (Markdown): what it is, "
                   "its controls and limits.",
    "required": {},
    "optional": {},
}

# Same rules as musegadget.link_client.check_model / device_guide.check.
_MODEL_ID_RE = re.compile(r"[a-z0-9-]{1,64}")
_MODEL_NAME_RE = re.compile(r"[ !#-\[\]-~]{1,%d}" % MAX_MODEL_NAME_BYTES)

GUIDE = """# Apothic Muse Core

Apothic Muse Core is an ACP agent host on a Linux machine. It reaches Muse
over the gadget SDK Link channel and serves one ACP session per Muse side
chat, so this device is a chat endpoint rather than a board with a screen.

## What it can do

- Chat: send a message to Muse and stream the reply back to the ACP client.
- Commands: system.run runs a shell command; file.read and file.write move a
  file in 64 KiB chunks; device.health reports uptime, load, memory, disk and
  temperature.
- Voice: post a WAV note of at most 2 MiB to the chat.
- Guide: this document, served as the device.guide command.

## Limits

- At most four commands run at once.
- file.read and file.write move at most 65536 bytes per call; a write
  publishes only when its final chunk arrives and its SHA-256 matches.
- system.run defaults to a 30 second timeout and never exceeds 600 seconds.
- Replies are not named, so one ask per side chat at a time.
- History is the newest 50 events; there is no older backlog.

## Controls

None. Muse Core has no buttons, screen or speaker; it is driven entirely
through its ACP session and the Link channel.

## Recovery

Restart the ACP server to open a fresh Link session. If Muse reports the
device as unpaired, pair it again from the Muse app (Developer mode on,
Settings > Devices) with the official musegadget CLI; Muse Core itself never
asks for, stores or prints an SDK token.
"""


def _sdk_description_class():
    """The SDK's ``DeviceDescription``, or None when it cannot be imported."""
    src = os.environ.get(
        "MUSE_GADGET_SDK_SRC",
        os.path.expanduser("~/Code/muse-gadget-sdk/linux/src"))
    if src not in sys.path and os.path.isdir(os.path.join(src, "musegadget")):
        sys.path.insert(0, src)
    try:
        from musegadget.link_client import DeviceDescription
        return DeviceDescription
    except Exception:  # ImportError, or a missing dependency inside it
        return None


def check_identity(model_id: str, model_name: str, guide: str | None) -> None:
    """Raise ValueError outside DEVICE.md's identity and guide rules."""
    if not isinstance(model_id, str) or not _MODEL_ID_RE.fullmatch(model_id):
        raise ValueError(
            "model_id must be 1 to 64 lowercase letters, digits and hyphens")
    if not isinstance(model_name, str) or not _MODEL_NAME_RE.fullmatch(model_name):
        raise ValueError(
            f"model_name must be 1 to {MAX_MODEL_NAME_BYTES} printable ASCII "
            'characters, without " or \\')
    if guide is not None:
        size = len(guide.encode("utf-8")) if isinstance(guide, str) else 0
        if not 0 < size <= MAX_GUIDE_BYTES:
            raise ValueError(
                f"device guide is {size} bytes; it must be 1 to {MAX_GUIDE_BYTES}")


@dataclass
class MuseDeviceDescription:
    """The SDK ``DeviceDescription`` fields, for hosts where it cannot import.

    ``register_params()`` builds the same ``link.register`` payload as
    ``musegadget.link_client.DeviceDescription`` (protocols/DEVICE.md,
    "Identity in `link.register`").
    """

    node_id: str
    display_name: str
    version: str
    commands: dict
    device_family: str = DEVICE_FAMILY
    model_id: str = MODEL_ID
    model_name: str = MODEL_NAME
    guide: str | None = None

    def __post_init__(self) -> None:
        check_identity(self.model_id, self.model_name, self.guide)

    def register_params(self) -> dict:
        commands = dict(self.commands)
        if self.guide is not None:
            commands[GUIDE_COMMAND] = GUIDE_SPEC
        return {
            "node_id": self.node_id,
            "display_name": self.display_name,
            "platform": "linux",
            "version": self.version,
            "device_family": self.device_family,
            "model_id": self.model_id,
            "metadata": {"model_name": self.model_name},
            "is_wakeup_supported": False,
            "commands_v2": commands,
        }


def describe(*, node_id: str = "", display_name: str = "",
             version: str | None = None, commands: dict | None = None,
             guide: str | None = GUIDE):
    """The description this host registers: its own identity and its guide."""
    if version is None:
        from . import __version__

        version = __version__
    factory = _sdk_description_class() or MuseDeviceDescription
    return factory(node_id=node_id,
                   display_name=display_name,
                   version=version,
                   commands=dict(commands or {}),
                   model_id=MODEL_ID,
                   model_name=MODEL_NAME,
                   guide=guide)
