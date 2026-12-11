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
    # 'Take no ARGUMENTS' means no parameters, not no verb. The original form
    # asserted the empty argv, which pinned the defect: runCli prints USAGE on a
    # missing verb and exits 0, so the help text was reported as whoami's data.
    # The live store is what exposed it.
    assert rooms.argv_for("whoami", {}) == (["whoami"], {})
    assert rooms.argv_for("list", {}) == (["list"], {})
    for verb in ("whoami", "list"):
        assert rooms.argv_for(verb, {})[0], verb + " must pass its own verb"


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


def test_main_rejects_malformed_params(tmp_path, monkeypatch, capsys):
    import io

    # Stub the CLI and node, as test_main_reads_params_from_stdin does: without
    # them this resolves the operator's real pi-rooms CLI under the real lane
    # identity, whose inbox is held by a live pid, and the empty-params call is
    # refused for a reason that has nothing to do with parsing.
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    monkeypatch.setenv("MUSE_NODE", _stub_node(tmp_path, "{}", 0))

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


def _stub_node_lines(tmp_path, lines, code):
    """A fake node that answers with several lines and one exit code.

    `watch` is the only verb that prints one object PER LINE, so the stream arms
    need a stub with more than one line. The single-payload stub above cannot
    express that shape: printf with a %s argument does not expand its escapes.
    """
    stub = tmp_path / "node"
    fmt = "\\n".join(["%s"] * len(lines))
    stub.write_text("#!/bin/sh\nprintf '" + fmt + "\\n' " + " ".join(repr(x) for x in lines) + "\nexit " + str(code) + "\n")
    stub.chmod(0o755)
    return str(stub)


def _stream_result(tmp_path, monkeypatch, lines, code, params=None):
    cli = tmp_path / "cli.ts"
    cli.write_text("// stub\n")
    monkeypatch.setenv("MUSE_PI_ROOMS_CLI", str(cli))
    monkeypatch.setenv("MUSE_NODE", _stub_node_lines(tmp_path, lines, code))
    return rooms.run(params if params is not None else {"target": "inbox", "name": "lane"}, "watch")


def test_stream_decode_keeps_every_line():
    # Positive control for the stream path: a known two-line payload must arrive
    # as two events before any of the absence arms below are believed.
    events = rooms.decode_stream('{"seq": 1}\n{"seq": 2}\n')
    assert events == [{"seq": 1}, {"seq": 2}]


def test_stream_decode_skips_blank_lines_only():
    events = rooms.decode_stream('{"seq": 1}\n\n{"seq": 2}\n')
    assert len(events) == 2


def test_stream_decode_keeps_an_unparsable_line_as_text():
    events = rooms.decode_stream("{\"seq\": 1}\nnot json\n")
    assert events[0] == {"seq": 1}
    assert events[1] == "not json"


def test_stream_events_are_decoded_not_reported_as_raw_text():
    result = rooms.classify_stream(0, '{"seq": 1}\n{"seq": 2}\n', "", "watch")
    assert result["ok"] is True
    assert result["stream"] is True
    assert result["events"] == [{"seq": 1}, {"seq": 2}]


def test_a_quiet_stream_poll_is_empty_and_not_an_outage():
    # Exit 3 on a stream is the most common answer a long-lived watcher gives,
    # so collapsing it here would report a healthy watcher as a broken store.
    result = rooms.classify_stream(3, "", "", "watch")
    assert result["ok"] is True
    assert result["empty"] is True
    assert "store_unavailable" not in result


def test_stream_refusal_and_store_outage_stay_apart():
    refused = rooms.classify_stream(1, "", "held by pid", "watch")
    assert refused["refused"] is True and refused["ok"] is False
    store = rooms.classify_stream(4, "", "store gone", "watch")
    assert store["store_unavailable"] is True


def test_watch_inbox_claims_by_default_and_can_decline():
    argv, problem = rooms.argv_for_watch({"target": "inbox", "name": "lane"})
    assert argv == ["watch", "--inbox", "lane", "--claim"]
    assert problem == {}
    plain, problem = rooms.argv_for_watch({"target": "inbox", "name": "lane", "claim": False})
    assert "--claim" not in plain


def test_watch_room_takes_a_cursor():
    argv, problem = rooms.argv_for_watch({"target": "room", "room": "ops", "since": 7})
    assert argv == ["watch", "--room", "ops", "--since", "7"]
    assert problem == {}


def test_watch_forwards_a_cursor_on_an_inbox_rather_than_dropping_it():
    # The store refuses --since on an inbox. Forwarding it lets that refusal
    # reach the caller; dropping it would answer a question already refused.
    argv, problem = rooms.argv_for_watch({"target": "inbox", "name": "lane", "since": 4})
    assert "--since" in argv
    assert "4" in argv


def test_watch_rejects_a_bad_target_and_a_bad_cursor():
    _, problem = rooms.argv_for_watch({"target": "pane"})
    assert "target" in problem["error"]
    _, bad = rooms.argv_for_watch({"target": "room", "room": "ops", "since": -1})
    assert "since" in bad["error"]
    _, missing = rooms.argv_for_watch({"target": "inbox"})
    assert "name" in missing["error"]


def test_watch_once_is_passed_through():
    argv, _ = rooms.argv_for_watch({"target": "inbox", "name": "lane", "once": True})
    assert "--once" in argv


def test_run_watch_returns_events_through_the_stream_path(tmp_path, monkeypatch):
    result = _stream_result(tmp_path, monkeypatch, ['{"seq": 1}', '{"seq": 2}'], 0)
    assert result["ok"] is True
    assert result["stream"] is True
    assert len(result["events"]) == 2


def test_run_watch_on_a_quiet_poll_is_not_an_outage(tmp_path, monkeypatch):
    result = _stream_result(tmp_path, monkeypatch, [], 3)
    assert result["ok"] is True
    assert result["empty"] is True


def test_run_watch_claims_the_inbox(tmp_path, monkeypatch):
    result = _stream_result(tmp_path, monkeypatch, [], 3)
    assert "--claim" in result["argv"]
