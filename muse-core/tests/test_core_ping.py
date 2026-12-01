"""core/ping and the protocol/version contract (mock only - no pairing, no token).

The point of ``core/ping`` is liveness: it must answer while the gadget is
unpaired, the SDK is absent, or the transport is broken - exactly when a
supervisor needs it. So the transport in these tests is hostile: every method
records the call and raises. A ping that touches the Link fails here instead of
failing on a user's machine.

The version tests hold the other half of the contract: ``protocol`` is the only
gate, ``core_version`` is diagnostic, and the version string is written in one
place (``muse_core/version.py``) that packaging also reads.
"""

from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

import muse_core
from muse_core import sdk as sdk_seam
from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.extensions import EXTENSIONS, capability_meta, method_names
from muse_core.legacy import FORGET_EXTENSION
from muse_core.link import LinkNotPaired
from muse_core.version import CORE_PROTOCOL, __version__

PACKAGE = Path(muse_core.__file__).resolve().parent
PROJECT = PACKAGE.parent.parent  # muse-core/

#: The vendored SDK subset (swarm-erj.43) is upstream's code, not muse-core's:
#: ``musegadget/__init__.py`` carries the SDK's own ``__version__``, recorded in
#: ``_vendor/PROVENANCE.json``. Counting it as one of our modules would read
#: upstream's version literal as a second copy of ours - the one-literal rule
#: broken by a file we are not allowed to edit.
VENDORED = PACKAGE / "_vendor"


def own_modules() -> list[Path]:
    """Every module muse-core itself ships: the vendored SDK subset excluded."""
    return [path for path in sorted(PACKAGE.rglob("*.py"))
            if VENDORED not in path.parents]

PING = "ai.apothic/muse/core/ping"
#: The other core-group extension: the retired pairing copy (swarm-erj.45).
FORGET = FORGET_EXTENSION
#: The surface capability map (swarm-72k).
SURFACES = "ai.apothic/muse/core/surfaces"

#: The exact answer shape. Pinned so a field cannot disappear silently.
PING_KEYS = {
    "ok", "name", "version", "pid", "uptime_s", "started_at",
    "transport", "protocol", "started",
}


class ExplodingTransport:
    """A transport that fails the test if anything calls it."""

    kind = "exploding"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def _record(self, name: str, *args, **kwargs):
        self.calls.append(name)
        raise AssertionError(f"core/ping touched the transport: {name}")

    async def start(self):
        self._record("start")

    async def close(self):
        self._record("close")

    async def send(self, *args, **kwargs):
        self._record("send")

    async def ask(self, *args, **kwargs):
        self._record("ask")

    async def ensure(self, *args, **kwargs):
        self._record("ensure")

    async def exists(self, *args, **kwargs):
        self._record("exists")

    async def history(self, *args, **kwargs):
        self._record("history")

    async def events(self, *args, **kwargs):
        self._record("events")

    async def voice(self, *args, **kwargs):
        self._record("voice")

    async def status(self):
        self._record("status")


class UnpairedTransport(ExplodingTransport):
    """A transport that would fail to start, as an unpaired gadget does."""

    async def start(self):
        self.calls.append("start")
        raise LinkNotPaired("not paired; run `musegadget pair` first")


def make_agent(transport=None) -> MuseAgent:
    # The device surface is irrelevant to ping; a bare object keeps the test
    # from resolving the SDK seam at all.
    return MuseAgent(link=transport or ExplodingTransport(), device=object())


@pytest.mark.asyncio
async def test_ping_answers_without_touching_the_transport():
    transport = ExplodingTransport()
    agent = make_agent(transport)

    ping = await agent.ext_method(PING, {})

    assert transport.calls == []
    assert set(ping) == PING_KEYS
    assert ping["ok"] is True
    assert ping["name"] == "muse-core"
    assert ping["version"] == __version__
    assert ping["pid"] == os.getpid()
    assert ping["transport"] == "exploding"
    assert ping["protocol"] == CORE_PROTOCOL
    assert ping["started"] is False


@pytest.mark.asyncio
async def test_ping_answers_while_unpaired_and_never_starts_the_link():
    """The bead's requirement: liveness must not need pairing or the SDK.

    The transport here raises ``LinkNotPaired`` from ``start()``. A prompt would
    surface that; a ping must not even try.
    """
    transport = UnpairedTransport()
    agent = make_agent(transport)

    ping = await agent.ext_method(PING, {})

    assert ping["ok"] is True
    assert ping["started"] is False
    assert transport.calls == []


@pytest.mark.asyncio
async def test_ping_answers_with_the_sdk_absent(seam):
    """No musegadget import: every seam part is a labelled stand-in.

    The device surface resolves at construction, so this is the real
    "SDK not installed" shape rather than a bypass of it.
    """
    seam()
    agent = MuseAgent(link=ExplodingTransport(), device=DeviceCommands())

    ping = await agent.ext_method(PING, {})
    init = await agent.initialize(protocol_version=1)

    meta = init.agent_capabilities.field_meta["ai.apothic/muse"]
    assert ping["ok"] is True
    assert ping["transport"] == "exploding"
    assert ping["protocol"] == meta["protocol"] == CORE_PROTOCOL


@pytest.mark.asyncio
async def test_ping_reports_uptime_that_moves_and_a_start_time_in_the_past():
    agent = make_agent()

    first = await agent.ext_method(PING, {})
    await asyncio.sleep(0.02)
    second = await agent.ext_method(PING, {})

    assert first["uptime_s"] >= 0
    assert second["uptime_s"] > first["uptime_s"]
    started = datetime.fromisoformat(first["started_at"])
    assert started.tzinfo is not None
    assert started <= datetime.now(timezone.utc)
    # Same process start across calls, to the microsecond.
    assert second["started_at"] == first["started_at"]


@pytest.mark.asyncio
async def test_ping_reports_started_once_the_link_has_actually_started():
    class Starts(ExplodingTransport):
        async def start(self):
            self.calls.append("start")

    transport = Starts()
    agent = make_agent(transport)
    await agent._ensure_link()  # what a prompt does before asking

    ping = await agent.ext_method(PING, {})
    assert ping["started"] is True
    assert transport.calls == ["start"]


def test_capability_meta_carries_protocol_and_version():
    meta = capability_meta("mock")["ai.apothic/muse"]

    assert meta["protocol"] == CORE_PROTOCOL
    assert isinstance(meta["protocol"], int)
    assert meta["core_version"] == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", meta["core_version"])
    assert meta["transport"] == "mock"
    # The core group is exactly these three; order is not part of the contract.
    assert set(meta["core"]) == {PING, FORGET, SURFACES}
    assert f"_{PING}" in meta["extensions"]
    assert f"_{FORGET}" in meta["extensions"]


def test_ping_is_registered_in_the_extension_table():
    assert PING in EXTENSIONS
    entry = EXTENSIONS[PING]
    assert entry["group"] == "core"
    assert entry["params"] == []
    assert f"_{PING}" in method_names()


@pytest.mark.asyncio
async def test_initialize_and_ping_report_the_same_contract():
    agent = make_agent()

    init = await agent.initialize(protocol_version=1)
    meta = init.agent_capabilities.field_meta["ai.apothic/muse"]
    ping = await agent.ext_method(PING, {})

    assert init.agent_info.name == "muse-core"
    assert init.agent_info.version == __version__
    assert meta["protocol"] == ping["protocol"] == CORE_PROTOCOL
    assert meta["core_version"] == ping["version"] == __version__
    assert meta["transport"] == ping["transport"] == "exploding"


def test_the_version_literal_is_written_in_one_place():
    """``core_version`` comes from one literal that packaging also reads."""
    literals: list[str] = []
    for path in own_modules():
        for line in path.read_text(encoding="utf-8").splitlines():
            if re.search(r"^__version__\s*=", line):
                literals.append(str(path.relative_to(PACKAGE)))
    assert literals == ["version.py"], literals

    pyproject = (PROJECT / "pyproject.toml").read_text(encoding="utf-8")
    project_table = pyproject.split("[project]", 1)[1].split("\n[", 1)[0]
    assert 'dynamic = ["version"]' in project_table
    assert not re.search(r'^version\s*=\s*"', project_table, re.M)
    dynamic_table = pyproject.split("[tool.setuptools.dynamic]", 1)[1]
    assert 'version = {attr = "muse_core.version.__version__"}' in dynamic_table


def test_no_module_restates_the_current_version():
    """A second copy of the string is how a client gets told the wrong version."""
    restated = [
        str(path.relative_to(PACKAGE))
        for path in own_modules()
        if path.name != "version.py" and __version__ in path.read_text(encoding="utf-8")
    ]
    assert restated == []


def test_the_excluded_tree_is_upstreams_and_provably_unmodified():
    """The one-literal rule skips exactly one tree, and only because it is not ours.

    A blanket exclusion would be a hole: any future module could restate the
    version by living under ``_vendor``. So the exclusion has to be true of the
    tree it names - upstream's own version literal, and provably unmodified
    against the commit ``PROVENANCE.json`` records.
    """
    vendored = VENDORED / "musegadget" / "__init__.py"
    assert vendored.is_file(), "the excluded tree is not the vendored SDK"
    assert "__version__" in vendored.read_text(encoding="utf-8")

    assert sdk_seam.bundle_problems() == [], sdk_seam.bundle_problems()
    commit = sdk_seam.provenance()["commit"]
    assert re.fullmatch(r"[0-9a-f]{40}", commit), commit
