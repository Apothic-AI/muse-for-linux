# watch.* — condition watcher arms (swarm-lf4g).
#
# Loaded by file path, as the other drop-ins are. The arms that matter are the two
# that keep a healthy waiting state from reading as a fault: a condition that is
# simply not due yet, and a condition whose probe cannot answer.

import importlib.util
import json
import sys
import time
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


watchers = load("watchers")


def _state(tmp_path, monkeypatch, name="watchers.json"):
    path = tmp_path / name
    monkeypatch.setenv("MUSE_WATCH_STATE", str(path))
    return path


def test_a_timer_is_armed_and_recorded(tmp_path, monkeypatch):
    # Positive control: an armed timer must exist in the state file before any
    # not-due arm below is believed.
    _state(tmp_path, monkeypatch)
    result = watchers.create({"kind": "timer", "prompt": "check in", "params": {"at": time.time() + 3600}})
    assert result["ok"] is True
    assert result["watcher"]["armed"] is True
    assert json.loads(Path(_state(tmp_path, monkeypatch)).read_text())["watchers"]


def test_a_timer_not_yet_due_reads_as_not_due(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "timer", "prompt": "later", "params": {"at": time.time() + 3600}})
    row = watchers.check({})["watchers"][0]
    assert row["due"] is False
    assert row.get("unmeasurable") is not True


def test_a_past_timer_is_due(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "timer", "prompt": "now", "params": {"at": time.time() - 10}})
    assert watchers.check({})["watchers"][0]["due"] is True


def test_a_file_moves_after_arming(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watched = tmp_path / "signal.txt"
    watched.write_text("before")
    watchers.create({"kind": "file", "prompt": "look", "params": {"path": str(watched)}})
    time.sleep(0.02)
    watched.write_text("after")
    assert watchers.check({})["watchers"][0]["due"] is True


def test_an_absent_file_reads_as_absent_not_broken(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "file", "prompt": "look", "params": {"path": str(tmp_path / "nope.txt")}})
    row = watchers.check({})["watchers"][0]
    assert row["due"] is False
    assert "does not exist" in row["detail"]


def test_a_process_condition_reads_liveness(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "process", "prompt": "finished", "params": {"pid": 1}})
    watchers.create({"kind": "process", "prompt": "gone", "params": {"pid": 999999999}})
    # Keyed by detail rather than by position. The original positional form was
    # wrong twice over: the state file is stored with sort_keys=True, so rows come
    # back ordered by the random id, and the assertion therefore read whichever
    # watcher won the sort rather than the one being described.
    rows = {row["detail"]: row for row in watchers.check({})["watchers"]}
    assert rows["pid 1"]["due"] is False
    assert rows["pid 999999999"]["due"] is True


def test_a_missing_probe_is_unmeasurable_and_named(tmp_path, monkeypatch):
    # The distinction the design turns on: a probe that cannot answer is NOT a
    # condition that is not met.
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "lane-status", "prompt": "idle", "params": {"lane": "x", "status": "idle"}})
    monkeypatch.setattr(watchers, "_probe", lambda argv: ("", "herdr is not installed"))
    row = watchers.check({})["watchers"][0]
    assert row["unmeasurable"] is True
    assert row["due"] is False
    assert "herdr" in row["detail"]


def test_a_probe_that_answers_is_measured(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "lane-status", "prompt": "idle", "params": {"lane": "x", "status": "idle"}})
    monkeypatch.setattr(watchers, "_probe", lambda argv: ("agent_status: idle", ""))
    assert watchers.check({})["watchers"][0]["due"] is True


def test_firing_is_recorded_not_reported(tmp_path, monkeypatch):
    # The receipt is the write. A one-shot disarms; a recurring one stays armed.
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "timer", "prompt": "once", "params": {"at": time.time() - 1}})
    ident = watchers.check({})["watchers"][0]["id"]
    fired = watchers.fire({"id": ident})
    assert fired["ok"] is True
    assert fired["prompt"] == "once"
    assert watchers.check({})["watchers"][0]["armed"] is False

    _state(tmp_path, monkeypatch, "watchers2.json")
    watchers.create({"kind": "timer", "prompt": "again", "recurring": True, "params": {"at": time.time() - 1}})
    ident = watchers.check({})["watchers"][0]["id"]
    watchers.fire({"id": ident})
    assert watchers.check({})["watchers"][0]["armed"] is True


def test_cancel_names_what_was_removed(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    watchers.create({"kind": "timer", "prompt": "x", "params": {"at": 1}})
    ident = watchers.check({})["watchers"][0]["id"]
    removed = watchers.cancel({"id": ident})
    assert removed["ok"] is True
    assert removed["removed"] == ident
    assert watchers.check({})["watchers"] == []


def test_a_missing_id_is_named_not_reported_as_success(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    result = watchers.cancel({"id": "nothing"})
    assert result["ok"] is False
    assert "nothing" in result["error"]


def test_each_kind_requires_its_own_parameters():
    problem = watchers.checkable("timer", {})
    assert problem and "at" in problem
    assert watchers.checkable("file", {}) and "path" in watchers.checkable("file", {})
    assert watchers.checkable("process", {}) and "pid" in watchers.checkable("process", {})
    # Both of these supply the field that is checked FIRST, so the assertion is
    # about the field that is missing. Written with an empty body the lane-status
    # arm passed for the wrong reason: "lane" matches inside the phrase
    # "lane-status params need 'status'" without the lane check ever running.
    problem = watchers.checkable("lane-status", {"status": "idle"})
    assert problem and "lane" in problem
    problem = watchers.checkable("bead-status", {"status": "closed"})
    assert problem and "id" in problem
    assert watchers.checkable("timer", {"at": 5}) is None


def test_create_rejects_an_unknown_kind_and_a_missing_prompt():
    assert watchers.create({"kind": "clock", "prompt": "x", "params": {}})["ok"] is False
    assert watchers.create({"kind": "timer", "params": {"at": 1}})["ok"] is False


def test_an_unknown_verb_is_reported():
    result = watchers.run({}, "sleep")
    assert result["ok"] is False
    assert "sleep" in result["error"]


def test_main_reports_bad_params(tmp_path, monkeypatch):
    _state(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": lambda self: "not json"})())
    assert watchers.main(["list"]) == 2
