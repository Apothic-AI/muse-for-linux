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
**contains** the subset it must have: ``musegadget/__init__.py``,
``musegadget/fileops.py``, the Link client (``link_client.py``) with the Noise
stack it imports - ``tls.py``, ``muse_api.py``, ``server_hosts.py``,
``streaming.py``, ``identity.py`` and ``noise/`` - the upstream ``LICENSE``
verbatim and a ``PROVENANCE.json`` naming the commit, every file copied and
its sha256. They live in :func:`bundled_path`, which is on ``sys.path`` by
default - a path inside the installed package, not a directory in a home.

``cryptography`` and ``websockets`` are declared runtime dependencies of this
package (swarm-q9vd): the bundled Link client imports them, so the wheel carries
them and an installed core can open the deterministic history read with no SDK
checkout, no venv and no network on first use.

The subset is deliberately partial, and what is missing is stated per part
rather than left to be discovered:

* ``executor`` is bundled with **one named patch** (``swarm-erj.76``): upstream
  ``executor.py`` imports ``musegadget.link_client`` at module level
  (``executor.py:41``), and the Link client's Noise stack needs ``cryptography``
  and ``websockets`` (``link_client.py:50-53``). The patch moves that import
  into ``Executor.specs`` (its only user) and changes nothing else, so
  ``Executor.run`` - all that :mod:`muse_core.device` calls - needs no crypto
  stack. The part reports ``real`` and carries the patch as a
  :class:`Patch`; ``PROVENANCE.json`` records the upstream digest, the patched
  digest and the diff, and :meth:`Part.verify` recomputes both. A bundled file
  that differs from what the patch says cannot be claimed ``real``.
* ``description`` is bundled too (swarm-q9vd): it *is* ``link_client``, and
  before this change the release artifact could not import it at all, so every
  resume degraded to the live buffer (``UNAVAILABLE: ... needs the full
  musegadget SDK``). The ordinary chat path still uses the service transport,
  but :mod:`muse_core.history` opens its own unregistered direct-Link session
  for the deterministic read, which is the whole reason the client ships.

A full checkout stays a **developer override**: ``--sdk-src PATH``, or the
deprecated ``MUSE_GADGET_SDK_SRC`` (:func:`muse_core.config.deprecated`), wins
over the bundle for every part in that process.

Each of the three is resolved here, once, and the resolution records the
branch it took *for that part*:

``real``
    the module imported from the chosen source. When that source is this
    artifact's ``_vendor``, any modification is a named :class:`Patch` the
    provenance records, and verification replays it against the bytes.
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
import re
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
    "voice": "musegadget.voice_call",
}

PART_NAMES = ("executor", "fileops", "description", "voice")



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


#: The grammar of a ``not_copied`` key, which is what makes the record
#: auditable. A key is a comma-separated list of paths, each relative to the
#: directory that holds ``musegadget/`` (one level above
#: ``upstream_subdirectory``), so an auditor can resolve every one against the
#: upstream tree. A token containing a ``/`` is a path - a trailing ``/`` means
#: every file beneath it - and a bare token is a sibling of the previous token's
#: directory. Anything else is prose, and prose cannot be diffed: the gate in
#: ``tests/test_bundled_sdk.py`` reads the record through this function and
#: refuses a token it cannot place.
def not_copied_paths(record: dict | None = None) -> list[str]:
    """Every upstream path ``not_copied`` declares, in declaration order.

    A directory token is returned exactly as written, trailing ``/`` included:
    expanding it is the caller's job, against the tree the caller measured,
    because this function has no upstream to look at and a name it expanded by
    itself would be a guess presented as a measurement.
    """
    declared = (provenance() if record is None else record).get("not_copied") or {}
    if not isinstance(declared, dict):
        raise ValueError("not_copied must be a mapping of path list -> why")

    paths: list[str] = []
    for key in declared:
        if not isinstance(key, str):
            raise ValueError(f"not_copied key {key!r} is not text")
        directory = None
        for token in key.split(","):
            token = token.strip()
            if not token:
                raise ValueError(f"{key!r}: empty path in the list")
            if any(ch.isspace() for ch in token):
                raise ValueError(f"{key!r}: {token!r} is prose, not a path")
            if "*" in token or "?" in token:
                raise ValueError(f"{key!r}: {token!r} is a glob, not a path")
            segments = token.rstrip("/").split("/")
            if len(segments) > 1:
                # ``musegadget/noise/`` and ``musegadget/data/x``: rooted at the
                # base, so they resolve on their own.
                path = token
            else:
                # ``server_hosts.py`` and ``noise/``: a sibling of the previous
                # token's directory, which is how a grouped entry stays short.
                if directory is None:
                    raise ValueError(
                        f"{key!r}: {token!r} names no directory to be a "
                        "sibling of, so it cannot be resolved upstream")
                path = directory + "/" + token
            directory = path.rstrip("/").rsplit("/", 1)[0]
            if path not in paths:
                paths.append(path)
    return paths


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
    for entry in recorded.get("modifications", []):
        # A modified file is a shipped file too; its recorded hash is the
        # patched copy's, and Patch.verify replays the diff against upstream.
        path = entry.get("path", "")
        if path in expected:
            problems.append(f"{root / 'PROVENANCE.json'}: {path!r} is both "
                            "copied and modified")
        expected[path] = entry.get("sha256", "")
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
    # An omission the bundle actually carries is a contradiction, not a
    # conservative note: it makes every reader of ``not_copied`` wrong at once.
    try:
        declared = not_copied_paths(recorded)
    except ValueError as exc:
        problems.append(f"{root / 'PROVENANCE.json'}: not_copied: {exc}")
        declared = []
    for path in declared:
        if path.endswith("/"):
            carried = sorted(name for name in present if name.startswith(path))
        else:
            carried = [path] if path in present else []
        if carried:
            problems.append(
                f"{root / 'PROVENANCE.json'}: {path!r} is declared not copied, "
                f"but the bundle carries {carried}")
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
BUNDLED_PARTS = ("executor", "fileops", "description", "voice")

#: Every part is bundled now, so there is no "this artifact chose not to ship
#: it" reason left to report. Kept as a named value because :func:`load` reads
#: it for a part that is neither bundled nor importable; an empty mapping is the
#: honest statement of that, and the fallback below still names the part rather
#: than passing a silent stand-in.
BUNDLE_REASONS: dict[str, str] = {}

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
    *last*, so a full ``musegadget`` package already installed in the environment
    (or earlier on ``PYTHONPATH``) outranks this artifact's subset: a developer's
    checkout must win, and the subset is the fallback that makes a shipped app
    work with no checkout at all.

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
    """True when the Link client imports: the direct ``real`` transport's need.

    This is the live-Link question ("is ``musegadget.link_client`` installed?").
    Since swarm-q9vd the artifact's own ``_vendor`` carries the Link client, so
    an installed copy answers True - which is what lets the deterministic
    history read work with no SDK checkout.

    True here does not yet mean a *connect* would work: ``link_client`` imports
    ``websockets`` lazily, inside the connect path, so a tree that shipped
    without it would still answer True. :func:`muse_core.history.capability` is
    the check that also proves the connect stack, and the release gate runs it.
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


@dataclass(frozen=True)
class Patch:
    """One named modification of a bundled upstream file.

    ``PROVENANCE.json`` records the upstream digest, the patched digest and the
    unified diff between them. Keeping the patch an object rather than a caveat
    is what lets ``real`` stay exactly two values while still saying what
    shipped: a part that carries a patch can only pass :meth:`Part.verify` if
    the shipped bytes are that patch applied to the upstream bytes, so an
    undocumented edit cannot ride along as ``real``.
    """

    path: str
    upstream_sha256: str
    sha256: str
    summary: str
    text: str

    @property
    def patch_sha256(self) -> str:
        """The digest of the diff itself, so the recorded patch cannot drift."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def verify(self, data: bytes) -> None:
        """Raise :class:`SeamMismatch` unless ``data`` is exactly this patch."""
        actual = hashlib.sha256(data).hexdigest()
        if actual != self.sha256:
            raise SeamMismatch(
                f"{self.path} is sha256 {actual}, not the patched {self.sha256} "
                "PROVENANCE.json records: the file was edited after its patch "
                "was named")
        try:
            restored = reverse_apply(data, self.text)
        except ValueError as exc:
            raise SeamMismatch(
                f"{self.path}: the recorded patch does not apply in reverse "
                f"({exc})") from None
        restored_sha = hashlib.sha256(restored).hexdigest()
        if restored_sha != self.upstream_sha256:
            raise SeamMismatch(
                f"{self.path}: reversing the recorded patch gives sha256 "
                f"{restored_sha}, not the upstream {self.upstream_sha256}")


_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _hunks(patch: str) -> list[dict]:
    """Split a unified diff into hunks with their before/after lines."""
    hunks: list[dict] = []
    current: dict | None = None
    for line in patch.splitlines(keepends=True):
        header = _HUNK_HEADER.match(line)
        if header:
            current = {
                "old_len": int(header.group(2) or "1"),
                "new_start": int(header.group(3)),
                "new_len": int(header.group(4) or "1"),
                "before": [],
                "after": [],
            }
            hunks.append(current)
            continue
        if current is None:
            continue  # the ---/+++ file headers
        if line.startswith("+"):
            current["after"].append(line[1:])
        elif line.startswith("-"):
            current["before"].append(line[1:])
        elif line.startswith(" "):
            current["before"].append(line[1:])
            current["after"].append(line[1:])
        elif line.startswith("\\"):
            continue  # "\ No newline at end of file"
        else:
            raise ValueError(f"unexpected patch line: {line!r}")
    if not hunks:
        raise ValueError("the patch has no hunks")
    for hunk in hunks:
        if len(hunk["before"]) != hunk["old_len"]:
            raise ValueError(
                f"hunk at +{hunk['new_start']} declares {hunk['old_len']} old "
                f"lines but carries {len(hunk['before'])}")
        if len(hunk["after"]) != hunk["new_len"]:
            raise ValueError(
                f"hunk at +{hunk['new_start']} declares {hunk['new_len']} new "
                f"lines but carries {len(hunk['after'])}")
    return hunks


def reverse_apply(data: bytes, patch: str) -> bytes:
    """Undo a unified diff on ``data``, or raise ``ValueError``.

    Strict on purpose: every hunk must match the file exactly where its header
    says and hunks must be in order, so "this patch is the only difference" is
    a property of the bytes rather than a claim in a comment.
    """
    lines = data.decode("utf-8").splitlines(keepends=True)
    restored: list[str] = []
    cursor = 0
    for hunk in _hunks(patch):
        start = hunk["new_start"] - 1
        if start < cursor:
            raise ValueError("hunks overlap or are out of order")
        if start + len(hunk["after"]) > len(lines):
            raise ValueError("a hunk runs past the end of the file")
        restored.extend(lines[cursor:start])
        if lines[start:start + len(hunk["after"])] != hunk["after"]:
            raise ValueError(f"the hunk at line {hunk['new_start']} does not match")
        restored.extend(hunk["before"])
        cursor = start + len(hunk["after"])
    restored.extend(lines[cursor:])
    return "".join(restored).encode("utf-8")


def _provenance_entry(relative_path: str) -> dict | None:
    """The provenance record for one bundled file, copied or modified."""
    try:
        record = provenance()
    except (OSError, ValueError):
        return None
    for key in ("modifications", "copied"):
        for entry in record.get(key, []):
            if entry.get("path") == relative_path:
                return entry
    return None


def provenance_patches(relative_path: str) -> tuple[Patch, ...]:
    """Every named patch ``PROVENANCE.json`` records for one bundled file."""
    try:
        record = provenance()
    except (OSError, ValueError):
        return ()
    patches = []
    for entry in record.get("modifications", []):
        if entry.get("path") != relative_path:
            continue
        patches.append(Patch(
            path=entry.get("path", ""),
            upstream_sha256=entry.get("upstream_sha256", ""),
            sha256=entry.get("sha256", ""),
            summary=entry.get("summary", ""),
            text=entry.get("patch", ""),
        ))
    return tuple(patches)


def _bundled_location(name: str) -> tuple[pathlib.Path, str] | None:
    """The file and bundle-relative path a part resolved to, inside ``_vendor``."""
    module = sys.modules.get(MODULE_NAMES[name])
    location = getattr(module, "__file__", None)
    if not location:
        return None
    root = pathlib.Path(bundled_path()).resolve()
    path = pathlib.Path(location).resolve()
    if root not in path.parents:
        return None
    return path, path.relative_to(root).as_posix()


@dataclass
class Part:
    """One resolved SDK module and the branch its resolution took."""

    name: str
    impl: Any = None
    branch: str = STAND_IN
    detail: str = ""
    patches: tuple[Patch, ...] = ()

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
            bundled = _bundled_location(self.name)
            if bundled is not None:
                path, relative = bundled
                entry = _provenance_entry(relative)
                if entry is None:
                    raise SeamMismatch(
                        f"part {self.name!r} is the bundled {relative}, which "
                        "PROVENANCE.json does not name")
                data = path.read_bytes()
                actual = hashlib.sha256(data).hexdigest()
                if actual != entry.get("sha256"):
                    raise SeamMismatch(
                        f"part {self.name!r} is the bundled {relative}, whose "
                        f"sha256 {actual} is not the {entry.get('sha256')} "
                        "PROVENANCE.json records: it was patched silently")
                expected = provenance_patches(relative)
                if tuple(p.path for p in self.patches) != tuple(
                        p.path for p in expected):
                    raise SeamMismatch(
                        f"part {self.name!r} carries patches "
                        f"{[p.path for p in self.patches]}, but "
                        f"PROVENANCE.json names {[p.path for p in expected]}")
                for patch in self.patches:
                    patch.verify(data)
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
        """Which branch this part took, the patch it carries, or why a stand-in."""
        if self.branch == REAL:
            if self.patches:
                named = "; ".join(f"{p.path}: {p.summary}" for p in self.patches)
                return (f"{self.name}: real {MODULE_NAMES[self.name]} "
                        f"(patched — {named})")
            return f"{self.name}: real {MODULE_NAMES[self.name]}"
        return f"{self.name}: stand-in — {self.detail}"


@dataclass
class Sdk:
    """The SDK surface muse-core resolved, part by part."""

    executor: Part
    fileops: Part
    description: Part
    voice: Part = None  # type: ignore[assignment]
    source: str = ""
    _executor_instance: Any = field(default=None, init=False, repr=False,
                                    compare=False)

    def parts(self) -> tuple[Part, ...]:
        return tuple(part for part in
                     (self.executor, self.fileops, self.description, self.voice)
                     if part is not None)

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
                else BUNDLE_REASONS.get(name, f"not bundled: {name}"))
        else:
            patches: tuple[Patch, ...] = ()
            bundled = _bundled_location(name)
            if bundled is not None:
                patches = provenance_patches(bundled[1])
            resolved[name] = Part(name, impl, REAL, "", patches)
    return Sdk(executor=resolved["executor"],
               fileops=resolved["fileops"],
               description=resolved["description"],
               voice=resolved["voice"],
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
