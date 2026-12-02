"""The bundled SDK subset is upstream, stdlib-only, and needs no checkout.

swarm-erj.43 ships part of musegadget inside this artifact so a fresh install
can serve file.read / file.write with no clone on disk, no pip step and no
environment variable. That claim is worth exactly the proof behind it, so this
module holds the gates:

* the subset is what PROVENANCE.json says it is, byte for byte - a hand-patched
  vendor file fails here rather than in review;
* the subset is stdlib-only, so bundling it adds no dependency to a shipped
  install;
* importing muse_core never imports cryptography, websockets or
  musegadget.link_client - the modules the SDK Link client would drag in;
* the seam reports which branch it took, for each part, and a part this artifact
  does not carry says so as a choice instead of looking like a broken machine.

Mock only: no pairing, no token, no live Link, no gadget. Nothing here can make a
real-mode result, and nothing here claims one.
"""

from __future__ import annotations

import ast
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

import muse_core
from muse_core import sdk as sdk_seam
from muse_core.device import DeviceCommands

PACKAGE = pathlib.Path(muse_core.__file__).resolve().parent
VENDORED = PACKAGE / "_vendor"
MUSE_GADGET = VENDORED / "musegadget"

CRYPTO_STACK = ("cryptography", "websockets")


@pytest.fixture
def seam_sandbox():
    """Put sys.path, the import cache and ACTIVE back after a reload test.

    ``sdk_seam.reload()`` forgets ``musegadget`` in ``sys.modules`` and imports
    fresh module objects, so assigning a previously saved ``ACTIVE`` back is
    not a restore: it is a seam whose parts point at dead modules, and
    :meth:`Part.verify` correctly calls that a false claim. Restore the import
    cache with the seam, which is why this fixture exists (it is the same
    discipline as ``test_sdk_seam.sandbox``).
    """
    saved_path = list(sys.path)
    saved_inserted = list(sdk_seam._inserted)
    saved_active = sdk_seam.ACTIVE
    saved_modules = {name: module for name, module in sys.modules.items()
                     if name == "musegadget" or name.startswith("musegadget.")}
    yield
    sys.path[:] = saved_path
    sdk_seam._inserted[:] = saved_inserted
    for name in [n for n in sys.modules
                 if n == "musegadget" or n.startswith("musegadget.")]:
        del sys.modules[name]
    sys.modules.update(saved_modules)
    sdk_seam.ACTIVE = saved_active


def provenance() -> dict:
    """The bundle recorded provenance, read from disk each time."""
    return json.loads((VENDORED / "PROVENANCE.json").read_text(encoding="utf-8"))


def imported_top_levels(path: pathlib.Path) -> set[str]:
    """Every top-level module a file imports, at any depth."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names.add(node.module.split(".")[0])
    return names


def bundled_python() -> list[pathlib.Path]:
    """Every Python file in the bundle, bytecode caches excluded."""
    return [path for path in sorted(VENDORED.rglob("*.py"))
            if "__pycache__" not in path.parts]


def test_the_bundle_ships_the_upstream_licence_verbatim():
    """Apache-2.0 section 4: give recipients a copy of the licence."""
    record = provenance()
    assert record["license"] == "Apache-2.0"
    licence = VENDORED / record["license_file"]
    assert licence.is_file(), licence
    text = licence.read_text(encoding="utf-8")
    assert "Apache License" in text
    assert "Version 2.0, January 2004" in text
    # Section 4(b): modified files must be marked. The licence itself is not
    # one of them - it ships byte-identical - and every modification names the
    # upstream bytes it derives from (swarm-erj.76).
    modified = {entry["path"] for entry in record["modifications"]}
    assert record["license_file"] not in modified, modified
    for entry in record["modifications"]:
        assert entry["upstream_sha256"], entry
        assert entry["sha256"], entry
        assert entry["patch_sha256"], entry
        assert entry["summary"], entry


def test_provenance_names_the_upstream_commit_and_nothing_invented():
    record = provenance()
    assert record["upstream"] == (
        "https://github.com/facebookincubator/muse-gadget-sdk")
    assert record["upstream_subdirectory"] == "linux/src/musegadget"
    assert re.fullmatch(r"[0-9a-f]{40}", record["commit"]), record["commit"]
    assert record["commit_date"], record
    assert record["not_copied"], "the omissions must be stated, not implied"


def test_every_bundled_file_matches_its_recorded_sha256():
    """A renamed, edited or extra file in _vendor is a failed test."""
    assert sdk_seam.bundle_problems() == [], sdk_seam.bundle_problems()


def test_the_bundle_carries_exactly_the_files_provenance_names():
    record = provenance()
    recorded = {entry["path"] for entry in record["copied"]}
    recorded |= {entry["path"] for entry in record["modifications"]}
    assert record["license_file"] in recorded

    present = {path.relative_to(VENDORED).as_posix()
               for path in VENDORED.rglob("*")
               if path.is_file() and "__pycache__" not in path.parts}
    # Ours, and not claimed as upstream: the package marker and the record.
    present -= {"PROVENANCE.json", "__init__.py"}

    assert present == recorded, (
        sorted(present - recorded), sorted(recorded - present))



def test_the_bundled_subset_is_stdlib_only():
    """The subset must add no dependency to a shipped install."""
    files = bundled_python()
    assert files, f"nothing bundled at {VENDORED}"

    for path in files:
        outside = {name for name in imported_top_levels(path)
                   if name not in sys.stdlib_module_names
                   and name != "musegadget"}
        assert outside == set(), (
            f"{path.relative_to(VENDORED)} imports {sorted(outside)}: the "
            "bundle is meant to need nothing but the standard library")


def _probe_script() -> str:
    return "\n".join([
        "import sys",
        "BLOCKED = {'cryptography', 'websockets'}",
        "",
        "class Block:",
        "    def find_spec(self, name, path=None, target=None):",
        "        if name.split('.')[0] in BLOCKED:",
        "            raise ImportError('blocked by the probe: ' + name)",
        "        return None",
        "",
        "sys.meta_path.insert(0, Block())",
        "import muse_core",
        "from muse_core import sdk as sdk_seam",
        "seam = sdk_seam.ACTIVE",
        "print('fileops=' + seam.fileops.branch)",
        "print('executor=' + seam.executor.branch)",
        "print('description=' + seam.description.branch)",
        "print('fileops_file=' + sys.modules['musegadget.fileops'].__file__)",
        "print('executor_file=' + sys.modules['musegadget.executor'].__file__)",
        "print('link_client=' + str('musegadget.link_client' in sys.modules))",
        "print('blocked=' + ','.join(sorted(",
        "    name for name in sys.modules",
        "    if name.split('.')[0] in BLOCKED)))",
    ])


def test_importing_muse_core_imports_no_crypto_stack(tmp_path):
    """The shipped path must not pull cryptography, websockets or link_client.

    Not a grep and not semi-blaming a comment: the probe installs a meta_path
    finder that raises if either distribution is imported even once, so the
    assertion holds for an import nobody in this file wrote down.
    """
    probe = tmp_path / "probe.py"
    probe.write_text(_probe_script(), encoding="utf-8")

    env = {key: value for key, value in __import__("os").environ.items()
           if not key.startswith(("MUSE_", "MUSEGADGET_"))}
    env["PYTHONPATH"] = str(PACKAGE.parent)
    result = subprocess.run([sys.executable, str(probe)], cwd=str(tmp_path),
                            env=env, capture_output=True, text=True)

    assert result.returncode == 0, result.stderr[-3000:]
    report = dict(line.split("=", 1) for line in result.stdout.splitlines()
                  if "=" in line)

    assert report["fileops"] == sdk_seam.REAL
    assert report["executor"] == sdk_seam.REAL
    assert report["blocked"] == "", report["blocked"]
    assert report["link_client"] == "False", report["link_client"]
    assert str(VENDORED) in report["fileops_file"], report["fileops_file"]
    assert str(VENDORED) in report["executor_file"], report["executor_file"]


def test_the_bundle_serves_file_read_and_write_without_a_checkout(tmp_path):
    """The subset is not a label: the device commands run on that copy."""
    device = DeviceCommands()
    module_file = pathlib.Path(device._fileops.__file__).resolve()
    assert VENDORED in module_file.parents, module_file

    import asyncio

    target = tmp_path / "bundled.txt"
    payload = "written by the bundled subset\n"

    written = asyncio.run(device.file_write(
        path=str(target), offset=0, data_b64=__import__("base64").b64encode(
            payload.encode()).decode(), final=True, create_parents=True))
    assert written["complete"] is True, written
    assert target.read_text(encoding="utf-8") == payload

    read_back = asyncio.run(device.file_read(path=str(target)))
    assert read_back["size"] == len(payload)
    assert __import__("base64").b64decode(read_back["data_b64"]).decode() == payload


def test_the_vendored_executor_is_the_recorded_patch_and_nothing_else():
    """Apache-2.0 4(b) as a diff: upstream + the named patch == the shipped file.

    A prose note cannot fail. This can: reversing the recorded patch must give
    bytes whose digest is the upstream commit's file, byte for byte, so any
    unrecorded edit changes the result and fails the test.
    """
    record = provenance()
    modified = {entry["path"]: entry for entry in record["modifications"]}
    assert set(modified) == {"musegadget/executor.py"}, sorted(modified)

    entry = modified["musegadget/executor.py"]
    shipped = (VENDORED / entry["path"]).read_bytes()
    assert hashlib.sha256(shipped).hexdigest() == entry["sha256"]

    patch = sdk_seam.Patch(path=entry["path"],
                           upstream_sha256=entry["upstream_sha256"],
                           sha256=entry["sha256"], summary=entry["summary"],
                           text=entry["patch"])
    assert patch.patch_sha256 == entry["patch_sha256"], "the recorded diff drifted"
    restored = sdk_seam.reverse_apply(shipped, patch.text)
    assert hashlib.sha256(restored).hexdigest() == entry["upstream_sha256"]

    # The documented change is the one import moved into the one function that
    # uses it - not a general licence to edit the file.
    assert "-from musegadget.link_client import (" in entry["patch"]
    assert "+        from musegadget.link_client import (" in entry["patch"]
    assert entry["summary"]


def test_a_silently_patched_bundle_file_cannot_be_real(tmp_path, monkeypatch):
    """The red proof: an edit the patch does not name makes ``real`` a lie."""
    copy = tmp_path / "_vendor"
    shutil.copytree(VENDORED, copy)
    monkeypatch.setattr(sdk_seam, "bundled_path", lambda: str(copy))
    target = copy / "musegadget" / "executor.py"
    module = sys.modules["musegadget.executor"]
    monkeypatch.setattr(module, "__file__", str(target))

    part = sdk_seam.Part("executor", module, sdk_seam.REAL, "",
                         sdk_seam.provenance_patches("musegadget/executor.py"))
    part.verify()  # the untouched copy is exactly what the record says

    original = target.read_bytes()
    mutated = original.replace(b"log = logging", b"log  = logging", 1)
    assert mutated != original
    target.write_bytes(mutated)
    with pytest.raises(sdk_seam.SeamMismatch) as caught:
        part.verify()
    assert "patched" in str(caught.value), caught.value

    # A modified file that carries no named patch cannot be claimed real.
    with pytest.raises(sdk_seam.SeamMismatch):
        sdk_seam.Part("executor", module, sdk_seam.REAL, "").verify()

    # Even a forged digest does not help: the recorded patch must still
    # reproduce the upstream bytes. Re-derive the patch from the forged record
    # so the digest check passes and only the diff is left to catch it.
    record = json.loads((copy / "PROVENANCE.json").read_text(encoding="utf-8"))
    record["modifications"][0]["sha256"] = hashlib.sha256(mutated).hexdigest()
    (copy / "PROVENANCE.json").write_text(json.dumps(record), encoding="utf-8")
    forged = sdk_seam.Part("executor", module, sdk_seam.REAL, "",
                           sdk_seam.provenance_patches("musegadget/executor.py"))
    with pytest.raises(sdk_seam.SeamMismatch, match="reverse"):
        forged.verify()


def test_the_bundled_executor_serves_device_commands_without_the_link_stack():
    """The patch is behaviour-preserving on the path this app takes."""
    device = DeviceCommands()
    executor = device.sdk.executor
    assert executor.branch == sdk_seam.REAL
    assert pathlib.Path(executor.impl.__file__).resolve().parent == MUSE_GADGET
    assert [p.path for p in executor.patches] == ["musegadget/executor.py"]

    running = device.sdk.new_executor()
    health = running.run("device.health", {})
    assert health["ok"] is True, health
    assert health["payload"]["hostname"], health

    ran = running.run("system.run", {"command": "printf bundled-executor"})
    assert ran["ok"] is True, ran
    assert ran["payload"]["stdout"] == "bundled-executor", ran

    # specs() is the registration-envelope check and is the *only* user of the
    # Link names, so it is the one call that still needs the full SDK. Under
    # the service transport the musegadget service owns registration, so this
    # is a boundary, not a regression: assert it is named, not accidental.
    with pytest.raises(ImportError, match="musegadget.link_client"):
        running.specs()


def test_the_sdk_src_flag_is_authoritative_and_is_taken_back_out(tmp_path,
                                                                 seam_sandbox):
    """--sdk-src wins, and switching away from it leaves nothing behind."""
    checkout = tmp_path / "checkout"
    package = checkout / "musegadget"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        chr(95) * 2 + "version" + chr(95) * 2 + " = " + chr(34) + "0.0.0"
        + chr(34) + chr(10), encoding="utf-8")
    (package / "fileops.py").write_text(
        "MAX_CHUNK_BYTES = 7" + chr(10) + "OPERATIONS = {}" + chr(10),
        encoding="utf-8")

    saved_active = sdk_seam.ACTIVE
    resolved = sdk_seam.load(str(checkout))
    assert resolved.fileops.branch == sdk_seam.REAL
    assert resolved.fileops.impl.MAX_CHUNK_BYTES == 7

    back = sdk_seam.reload()
    assert back.fileops.impl is not resolved.fileops.impl
    # The flag source is gone from sys.path as well as from the report:
    # a module that only exists there cannot be imported any more.
    assert str(checkout) not in sys.path
    assert back.source == sdk_seam.bundled_path()
    assert back is not saved_active
    back.verify()


def test_a_full_sdk_on_path_is_not_shadowed_by_the_bundle(tmp_path, monkeypatch,
                                                           seam_sandbox):
    """The bundle is appended, so an installed SDK still wins every part."""
    installed = tmp_path / "installed"
    package = installed / "musegadget"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        chr(95) * 2 + "version" + chr(95) * 2 + " = " + chr(34) + "7.7.7"
        + chr(34) + chr(10), encoding="utf-8")
    (package / "executor.py").write_text("VERSION = 777" + chr(10),
                                         encoding="utf-8")
    (package / "link_client.py").write_text(
        "class DeviceDescription:" + chr(10) + "    VERSION = '7.7.7'"
        + chr(10), encoding="utf-8")
    (package / "fileops.py").write_text("VERSION = '7.7.7'" + chr(10),
                                        encoding="utf-8")

    saved_active = sdk_seam.ACTIVE
    monkeypatch.syspath_prepend(str(installed))
    resolved = sdk_seam.reload()
    for part in resolved.parts():
        assert part.branch == sdk_seam.REAL, (part.name, part.detail)
    assert resolved is not saved_active
    resolved.verify()
