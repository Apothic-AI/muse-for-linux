"""Provisioning install and drift arms (swarm-e4cl).

Nothing here touches the real commands directory: every call passes an explicit
path or sets MUSEGADGET_COMMANDS_DIR to a tmp_path, and one arm proves the env
route resolves there rather than silently falling back to the default.
"""

import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
DROPINS = CORE / "src" / "muse_core" / "dropins"
VENDOR = CORE / "src" / "muse_core" / "_vendor" / "musegadget"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    # Register before exec: dataclasses looks the class's module up in
    # sys.modules, and an unregistered module answers None.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


install_mod = load("dropin_install", DROPINS / "install.py")
sdk_commands = load("sdk_commands", VENDOR / "commands.py")

EXECUTABLES = ("fs_edit.py", "fs_read_range.py", "fs_patch.py", "rooms.py", "watchers.py")
DEFINITIONS = (
    "fs.edit.json", "fs.read_range.json", "fs.patch.json", "rooms.whoami.json", "rooms.dm.json",
    "rooms.post.json", "rooms.read.json", "rooms.list.json",
    "rooms.watch.json", "watch.create.json", "watch.list.json",
    "watch.cancel.json",
)
#: Every file an install must place. Written out rather than derived from the
#: install module, so the pin still fails when the module stops shipping one.
EXPECTED = {"bin/" + name for name in EXECUTABLES} | set(DEFINITIONS)
#: Per-command required params, so the load arm checks each command against its
#: own contract rather than handing rooms.read an fs payload.
REQUIRED = {
    "fs.edit": {"path": "/tmp/x", "old_text": "a", "new_text": "b"},
    "fs.read_range": {"path": "/tmp/x"},
    "fs.patch": {"patch": "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"},
    "rooms.whoami": {},
    "rooms.list": {},
    "rooms.dm": {"to": "someone", "body": "hi"},
    "rooms.post": {"room": "room", "body": "hi"},
    "rooms.read": {"target": "inbox"},
    "rooms.watch": {"target": "inbox", "name": "lane"},
    "watch.create": {"kind": "timer", "prompt": "check in", "params": {"at": 1}},
    "watch.list": {},
    "watch.cancel": {"id": "abc123"},
}


def test_fresh_install_places_every_file(tmp_path):
    target = tmp_path / "commands.d"
    report = install_mod.install(str(target))
    assert {p["file"] for p in report["placed"]} == EXPECTED
    assert all(p["action"] == "installed" for p in report["placed"])
    assert report["restart_needed"] is True
    assert "restart" in report["restart_note"]
    for name in ("commands.d", "commands.d/bin"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o755
    for rel in EXPECTED:
        assert (target / rel).exists()


def test_second_install_is_idempotent(tmp_path):
    target = tmp_path / "commands.d"
    install_mod.install(str(target))
    report = install_mod.install(str(target))
    assert all(p["action"] == "unchanged" for p in report["placed"])
    assert report["restart_needed"] is False
    assert report["restart_note"] == "nothing changed; no restart needed"


def test_drift_is_detected_then_repaired(tmp_path):
    target = tmp_path / "commands.d"
    install_mod.install(str(target))
    (target / "fs.edit.json").write_text("{\"description\": \"tampered\"}", encoding="utf-8")
    status = install_mod.status(str(target))
    assert "fs.edit.json" in status["drift"]
    assert any(f["action"] == "drift" for f in status["files"] if f["file"] == "fs.edit.json")
    report = install_mod.install(str(target))
    assert [p["action"] for p in report["placed"] if p["file"] == "fs.edit.json"] == ["updated"]
    assert install_mod.status(str(target))["drift"] == []


def test_status_writes_nothing(tmp_path):
    target = tmp_path / "commands.d"
    install_mod.install(str(target))
    before = sorted(p.name for p in target.rglob("*"))
    install_mod.status(str(target))
    after = sorted(p.name for p in target.rglob("*"))
    assert before == after


def test_executable_modes_and_resolved_paths(tmp_path):
    target = tmp_path / "commands.d"
    install_mod.install(str(target))
    for rel in ("bin/fs_edit.py", "bin/fs_read_range.py"):
        assert stat.S_IMODE((target / rel).stat().st_mode) == 0o755
    for rel in ("fs.edit.json", "fs.read_range.json"):
        definition = json.loads((target / rel).read_text(encoding="utf-8"))
        argv = definition["exec"]
        assert len(argv) == 1
        assert "__BIN__" not in argv[0]
        executable = Path(argv[0])
        assert executable.is_file()
        assert os.access(executable, os.X_OK)


def test_sdk_load_reads_an_installed_directory(tmp_path):
    """The installed directory must parse through the SDK's own loader."""
    target = tmp_path / "commands.d"
    install_mod.install(str(target))
    loaded = sdk_commands.load(target)
    names = [command.name for command in loaded]
    # Sorted comparison: the loader's order is its own, and this arm is about the
    # SET of commands, not about ordering it happens to produce.
    assert sorted(names) == sorted(REQUIRED)
    assert set(names) == set(REQUIRED)
    for command in loaded:
        checked = command.check_params(REQUIRED[command.name])
        for key in REQUIRED[command.name]:
            assert checked[key] == REQUIRED[command.name][key]


def test_bin_subdirectory_does_not_break_load(tmp_path):
    target = tmp_path / "commands.d"
    target.mkdir()
    (target / "fs.edit.json").write_text(json.dumps({
        "description": "probe", "exec": ["/bin/true"], "required": {}}), encoding="utf-8")
    (target / "bin").mkdir()
    (target / "bin" / "ignored.txt").write_text("not a command", encoding="utf-8")
    loaded = sdk_commands.load(target)
    assert [command.name for command in loaded] == ["fs.edit"]


def test_env_route_resolves_to_the_given_directory(tmp_path, monkeypatch):
    target = tmp_path / "from-env"
    monkeypatch.setenv(install_mod.COMMANDS_DIR_ENV, str(target))
    assert install_mod.commands_dir() == target
    report = install_mod.install()
    assert Path(report["commands_dir"]) == target
    assert (target / "fs.edit.json").exists()


def test_default_is_not_silently_used(tmp_path, monkeypatch):
    """A zero from the env route must not be the default answering instead."""
    monkeypatch.setenv(install_mod.COMMANDS_DIR_ENV, str(tmp_path / "explicit"))
    assert install_mod.commands_dir() != install_mod.DEFAULT_COMMANDS_DIR


def test_ownership_verdict_names_its_branch(tmp_path):
    target = tmp_path / "commands.d"
    target.mkdir(mode=0o755)
    verdict = install_mod.status(str(target))["ownership"]
    assert verdict["exists"] is True
    assert verdict["enforced"] in (True, False)
    if os.geteuid() != 0:
        assert verdict["enforced"] is False
        assert "root service" in verdict["why"] or "not measured as root" in verdict["why"]
