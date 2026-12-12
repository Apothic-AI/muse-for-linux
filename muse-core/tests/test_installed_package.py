"""The artifact is a real package, proved by installing it (swarm-erj.42).

This is not a build check. It builds the wheel, installs it into a throwaway
venv, and then runs the console script *from that venv* with the source tree
off ``sys.path`` - so a green result cannot have come from ``src/``.

What it holds:

* ``muse-core --version`` prints the version the *wheel metadata* carries, and
  that is the version written in ``src/muse_core/version.py``;
* ``importlib.metadata.version("muse-core")`` in the throwaway venv agrees;
* ``muse_core.__file__`` resolves inside the venv, never inside the repo;
* the wheel carries the bundled SDK subset - including the Link client and
  the Noise closure it imports - with its licence and provenance record, and
  declares the crypto stack that client needs (swarm-q9vd). Before that bead
  the subset deliberately omitted it (swarm-erj.43) and every resume degraded
  to the live buffer;
* a headless mock conversation works end to end against the installed script:
  ``initialize`` (with the wire contract), ``core/ping``, ``session/new`` and
  ``session/prompt``, with a mock-labelled reply and ``stopReason: end_turn``.

Needs the network the first time (it resolves the wheel's real dependencies).
It is mock-only: nothing pairs, and no live Link is involved.
"""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parent.parent          # muse-core/
BUILDER = PACKAGE / "scripts" / "build_artifact.py"
VERSION_SOURCE = PACKAGE / "src" / "muse_core" / "version.py"

SESSION_TIMEOUT_S = 90


def _clean_env() -> dict:
    """The environment an installed run gets: none of our variables, no path hacks."""
    return {key: value for key, value in os.environ.items()
            if not key.startswith(("MUSE_", "MUSEGADGET_"))
            and key != "PYTHONPATH"}


def _run(argv, **kwargs):
    result = subprocess.run(argv, capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        raise AssertionError(
            f"command failed ({result.returncode}): {' '.join(map(str, argv))}\n"
            f"--- stdout ---\n{result.stdout[-3000:]}\n"
            f"--- stderr ---\n{result.stderr[-3000:]}")
    return result


def _source_version() -> tuple[str, int]:
    text = VERSION_SOURCE.read_text(encoding="utf-8")
    version = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M).group(1)
    protocol = int(re.search(r"^CORE_PROTOCOL\s*=\s*(\d+)", text, re.M).group(1))
    return version, protocol


@pytest.mark.slow
def test_the_artifact_installs_and_runs_from_the_wheel(tmp_path):
    version, protocol = _source_version()
    dist = tmp_path / "dist"

    # 1. Build. The builder picks an interpreter that can actually build (this
    #    venv has no setuptools, so it falls back to one that does).
    #
    # Every step below runs with a clean environment. That is not tidiness: a
    # stale src/*.egg-info plus PYTHONPATH=src is enough for pip to believe
    # muse-core is already installed, and it then silently skips the wheel -
    # the test would prove the source tree instead of the artifact.
    clean = _clean_env()
    _run([sys.executable, str(BUILDER), "--dist", str(dist)], env=clean)
    manifest = json.loads((dist / "manifest.json").read_text(encoding="utf-8"))
    wheels = list(dist.glob("*.whl"))
    assert len(wheels) == 1, wheels
    wheel = wheels[0]

    # 2. The manifest describes the wheel it sits beside, not a wish.
    assert manifest["artifact"] == wheel.name
    assert manifest["version"] == version
    assert manifest["core_protocol"] == protocol
    assert re.fullmatch(r"[0-9a-f]{64}", manifest["artifact_sha256"])
    # A version directory is named <version>-<sha8> after CONTENT, not after a
    # build: a rebuilt wheel is not byte-reproducible, so artifact_sha256
    # identifies one build while source_commit identifies the code. When the
    # build ran outside a git tree the key is None and the consumer falls back
    # to the artifact hash - the seam doc names that order explicitly.
    source = manifest["source_commit"]
    assert source is None or re.fullmatch(r"[0-9a-f]{40}(-dirty)?", source), source
    # The dependency that broke the first install attempt: 1.0.0 dropped
    # acp/helpers.py, so the wheel must carry an upper bound that cannot
    # resolve into a later break. The floor moved to 1.1.0 (swarm-l47d.8); the
    # ceiling only moved, it did not disappear.
    assert any(dep.startswith("agent-client-protocol") and "<2" in dep
               for dep in manifest["dependencies"]), manifest["dependencies"]
    # 2b. What the wheel carries is the point of this bead: the bundled SDK
    #     subset, with the licence and the record that make shipping it lawful
    #     and checkable. A wheel missing any of these redistributes Apache-2.0
    #     code with no licence text and no way to tell which commit it is
    #     (swarm-erj.43).
    with zipfile.ZipFile(wheel) as archive:
        carried = set(archive.namelist())
    for name in ("muse_core/_vendor/musegadget/fileops.py",
                 "muse_core/_vendor/musegadget/executor.py",
                 "muse_core/_vendor/musegadget/commands.py",
                 "muse_core/_vendor/musegadget/device_guide.py",
                 "muse_core/_vendor/musegadget/reaper.py",
                 "muse_core/_vendor/musegadget/config.py",
                 "muse_core/_vendor/musegadget/link_client.py",
                 "muse_core/_vendor/musegadget/voice_call.py",
                 "muse_core/_vendor/musegadget/voice_audio.py",
                 "muse_core/_vendor/musegadget/voice_gate.py",
                 "muse_core/_vendor/musegadget/tls.py",
                 "muse_core/_vendor/musegadget/noise/noise_xx.py",
                 "muse_core/_vendor/musegadget/data/guide.md",
                 "muse_core/_vendor/musegadget/LICENSE",
                 "muse_core/_vendor/PROVENANCE.json"):
        assert name in carried, (name, sorted(carried))

    # 2c. The declared set is the shipped set. The bundle now carries the Link
    #     client, so the crypto stack it imports is declared and installed; the
    #     SDK package itself is not (it is not on PyPI). swarm-erj.43 asserted
    #     the opposite while the subset carried fileops.py only.
    declared = {re.match(r"[A-Za-z0-9._-]+", dependency).group(0).lower()
                for dependency in manifest["dependencies"]}
    assert declared == {"agent-client-protocol", "pydantic", "cryptography",
                        "websockets", "sounddevice"}, manifest["dependencies"]

    # 3. A throwaway venv, and the wheel installed into it with real deps.
    venv = tmp_path / "venv"
    _run([sys.executable, "-m", "venv", str(venv)], env=clean)
    bin_dir = venv / "bin"
    python, core = bin_dir / "python", bin_dir / "muse-core"
    _run([str(bin_dir / "pip"), "install", str(wheel)], env=clean)

    # The package is really in the venv's own site-packages - not merely
    # importable through a path that leaked in from the test process.
    installed_tree = list(venv.glob("lib/python*/site-packages/muse_core/__init__.py"))
    assert installed_tree, "pip did not install muse_core into the throwaway venv"

    env = dict(clean)
    env["VIRTUAL_ENV"] = str(venv)

    # 4. It imported from the venv, not from the source tree.
    probe = _run([str(python), "-c",
                  "import importlib.metadata as m, json, muse_core;"
                  "print(json.dumps({'version': m.version('muse-core'),"
                  " 'file': muse_core.__file__}))"],
                 cwd=str(tmp_path), env=env)
    installed = json.loads(probe.stdout.strip().splitlines()[-1])
    assert installed["version"] == manifest["version"]
    assert str(venv) in installed["file"]
    assert str(PACKAGE / "src") not in installed["file"]

    # 4b. The installed copy resolves the SDK subset it carries, and imports no
    #     crypto stack to do it. Measured in site-packages, not in src/, so the
    #     bundle is what answers and not the developer clone beside it.
    seam = _run([str(python), "-c",
                 # Import both wheels the Link client needs: cryptography
                 # arrives at module scope, websockets only inside the connect
                 # path, so asserting on sys.modules alone would miss it.
                 "import json, sys, cryptography, websockets,"
                 " muse_core.sdk as s;"
                 "s.ACTIVE.verify();"
                 "print(json.dumps({"
                 " 'executor': s.ACTIVE.executor.branch,"
                 " 'executor_file': s.ACTIVE.executor.impl.__file__,"
                 " 'executor_patches': [p.path for p in"
                 "     s.ACTIVE.executor.patches],"
                 " 'fileops': s.ACTIVE.fileops.branch,"
                 " 'fileops_file': s.ACTIVE.fileops.impl.__file__,"
                 " 'problems': s.bundle_problems(),"
                 # A SET, not a generator: one entry per imported submodule
                 # made the old '== []' assertion pass on emptiness alone.
                 " 'crypto': sorted({"
                 "   name.split('.')[0] for name in sys.modules"
                 "   if name.split('.')[0] in ('cryptography', 'websockets')}),"
                 " 'link_client': 'musegadget.link_client' in sys.modules}))"],
                cwd=str(tmp_path), env=env)
    resolved = json.loads(seam.stdout.strip().splitlines()[-1])
    # swarm-erj.76: the patched executor is the bundle's, not a checkout's, and
    # verify() inside this process replayed the named patch against the bytes.
    assert resolved["executor"] == "real", resolved
    assert str(venv) in resolved["executor_file"], resolved
    assert resolved["executor_patches"] == ["musegadget/executor.py"], resolved
    assert resolved["fileops"] == "real", resolved
    assert str(venv) in resolved["fileops_file"], resolved
    assert resolved["problems"] == [], resolved
    # The stack arrives with the wheel, so the installed core can import the
    # Link client without a venv, a checkout or the musegadget service.
    assert resolved["crypto"] == ["cryptography", "websockets"], resolved
    assert resolved["link_client"] is True, resolved

    # 4c. And the crypto stack really is installed beside it - resolved from the
    #     venv's own site-packages, not from the host.
    site_packages = next(venv.glob("lib/python*/site-packages"))
    installed_names = {path.name.lower() for path in site_packages.iterdir()}
    assert any(n.startswith("websockets") for n in installed_names), installed_names
    assert any(n.startswith("cryptography") for n in installed_names), installed_names

    # 5. --version prints the artifact's version, not a hardcoded one.
    printed = _run([str(core), "--version"], cwd=str(tmp_path), env=env)
    assert printed.stdout.split() == ["muse-core", manifest["version"],
                                      "protocol", str(protocol)]

    # 6. A headless mock conversation against the installed console script.
    transcript = _speak_to_installed_core(core, tmp_path, env)
    assert transcript["agent_version"] == manifest["version"]
    assert transcript["protocol"] == protocol
    assert transcript["ping_transport"] == "mock"
    assert transcript["ping_version"] == manifest["version"]
    uuid.UUID(transcript["session_id"])
    assert transcript["stop_reason"] == "end_turn"
    assert "[mock link]" in transcript["reply"]
    assert "installed package" in transcript["reply"]


def _read_line(process, deadline: float) -> str:
    ready, _, _ = select.select([process.stdout], [], [],
                                max(0.0, deadline - time.monotonic()))
    if not ready:
        raise AssertionError("timed out waiting for the installed muse-core")
    line = process.stdout.readline()
    if not line:
        raise AssertionError("the installed muse-core closed stdout")
    return line


def _speak_to_installed_core(core: Path, cwd: Path, env: dict) -> dict:
    """One headless mock session: initialize, ping, session/new, prompt."""
    process = subprocess.Popen(
        [str(core), "--transport", "mock"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1, cwd=str(cwd), env=env)
    deadline = time.monotonic() + SESSION_TIMEOUT_S
    seen: list[dict] = []

    def request(request_id: int, method: str, params: dict) -> dict:
        process.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "id": request_id, "method": method,
             "params": params}) + "\n")
        process.stdin.flush()
        while True:
            message = json.loads(_read_line(process, deadline))
            if message.get("id") == request_id:
                assert "error" not in message, message
                return message["result"]
            seen.append(message)

    try:
        init = request(1, "initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False,
                                          "writeTextFile": False}},
            "clientInfo": {"name": "installed-package-test", "version": "0"},
        })
        meta = init["agentCapabilities"]["_meta"]["ai.apothic/muse"]
        ping = request(2, "_ai.apothic/muse/core/ping", {})
        session = request(3, "session/new", {"cwd": str(cwd), "mcpServers": []})
        session_id = session["sessionId"]
        prompt = request(4, "session/prompt", {
            "sessionId": session_id,
            "prompt": [{"type": "text",
                        "text": "hello from the installed package"}],
        })
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        stderr = process.stderr.read() if process.stderr else ""

    reply = "".join(
        message["params"]["update"].get("content", {}).get("text", "")
        for message in seen
        if message.get("method") == "session/update"
        and message["params"]["update"].get("sessionUpdate") == "agent_message_chunk")

    return {
        "agent_version": init["agentInfo"]["version"],
        "protocol": meta["protocol"],
        "ping_transport": ping["transport"],
        "ping_version": ping["version"],
        "session_id": session_id,
        "stop_reason": prompt["stopReason"],
        "reply": reply,
        "stderr": stderr,
    }


def test_the_declared_acp_dependency_has_an_upper_bound():
    """A fast guard for the install failure this bead actually hit.

    ``agent-client-protocol>=0.8.1`` with no ceiling resolved to 1.1.0, which
    has no ``acp/helpers.py``, so the installed package could not even import.

    The migration to 1.1.0 (swarm-l47d.8) moved the floor and kept the ceiling:
    what this test guards is the *shape* — a declared ACP spec that cannot
    silently roll forward into an unreviewed break — not the literal ``<1``.
    """
    text = (PACKAGE / "pyproject.toml").read_text(encoding="utf-8")
    spec = re.search(r'"(agent-client-protocol[^"]*)"', text).group(1)
    assert "<2" in spec, f"{spec}: the ACP spec must keep an upper bound"
    assert ">=1.1.0" in spec, f"{spec}: the proven floor is 1.1.0"