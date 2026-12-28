"""The retired pairing copy, the state-redirection gate, and ``--endpoint``.

Swarm-erj.45: the Dec 1 probe copied root-only pairing state to
``~/.musegadget-state`` and pointed the SDK at it with an environment variable.
That copy dies at the first token rotation, so it stops being load-bearing:
muse-core reads no pairing state, the service socket is the credential, and no
variable can move Link state.

What is left is the leftover on disk. These tests hold three lines:

* nothing shipped names the retired variable (a gate, not a promise);
* an existing copy is reported with its exact path and is never deleted
  silently — removal needs the exact path and ``confirm: true``;
* removing it changes nothing about a working connection, and ``--endpoint``
  really does reach the socket the flag names.
"""

from __future__ import annotations

import pathlib

import pytest

import muse_core
import test_acp_stdio
from muse_core import config, legacy
from muse_core.__main__ import build_agent
from muse_core.link import LinkStatus, MockLinkTransport
from muse_core.service_link import MAX_WAIT_S

from test_service_link import FakeService, answering

PACKAGE = pathlib.Path(muse_core.__file__).resolve().parent
REPO = PACKAGE.parent.parent.parent  # the muse-for-linux worktree

STATUS = "ai.apothic/muse/link/status"
ASK = "ai.apothic/muse/link/ask"
FORGET = legacy.FORGET_EXTENSION


# -- the gate: no variable moves Link state ---------------------------------

def test_no_shipped_module_names_the_retired_state_variable():
    """The workaround is retired in code, not just in the README."""
    # ``_vendor`` is upstream's code, carried with its provenance; it is not
    # muse-core naming a variable. This gate is about the modules we write.
    offenders = [path.name for path in PACKAGE.rglob("*.py")
                 if "_vendor" not in path.relative_to(PACKAGE).parts
                 and "MUSEGADGET_STATE_DIR" in path.read_text(encoding="utf-8")]
    assert offenders == [], (
        "MUSEGADGET_STATE_DIR is retired: muse-core reads no pairing state "
        f"(the service socket is the credential), but {offenders} mention it")


def test_the_retired_variable_is_not_a_configuration_knob():
    assert "MUSEGADGET_STATE_DIR" not in config.ENV_FLAGS
    assert config.ENV_FLAGS[config.ENDPOINT_ENV] == "--endpoint"


# -- detection and the offer ------------------------------------------------

def test_a_retired_copy_is_detected_at_its_exact_path(monkeypatch, tmp_path):
    copy = tmp_path / legacy.STATE_COPY_NAME
    copy.mkdir()
    (copy / "pairing.json").write_text("{}")
    monkeypatch.setenv("HOME", str(tmp_path))

    offer = legacy.offer()

    assert offer is not None
    assert offer["path"] == str(copy)
    assert offer["delete_with"] == FORGET
    assert copy.is_dir()          # detection never deletes


async def test_status_offers_the_copy_without_deleting_it(monkeypatch, tmp_path):
    copy = tmp_path / legacy.STATE_COPY_NAME
    copy.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    agent = build_agent(config.Config(transport="mock"))

    status = await agent.ext_method(STATUS, {})

    assert status["stale_state_copy"]["path"] == str(copy)
    assert status["stale_state_copy"]["sentence"] == legacy.SENTENCE
    assert copy.is_dir(), "status must never delete a user's file"


async def test_no_copy_means_no_offer(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    agent = build_agent(config.Config(transport="mock"))

    assert (await agent.ext_method(STATUS, {}))["stale_state_copy"] is None


# -- removal needs the exact path and consent -------------------------------

@pytest.fixture
def copy(monkeypatch, tmp_path):
    path = tmp_path / legacy.STATE_COPY_NAME
    path.mkdir()
    (path / "pairing.json").write_text("{}")
    monkeypatch.setenv("HOME", str(tmp_path))
    return path


async def test_forgetting_needs_confirmation(copy):
    agent = build_agent(config.Config(transport="mock"))

    result = await agent.ext_method(FORGET, {"path": str(copy)})

    assert result["ok"] is False
    assert "confirm" in result["error"]
    assert copy.is_dir()


async def test_forgetting_refuses_a_path_it_did_not_offer(copy, tmp_path):
    agent = build_agent(config.Config(transport="mock"))
    elsewhere = tmp_path / "somebody-elses-state"
    elsewhere.mkdir()

    result = await agent.ext_method(
        FORGET, {"path": str(elsewhere), "confirm": True})

    assert result["ok"] is False
    assert result["path"] == str(copy)      # it names the real one
    assert elsewhere.is_dir() and copy.is_dir()


async def test_forgetting_refuses_a_symlink(monkeypatch, tmp_path):
    target = tmp_path / "real-state"
    target.mkdir()
    link = tmp_path / legacy.STATE_COPY_NAME
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    agent = build_agent(config.Config(transport="mock"))

    result = await agent.ext_method(FORGET, {"path": str(link), "confirm": True})

    assert result["ok"] is False
    assert "symlink" in result["error"]
    assert target.is_dir()


async def test_forgetting_removes_the_exact_copy_when_asked(copy):
    agent = build_agent(config.Config(transport="mock"))

    result = await agent.ext_method(FORGET, {"path": str(copy), "confirm": True})

    assert result == {"ok": True, "removed": str(copy)}
    assert not copy.exists()


async def test_forgetting_a_copy_that_is_gone_is_an_answer_not_a_crash(copy):
    agent = build_agent(config.Config(transport="mock"))
    assert (await agent.ext_method(FORGET, {"path": str(copy), "confirm": True}))["ok"]

    again = await agent.ext_method(FORGET, {"path": str(copy), "confirm": True})

    assert again["ok"] is False
    assert "no retired pairing copy" in again["error"]


# -- --endpoint is the socket, and no variable moves it ---------------------

@pytest.fixture
async def socket_service(tmp_path):
    fake = FakeService(tmp_path / "musegadget.sock")
    await fake.start()
    fake.handler = answering({"ok": True, "reply": "over the socket"})
    try:
        yield fake
    finally:
        await fake.stop()


async def test_the_endpoint_flag_reaches_the_socket_and_answers(
        monkeypatch, socket_service):
    """No environment at all: the flag is the only selector (swarm-erj.45)."""
    monkeypatch.delenv(config.ENDPOINT_ENV, raising=False)
    monkeypatch.delenv(config.TRANSPORT_ENV, raising=False)
    cfg = config.from_argv(["--transport", "service",
                            "--endpoint", str(socket_service.path)])

    agent = build_agent(cfg)
    assert agent._link.socket_path == socket_service.path
    assert (await agent._link.status()).endpoint == str(socket_service.path)

    reply = await agent.ext_method(ASK, {"message": "hi", "session_id": "chat-1"})

    assert reply["reply"] == "over the socket"
    # No 120 s default: the socket request asks for the service's own wait cap
    # (swarm-olwfp).
    assert {"message": "hi", "wait": MAX_WAIT_S, "session_id": "chat-1"} \
        in socket_service.requests
    await agent._link.close()


async def test_the_retired_state_variable_cannot_redirect_the_link(
        monkeypatch, socket_service, tmp_path):
    """Setting it changes neither the endpoint nor the answer."""
    monkeypatch.setenv("MUSEGADGET_STATE_DIR", str(tmp_path / "nowhere"))
    cfg = config.from_argv(["--transport", "service",
                            "--endpoint", str(socket_service.path)])

    agent = build_agent(cfg)

    assert cfg.endpoint == socket_service.path
    assert agent._link.socket_path == socket_service.path
    reply = await agent.ext_method(ASK, {"message": "hi", "session_id": "chat-2"})
    assert reply["reply"] == "over the socket"
    await agent._link.close()


# -- a working mock conversation needs no copy at all ----------------------

@pytest.mark.slow
def test_a_mock_conversation_works_with_no_pairing_copy(tmp_path):
    """Acceptance 4: removing the copy changes nothing about a connection.

    The stdio end-to-end run with HOME on an empty directory: no
    ~/.musegadget-state, no state override, and the whole mock handshake,
    session/prompt and extension call still pass.
    """
    assert not (tmp_path / legacy.STATE_COPY_NAME).exists()

    assert test_acp_stdio.main(home=tmp_path) == 0

def test_the_readmes_no_longer_teach_the_retired_workaround():
    """Acceptance 3: no instruction to set the retired variable survives."""
    docs = [REPO / "README.md", PACKAGE.parent.parent / "README.md"]
    offenders = [str(path) for path in docs
                 if path.exists() and "MUSEGADGET_STATE_DIR" in path.read_text()]
    assert offenders == [], (
        "the retired state-dir override is not an instruction any more: "
        + ", ".join(offenders))


@pytest.mark.slow
def test_a_copy_on_disk_changes_nothing_about_the_conversation(tmp_path):
    """The other half of acceptance 4: with the copy present, the run is the
    same - and the copy survives it, because nothing deletes it silently."""
    copy = tmp_path / legacy.STATE_COPY_NAME
    copy.mkdir()
    (copy / "pairing.json").write_text("{}")

    assert test_acp_stdio.main(home=tmp_path) == 0
    assert copy.is_dir()