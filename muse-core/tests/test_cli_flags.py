"""The core's configuration is the command line (swarm-erj.34).

Three rules, each enforced here rather than assumed:

* every flag beats the environment variable it replaces, and the variable is
  not even read when the flag is present (no warning, no fallback);
* with no flags and no variables the transport is **service** (the
  musegadget socket, swarm-erj.45) - a missing flag must never hand a user a
  mock conversation - and mock is explicit;
* exactly one module reads a ``MUSE_*``/``MUSEGADGET_*`` variable, so the
  deprecation path cannot quietly spread.

Mock only: nothing here pairs, sends, or opens a live transport.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import muse_core
from muse_core import config, sdk
from muse_core.__main__ import build_agent
from muse_core.config import Config
from muse_core.link import (LinkStatus, MockLinkTransport, RealLinkTransport,
                            make_transport)
from muse_core.version import CORE_PROTOCOL, __version__

PACKAGE = Path(muse_core.__file__).resolve().parent

ALL_VARIABLES = (config.TRANSPORT_ENV, config.STATE_DIR_ENV,
                 config.SDK_SRC_ENV, config.ENDPOINT_ENV)


@pytest.fixture(autouse=True)
def no_deprecated_variables(monkeypatch):
    """Every test starts with the variables unset and the warning log empty."""
    for name in ALL_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "_warned", set())


# -- defaults ---------------------------------------------------------------

def test_no_flags_and_no_variables_default_to_service():
    """Default is the service socket (swarm-erj.45), never mock."""
    cfg = config.from_argv([])

    assert cfg.transport == "service"
    assert cfg.state_dir is None
    assert cfg.sdk_src is None
    assert cfg.endpoint == config.DEFAULT_ENDPOINT


def test_make_transport_defaults_to_service_and_mock_is_explicit():
    assert make_transport().kind == "service"
    assert make_transport("mock").kind == "mock"
    # The direct Link stays an explicit, working fallback.
    assert make_transport("real").kind == "real"


# -- each flag beats its variable -------------------------------------------

def test_transport_flag_beats_the_variable(monkeypatch):
    monkeypatch.setenv(config.TRANSPORT_ENV, "mock")
    assert config.from_argv(["--transport", "real"]).transport == "real"
    # ...and the other way round, so the assertion is about precedence and not
    # about which value happens to be the default.
    monkeypatch.setenv(config.TRANSPORT_ENV, "real")
    assert config.from_argv(["--transport", "mock"]).transport == "mock"


def test_state_dir_flag_beats_the_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(config.STATE_DIR_ENV, "/tmp/from-the-environment")
    cfg = config.from_argv(["--state-dir", str(tmp_path / "chats")])

    assert cfg.state_dir == tmp_path / "chats"


def test_sdk_src_flag_beats_the_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(config.SDK_SRC_ENV, "/tmp/from-the-environment")
    cfg = config.from_argv(["--sdk-src", str(tmp_path / "sdk-src")])

    assert cfg.sdk_src == tmp_path / "sdk-src"


def test_endpoint_flag_beats_the_variable(monkeypatch, tmp_path):
    monkeypatch.setenv(config.ENDPOINT_ENV, "/tmp/from-the-environment.sock")
    cfg = config.from_argv(["--endpoint", str(tmp_path / "muse.sock")])

    assert cfg.endpoint == tmp_path / "muse.sock"


def test_a_given_flag_does_not_even_read_its_variable(monkeypatch, capsys):
    """Precedence by short-circuit: no read, so no deprecation warning."""
    monkeypatch.setenv(config.TRANSPORT_ENV, "mock")
    config.from_argv(["--transport", "real"])

    assert config.TRANSPORT_ENV not in capsys.readouterr().err


# -- the deprecated path ----------------------------------------------------

@pytest.mark.parametrize("variable, flag, expected", [
    (config.TRANSPORT_ENV, "--transport", "mock"),
    (config.STATE_DIR_ENV, "--state-dir", "/tmp/env-state"),
    (config.SDK_SRC_ENV, "--sdk-src", "/tmp/env-sdk"),
    (config.ENDPOINT_ENV, "--endpoint", "/tmp/env.sock"),
])
def test_a_variable_still_works_and_warns_once_on_stderr(
        monkeypatch, capsys, variable, flag, expected):
    monkeypatch.setenv(variable, expected)

    first = config.from_argv([])
    config.from_argv([])  # a second read must not warn again

    captured = capsys.readouterr()
    assert captured.out == ""                      # stdout is the ACP channel
    assert captured.err.count(variable) == 1
    assert flag in captured.err
    value = {"--transport": first.transport,
             "--state-dir": str(first.state_dir),
             "--sdk-src": str(first.sdk_src),
             "--endpoint": str(first.endpoint)}[flag]
    assert value == expected


def test_an_unknown_transport_in_the_variable_is_refused(monkeypatch):
    monkeypatch.setenv(config.TRANSPORT_ENV, "carrier-pigeon")

    with pytest.raises(SystemExit):
        config.from_argv([])


# -- --version --------------------------------------------------------------

def test_version_prints_name_semver_and_protocol_and_exits_zero(capsys):
    with pytest.raises(SystemExit) as exit_info:
        config.from_argv(["--version"])

    assert exit_info.value.code == 0
    printed = capsys.readouterr().out.split()
    assert printed == ["muse-core", __version__, "protocol", str(CORE_PROTOCOL)]
    assert re.fullmatch(r"\d+\.\d+\.\d+", printed[1])


# -- flags reach the things that use them -----------------------------------

def test_state_dir_flag_reaches_the_mock_transport(tmp_path):
    transport = make_transport("mock", state_dir=tmp_path / "chats")

    assert isinstance(transport, MockLinkTransport)
    assert transport.state_dir == tmp_path / "chats"


def test_endpoint_flag_reaches_the_real_transport(tmp_path):
    transport = make_transport("real", endpoint=tmp_path / "muse.sock")

    assert isinstance(transport, RealLinkTransport)
    assert transport.endpoint == str(tmp_path / "muse.sock")


def test_build_agent_wires_the_flags_into_the_agent(tmp_path):
    cfg = Config(transport="mock", state_dir=tmp_path / "chats")
    agent = build_agent(cfg)

    assert isinstance(agent._link, MockLinkTransport)
    assert agent._link.state_dir == tmp_path / "chats"


def test_sdk_src_flag_is_honoured_by_reloading_the_seam(tmp_path):
    """A tree with no musegadget: the seam says stand-in, and says from where."""
    try:
        resolved = build_agent(Config(transport="mock", sdk_src=tmp_path))._link
        assert isinstance(resolved, MockLinkTransport)  # the flag did not break wiring
        assert sdk.ACTIVE.source == str(tmp_path)
        assert all(part.branch == sdk.STAND_IN for part in sdk.ACTIVE.parts())
        assert all(part.detail for part in sdk.ACTIVE.parts())
    finally:
        sdk.reload()  # put the default resolution back for the rest of the suite


@pytest.mark.asyncio
async def test_status_reports_the_endpoint():
    """`--endpoint` is observable, not a flag that vanishes into a constructor."""

    class FakeLink:
        kind = "fake"

        async def status(self):
            return LinkStatus(transport="fake", paired=False,
                              endpoint="/run/musegadget/musegadget.sock")

    agent = build_agent(Config(transport="mock"))
    agent._link = FakeLink()

    status = await agent.ext_method("ai.apothic/muse/link/status", {})
    assert status["endpoint"] == "/run/musegadget/musegadget.sock"


# -- the environment gate ---------------------------------------------------

#: A read of one of *our* variables, however it is spelled in code.
OURS = re.compile(
    r"os\.(?:environ\.get|getenv)\(\s*[\"']((?:MUSE_|MUSEGADGET_)[A-Z0-9_]*)")


def test_only_config_reads_our_environment_variables():
    """The gate: one module may read them, and it warns when it does."""
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.name == "config.py":
            continue
        for match in OURS.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.name}: {match.group(1)}")

    assert offenders == [], (
        "read these through muse_core.config.deprecated() instead: "
        + ", ".join(offenders))


def test_every_variable_config_knows_maps_to_a_flag():
    assert set(config.ENV_FLAGS) == set(ALL_VARIABLES)
    assert all(name.startswith(("MUSE_", "MUSEGADGET_")) for name in config.ENV_FLAGS)
    assert all(flag.startswith("--") for flag in config.ENV_FLAGS.values())
# --- integration with swarm-erj.44 -------------------------------------------
# The flag vocabulary and the transport factory are two places that must agree:
# .34 shipped ("mock", "real") while .44 added the service-socket transport, so
# config rejected --transport service before make_transport ever saw it (found
# live, not by a test - which is why this is a test now). Asserted from both
# sides so the next transport cannot be half-added.


def test_every_transport_name_config_accepts_is_one_that_make_transport_builds():
    from muse_core.config import TRANSPORTS
    from muse_core.link import make_transport

    for name in TRANSPORTS:
        assert make_transport(name, state_dir="/tmp/muse-test-state") is not None


def test_the_service_transport_is_selectable_by_flag_and_by_deprecated_variable(
        monkeypatch):
    from muse_core.config import from_argv

    assert from_argv(["--transport", "service"]).transport == "service"
    monkeypatch.setenv("MUSE_LINK_TRANSPORT", "service")
    assert from_argv([]).transport == "service"
