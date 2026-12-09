"""Mock chat identity and history must survive a process restart.

The contract (AGENTS.md): one ACP session is one Muse side chat — `session/new`
mints the UUID, `session/load` resumes that same chat. Before this, the mock
transport kept chats in a dict, so a freshly minted id failed `exists()` the
moment the process went away and there was no history to replay.

Every test below that is about durability tears one agent/transport down and
builds another over the same state dir, on purpose: a same-process assertion
would prove nothing about a restart — it would only prove the dict still had
the chat in it. Mock transport only: no pairing, no token, no live Link.
"""

import uuid
from pathlib import Path

import pytest
from acp.exceptions import RequestError

from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.link import LinkTransport, MockLinkTransport, RealLinkTransport
from muse_core.mockstore import ENV_STATE_DIR, MockChatStore, default_state_dir


class FakeConn:
    """An ACP client connection that records what the agent streams."""

    def __init__(self) -> None:
        self.updates: list[tuple[str, object]] = []

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append((session_id, update))

    def replay(self, session_id: str) -> list[tuple[str, str]]:
        """(kind, text) for one session, in arrival order."""
        out = []
        for sid, update in self.updates:
            if sid != session_id:
                continue
            kind = getattr(update, "session_update", "")
            if kind not in ("user_message_chunk", "agent_message_chunk"):
                continue
            content = getattr(update, "content", None)
            out.append((kind, getattr(content, "text", "")))
        return out


def launch(state_dir: Path) -> tuple[MockLinkTransport, MuseAgent, FakeConn]:
    """One process's worth of agent: a fresh transport over `state_dir`."""
    link = MockLinkTransport(state_dir=state_dir)
    agent = MuseAgent(link=link, device=DeviceCommands())
    conn = FakeConn()
    agent.on_connect(conn)
    return link, agent, conn


def prompt_text(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


@pytest.mark.asyncio
async def test_a_chat_survives_a_restart_and_replays_in_order(tmp_path):
    state = tmp_path / "state"

    # --- first process: mint a chat, hold two turns ----------------------
    link1, agent1, _conn1 = launch(state)
    session_id = (await agent1.new_session(cwd="/tmp", mcp_servers=[])).session_id
    assert (await agent1.prompt(prompt_text("first question"),
                                session_id=session_id)).stop_reason == "end_turn"
    assert (await agent1.prompt(prompt_text("second question"),
                                session_id=session_id)).stop_reason == "end_turn"
    first_reply = MockLinkTransport._mock_reply("first question", session_id)
    second_reply = MockLinkTransport._mock_reply("second question", session_id)

    # --- teardown: nothing of this process may be needed by the next -----
    await link1.close()
    del link1, agent1

    # The chat is on disk, not merely in the objects we just dropped.
    stored = MockChatStore(state).load(session_id)
    assert stored is not None
    assert [event["role"] for event in stored["events"]] == [
        "user", "assistant", "user", "assistant"]

    # --- second process: same state dir, everything else new ------------
    link2, agent2, conn2 = launch(state)
    assert await link2.exists(session_id) is True
    assert await agent2.load_session(cwd="/tmp", session_id=session_id,
                                     mcp_servers=[]) is not None

    # session/load replays the chat in arrival order, as ACP does.
    assert conn2.replay(session_id) == [
        ("user_message_chunk", "first question"),
        ("agent_message_chunk", first_reply),
        ("user_message_chunk", "second question"),
        ("agent_message_chunk", second_reply),
    ]

    # And the resumed chat continues: the next turn appends to the same chat
    # instead of starting a fresh one, and stays in order on disk.
    assert (await agent2.prompt(prompt_text("third question"),
                                session_id=session_id)).stop_reason == "end_turn"
    history = await link2.history(session_id)
    assert [event["role"] for event in history] == [
        "user", "assistant", "user", "assistant", "user", "assistant"]
    assert history[-2]["text"] == "third question"
    await link2.close()


@pytest.mark.asyncio
async def test_a_minted_chat_exists_after_a_restart_with_no_prompt(tmp_path):
    """session/new alone is durable: mint, restart, exists() is still true."""
    state = tmp_path / "state"
    link1, agent1, _ = launch(state)
    session_id = (await agent1.new_session(cwd="/tmp", mcp_servers=[])).session_id
    assert await link1.exists(session_id) is True
    await link1.close()
    del link1, agent1

    link2, agent2, conn2 = launch(state)
    assert await link2.exists(session_id) is True
    await agent2.load_session(cwd="/tmp", session_id=session_id, mcp_servers=[])
    assert conn2.replay(session_id) == []  # minted, never spoken in
    assert (await link2.history(session_id)) == []
    await link2.close()


@pytest.mark.asyncio
async def test_asking_about_an_unknown_chat_does_not_mint_it(tmp_path):
    state = tmp_path / "state"
    link, agent, _ = launch(state)
    unknown = str(uuid.uuid4())
    assert await link.exists(unknown) is False
    assert await link.exists(unknown) is False  # idempotent, still not minted
    assert await link.history(unknown) == []
    with pytest.raises(RequestError) as missing:
        await agent.load_session(cwd="/tmp", session_id=unknown, mcp_servers=[])
    assert missing.value.code == -32002
    # No chat file was created by any of those reads.
    assert not (state / "chats").exists() or list((state / "chats").iterdir()) == []


@pytest.mark.asyncio
async def test_two_state_dirs_do_not_see_each_other(tmp_path):
    """Durability must not become a global namespace."""
    here = tmp_path / "here"
    there = tmp_path / "there"
    link_here, agent_here, _ = launch(here)
    session_id = (await agent_here.new_session(cwd="/tmp",
                                               mcp_servers=[])).session_id
    link_there, _, _ = launch(there)
    assert await link_here.exists(session_id) is True
    assert await link_there.exists(session_id) is False


@pytest.mark.asyncio
async def test_list_sessions_includes_chats_from_an_earlier_run(tmp_path):
    state = tmp_path / "state"
    link1, agent1, _ = launch(state)
    session_id = (await agent1.new_session(cwd="/tmp", mcp_servers=[])).session_id
    await link1.close()
    del link1, agent1

    _, agent2, _ = launch(state)
    listed = await agent2.list_sessions(cwd=None)
    ids = [info.session_id for info in listed.sessions]
    assert session_id in ids
    assert all(info.updated_at for info in listed.sessions
               if info.session_id == session_id)


def test_default_state_dir_is_a_user_state_dir(monkeypatch, tmp_path):
    """The default has to be writable by its owner, outside the repo, and
    outside /var/lib — and overridable, which is what tests rely on."""
    monkeypatch.delenv(ENV_STATE_DIR, raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    default = default_state_dir()
    assert default == Path.home() / ".local" / "state" / "muse-core" / "mock"
    repo = Path(__file__).resolve().parent.parent
    assert repo not in default.parents
    assert not default.is_relative_to("/var/lib")

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert default_state_dir() == tmp_path / "xdg" / "muse-core" / "mock"

    monkeypatch.setenv(ENV_STATE_DIR, str(tmp_path / "explicit"))
    assert default_state_dir() == tmp_path / "explicit"
    assert MockLinkTransport().state_dir == tmp_path / "explicit"


def test_a_transport_with_no_state_dir_uses_the_env_dir(tmp_path):
    """What keeps the suite from writing to the shared user state dir."""
    import os

    state = MockLinkTransport().state_dir
    assert state == Path(os.environ[ENV_STATE_DIR])
    assert Path(state).is_relative_to(tmp_path)


def test_real_transport_keeps_no_mock_state():
    """The real transport must not gain persistence: this fix is mock-only."""
    assert RealLinkTransport.ensure is LinkTransport.ensure
    assert RealLinkTransport.known_chats is LinkTransport.known_chats
    assert RealLinkTransport.__dict__.get("state_dir") is None
