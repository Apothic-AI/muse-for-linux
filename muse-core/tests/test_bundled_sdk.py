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
import json
import pathlib
import re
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
    # Section 4(b): modified files must be marked. There are none, so the
    # licence ships unmodified and no marking is owed.
    assert record["modifications"] == [], record["modifications"]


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
    assert report["blocked"] == "", report["blocked"]
    assert report["link_client"] == "False", report["link_client"]
    assert str(VENDORED) in report["fileops_file"], report["fileops_file"]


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


def test_the_device_commands_do_not_need_the_sdk_executor():
    """The part the bundle cannot carry is a choice, and the seam says so."""
    device = DeviceCommands()
    detail = device.sdk.executor.detail

    if device.sdk.executor.branch == sdk_seam.REAL:
        pytest.skip("a full SDK is installed here; the bundle is not the source")
    assert detail.startswith("not bundled:"), detail
    assert "--sdk-src" in detail, detail
    assert "unavailable" not in detail, detail
    # And the reason names what a shipped user actually gets instead.
    assert "muse_core.device" in detail, detail


def test_the_sdk_src_flag_is_authoritative_and_is_taken_back_out(tmp_path):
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
    try:
        resolved = sdk_seam.load(str(checkout))
        assert resolved.fileops.branch == sdk_seam.REAL
        assert resolved.fileops.impl.MAX_CHUNK_BYTES == 7

        back = sdk_seam.reload()
        assert back.fileops.impl is not resolved.fileops.impl
        # The flag source is gone from sys.path as well as from the report:
        # a module that only exists there cannot be imported any more.
        assert str(checkout) not in sys.path
        assert back.source == sdk_seam.bundled_path()
    finally:
        sdk_seam.reload()
        sdk_seam.ACTIVE = saved_active


def test_a_full_sdk_on_path_is_not_shadowed_by_the_bundle(tmp_path, monkeypatch):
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
    try:
        resolved = sdk_seam.reload()
        for part in resolved.parts():
            assert part.branch == sdk_seam.REAL, (part.name, part.detail)
    finally:
        sdk_seam.reload()
        sdk_seam.ACTIVE = saved_active
