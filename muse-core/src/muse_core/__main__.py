"""Entry point: ``python3 -m muse_core`` runs the ACP agent over stdio.

Configuration is the command line, not the environment: the app passes
``--transport``, ``--state-dir``, ``--sdk-src`` and ``--endpoint`` explicitly
(see :mod:`muse_core.config`). ``--version`` prints the wire contract and exits.
"""

from __future__ import annotations

import asyncio
from typing import Sequence

from acp import run_agent

from . import config, sdk
from .agent import MuseAgent
from .device import DeviceCommands
from .link import make_transport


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
    asyncio.run(run_agent(build_agent(config.from_argv(argv))))


if __name__ == "__main__":
    main()