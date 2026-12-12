"""Every third-party import muse-core ships must be a declared dependency.

The defect this covers: ``websockets`` was absent from ``~/.venvs/muse-core``
and had to be pip-installed by hand before ``MUSE_LINK_TRANSPORT=real`` would
start. It was declared nowhere, because the real transport imports
``musegadget`` from a clone on disk — so the SDK's own requirements arrived
invisibly, and a fresh machine could not run real mode.

Two checks, both deterministic and offline:

* every third-party top-level import in every module muse-core ships is either
  stdlib or provided by a declared dependency (so a new undeclared import fails
  a test instead of a fresh install);
* the crypto stack the bundled Link client imports — ``cryptography`` and
  ``websockets`` — IS declared, with floors taken from the SDK's own
  ``pyproject.toml``, while ``musegadget`` itself is not (it is not on PyPI, so
  no install of this wheel could supply it). This is the reverse of the
  swarm-erj.43 check, and the reason is a change of subject: the artifact now
  ships the Link client, so it now genuinely imports the stack (swarm-q9vd).
"""

from __future__ import annotations

import ast
import importlib
import importlib.metadata
import pathlib
import re
import sys
import tomllib

import muse_core

from stub_musegadget import install as install_stub_musegadget

PYPROJECT = pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml"

#: The package muse-core itself ships.
OWN_PACKAGE = "muse_core"

#: The optional gadget SDK: a clone on disk (``MUSE_GADGET_SDK_SRC``), never a
#: pip dependency — it is not on PyPI, so declaring it would claim an install
#: that cannot happen. muse-core names it in ``status()`` when it is missing.
OPTIONAL_SDK = "musegadget"

#: Declared distributions whose import name is not their project name: the
#: official ACP Python SDK installs the ``acp`` package.
IMPORT_NAMES = {"agent-client-protocol": "acp"}

#: What the gadget SDK needs (``~/Code/muse-gadget-sdk/linux/pyproject.toml``:
#: ``cryptography>=3.3.2``, ``websockets>=15``). The two wheels are declared by
#: THIS package because the bundle carries the Link client that imports them
#: (swarm-q9vd); the SDK package is not, because it cannot be installed from
#: PyPI at all (swarm-erj.43).
SDK_WHEELS = ("musegadget", "cryptography", "websockets")

#: The wheels this package declares, with the SDK floor each must keep.
DECLARED_SDK_WHEELS = {"cryptography": "cryptography>=3.3.2",
                       "websockets": "websockets>=15",
                       "sounddevice": "sounddevice>=0.5,<1"}


def requirements() -> list[str]:
    """Every declared runtime requirement string."""
    return list(tomllib.loads(PYPROJECT.read_text())["project"]["dependencies"])


def requirement_name(requirement: str) -> str:
    """The distribution name out of a requirement string."""
    return re.split(r"[<>=!~\[;\s]", requirement, maxsplit=1)[0].strip().lower()


def declared_distributions() -> set[str]:
    return {requirement_name(requirement) for requirement in requirements()}


def shipped_modules() -> dict[str, pathlib.Path]:
    """Every module muse-core ships: name -> the file that defines it.

    ``_vendor`` is excluded: those files are upstream's, carried verbatim (or
    with a provenance-recorded patch), and their import closure is gated by
    ``test_bundled_sdk.py`` as stdlib-only plus their own ``musegadget``
    package. Sweeping them here would ask this artifact to declare upstream's
    internal imports as its own dependencies.
    """
    root = pathlib.Path(muse_core.__file__).parent
    modules: dict[str, pathlib.Path] = {}
    for path in sorted(root.rglob("*.py")):
        if "_vendor" in path.relative_to(root).parts:
            continue
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join([OWN_PACKAGE, *parts])] = path
    return modules


def imported_top_levels(path: pathlib.Path) -> set[str]:
    """Every top-level module the file imports, at any depth.

    Parsed rather than imported, so a module-level or function-level import is
    seen either way — the real transport's SDK imports live inside a function.
    """
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names.add(node.module.split(".")[0])
    return names


def is_declared(module: str, declared: set[str]) -> bool:
    """True when a declared distribution provides this import name."""
    providers = {name.lower()
                 for name in importlib.metadata.packages_distributions()
                 .get(module, [])}
    if providers & declared:
        return True
    return any(IMPORT_NAMES.get(distribution) == module
               for distribution in declared)


def test_every_third_party_import_is_a_declared_dependency(monkeypatch):
    """The class test: no shipped module imports something nobody declared."""
    # The SDK is optional by design, so make it importable for the sweep: a
    # future module-level ``musegadget`` import would otherwise fail here with
    # ModuleNotFoundError rather than being classified.
    install_stub_musegadget(monkeypatch)

    modules = shipped_modules()
    assert "muse_core.link" in modules  # the real-transport path is in the sweep
    declared = declared_distributions()

    undeclared: dict[str, set[str]] = {}
    for name, path in modules.items():
        importlib.import_module(name)  # every module muse-core ships loads
        for module in imported_top_levels(path):
            if module in sys.stdlib_module_names:
                continue
            if module in (OWN_PACKAGE, OPTIONAL_SDK):
                continue
            if not is_declared(module, declared):
                undeclared.setdefault(module, set()).add(path.name)

    assert not undeclared, (
        "these imports are neither stdlib nor declared in pyproject.toml "
        f"[project].dependencies: {undeclared}; declared: {sorted(declared)}")


def test_the_declared_wheels_are_the_ones_the_bundled_link_client_imports():
    """Declare exactly what the artifact imports, and nothing it cannot install.

    swarm-erj.43 removed ``websockets`` while the bundle carried only
    ``fileops.py``: a dependency on a module nothing imports is a claim the
    wheel cannot honour. swarm-q9vd changed the subject - the bundle now carries
    ``musegadget.link_client`` and its Noise closure - so the same rule now
    REQUIRES the declaration, because without it the installed core cannot open
    the history read at all.

    ``musegadget`` stays undeclared for the original reason, which the change
    does not touch: it is not on PyPI, so no ``pip install`` of this wheel could
    ever supply it. The floors are the SDK's own, not invented here.
    """
    declared = {requirement_name(r): r for r in requirements()}
    assert "musegadget" not in declared, (
        "musegadget is not on PyPI; declaring it would ask pip for something "
        f"that cannot be installed - declared: {sorted(declared)}")
    for distribution, floor in DECLARED_SDK_WHEELS.items():
        assert distribution in declared, (
            f"{distribution} is imported by the bundled Link client and must be "
            f"declared - declared: {sorted(declared)}")
        assert declared[distribution].startswith(floor), (
            f"{declared[distribution]!r} must keep the gadget SDK's own floor "
            f"{floor!r}")


def test_the_bundled_subset_imports_nothing_undeclared():
    """The removal above is only honest while this is true of what ships."

    Every third-party import in ``_vendor`` must be provided by a declared
    distribution: the bundle is no longer stdlib-only, so the guard is the
    precise one - what it imports, we declare.
    """
    vendored = pathlib.Path(muse_core.__file__).parent / "_vendor"
    modules = sorted(vendored.rglob("*.py"))
    assert modules, f"no bundled SDK subset at {vendored}"

    declared = set(declared_distributions())
    for path in modules:
        outside = {name for name in imported_top_levels(path)
                   if name not in sys.stdlib_module_names
                   and name != "musegadget"}  # the bundle's own package
        undeclared = outside - declared
        assert undeclared == set(), (
            f"{path.relative_to(vendored)} imports {sorted(undeclared)}; the "
            "bundled subset must import only the standard library, its own "
            "package, or a distribution pyproject.toml declares")
