"""Entry point: ``python3 -m muse_core`` runs the ACP agent over stdio.

Configuration is the command line, not the environment: the app passes
``--transport``, ``--state-dir``, ``--sdk-src`` and ``--endpoint`` explicitly
(see :mod:`muse_core.config`). ``--version`` prints the wire contract and exits;
``--history-check`` reports whether this build can read chat history and exits
(the release gate runs it under the runtime interpreter).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Sequence

from acp import run_agent
from acp.exceptions import RequestError

from . import config, sdk
from .agent import MuseAgent
from .device import DeviceCommands
from .link import make_transport


class _ExpectedRequestAnswers(logging.Filter):
    """Keep a typed RequestError out of this core's log.

    A RequestError is an ANSWER, not a fault: acp's connection sends it to the
    client as the JSON-RPC error before re-raising, and the task supervisor then
    logs every escaping exception as "Background task failed" with a traceback.
    For a request that was answered correctly - "no Muse side chat with id ..."
    is the ordinary answer to resuming a chat Muse no longer has - that turns a
    normal outcome into what reads like a crash in the log a person attaches to
    a bug report (swarm-c8b4). Everything else still logs with its traceback.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        return not isinstance(exc, RequestError)


def build_agent(cfg: config.Config) -> MuseAgent:
    """Build the agent exactly as the flags ask, with nothing left implicit."""
    if cfg.sdk_src is not None:
        # The seam resolves at import, before a command line exists, so
        # --sdk-src is honoured by re-resolving it here - before the device
        # surface is constructed from it.
        sdk.reload(cfg.sdk_src)
    link = make_transport(cfg.transport, state_dir=cfg.state_dir,
                          endpoint=cfg.endpoint)
    return MuseAgent(link=link, device=DeviceCommands())


def main(argv: Sequence[str] | None = None) -> None:
    cfg = config.from_argv(argv)
    if cfg.history_check:
        # The release gate's question, answered by the shipped entry point, so
        # a tree proves the capability it will actually run with (swarm-q9vd).
        from .history import capability
        ok, detail = capability()
        print(f"history: {'readable' if ok else 'unavailable'} {detail}",
              flush=True)
        raise SystemExit(0 if ok else 1)
    if cfg.voice_check:
        # Same gate shape as --history-check: answered by the shipped entry
        # point, under the interpreter this build runs with (swarm-rcmc.1).
        # No pairing file is read and no device is opened.
        if cfg.sdk_src is not None:
            sdk.reload(cfg.sdk_src)
        from .voice import capability
        ok, detail = capability()
        print(f"voice: {'available' if ok else 'unavailable'} {detail}",
              flush=True)
        raise SystemExit(0 if ok else 1)
    if cfg.dropin_status:
        # The drift question, answered by the shipped entry point and under the
        # interpreter this build actually runs with (swarm-e4cl). It writes
        # nothing, so a drift check cannot repair what it is measuring.
        from .dropins.install import status
        print(json.dumps(status(), indent=2), flush=True)
        raise SystemExit(0)
    if cfg.install_dropins:
        from .dropins.install import install
        report = install()
        print(json.dumps(report, indent=2), flush=True)
        raise SystemExit(0 if report["ownership"]["root_ok"] is not False else 1)
    # Installed before the connection exists, so the first request is covered.
    logging.getLogger().addFilter(_ExpectedRequestAnswers())
    asyncio.run(run_agent(build_agent(cfg)))


if __name__ == "__main__":
    main()