"""Best-effort herdr self-reporting (the bridge technique).

When muse-core runs inside a herdr pane, the pane process inherits
``HERDR_PANE_ID`` and ``HERDR_BIN_PATH``. The agent reports state with
``herdr pane report-agent`` — working on ask, done on reply, blocked on
error — which is the self-report escape hatch from the harness research
report (``muse-lanes-in-herdr.md`` §1.2). This gets the lane a name/state
in the sidebar, waits, notifications and session restore with no herdr
change.

Reporting is best-effort and never fatal: outside herdr, or if the binary
is missing, it silently does nothing.
"""

from __future__ import annotations

import asyncio
import os

_STATE = {"idle", "working", "blocked", "unknown", "done"}


def in_herdr_pane() -> bool:
    return bool(os.environ.get("HERDR_PANE_ID"))


def herdr_bin() -> str:
    return os.environ.get("HERDR_BIN_PATH", "herdr")


async def report(state: str, session_id: str | None = None,
                 message: str | None = None) -> bool:
    """Report agent state to herdr. Returns True if herdr accepted it."""
    if not in_herdr_pane() or state not in _STATE:
        return False
    # herdr's report-agent states are idle|working|blocked|unknown; "done"
    # in the bridge doc means "a reply arrived", i.e. back to idle.
    reported = "idle" if state == "done" else state
    argv = [herdr_bin(), "pane", "report-agent", "--state", reported,
            "--agent", "muse"]
    if session_id:
        argv += ["--agent-session-id", session_id]
    if message:
        argv += ["--message", message[:500]]
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(proc.wait(), timeout=5)
        return proc.returncode == 0
    except Exception:
        return False
