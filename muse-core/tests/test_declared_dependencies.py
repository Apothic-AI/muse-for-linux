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

#: The floor the SDK itself declares for websockets
#: (``~/Code/muse-gadget-sdk/linux/pyproject.toml``: ``websockets>=15``).
SDK_WEBSOCKETS_FLOOR = 15


def requirements() -> list[str]:
    """Every declared runtime requirement string."""
    return list(tomllib.loads(PYPROJECT.read_text())["project"]["dependencies"])


def requirement_name(requirement: str) -> str:
    """The distribution name out of a requirement string."""
    return re.split(r"[<>=!~\[;\s]", requirement, maxsplit=1)[0].strip().lower()


def declared_distributions() -> set[str]:
    return {requirement_name(requirement) for requirement in requirements()}


def shipped_modules() -> dict[str, pathlib.Path]:
    """Every module muse-core ships: name -> the file that defines it."""
    root = pathlib.Path(muse_core.__file__).parent
    modules: dict[str, pathlib.Path] = {}
    for path in sorted(root.rglob("*.py")):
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


def test_the_real_transports_websockets_requirement_is_declared():
    """Real mode needs websockets, and nothing installs it for us.

    The Link client's HTTP streams ride on ``websockets``; muse-core reaches it
    through the SDK clone, so the declaration has to be made here — with the
    floor the SDK sets, not one invented for this repo.
    """
    declared = {requirement_name(r): r for r in requirements()}
    assert "websockets" in declared, (
        "websockets is required by real mode (the SDK's Link client) but is "
        f"declared nowhere; declared: {sorted(declared)}")

    floor = re.search(r"[>=~]=\s*(\d+)", declared["websockets"])
    assert floor, f"no floor in {declared['websockets']!r}"
    assert int(floor.group(1)) >= SDK_WEBSOCKETS_FLOOR, (
        f"{declared['websockets']} is below the SDK's floor "
        f"(websockets>={SDK_WEBSOCKETS_FLOOR})")

    # Declared *and* present here: an environment that satisfies the
    # requirement is the one real mode has actually been exercised in.
    installed = importlib.metadata.version("websockets")
    assert int(installed.split(".")[0]) >= SDK_WEBSOCKETS_FLOOR, installed
