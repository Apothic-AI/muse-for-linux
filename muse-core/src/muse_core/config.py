"""Core configuration: flags first, deprecated environment variables second.

The app (the TUI) passes everything explicitly, so the user sets nothing:

    --transport mock|service|real   which Link backend talks to Muse
                                    (default service: the musegadget socket)
    --state-dir PATH         where the mock transport keeps chats
    --sdk-src PATH           where the musegadget source tree is
    --endpoint PATH          the musegadget service socket
    --version                name, semver and protocol on one line, exit 0
    --history-check          can this build read chat history? exit 0/1
    --dropin-status          what the drop-in agent tools need here? exit 0
    --install-dropins        place the drop-in agent tools, then report

Absence of ``--transport`` means **real**, never mock: a user must never be
quietly handed a mock conversation because a flag was forgotten. Mock is
selected explicitly, by ``--transport mock`` (the TUI's ``--mock``).

The old environment variables still work for local development, but only as a
deprecation path: :func:`deprecated` is the single place anything reads them,
it warns once per variable, and the warning goes to **stderr** because stdout
is the ACP channel.

Nothing here imports anything from the package that could touch the Link, the
SDK or the disk, so it is safe to import from ``link``, ``sdk`` and
``mockstore`` without a cycle.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .version import CORE_PROTOCOL, __version__

#: The deprecated variable for each flag. This is the only place they are named.
TRANSPORT_ENV = "MUSE_LINK_TRANSPORT"
STATE_DIR_ENV = "MUSE_MOCK_STATE_DIR"
SDK_SRC_ENV = "MUSE_GADGET_SDK_SRC"
ENDPOINT_ENV = "MUSEGADGET_SOCKET"

#: Variable -> the flag that replaces it, used in the deprecation warning.
ENV_FLAGS = {
    TRANSPORT_ENV: "--transport",
    STATE_DIR_ENV: "--state-dir",
    SDK_SRC_ENV: "--sdk-src",
    ENDPOINT_ENV: "--endpoint",
}

#: The ordinary live path is the musegadget **service** socket
#: (provisioning.md §3). "real" is the direct-Link fallback: kept selectable
#: and tested, not the default; "mock" is explicit only.
DEFAULT_TRANSPORT = "service"
TRANSPORTS = ("mock", "service", "real")

#: The musegadget service socket. Upstream's default, so the flag only matters
#: when it is overridden.
DEFAULT_ENDPOINT = Path("/run/musegadget/musegadget.sock")

_warned: set[str] = set()


def deprecated(name: str) -> str | None:
    """The value of a deprecated variable, warning once on stderr.

    This is the *only* function in the package that reads a ``MUSE_*`` or
    ``MUSEGADGET_*`` variable, which is what lets a test enforce the rule
    rather than trusting it. Returns ``None`` when the variable is unset or
    empty, so callers can use ``or``.
    """
    value = os.environ.get(name)
    if not value:
        return None
    if name not in _warned:
        _warned.add(name)
        flag = ENV_FLAGS.get(name, "an explicit flag")
        print(
            f"muse-core: {name} is deprecated; pass {flag} instead "
            f"(the variable is ignored in a later release)",
            file=sys.stderr,
            flush=True,
        )
    return value


def _path(value: str | None) -> Path | None:
    return Path(value).expanduser() if value else None


@dataclass(frozen=True)
class Config:
    """Everything the process needs to know before it starts."""

    #: One of TRANSPORTS. Default service: no flag must never mean mock, and
    #: the service socket is the ordinary live path.
    transport: str = DEFAULT_TRANSPORT
    #: Mock chat state. ``None`` lets the transport apply its own default.
    state_dir: Path | None = None
    #: musegadget source tree. ``None`` lets the SDK seam apply its default.
    sdk_src: Path | None = None
    #: The musegadget service socket.
    endpoint: Path = DEFAULT_ENDPOINT
    #: ``--history-check``: report whether the deterministic chat-history read
    #: can run here and exit, instead of starting the server. The release gate
    #: runs this under the runtime interpreter (swarm-q9vd).
    history_check: bool = False
    #: ``--voice-check``: report whether this build can run a live voice
    #: call over the direct Link and exit, instead of starting the server.
    #: Mirrors ``--history-check`` (swarm-rcmc.1).
    voice_check: bool = False
    #: "--dropin-status": report what the installed drop-in agent tools need,
    #: without writing (swarm-e4cl). A drift check must not repair anything, so
    #: it is its own question rather than an install with a flag.
    dropin_status: bool = False
    #: "--install-dropins": place the drop-in definitions and executables into
    #: the SDK's commands directory and report (swarm-e4cl).
    install_dropins: bool = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="muse-core",
        description="ACP server for Muse, speaking JSON-RPC over stdio.",
    )
    parser.add_argument(
        "--transport", choices=TRANSPORTS, default=None,
        help="Link backend: service (default, the musegadget socket), mock, "
             "or real (the direct-Link fallback)")
    parser.add_argument(
        "--state-dir", type=Path, default=None, metavar="PATH",
        help="where the mock transport keeps chats "
             "(default: $XDG_STATE_HOME/muse-core/mock)")
    parser.add_argument(
        "--sdk-src", type=Path, default=None, metavar="PATH",
        help="directory containing the musegadget package "
             "(default: the bundled copy, else a developer checkout)")
    parser.add_argument(
        "--endpoint", type=Path, default=None, metavar="PATH",
        help=f"musegadget service socket (default: {DEFAULT_ENDPOINT})")
    parser.add_argument(
        "--history-check", action="store_true",
        help="report whether the deterministic chat-history read can run here, "
             "then exit 0 (readable) or 1 (not)")
    parser.add_argument(
        "--voice-check", action="store_true",
        help="report whether a live voice call can run here, "
             "then exit 0 (available) or 1 (not)")
    parser.add_argument(
        "--dropin-status", action="store_true",
        help="report what the installed drop-in agent tools need here, "
             "then exit 0")
    parser.add_argument(
        "--install-dropins", action="store_true",
        help="place the drop-in agent tools in the commands directory, "
             "then print their report")
    parser.add_argument(
        "--version", action="version",
        version=f"muse-core {__version__} protocol {CORE_PROTOCOL}",
        help="print name, version and protocol, then exit")
    return parser


def from_argv(argv: Sequence[str] | None = None) -> Config:
    """Parse the command line, falling back to the deprecated variables.

    A flag always wins over its variable; the variable is consulted only when
    the flag is absent, and using it prints one warning line on stderr.
    """
    args = build_parser().parse_args(argv)

    transport = (args.transport or deprecated(TRANSPORT_ENV)
                 or DEFAULT_TRANSPORT)
    transport = transport.lower()
    if transport not in TRANSPORTS:
        # The flag is already constrained by argparse; this is the env path.
        raise SystemExit(
            f"muse-core: unknown transport {transport!r} "
            f"(want {'|'.join(TRANSPORTS)})")

    return Config(
        transport=transport,
        state_dir=args.state_dir or _path(deprecated(STATE_DIR_ENV)),
        sdk_src=args.sdk_src or _path(deprecated(SDK_SRC_ENV)),
        endpoint=(args.endpoint or _path(deprecated(ENDPOINT_ENV))
                  or DEFAULT_ENDPOINT),
        history_check=bool(args.history_check),
        voice_check=bool(args.voice_check),
        dropin_status=bool(args.dropin_status),
        install_dropins=bool(args.install_dropins),
    )