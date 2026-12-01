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

The package is optional: it lives in a clone of
``facebookincubator/muse-gadget-sdk`` (``linux/src``, overridable with
``MUSE_GADGET_SDK_SRC``) and its modules need dependencies this venv may not
have. Each of the three is resolved here, once, and the resolution records the
branch it took *for that part*:

``real``
    the module imported from the real package.
``stand-in``
    it did not, and :attr:`Part.detail` names the exact failure and the
    missing distribution, so a green run cannot be green about a branch it did
    not take.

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

import os
import sys
from dataclasses import dataclass, field
from typing import Any

from .config import deprecated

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


def source_path(explicit: str | os.PathLike[str] | None = None) -> str:
    """Where the musegadget package is expected (its clone's ``src`` dir).

    ``--sdk-src`` wins when given. Otherwise the deprecated
    ``MUSE_GADGET_SDK_SRC`` still works (with one stderr warning from
    :func:`muse_core.config.deprecated`), then a developer checkout.
    """
    if explicit:
        return os.path.expanduser(str(explicit))
    return deprecated("MUSE_GADGET_SDK_SRC") or os.path.expanduser(
        "~/Code/muse-gadget-sdk/linux/src")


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
    src = source_path(explicit)
    if explicit:
        # An explicit source is authoritative: forget every SDK module already
        # imported and every path this process added, so a tree that cannot
        # satisfy the import degrades to a labelled stand-in instead of quietly
        # falling back to a different checkout.
        _forget_sdk_modules()
        for added in list(_inserted):
            try:
                sys.path.remove(added)
            except ValueError:
                pass
            _inserted.remove(added)
    if src not in sys.path and os.path.isdir(os.path.join(src, "musegadget")):
        sys.path.insert(0, src)
        _inserted.append(src)
    return src


def available() -> bool:
    """True when the ``musegadget`` package itself imports from that clone.

    This is the live-Link question ("is the SDK installed at all?"), not the
    per-part branch question -- ``executor`` can fail while the package imports.
    """
    _add_source_to_path()
    try:
        import musegadget  # noqa: F401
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


def load(src: str | None = None) -> Sdk:
    """Resolve the three SDK parts once, recording each branch it took."""
    src = _add_source_to_path(src)
    resolved: dict[str, Part] = {}
    for name in PART_NAMES:
        try:
            if name == "description":
                from musegadget.link_client import DeviceDescription as impl
            else:
                impl = __import__(MODULE_NAMES[name], fromlist=["_"])
        except Exception as exc:  # ImportError, or a dependency failing inside
            resolved[name] = Part(name, None, STAND_IN,
                                  _describe_failure(name, exc))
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
