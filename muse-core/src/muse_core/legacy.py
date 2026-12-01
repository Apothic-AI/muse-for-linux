"""The retired pairing copy: detect it, offer it, never delete it silently.

The Dec 1 probe copied root-only pairing state to ``~/.musegadget-state`` and
pointed the SDK at it with an environment variable. ``provisioning.md`` §3.2:
that copy dies at the first token rotation, because rotation spends **both**
tokens, so it can never heal itself — it is a file holding credentials that
does nothing. muse-core no longer reads it, and no variable in muse-core can
point Link state at it: the service socket is the credential now.

What is left is the leftover on the user's disk. This module detects it, says
so with the **exact path**, and removes it only when the app asks explicitly
for that exact path. Nothing here runs at startup, and nothing here deletes
anything on its own.
"""

from __future__ import annotations

import os
import pathlib
import shutil

#: What the retired workaround created, under the user's home.
STATE_COPY_NAME = ".musegadget-state"

#: The extension an app calls to remove it, once the user has agreed.
#: The extension an app calls to remove it, once the user has agreed.
#: The last segment is the handler suffix (see MuseAgent.ext_method), so it
#: is snake_case like the rest of the surface.
FORGET_EXTENSION = "ai.apothic/muse/core/forget_state_copy"

SENTENCE = ("An old copy of pairing data is on this machine and is no longer "
            "used.")


def state_copy_path(home: str | os.PathLike | None = None) -> pathlib.Path:
    """Where the retired copy would be, whether or not it exists."""
    base = pathlib.Path(home) if home is not None else pathlib.Path.home()
    return base / STATE_COPY_NAME


def stale_state_copy(home: str | os.PathLike | None = None) -> pathlib.Path | None:
    """The retired copy, if this machine still has one.

    A symlink counts as present — it is still a leftover — but :func:`forget`
    refuses to follow it: deleting through a link is somebody else's file.
    """
    path = state_copy_path(home)
    if path.is_symlink():
        return path
    return path if path.is_dir() else None


def offer(home: str | os.PathLike | None = None) -> dict | None:
    """What an app needs to show the offer, with the exact path — or None."""
    path = stale_state_copy(home)
    if path is None:
        return None
    return {
        "path": str(path),
        "sentence": SENTENCE,
        "delete_with": FORGET_EXTENSION,
        "confirm": True,
        "why": ("muse-core reads no pairing state: the musegadget service owns "
                "the token, and a copy is spent at the first rotation."),
    }


def forget(path: pathlib.Path, *, confirmed: bool) -> dict:
    """Remove exactly this copy. The caller has already checked the path."""
    if not confirmed:
        return {"ok": False, "path": str(path),
                "error": "not deleted: pass confirm: true to remove it"}
    if path.is_symlink():
        return {"ok": False, "path": str(path),
                "error": "refusing to delete a symlink; remove it yourself"}
    if not path.is_dir():
        return {"ok": False, "path": str(path),
                "error": "there is no such directory any more"}
    shutil.rmtree(path)
    return {"ok": True, "removed": str(path)}
