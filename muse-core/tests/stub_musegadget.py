"""A stubbed ``musegadget`` package, so the SDK path can run without a gadget.

The real transport imports ``musegadget`` inside the function that builds a
Link session, so a test can only reach that code with the package importable.
Under ``~/.venvs/muse-core`` it is a clone on ``sys.path`` whose modules need a
pairing and a network; here it is a shape-only stub whose identity keeps
``load_or_create`` at **module level**, exactly as the SDK does — the rename
that broke every real start (``Identity.load_or_create()`` is an
AttributeError).

Nothing here is the SDK, and nothing here touches a socket.
"""

from __future__ import annotations

import sys
import types

#: What one installed stub observed, for the test that asked for it.
built: dict = {}


class StubIdentity:
    node_id = "stub-node-id"
    ble_name = "stub-muse-core"

    def for_pairing(self, pairing):
        built["paired_with"] = pairing
        return self


class StubExecutor:
    def __init__(self, account, commands):
        built["executor_args"] = (account, commands)

    def run(self, command, params, timeout_ms=None):
        return {"ok": True, "payload": {"stdout": "stub\n", "exit_code": 0}}

    def specs(self, node_id=None, display_name=None):
        built["specs"] = (node_id, display_name)
        return {"device.health": {"description": "stub"}}


class StubSession:
    def __init__(self, **kwargs):
        built["session_kwargs"] = kwargs

    async def run(self, stop):
        built["ran"] = True
        return None


def install(monkeypatch) -> dict:
    """Make every ``musegadget`` module the transport imports a stub."""
    built.clear()

    def load_or_create(directory=None, random_bytes=None):
        built["loaded"] = True
        return StubIdentity()

    class Account:
        @staticmethod
        def current():
            return "stub-account"

    def fetch_vms_with_status(token, api):
        built["token"] = token
        return ([{"vm_id": "vm-1", "vm_name": "stub", "is_default": True}], 200)

    package = types.ModuleType("musegadget")
    config = types.ModuleType("musegadget.config")
    config.commands_dir = lambda: "/tmp/stub-commands"
    muse_api = types.ModuleType("musegadget.muse_api")
    muse_api.api_root = lambda url: "https://stub.invalid/"
    muse_api.fetch_vms_with_status = fetch_vms_with_status
    server_hosts = types.ModuleType("musegadget.server_hosts")
    server_hosts.noise_host = lambda host: "stub.noise.invalid"
    tls = types.ModuleType("musegadget.tls")
    tls.client_context = lambda: object()
    identity = types.ModuleType("musegadget.identity")
    identity.Identity = StubIdentity
    identity.load_or_create = load_or_create
    executor = types.ModuleType("musegadget.executor")
    executor.Executor = StubExecutor
    executor.Account = Account
    commands = types.ModuleType("musegadget.commands")
    commands.load = lambda directory: {"directory": directory}
    link_client = types.ModuleType("musegadget.link_client")
    link_client.LinkSession = StubSession

    package.config = config
    package.muse_api = muse_api
    package.server_hosts = server_hosts
    package.tls = tls
    package.identity = identity
    package.executor = executor
    package.commands = commands
    package.link_client = link_client
    for name, module in (("musegadget", package),
                         ("musegadget.config", config),
                         ("musegadget.muse_api", muse_api),
                         ("musegadget.server_hosts", server_hosts),
                         ("musegadget.tls", tls),
                         ("musegadget.identity", identity),
                         ("musegadget.executor", executor),
                         ("musegadget.commands", commands),
                         ("musegadget.link_client", link_client)):
        monkeypatch.setitem(sys.modules, name, module)
    return built
