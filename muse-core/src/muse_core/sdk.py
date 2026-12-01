"""The one seam between muse-core and the optional Linux Device SDK.

muse-core uses three things from the ``musegadget`` package:

===============  ============================================================
``executor``     ``musegadget.executor``: ``Executor`` / ``device_health``
                 (``system.run``, ``device.health``)
``fileops``      ``musegadget.fileops``: ``read`` / ``write``
                 (``file.read``, ``file.write``)
``description``  ``musegadget.link_client``: ``DeviceDescription`` (the
                 ``link.register`` identity)
===============  ============================================================

A shipped app needs no SDK clone and no environment variable. This artifact
**contains** the subset it must have to serve ``file.read`` and ``file.write``:
``musegadget/__init__.py``, ``musegadget/fileops.py``, the upstream ``LICENSE``
verbatim and a ``PROVENANCE.json`` naming the commit, every file copied and
its sha256. They live in :func:`bundled_path`, which is on ``sys.path`` by
default - a path inside the installed package, not a directory in a home.

The subset is deliberately partial, and what is missing is stated per part
rather than left to be discovered:

* ``executor`` is **not** bundled. ``executor.py`` imports
  ``musegadget.link_client`` at module level (``executor.py:41``), and the Link
  client's Noise stack needs ``cryptography`` and ``websockets``
  (``link_client.py:50-53``). Shipping it would make the SDK's crypto stack
  this artifact's runtime dependencies. The part reports ``stand-in``, device
  commands answer from this package's own :mod:`muse_core.device`, and a full
  checkout passed as ``--sdk-src`` upgrades it to ``real``.
* ``description`` is not bundled either: it *is* ``link_client``. Under the
  ``service`` transport the running ``musegadget`` service owns the Link
  session, so muse-core never builds one - the part reports ``stand-in`` with
  that reason (:mod:`muse_core.identity` registers the same payload itself).

A full checkout stays a **developer override**: ``--sdk-src PATH``, or the
deprecated ``MUSE_GADGET_SDK_SRC`` (:func:`muse_core.config.deprecated`), wins
over the bundle for every part in that process.

Each of the three is resolved here, once, and the resolution records the
branch it took *for that part*:

``real``
    the module imported from the chosen source.
``stand-in``
    it did not, and :attr:`Part.detail` names the reason (the exact failure
    when an import was tried, or who provides the part instead), so a green
    run cannot be green about a branch it did not take.

Nothing else in muse-core resolves these three, so a test that exercises the
SDK branch while the SDK is unavailable replaces :data:`ACTIVE` with a seam
whose parts are stand-ins -- the branch is a property of the seam, reported in
the pytest terminal summary, not an assumption the test makes.

:meth:`Sdk.verify` checks the claims against reality: a part that says
``real`` must be the module Python actually imported as
``musegadget.<name>``, and a part that says ``stand-in`` must not be that
module and must say why. A test that asserts on this fails if a future change
makes the seam claim a branch it did not take.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import sys
from dataclasses import dataclass, field
from typing import Any

REAL = "real"
STAND_IN = "stand-in"

#: The part name -> the SDK module that provides it.
MODULE_NAMES = {
    "executor": "musegadget.executor",
    "fileops": "musegadget.fileops",
    "description": "musegadget.link_client",
}

PART_NAMES = ("executor", "fileops", "description")



class SeamMismatch(RuntimeError):
    """A branch claim disagrees with what is actually loaded."""


def bundled_path() -> str:
    """The SDK subset this artifact ships: ``<muse_core>/_vendor``.

    Deliberately not a directory in a home directory and deliberately not
    configurable: a shipped app resolves its own copy the same way on every
    machine, with no environment variable to be unset or half-set.
    """
    return str(pathlib.Path(__file__).resolve().parent / "_vendor")


def developer_checkout() -> str:
    """The full SDK clone a developer passes as ``--sdk-src``.

    Not a default: shipped apps must never pick up a tree that happens to sit
    in somebody's home. Kept as a named value so the gate that checks the
    clone (``tests/test_surfaces.py``) and the flag's help text agree.
    """
    return os.path.expanduser("~/Code/muse-gadget-sdk/linux/src")


def source_path(explicit: str | os.PathLike[str] | None = None) -> str:
    """Where ``musegadget`` is imported from: the bundle, unless told otherwise.

    ``--sdk-src`` wins when given (a developer checkout; after `swarm-erj.34`
    the deprecated ``MUSE_GADGET_SDK_SRC`` is resolved in :mod:`muse_core.config`
    and arrives here as that flag). Otherwise it is :func:`bundled_path` -
    never an ambient tree, so what an app runs is not an accident of
    ``PYTHONPATH`` or of which home directory it is in.
    """
    if explicit:
        return os.path.expanduser(str(explicit))
    return bundled_path()


def provenance() -> dict:
    """The bundled subset's ``PROVENANCE.json``: upstream, commit, files, hashes."""
    path = pathlib.Path(bundled_path()) / "PROVENANCE.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256_of(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: Files in the bundle that are muse-core's, not upstream's. The marker makes
#: ``_vendor`` a package (otherwise a wheel ships the modules as loose data and
#: drops LICENSE and PROVENANCE.json with them); PROVENANCE.json is the record
#: itself. Neither is claimed to be upstream code, so neither is in ``copied``.
OUR_FILES = ("__init__.py", "PROVENANCE.json")


def bundle_problems() -> list[str]:
    """Every disagreement between the bundled files and their provenance.

    Empty means the subset is exactly what ``PROVENANCE.json`` says was copied
    from the pinned upstream commit: no file edited, added or removed in place.
    A test asserts this is empty, so a hand-patched vendor copy fails the suite
    instead of quietly shipping as "the SDK".
    """
    root = pathlib.Path(bundled_path())
    if not root.is_dir():
        return [f"no bundled SDK subset at {root}"]
    try:
        recorded = provenance()
    except (OSError, ValueError) as exc:
        return [f"{root / 'PROVENANCE.json'}: {exc}"]

    problems: list[str] = []
    expected: dict[str, str] = {}
    for entry in recorded.get("copied", []):
        expected[entry.get("path", "")] = entry.get("sha256", "")
    if not expected:
        problems.append(f"{root / 'PROVENANCE.json'}: names no copied files")
    license_file = recorded.get("license_file")
    if license_file and license_file not in expected:
        problems.append(f"{root / 'PROVENANCE.json'}: license_file "
                        f"{license_file!r} is not listed in copied")

    present = {path.relative_to(root).as_posix()
               for path in root.rglob("*")
               if path.is_file() and "__pycache__" not in path.parts}
    present -= set(OUR_FILES)  # muse-core's, not upstream's: never claimed as copied
    for missing in sorted(set(expected) - present):
        problems.append(f"bundled file missing: {missing}")
    for extra in sorted(present - set(expected)):
        problems.append(f"bundled file not in PROVENANCE.json: {extra}")
    for name, digest in sorted(expected.items()):
        path = root / name
        if not path.is_file():
            continue
        actual = _sha256_of(path)
        if actual != digest:
            problems.append(f"{name}: sha256 {actual} != PROVENANCE {digest}")
    return problems


#: Parts of the seam this artifact actually ships. Everything else is reported
#: ``stand-in`` with :data:`BUNDLE_REASONS` rather than discovered as an import
#: failure, because "we chose not to ship it" and "your machine is missing it"
#: are different facts and a user acts differently on each.
BUNDLED_PARTS = ("fileops",)

BUNDLE_REASONS = {
    "executor": (
        "not bundled: musegadget/executor.py imports musegadget.link_client at "
        "module level (executor.py:41), and the Link client needs the "
        "cryptography and websockets stack, so shipping executor would make the "
        "SDK's crypto stack this app's dependencies. Device commands answer "
        "from muse_core.device; --sdk-src with an SDK checkout gives the real "
        "musegadget.executor"),
    "description": (
        "not bundled: it is musegadget.link_client, whose Noise stack needs "
        "cryptography and websockets. Under --transport service the running "
        "musegadget service owns the Link session, so muse-core never builds "
        "one; --sdk-src with an SDK checkout gives the real DeviceDescription"),
}

#: Source paths this process put on ``sys.path`` itself. An explicit --sdk-src
#: must be able to take them back out, or a stale checkout would satisfy the
#: import while the flag appeared to be honoured.
_inserted: list[str] = []


def _forget_sdk_modules() -> None:
    """Drop ``musegadget`` from the import cache so a new path can be tried."""
    for name in [m for m in sys.modules
                 if m == "musegadget" or m.startswith("musegadget.")]:
        del sys.modules[name]


def _add_source_to_path(explicit: str | os.PathLike[str] | None = None) -> str:
    """Put the one SDK source on ``sys.path``: the flag, else the bundle.

    An explicit ``--sdk-src`` is authoritative and goes *first*. The bundle goes
    *last*, because it carries ``fileops`` only and a full ``musegadget`` package
    already installed in the environment (or earlier on ``PYTHONPATH``) must win
    the import - otherwise the direct ``real`` transport would lose
    ``link_client`` on exactly the machines that have the SDK.

    One source at a time. Every path this function added before is taken back out
    first, and the SDK modules are forgotten with it: leaving the previous tree on
    ``sys.path`` would let a later resolution import from a checkout it no longer
    reports, which is the shape of a lie :meth:`Part.verify` cannot detect.
    """
    src = source_path(explicit)
    took_back = False
    for added in list(_inserted):
        try:
            sys.path.remove(added)
            took_back = True
        except ValueError:
            pass
        _inserted.remove(added)
    if took_back or explicit:
        # The import cache can only disagree with the paths once they changed.
        _forget_sdk_modules()
    if src not in sys.path and os.path.isdir(os.path.join(src, "musegadget")):
        if explicit:
            sys.path.insert(0, src)
        else:
            sys.path.append(src)  # last: an installed full SDK outranks the subset
        _inserted.append(src)
    return src


def available() -> bool:
    """True when the *full* SDK is importable: the direct ``real`` transport's need.

    This is the live-Link question ("is ``musegadget.link_client`` installed?"),
    not the bundled-subset question. The subset carries ``fileops`` only, so a
    bundle on its own answers False here - correctly, because the direct
    transport opens the Link itself and the bundle does not contain it.
    """
    _add_source_to_path()
    try:
        import musegadget.link_client  # noqa: F401
    except Exception:
        return False
    return True


def _describe_failure(name: str, exc: BaseException) -> str:
    """Name the exact import failure and the missing distribution.

    Produces: ``real musegadget.executor unavailable (missing cryptography:
    ModuleNotFoundError: No module named 'cryptography'); ran against the
    stand-in`` -- so the operator knows what to install without a traceback.
    """
    missing = getattr(exc, "name", None)
    if isinstance(exc, ModuleNotFoundError) and missing:
        cause = f"missing {missing.split('.')[0]}: {type(exc).__name__}: {exc}"
    else:
        cause = f"{type(exc).__name__}: {exc}"
    return (f"real {MODULE_NAMES[name]} unavailable ({cause}); "
            "ran against the stand-in")


@dataclass
class Part:
    """One resolved SDK module and the branch its resolution took."""

    name: str
    impl: Any = None
    branch: str = STAND_IN
    detail: str = ""

    @property
    def present(self) -> bool:
        """True when this part has an implementation (real or stand-in)."""
        return self.impl is not None

    def _real_impl(self) -> Any:
        module = sys.modules.get(MODULE_NAMES[self.name])
        if self.name == "description":
            return getattr(module, "DeviceDescription", None)
        return module

    def verify(self) -> None:
        """Raise :class:`SeamMismatch` if the branch claim is not true."""
        real = self._real_impl()
        if self.branch == REAL:
            if self.impl is None or self.impl is not real:
                raise SeamMismatch(
                    f"part {self.name!r} claims the real "
                    f"{MODULE_NAMES[self.name]} but carries {self.impl!r}, "
                    f"which is not the module Python imported as "
                    f"{MODULE_NAMES[self.name]}")
        elif self.branch == STAND_IN:
            if self.impl is not None and self.impl is real:
                raise SeamMismatch(
                    f"part {self.name!r} claims a stand-in but carries the "
                    f"real {MODULE_NAMES[self.name]}")
            if not self.detail:
                raise SeamMismatch(
                    f"part {self.name!r} is a stand-in but does not say why")
        else:
            raise SeamMismatch(
                f"part {self.name!r} has unknown branch {self.branch!r}")

    def report(self) -> str:
        """Which branch this part took, and the reason when it is a stand-in."""
        if self.branch == REAL:
            return f"{self.name}: real {MODULE_NAMES[self.name]}"
        return f"{self.name}: stand-in — {self.detail}"


@dataclass
class Sdk:
    """The SDK surface muse-core resolved, part by part."""

    executor: Part
    fileops: Part
    description: Part
    source: str = ""
    _executor_instance: Any = field(default=None, init=False, repr=False,
                                    compare=False)

    def parts(self) -> tuple[Part, ...]:
        return (self.executor, self.fileops, self.description)

    def part(self, name: str) -> Part:
        for part in self.parts():
            if part.name == name:
                return part
        raise KeyError(name)

    def verify(self) -> None:
        for part in self.parts():
            part.verify()

    def reports(self) -> list[str]:
        return [part.report() for part in self.parts()]

    def summary(self) -> str:
        taken = ", ".join(f"{p.name}={p.branch}" for p in self.parts())
        return f"muse-core SDK seam: {taken}"

    def new_executor(self) -> Any:
        """A musegadget ``Executor`` for the current account (real branch only).

        The stand-in module's ``Executor.run`` takes the same explicit
        instance argument, so a placeholder keeps the call shape identical
        without inventing account machinery.
        """
        if self._executor_instance is None:
            self._executor_instance = (
                _real_executor() if self.executor.branch == REAL else object())
        return self._executor_instance


def _real_executor() -> Any:
    from musegadget import commands as gadget_commands
    from musegadget import config as gadget_config
    from musegadget.executor import Account, Executor

    return Executor(Account.current(),
                    gadget_commands.load(gadget_config.commands_dir()))


def _findable(name: str) -> bool:
    """True when some source on ``sys.path`` would provide this part.

    It separates two stand-ins that read alike and mean opposite things: *this
    artifact chose not to ship the module* (:data:`BUNDLE_REASONS`) and *the
    module is here but could not import* (:func:`_describe_failure`, which names
    the missing distribution). Only the second is the operator's to fix.
    """
    try:
        return importlib.util.find_spec(MODULE_NAMES[name]) is not None
    except (ImportError, ValueError):
        return False


def load(src: str | None = None) -> Sdk:
    """Resolve the three SDK parts once, recording each branch it took.

    Every part is attempted. The bundle carries ``fileops``; an SDK installed in
    the environment (or a ``--sdk-src`` checkout) may carry the rest, and where it
    does, that is the branch reported - the bundle never shadows a full package,
    which is why :func:`_add_source_to_path` appends it rather than prepending.

    A part that does not import is a ``stand-in`` whose detail says which case it
    is: not shipped with this artifact, or shipped and missing a dependency.
    """
    explicit = src is not None
    src = _add_source_to_path(src)
    resolved: dict[str, Part] = {}
    for name in PART_NAMES:
        try:
            if name == "description":
                from musegadget.link_client import DeviceDescription as impl
            else:
                impl = __import__(MODULE_NAMES[name], fromlist=["_"])
        except Exception as exc:  # ImportError, or a dependency failing inside
            present = explicit or name in BUNDLED_PARTS or _findable(name)
            resolved[name] = Part(
                name, None, STAND_IN,
                _describe_failure(name, exc) if present
                else BUNDLE_REASONS[name])
        else:
            resolved[name] = Part(name, impl, REAL, "")
    return Sdk(executor=resolved["executor"],
               fileops=resolved["fileops"],
               description=resolved["description"],
               source=src)


#: The resolution every part of muse-core consults. Tests replace this name.
ACTIVE = load()


def reload(src: str | os.PathLike[str] | None = None) -> Sdk:
    """Re-resolve the seam from ``src`` (the ``--sdk-src`` flag) into ACTIVE.

    The seam resolves at import, before a command line exists, so a process
    handed ``--sdk-src`` calls this once after parsing; tests call it to put
    the seam back. ``src`` is explicit here - it is never read from the
    environment, which is what makes the flag win.
    """
    global ACTIVE
    ACTIVE = load(src)
    return ACTIVE
