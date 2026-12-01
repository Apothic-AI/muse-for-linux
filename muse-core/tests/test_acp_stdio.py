#!/usr/bin/env python3
"""Headless end-to-end test: speak raw ACP JSON-RPC over stdio to muse-core.

Spawns `python3 -m muse_core --transport mock` (mock selected by flag, not by
an environment variable), then:
  initialize -> session/new -> session/prompt -> an extension call,
and asserts a streamed reply plus a UUID session id. Prints the transcript
so a human can see exactly what happened.

Usage: python3 tests/test_acp_stdio.py   (also collected by pytest as
``test_acp_stdio``, which asserts the same exit code)
Exit code 0 = pass.
"""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _pythonpath() -> str:
    """``ROOT/src``, plus a local ACP checkout only if this interpreter lacks it.

    The child is this interpreter (``sys.executable``), so whether ``acp``
    imports here is what matters — no absolute path from someone's machine is
    baked in, and a checkout that does not exist is simply not used.
    """
    parts = [str(ROOT / "src")]
    try:
        import acp  # noqa: F401
    except ImportError:
        legacy = Path.home() / "Code" / "acp-python" / "src"
        if legacy.is_dir():
            parts.append(str(legacy))
    inherited = os.environ.get("PYTHONPATH")
    if inherited:
        parts.append(inherited)
    return os.pathsep.join(parts)


def main(home=None) -> int:
    """Run the harness; ``home`` gives the child a clean HOME (no state copy)."""
    env = dict(os.environ)
    env.pop("MUSE_LINK_TRANSPORT", None)  # the flag below is the only selector
    if home is not None:
        # A home with no ~/.musegadget-state and no inherited state override:
        # swarm-erj.45 removed the copy, so a working run must not need one.
        env["HOME"] = str(home)
        env.pop("MUSEGADGET_STATE_DIR", None)
    env["PYTHONPATH"] = _pythonpath()
    proc = subprocess.Popen(
        [sys.executable, "-m", "muse_core", "--transport", "mock"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, cwd=ROOT, env=env, bufsize=1)
    assert proc.stdin and proc.stdout
    next_id = [0]

    def request(method, params):
        next_id[0] += 1
        rid = next_id[0]
        proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        ) + "\n")
        proc.stdin.flush()
        return rid

    def notify(method, params):
        proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        proc.stdin.flush()

    def read_until(rid, timeout_s=30):
        """Read NDJSON lines until the response with this id arrives."""
        import select
        chunks = []
        while True:
            r, _, _ = select.select([proc.stdout], [], [], timeout_s)
            if not r:
                raise TimeoutError(f"no response for request {rid}")
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("muse-core exited; stderr:\n"
                                   + (proc.stderr.read() if proc.stderr else ""))
            msg = json.loads(line)
            print("<<<", json.dumps(msg)[:600])
            if msg.get("method") == "session/update":
                chunks.append(msg)
                continue
            if msg.get("id") == rid:
                return msg, chunks
            # Unknown interleaved message: keep going.
            continue

    try:
        rid = request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False,
                                          "writeTextFile": False}},
            "clientInfo": {"name": "test_acp_stdio", "version": "0.1.0"}})
        resp, _ = read_until(rid)
        assert "result" in resp, resp
        caps = resp["result"]["agentCapabilities"]
        meta = caps["_meta"]["ai.apothic/muse"]
        print("advertised extensions:", len(meta["extensions"]))
        assert "_ai.apothic/muse/link/ask" in meta["extensions"]

        rid = request("session/new", {"cwd": "/tmp", "mcpServers": []})
        resp, _ = read_until(rid)
        session_id = resp["result"]["sessionId"]
        print("session_id:", session_id)
        uuid.UUID(session_id)

        rid = request("session/prompt", {
            "sessionId": session_id,
            "prompt": [{"type": "text", "text": "hello Muse, e2e test"}]})
        resp, chunks = read_until(rid)
        assert resp["result"]["stopReason"] == "end_turn", resp
        reply_text = ""
        for c in chunks:
            update = c["params"]["update"]
            content = update.get("content", {})
            if update.get("sessionUpdate") == "agent_message_chunk":
                reply_text += content.get("text", "")
        print("streamed reply:", reply_text)
        assert "[mock link]" in reply_text, "expected mock Link reply"

        rid = request("_ai.apothic/muse/device/health", {})
        resp, _ = read_until(rid)
        assert resp["result"]["payload"]["hostname"], resp
        print("device.health hostname:", resp["result"]["payload"]["hostname"])

        print("E2E PASS: initialize + session/new (UUID) + prompt (mock reply) "
              "+ extension call all worked over stdio.")
        return 0
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        err = proc.stderr.read() if proc.stderr else ""
        if err.strip():
            print("--- muse-core stderr ---", file=sys.stderr)
            print(err, file=sys.stderr)


@pytest.mark.slow
def test_acp_stdio():
    """The headless stdio e2e, collected instead of only run by hand."""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
