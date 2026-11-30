"""Entry point: ``python3 -m muse_core`` runs the ACP agent over stdio."""

import asyncio

from .agent import MuseAgent, main as _main  # noqa: F401
from acp import run_agent


def main() -> None:
    asyncio.run(run_agent(MuseAgent()))


if __name__ == "__main__":
    main()
