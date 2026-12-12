"""The bundled SDK subset is upstream, stdlib-only, and needs no checkout.

swarm-erj.43 ships part of musegadget inside this artifact so a fresh install
can serve file.read / file.write with no clone on disk, no pip step and no
environment variable. That claim is worth exactly the proof behind it, so this
module holds the gates:

* the subset is what PROVENANCE.json says it is, byte for byte - a hand-patched
  vendor file fails here rather than in review;
* every file upstream ships as installation material is either copied or named as
  an omission, measured against the SDK clone - so a file upstream adds after the
  last audit fails a gate instead of waiting to be noticed (swarm-l47d.9);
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
import tomllib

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



#: The only third-party distributions the bundle may import: the Noise stack
#: the Link client needs, plus sounddevice, which the vendored voice_audio
#: adapter imports lazily inside LiveAudio only (swarm-rcmc.1). It is a
#: closed set on purpose - the guard below is unchanged in strength, only
#: in subject (swarm-q9vd, swarm-rcmc.1).
BUNDLE_THIRD_PARTY = {"cryptography", "websockets", "sounddevice"}

#: pyproject.toml's declared runtime requirements, read rather than imported.
PYPROJECT = pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml"


def declared_requirement_names() -> set[str]:
    return {re.split(r"[<>=!~\[;\s]", requirement, maxsplit=1)[0].strip().lower()
            for requirement in
            tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]}


def test_the_bundled_subset_imports_only_stdlib_and_the_declared_noise_stack():
    """The subset may import exactly the declared third-party stack.

    Before swarm-q9vd this asserted "nothing but the standard library", and it
    was true only because musegadget.link_client was not bundled at all. The
    Link client is bundled now, so the honest form of the same guard is a
    CLOSED SET: the third-party imports the bundle is allowed to have, named
    here, each declared in pyproject.toml. A new import still fails this test.
    """
    files = bundled_python()
    assert files, f"nothing bundled at {VENDORED}"

    imported: dict[str, set[str]] = {}
    for path in files:
        outside = {name for name in imported_top_levels(path)
                   if name not in sys.stdlib_module_names
                   and name != "musegadget"}
        if outside:
            imported[path.relative_to(VENDORED).as_posix()] = outside

    unexpected = {path: sorted(names) for path, names in imported.items()
                  if names - BUNDLE_THIRD_PARTY}
    assert unexpected == {}, (
        f"the bundle imports third-party modules outside the declared Noise "
        f"stack {sorted(BUNDLE_THIRD_PARTY)}: {unexpected}")

    observed = set().union(*imported.values()) if imported else set()
    assert observed == BUNDLE_THIRD_PARTY, (
        f"the bundle imports {sorted(observed)}, expected exactly "
        f"{sorted(BUNDLE_THIRD_PARTY)}; if a wheel stopped being needed, "
        "remove it here AND from pyproject.toml")
    missing = BUNDLE_THIRD_PARTY - declared_requirement_names()
    assert missing == set(), (
        f"the bundle imports {sorted(missing)}, which pyproject.toml does not "
        "declare: the wheel would not carry it")


def _probe_script() -> str:
    return "\n".join([
        "import sys",
        "BLOCKED = {'cryptography', 'websockets', 'sounddevice'}",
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
        "print('voice_audio=' + str('musegadget.voice_audio' in sys.modules))",
        "print('sounddevice_loaded=' + str('sounddevice' in sys.modules))",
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
    assert report["voice_audio"] == "False", report["voice_audio"]
    assert report["sounddevice_loaded"] == "False", report["sounddevice_loaded"]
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
    assert set(modified) == {"musegadget/config.py", "musegadget/executor.py"}, sorted(modified)

    # Every modified file is checked the same way: the recorded digests must
    # describe the bytes that ship, and reversing the patch must land back on
    # the upstream file.
    for path in sorted(modified):
        entry = modified[path]
        shipped = (VENDORED / entry["path"]).read_bytes()
        assert hashlib.sha256(shipped).hexdigest() == entry["sha256"], path

        patch = sdk_seam.Patch(path=entry["path"],
                               upstream_sha256=entry["upstream_sha256"],
                               sha256=entry["sha256"], summary=entry["summary"],
                               text=entry["patch"])
        assert patch.patch_sha256 == entry["patch_sha256"], "the recorded diff drifted: " + path
        restored = sdk_seam.reverse_apply(shipped, patch.text)
        assert hashlib.sha256(restored).hexdigest() == entry["upstream_sha256"], path

    entry = modified["musegadget/executor.py"]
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

    # specs() is the registration-envelope check and the *only* user of the Link
    # names. swarm-erj.76 kept that import inside this function so run() needs
    # no Noise stack; swarm-q9vd then bundled the Link client, so the call now
    # RESOLVES from this artifact instead of raising. Assert the envelope is
    # built out of the bundled names - the behaviour the patch protected.
    specs = running.specs(node_id="probe")
    assert specs, "specs() returned no command definitions"
    assert "device.health" in specs, sorted(specs)
    assert "system.run" in specs, sorted(specs)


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
    (package / "voice_call.py").write_text("VERSION = '7.7.7'" + chr(10),
                                        encoding="utf-8")

    saved_active = sdk_seam.ACTIVE
    monkeypatch.syspath_prepend(str(installed))
    resolved = sdk_seam.reload()
    for part in resolved.parts():
        assert part.branch == sdk_seam.REAL, (part.name, part.detail)
    assert resolved is not saved_active
    resolved.verify()


# -- the install-material accounting, asserted against the SDK clone --------
#
# PROVENANCE.json's ``not_copied`` is a claim about upstream: every file the SDK
# uses to install its service is either carried in the bundle or named there as
# a deliberate omission. The claim is only worth what measures it, so these
# gates diff the record against the clone - the remedy for swarm-l47d.9, where
# upstream added ``data/musegadget.dinit`` and the hand-written list did not
# grow with it.

#: The record's paths are rooted one level above ``upstream_subdirectory``:
#: ``musegadget/fileops.py`` is ``linux/src/musegadget/fileops.py`` upstream.
SDK_BASE = pathlib.PurePosixPath("linux/src")

#: Installation material, as opposed to importable code. The SDK's installer
#: reads ``$DATA_DIR/musegadget.dinit``, ``musegadget.service``,
#: ``musegadget.openrc`` and ``requirements.lock`` from exactly this directory
#: (``linux/install.sh`` at the same commit), and ``data/guide.md`` is the one
#: file under it this bundle does carry. A file added here is a file this
#: artifact must account for.
INSTALL_MATERIAL = "musegadget/data"

#: Measured against upstream's default-branch tip, not the pinned commit: the
#: question "is every install file accounted for" is asked by an auditor
#: diffing against upstream, so a file added after the last audit must fail here
#: rather than wait to be noticed. There is deliberately no knob to aim this at
#: a convenient commit - a gate you can point anywhere is a gate that never fires.
UPSTREAM_REF = "origin/main"


def _sdk_repo() -> pathlib.Path:
    """The SDK clone's repository, or skip with the reason nothing was measured.

    Deliberately not ``sdk.source_path()``: that is the bundle this artifact
    ships. The accounting below is a claim about *upstream*, so it is asserted
    where upstream is - the developer clone ``test_surfaces.py`` also uses - and
    the bundle is not allowed to stand in for it. An absent clone means the
    claim is unchecked, and the skip says so instead of going green.
    """
    src = pathlib.Path(sdk_seam.developer_checkout())
    repo = src.parent.parent
    if not (repo / ".git").exists():
        pytest.skip(f"no Muse SDK clone at {repo}: the install-material "
                    "accounting is a claim about upstream, and the bundle "
                    "cannot stand in for it")
    return repo


def _git(repo: pathlib.Path, *args: str, binary: bool = False):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=not binary)


def _commit_of(repo: pathlib.Path, ref: str) -> str:
    """The commit ``ref`` names, or a skip naming what could not be measured."""
    found = _git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    if found.returncode != 0:
        pytest.skip(f"{repo}: {ref!r} does not resolve here, so no upstream "
                    "tree was measured")
    return found.stdout.strip()


def _files_at(repo: pathlib.Path, commit: str, directory: str) -> set[str]:
    """Every file under ``directory`` at ``commit``, in record-relative paths."""
    listed = _git(repo, "ls-tree", "-r", "--name-only", commit, "--",
                  str(SDK_BASE / directory))
    assert listed.returncode == 0, listed.stderr
    files = {pathlib.PurePosixPath(name).relative_to(SDK_BASE).as_posix()
             for name in listed.stdout.splitlines() if name}
    # A positive control: an empty reading is "I could not measure", never
    # "upstream has nothing", and the assertions below would pass vacuously.
    assert files, (f"{commit[:12]}:{directory} listed no files - the tree was "
                   "not measured, so nothing here proves anything")
    return files


def _carried(record: dict) -> set[str]:
    return {entry["path"] for section in ("copied", "modifications")
            for entry in record.get(section, [])}


def _accounted(record: dict, universe: set[str]) -> set[str]:
    """The install-material files the record accounts for, dirs expanded."""
    accounted = {path for path in _carried(record)
                 if path.startswith(INSTALL_MATERIAL + "/")}
    for path in sdk_seam.not_copied_paths(record):
        if path.endswith("/"):
            accounted |= {name for name in universe if name.startswith(path)}
        elif path.startswith(INSTALL_MATERIAL + "/"):
            accounted.add(path)
    return accounted


def test_the_declared_omissions_are_paths_an_auditor_can_resolve():
    """Prose cannot be diffed: every omission resolves to a path."""
    record = provenance()
    declared = sdk_seam.not_copied_paths(record)
    assert declared, ("the omissions must be stated as paths, not implied: "
                      "not_copied names none")
    for path in declared:
        assert not path.startswith("/"), path
        assert ".." not in pathlib.PurePosixPath(path).parts, path
    assert any(path.startswith(INSTALL_MATERIAL + "/") for path in declared), (
        f"nothing under {INSTALL_MATERIAL} is declared: the install material "
        "must be accounted for by name")
    # The other direction - a declared omission the bundle actually carries -
    # is asserted by sdk.bundle_problems(), which the test above runs.


def test_the_install_material_is_accounted_for_at_upstream_head():
    """The diff: upstream's install files against what this record names.

    Red with PROVENANCE.json as swarm-l47d.9 found it, naming
    ``musegadget/data/musegadget.dinit``: upstream gained a file and the
    hand-written omissions list did not.
    """
    record = provenance()
    repo = _sdk_repo()
    commit = _commit_of(repo, UPSTREAM_REF)
    universe = _files_at(repo, commit, INSTALL_MATERIAL)

    accounted = _accounted(record, universe)
    unaccounted = sorted(universe - accounted)
    phantom = sorted(accounted - universe)
    assert unaccounted == [], (
        f"upstream {UPSTREAM_REF} ({commit[:12]}) ships install material this "
        f"bundle neither copies nor names in PROVENANCE.json not_copied: "
        f"{unaccounted} - add each to not_copied, or carry it")
    assert phantom == [], (
        f"PROVENANCE.json names install material upstream {UPSTREAM_REF} "
        f"({commit[:12]}) does not ship: {phantom} - a phantom address reads "
        "exactly like a deleted file")


def test_every_declared_omission_exists_upstream():
    """An omission naming a file upstream never had is a phantom, not a choice."""
    record = provenance()
    repo = _sdk_repo()
    commit = _commit_of(repo, UPSTREAM_REF)
    universe = _files_at(repo, commit, "musegadget")

    missing = []
    for path in sdk_seam.not_copied_paths(record):
        if path.endswith("/"):
            if not any(name.startswith(path) for name in universe):
                missing.append(path)
        elif path not in universe:
            missing.append(path)
    assert missing == [], (
        f"PROVENANCE.json declares SDK paths upstream {UPSTREAM_REF} "
        f"({commit[:12]}) does not have: {missing}")


def test_the_recorded_omissions_measurement_accounts_for_its_own_commit():
    """The record names when it was measured; that commit must still add up.

    The tip above moves; this point does not. Together they say the accounting
    was true at a named commit and is still true now - and the record cannot
    quietly name a commit that does not exist.
    """
    record = provenance()
    measured = record.get("omissions_measured") or {}
    assert re.fullmatch(r"[0-9a-f]{40}", measured.get("commit", "")), measured
    assert measured.get("date"), measured

    repo = _sdk_repo()
    present = _git(repo, "cat-file", "-e", measured["commit"] + "^{commit}")
    if present.returncode != 0:
        # "Absent from here" and "never existed" are different faults, and a
        # shallow clone can only produce the first. Say which was measured
        # rather than calling a truncation a phantom address.
        if _git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
            pytest.skip(f"{repo} is a shallow clone with no {measured['commit'][:12]}: "
                        "the commit is absent from this clone, which is not the "
                        "same as absent from upstream - nothing was measured")
    assert present.returncode == 0, (
        f"PROVENANCE.json records omissions measured at {measured['commit']}, "
        f"which is not in {repo}: a phantom address")
    head = _commit_of(repo, UPSTREAM_REF)
    reachable = _git(repo, "merge-base", "--is-ancestor", measured["commit"], head)
    assert reachable.returncode == 0, (
        f"the recorded measurement {measured['commit'][:12]} is not an ancestor "
        f"of {UPSTREAM_REF} ({head[:12]}): it is not a point in upstream's "
        "history this accounting can describe")

    universe = _files_at(repo, measured["commit"], INSTALL_MATERIAL)
    unaccounted = sorted(universe - _accounted(record, universe))
    assert unaccounted == [], (
        f"at the recorded measurement {measured['commit'][:12]} the record "
        f"leaves install material unaccounted for: {unaccounted}")


def test_a_bundle_that_carries_a_declared_omission_is_a_contradiction(tmp_path,
                                                                   monkeypatch):
    """The other direction, so the omission list cannot lie in the safe way.

    Declaring a file "not copied" while shipping it is not conservative: every
    reader of ``not_copied`` - an auditor, the seam's own prose - is then wrong
    at once. Without this arm the new check could only ever fire on upstream's
    side, and a record that over-declared would stay green.
    """
    copy = tmp_path / "_vendor"
    shutil.copytree(VENDORED, copy)
    record = json.loads((copy / "PROVENANCE.json").read_text(encoding="utf-8"))
    record["not_copied"]["musegadget/fileops.py"] = {"why": "would be wrong"}
    record["not_copied"]["musegadget/data/"] = {"why": "would be wrong too"}
    (copy / "PROVENANCE.json").write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(sdk_seam, "bundled_path", lambda: str(copy))

    problems = sdk_seam.bundle_problems()
    assert any("musegadget/fileops.py" in line for line in problems), problems
    assert any("musegadget/data/" in line for line in problems), problems


def test_the_licence_is_recorded_where_upstream_keeps_it():
    """The digest was right and the implied address was not (swarm-l47d.9).

    ``license_file`` is the *bundle* path. Where upstream keeps those bytes is
    the repository root, outside ``upstream_subdirectory`` - so this asserts the
    address resolves and that the bytes behind it are the recorded ones.
    """
    record = provenance()
    source = record.get("license_repo_path")
    assert source, ("PROVENANCE.json must name where upstream keeps the licence "
                    "(repository root, outside upstream_subdirectory)")
    assert not source.startswith("/"), source
    assert ".." not in pathlib.PurePosixPath(source).parts, source

    repo = _sdk_repo()
    commit = _commit_of(repo, UPSTREAM_REF)
    shown = _git(repo, "cat-file", "blob", f"{commit}:{source}", binary=True)
    assert shown.returncode == 0, (
        f"upstream {commit[:12]} has no {source!r}: "
        f"{shown.stderr.decode(errors='replace').strip()}")

    shipped = {entry["path"]: entry["sha256"] for entry in record["copied"]}
    digest = hashlib.sha256(shown.stdout).hexdigest()
    assert digest == shipped[record["license_file"]], (
        f"{source!r} at {commit[:12]} hashes to {digest}, but the bundle's "
        f"{record['license_file']} is recorded as "
        f"{shipped[record['license_file']]}: the licence address and the "
        "licence bytes disagree")
