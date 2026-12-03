"""Two builds of one package directory must not race (swarm-0oja).

The builder used to write build/ and src/*.egg-info into the tree it built, so two
concurrent builds of one checkout shared mutable state and the loser died with

    error: [Errno 17] File exists: build/bdist.linux-x86_64/wheel/muse_core-0.1.0.dist-info

That mode was measured to be irrelevant: forcing build isolation changed nothing, because
isolation moves where pip gets build REQUIREMENTS from, not where setuptools writes the
wheel. So the assertions here are about the TREE, not about a flag.

What is asserted, against a copy of this package so the repository is never written to:

* two concurrent builds of ONE directory both succeed;
* neither build leaves build/ or *.egg-info behind;
* both wheels carry the same members;
* a FAILED build leaves nothing behind either, and the next build from the same
  directory succeeds - the sticky failure measured on the caller side, where one
  contention event poisoned every later build in that process.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_artifact.py"


def package_copy(dest: Path) -> Path:
    """A buildable copy of this package, so a failure cannot damage the checkout."""
    pkg = dest / "package"
    pkg.mkdir(parents=True)
    shutil.copytree(ROOT / "src", pkg / "src")
    shutil.copy2(ROOT / "pyproject.toml", pkg / "pyproject.toml")
    return pkg


def build(pkg: Path, dist: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--dist", str(dist), "--package", str(pkg)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def wheel_members(dist: Path) -> list[str]:
    (wheel,) = dist.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        return sorted(archive.namelist())


def residue(pkg: Path) -> list[str]:
    """Build products left in the package directory - the shared state that raced."""
    left = [name for name in ("build", "dist") if (pkg / name).exists()]
    left += [str(path.relative_to(pkg)) for path in pkg.glob("src/*.egg-info")]
    return left


def test_two_concurrent_builds_of_one_directory_both_succeed(tmp_path: Path) -> None:
    pkg = package_copy(tmp_path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda n: build(pkg, tmp_path / f"dist{n}"), (1, 2)))

    failed = [
        (r.returncode, r.stdout[-600:], r.stderr[-600:]) for r in results if r.returncode != 0
    ]
    assert not failed, f"one of two concurrent builds failed: {failed}"

    assert wheel_members(tmp_path / "dist1") == wheel_members(tmp_path / "dist2")
    assert residue(pkg) == [], f"a successful build left build products in the tree: {residue(pkg)}"


def test_a_failed_build_leaves_the_tree_buildable(tmp_path: Path) -> None:
    pkg = package_copy(tmp_path)

    # A build that fails inside pip's metadata step, which is where setuptools has
    # already begun writing into the tree.
    (pkg / "pyproject.toml").write_text("[build-system\nrequires = [\n")
    bad = build(pkg, tmp_path / "distbad")
    assert bad.returncode != 0, "the deliberately broken package built successfully"
    assert residue(pkg) == [], f"the FAILED build left build products behind: {residue(pkg)}"

    # The same directory, repaired: a poisoned tree is what made one contention event
    # break every later build.
    shutil.copy2(ROOT / "pyproject.toml", pkg / "pyproject.toml")
    good = build(pkg, tmp_path / "distgood")
    assert good.returncode == 0, good.stdout[-600:] + good.stderr[-600:]
    assert residue(pkg) == []
