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
* ``websockets`` — the SDK's Link client rides on it — is declared with a
  floor taken from the SDK's own ``pyproject.toml`` and is installed here.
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

#: What the gadget SDK itself needs (``~/Code/muse-gadget-sdk/linux/pyproject.toml``:
#: ``cryptography>=3.3.2``, ``websockets>=15``). Provisioned with the SDK - by its
#: own installer for the service, or by the developer for a ``--sdk-src`` checkout -
#: never declared here, where nothing in the shipped core imports it (swarm-erj.43).
SDK_WHEELS = ("musegadget", "cryptography", "websockets")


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


def test_the_sdk_and_its_wheels_are_not_this_artifacts_dependencies():
    """The SDK is provisioned by its own installer (swarm-erj.43).

    muse-core used to declare ``websockets>=15`` so that the direct transport
    could import ``musegadget.link_client`` from a clone on disk. That
    declaration was the artifact claiming a dependency it does not carry:
    the SDK is not on PyPI, so no ``pip install`` of this wheel ever supplied
    ``musegadget``, and the crypto stack arrived for a clone the user had to
    make by hand.

    Now the shipped subset is ``musegadget/fileops.py`` - copied verbatim and
    proving it (PROVENANCE.json) - and the rest of the SDK belongs to whoever
    owns the Link: the running ``musegadget`` service, or a developer checkout
    passed as ``--sdk-src``, whose own pyproject.toml declares
    ``cryptography>=3.3.2`` and ``websockets>=15``.

    So this asserts the negative, on purpose: declaring them here again would
    install a crypto stack this package never imports, and would hide which
    half of the system actually needs it.
    """
    declared = {requirement_name(r): r for r in requirements()}
    for distribution in SDK_WHEELS:
        assert distribution not in declared, (
            f"{distribution} is the gadget SDK's requirement, not "
            f"muse-core's: it is provisioned with the SDK (see README, "
            f"Real mode) - declared: {sorted(declared)}")


def test_the_bundled_subset_needs_nothing_but_the_standard_library():
    """The removal above is only honest while this is true of what ships."

    If ``musegadget/fileops.py`` ever grew a third-party import, leaving it
    undeclared would be a missing dependency dressed as a design decision.
    """
    vendored = pathlib.Path(muse_core.__file__).parent / "_vendor"
    modules = sorted(vendored.rglob("*.py"))
    assert modules, f"no bundled SDK subset at {vendored}"

    for path in modules:
        outside = {name for name in imported_top_levels(path)
                   if name not in sys.stdlib_module_names
                   and name != "musegadget"}  # the bundle's own package
        assert outside == set(), (
            f"{path.relative_to(vendored)} imports {sorted(outside)}; the "
            "bundled subset must stay stdlib-only or these become "
            "undeclared dependencies of a shipped install")
