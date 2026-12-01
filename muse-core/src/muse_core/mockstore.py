"""Durable chat identity and history for the mock Link transport.

Why this exists: the project contract is one ACP session = one Muse side chat —
``session/new`` mints the UUID, ``session/load`` resumes that same chat. In
mock mode that could not be tested at all, because :class:`MockLinkTransport`
kept chats in a dict: a freshly minted id failed ``exists()`` the moment the
process restarted, and there was no history to replay. This module is that
missing durability, and it is **mock only**. The real transport is untouched —
Link has no backlog, and server-side history over a live VM is a separate
surface that needs a paired gadget, which no lane can provide.

Layout under the state dir — one JSON file per chat::

    <state dir>/chats/<session id>.json

Every append rewrites that one file atomically (write a sibling temp file,
``fsync``, then ``os.replace``), so a reader never sees half a chat and a
killed process cannot leave a truncated one behind. Files are named by chat
id, so a lookup is a stat rather than a scan, and two processes that touch the
same dir cannot see each other's partial writes. Concurrent *writers* in two
processes are not serialised — that is beyond what a mock needs.

The state dir is ``MUSE_MOCK_STATE_DIR`` when set, else
``$XDG_STATE_HOME/muse-core/mock`` — by default
``~/.local/state/muse-core/mock``. A user state directory is the sane default
for a mock that is supposed to survive a restart: its owner can write it, it is
outside the repo (no stray, committable files), and outside ``/var/lib``
(nothing to own, back up or package).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .config import STATE_DIR_ENV, deprecated

# Kept as a name for callers and the test fixture; the variable itself is named
# once, in config.py.
ENV_STATE_DIR = STATE_DIR_ENV
RECORD_VERSION = 1

# A chat id is a UUID in practice, but a transport may be driven directly with
# a short label (tests do). Only these are used verbatim as a file name; every
# other id is hashed, so a hostile id can never escape ``chats/``.
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def default_state_dir() -> Path:
    """The state dir to use when none is passed in.

    ``--state-dir`` wins. When it is absent, the deprecated
    ``MUSE_MOCK_STATE_DIR`` still works (with one stderr warning), then
    ``$XDG_STATE_HOME/muse-core/mock``, then ``~/.local/state/muse-core/mock``.
    """
    override = deprecated(ENV_STATE_DIR)
    if override:
        return Path(override).expanduser()
    root = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(root).expanduser() / "muse-core" / "mock"


class MockStateError(Exception):
    """A chat file exists but cannot be read as a chat record."""


class MockChatStore:
    """Chat identity and event history on disk. Mock transport only."""

    def __init__(self, state_dir: str | os.PathLike | None = None) -> None:
        self.root = (Path(state_dir).expanduser() if state_dir is not None
                     else default_state_dir())
        self.chats_dir = self.root / "chats"

    # -- paths -----------------------------------------------------------
    def filename(self, session_id: str) -> str:
        if _SAFE_ID.match(session_id):
            return session_id + ".json"
        return hashlib.sha256(session_id.encode("utf-8")).hexdigest() + ".json"

    def path_for(self, session_id: str) -> Path:
        return self.chats_dir / self.filename(session_id)

    # -- read ------------------------------------------------------------
    def load(self, session_id: str) -> dict | None:
        """The stored record for one chat, or ``None`` if it was never written."""
        path = self.path_for(session_id)
        try:
            raw = path.read_text(encoding="utf-8")
        except (FileNotFoundError, NotADirectoryError):
            return None
        try:
            record = json.loads(raw)
        except ValueError as exc:
            raise MockStateError(f"{path}: not a chat record ({exc})") from exc
        if not isinstance(record, dict) or record.get("session_id") != session_id:
            # A hashed name collided with a different chat: the file is not
            # this chat, so this chat is not stored.
            return None
        return record

    def exists(self, session_id: str) -> bool:
        return self.path_for(session_id).is_file()

    def records(self) -> list[dict]:
        """Every stored chat, newest activity first. Unreadable files are skipped."""
        try:
            paths = sorted(self.chats_dir.glob("*.json"))
        except OSError:
            return []
        out = []
        for path in paths:
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and record.get("session_id"):
                out.append(record)
        out.sort(key=lambda r: r.get("updated_at") or 0, reverse=True)
        return out

    # -- write -----------------------------------------------------------
    def save(self, record: dict) -> None:
        """Atomically replace one chat's file with ``record``."""
        self.chats_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.path_for(record["session_id"])
        payload = json.dumps(record, ensure_ascii=False, indent=2,
                             sort_keys=True) + "\n"
        fd, tmp = tempfile.mkstemp(dir=self.chats_dir, prefix=".tmp-",
                                   suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def delete(self, session_id: str) -> bool:
        try:
            self.path_for(session_id).unlink()
            return True
        except FileNotFoundError:
            return False
