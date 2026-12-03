#!/usr/bin/env python3
"""Build the installable muse-core artifact and the manifest beside it.

The artifact is a wheel: one file the app can fetch, verify and install into its
own root (``docs/design/provisioning.md`` section 1.3). Beside it this writes
``manifest.json`` with the values a consumer checks *before* installing:

===============  ==========================================================
``version``      the version the installed package reports
``artifact``     the wheel's file name
``artifact_sha256``  sha256 of that exact file
``core_protocol``    the wire-protocol integer clients compare against
``requires_python``  as declared in the wheel
``dependencies``     exactly the ``Requires-Dist`` lines the wheel carries
===============  ==========================================================

The build is only a success if the wheel's own METADATA agrees with
``src/muse_core/version.py``: a manifest that disagrees with the package it
describes is worse than no artifact at all.

Stdlib only; it shells out to pip for the build. Usage:

    python3 scripts/build_artifact.py [--dist DIR] [--package DIR]

Exit 0 on success with one JSON line on stdout; non-zero, with the reason on
stderr, otherwise.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import sysconfig
import zipfile
from email.parser import HeaderParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGE_DIR = HERE.parent  # muse-core/


def read_literal(path: Path, name: str):
    """A module-level string/int literal, read without importing the package."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if any(getattr(target, "id", None) == name for target in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit(f"{path}: no module-level {name} = ... found")


def _has_build_tools(python: str) -> bool:
    try:
        result = subprocess.run(
            [python, "-c", "import setuptools, wheel"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def find_builder() -> tuple[str, bool]:
    """An interpreter that can build, and whether pip needs isolation.

    Prefers an interpreter that already has setuptools and wheel, so a build
    works with no network. Otherwise falls back to the current interpreter with
    pip's normal isolated build, which fetches the build requirements.
    """
    candidates = [sys.executable, shutil.which("python3"), "/usr/bin/python3",
                  sysconfig.get_config_var("installed_base") and
                  os.path.join(sysconfig.get_config_var("installed_base"), "bin/python3")]
    tried = []
    for candidate in candidates:
        if not candidate or candidate in tried:
            continue
        tried.append(candidate)
        if os.path.exists(candidate) and _has_build_tools(candidate):
            return candidate, False
    return sys.executable, True


def build_wheel(package_dir: Path, dist_dir: Path) -> Path:
    python, isolate = find_builder()
    dist_dir.mkdir(parents=True, exist_ok=True)
    before = set(dist_dir.glob("*.whl"))
    argv = [python, "-m", "pip", "wheel", "--no-deps",
            "--wheel-dir", str(dist_dir)]
    if not isolate:
        argv.append("--no-build-isolation")
    argv.append(str(package_dir))
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(
            "build failed.\n"
            f"  command: {' '.join(argv)}\n"
            f"  builder: {python} "
            f"({'with' if isolate else 'without'} build isolation)\n"
            f"  pip said:\n{result.stdout[-3000:]}{result.stderr[-3000:]}")
    produced = sorted(set(dist_dir.glob("*.whl")) - before)
    if len(produced) != 1:
        raise SystemExit(
            f"expected exactly one new wheel in {dist_dir}, found {produced}")
    return produced[0]


def build_wheel_in_a_copy(package_dir: Path, dist_dir: Path) -> Path:
    """Build the wheel in a private copy, so the checkout is never written to.

    setuptools creates build/ and src/*.egg-info inside the tree it builds, and it
    does so WITH build isolation as well as without it (measured: both modes leave
    them behind after a clean checkout). Those two directories are therefore shared
    mutable state: two builds of one checkout race in them, and the loser dies with
    "[Errno 17] File exists: build/bdist.../muse_core-0.1.0.dist-info". Copying the
    tree first gives each build its own directory, which the temporary directory
    removes again - so a successful build leaves the checkout exactly as it found it.
    """
    with tempfile.TemporaryDirectory(prefix="muse-core-build-") as tmp:
        work = Path(tmp) / "package"
        shutil.copytree(
            package_dir,
            work,
            symlinks=True,
            ignore=shutil.ignore_patterns(
                ".git", "build", "dist", "*.egg-info", "__pycache__", ".venv"
            ),
        )
        return build_wheel(work, dist_dir)


def wheel_text(wheel: Path, suffix: str) -> str:
    with zipfile.ZipFile(wheel) as archive:
        matches = [n for n in archive.namelist() if n.endswith(suffix)]
        if len(matches) != 1:
            raise SystemExit(
                f"{wheel.name}: expected one {suffix}, found {matches}")
        return archive.read(matches[0]).decode("utf-8")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_for(wheel: Path, version: str, protocol: int) -> dict:
    metadata = HeaderParser().parsestr(wheel_text(wheel, ".dist-info/METADATA"))
    name = (metadata.get("Name") or "").strip()
    wheel_version = (metadata.get("Version") or "").strip()
    if name != "muse-core":
        raise SystemExit(f"{wheel.name}: METADATA name is {name!r}, not 'muse-core'")
    if wheel_version != version:
        raise SystemExit(
            f"{wheel.name}: METADATA version {wheel_version!r} disagrees with "
            f"src/muse_core/version.py __version__ {version!r} - the artifact "
            f"would report a version it does not contain")
    entry_points = wheel_text(wheel, ".dist-info/entry_points.txt")
    if "muse-core = muse_core.__main__:main" not in entry_points:
        raise SystemExit(
            f"{wheel.name}: no muse-core console script pointing at "
            f"muse_core.__main__:main; entry_points.txt was:\n{entry_points}")
    return {
        "name": name,
        "version": wheel_version,
        "core_protocol": int(protocol),
        "artifact": wheel.name,
        "artifact_sha256": sha256_of(wheel),
        "source_commit": source_commit(),
        # The commit this artifact was built from, so a version directory can be
        # named <version>-<sha8> after content rather than after a build (a
        # rebuilt wheel is not byte-reproducible, so artifact_sha256 identifies
        # one build, not one commit). "-dirty" is appended when the tree had
        # uncommitted changes, because that artifact is not that commit.
        "requires_python": (metadata.get("Requires-Python") or "").strip() or None,
        "dependencies": [line.strip() for line in
                         (metadata.get_all("Requires-Dist") or [])],
    }


def source_commit() -> str | None:
    """The commit this artifact came from, or None when there is no git tree.

    A consumer names install directories after this (docs/design/
    managed-core-seam.md), so it is recorded as the commit plus "-dirty" when
    the tree was modified - a dirty artifact is not that commit, and a name
    that says otherwise is a small lie in a permanent place.
    """
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=PACKAGE_DIR,
                              capture_output=True, text=True, check=True)
        sha = head.stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            return None
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."],
                               cwd=PACKAGE_DIR,
                               capture_output=True, text=True, check=True)
        return sha + "-dirty" if dirty.stdout.strip() else sha
    except (OSError, subprocess.CalledProcessError):
        return None


def write_manifest(manifest: dict, dist_dir: Path) -> Path:
    path = dist_dir / "manifest.json"
    handle, tmp_name = tempfile.mkstemp(dir=dist_dir, prefix=".manifest-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    os.chmod(path, 0o644)  # world-readable: it is published beside the wheel
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dist", type=Path, default=PACKAGE_DIR / "dist",
                        help="where to write the wheel and manifest.json")
    parser.add_argument("--package", type=Path, default=PACKAGE_DIR,
                        help="the muse-core package directory to build")
    args = parser.parse_args(argv)

    version = read_literal(args.package / "src/muse_core/version.py", "__version__")
    protocol = read_literal(args.package / "src/muse_core/version.py", "CORE_PROTOCOL")

    wheel = build_wheel_in_a_copy(args.package, args.dist)
    manifest = manifest_for(wheel, version, protocol)
    manifest["builder"] = find_builder()[0]
    path = write_manifest(manifest, args.dist)

    print(json.dumps({"manifest": str(path), **manifest}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())