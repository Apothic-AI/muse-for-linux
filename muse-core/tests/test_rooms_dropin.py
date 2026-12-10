"""rooms.* — pi-rooms bridge arms (swarm-lf4g).

Loaded by file path, the same way as the fs drop-ins, so the installed copies work
on the standard library alone.

The arms that matter are the ones that keep a healthy answer from reading as a
broken one. The CLI answers an empty inbox with exit 3 and a refused name with
exit 1, and neither is a failure; a wrapper that collapses exit codes turns "no
new messages" into "the store is gone". The first two tests are the positive
control: a known-good reply must classify as ok before any absence arm is believed.
"""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
DROPINS = CORE / "src" / "muse_core" / "dropins"


def load(name):
    path = DROPINS / (name + ".py")
    spec = importlib.util.spec_from_file_location("dropin_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


rooms = load("rooms")

#: The SDK's command-name pattern, copied from the vendored config so this test
#: pins the names against the rule the SDK applies rather than a restatement.
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


def test_a_known_good_reply_is_ok():
    # Positive control. Without it, every failure arm below could pass by
    # never reaching the code under test.
    result = rooms.classify(0, '{"posts": []}', "", "read")
    assert result["ok"] is True
    assert result["data"] == {"posts": []}


def test_plain_text_data_is_preserved_not_dropped():
    result = rooms.classify(0, "hello", "", "read")
    assert result["ok"] is True
    assert result["data"] == "hello"


def test_an_empty_inbox_is_ok_and_empty():
    # Exit 3 is the healthy answer, not an outage. This is the arm that stops a
    # quiet inbox being reported as a broken store.
    result = rooms.classify(3, "", "", "read")
    assert result["ok"] is True
    assert result["empty"] is True
    assert "store_unavailable" not in result


def test_a_refusal_is_a_verdict_not_a_fault():
    result = rooms.classify(1, "", "read inbox --since: refused", "read")
    assert result["ok"] is False
    assert result["refused"] is True
    assert "store_unavailable" not in result


def test_usage_error_names_the_verb():
    result = rooms.classify(2, "", "unknown flag", "post")
    assert result["ok"] is False
    assert "post" in result["error"]


def test_store_unavailable_is_named_as_such():
    result = rooms.classify(4, "", "base missing", "whoami")
    assert result["ok"] is False
    assert result["store_unavailable"] is True


def test_an_unexpected_code_keeps_its_number():
    result = rooms.classify(7, "", "boom", "dm")
    assert result["ok"] is False
    assert "7" in result["error"]


def test_dm_requires_a_recipient_and_a_body():
    _, problem = rooms.argv_for("dm", {"body": "hi"})
    assert "to" in problem["error"]
    _, problem = rooms.argv_for("dm", {"to": "someone"})
    assert "body" in problem["error"]


def test_dm_builds_one_argv_with_a_string_body():
    argv, problem = rooms.argv_for("dm", {"to": "a,b", "body": "hi"})
    assert not problem
    assert argv == ["dm", "a,b", "hi"]


def test_post_requires_a_room():
    _, problem = rooms.argv_for("post", {"body": "hi"})
    assert "room" in problem["error"]


def test_read_room_takes_a_cursor_and_an_inbox_does_not():
    argv, problem = rooms.argv_for("read", {"target": "room", "room": "r", "since": 4})
    assert not problem
    assert argv == ["read", "r", "--since", "4"]
    # An inbox has no sequence number, so the cursor belongs to a room only.
    argv, problem = rooms.argv_for("read", {"target": "inbox"})
    assert not problem
    assert argv == ["read", "inbox", "--claim"]
    argv, _ = rooms.argv_for("read", {"target": "inbox", "claim": False})
    assert argv == ["read", "inbox"]


def test_read_rejects_a_bad_target_and_a_bad_cursor():
    _, problem = rooms.argv_for("read", {"target": "corridor"})
    assert "inbox" in problem["error"]
    _, problem = rooms.argv_for("read", {"target": "room", "room": "r", "since": -1})
    assert "since" in problem["error"]
    _, problem = rooms.argv_for("read", {"target": "room", "room": "r", "since": True})
    assert "since" in problem["error"]


def test_whoami_and_list_take_no_arguments():
    assert rooms.argv_for("whoami", {}) == ([], {})
    assert rooms.argv_for("list", {}) == (["list"], {})


def test_an_unknown_verb_is_reported():
    _, problem = rooms.argv_for("rooms", {})
    assert "unknown verb" in problem["error"]


def test_resolve_cli_reports_which_route_answered(tmp_path, monkeypatch):
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    path, by = rooms.resolve_cli()
    assert path == cli
    assert by == "MUSE_PI_ROOMS_CLI"


def test_a_set_but_missing_override_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(tmp_path / "absent.ts"))
    path, by = rooms.resolve_cli()
    assert path is None
    assert "not a file" in by


def test_absence_of_every_route_names_it(tmp_path, monkeypatch):
    monkeypatch.delenv("MUSE_PI_ROOMS_CLI", raising=False)
    monkeypatch.delenv("PI_ROOMS_CLI", raising=False)
    monkeypatch.setattr(rooms, "CLI_CANDIDATES", (tmp_path / "nothing.ts",))
    path, by = rooms.resolve_cli()
    assert path is None
    assert "MUSE_PI_ROOMS_CLI" in by


def _stub_node(tmp_path, payload, code):
    """A fake node that answers with one payload and one exit code."""
    stub = tmp_path / "node"
    stub.write_text("#!/bin/sh\nprintf '%s' " + repr(payload) + "\nexit " + str(code) + "\n")
    stub.chmod(0o755)
    return str(stub)


def test_run_passes_the_store_answer_through(tmp_path, monkeypatch):
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    monkeypatch.setenv("MUSE_NODE", _stub_node(tmp_path, '{"agents": []}', 0))
    result = rooms.run({"target": "inbox"}, "read")
    assert result["ok"] is True
    assert result["data"] == {"agents": []}
    assert result["cli"] == str(cli)
    assert "--claim" in result["argv"]


def test_run_reports_a_refused_call_without_retrying(tmp_path, monkeypatch):
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    monkeypatch.setenv("MUSE_NODE", _stub_node(tmp_path, "", 1))
    result = rooms.run({"target": "inbox"}, "read")
    assert result["refused"] is True
    assert result["ok"] is False


def test_run_without_node_says_what_is_missing(tmp_path, monkeypatch):
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("MUSE_NODE", raising=False)
    result = rooms.run({"target": "inbox"}, "read")
    assert result["ok"] is False
    assert "node" in result["error"]


def test_main_reads_params_from_stdin(tmp_path, monkeypatch, capsys):
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    monkeypatch.setenv("MUSE_NODE", _stub_node(tmp_path, "{}", 0))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO('{"target": "inbox"}'))
    code = rooms.main(["read"])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_main_rejects_malformed_params(monkeypatch, capsys):
    import io

    # Both calls replace stdin: pytest captures it, so reading the real one
    # raises rather than answering, and a test that relies on it measures pytest.
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = rooms.main(["read"])  # empty stdin is fine: it means no params
    assert code == 0
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", io.StringIO("[1, 2]"))
    code = rooms.main(["read"])
    assert code == 2
    assert "object" in json.loads(capsys.readouterr().out)["error"]


def test_main_without_a_verb_is_a_usage_error(capsys):
    assert rooms.main([]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_every_definition_points_at_the_shipped_executable():
    for name in ("whoami", "dm", "post", "read", "list"):
        spec = json.loads((DROPINS / "definitions" / ("rooms." + name + ".json")).read_text())
        assert NAME_RE.match("rooms." + name), "the SDK would reject this name"
        assert spec["exec"][0] == "__BIN__/rooms.py"
        assert spec["exec"][1] == name
        assert spec["timeout_ms"] <= 600000


def test_the_installed_copy_runs_the_way_the_sdk_runs_it(tmp_path):
    # Subprocess arm: exec with no shell, params on stdin, one JSON object out.
    script = DROPINS / "rooms.py"
    completed = subprocess.run(
        [sys.executable, str(script), "read"],
        input=json.dumps({"target": "inbox", "claim": False}),
        capture_output=True, text=True, timeout=30, check=False,
        env={**__import__("os").environ, "MUSE_PI_ROOMS_CLI": "/nonexistent/cli.ts"},
    )
    result = json.loads(completed.stdout)
    assert result["ok"] is False
    assert "no pi-rooms CLI" in result["error"]
