"""The seam must name the branch it took, and a false claim must fail.

The defect this covers: musegadget.executor and musegadget.link_client cannot
always be imported. A suite that ran the device path against
tests/stand_in_sdk.py without saying so would keep passing if the real SDK
changed shape.

Since swarm-erj.43 the artifact ships part of the SDK itself
(musegadget/fileops.py under muse_core/_vendor), so there are two kinds of
stand-in and they are not the same fact: a module this artifact chose not to
bundle, and a module that is present but could not import. The report has to
say which, because only the second is something the operator can fix by
installing a dependency - and both must be claims verify() agrees with.
"""

import sys

import pytest

import stand_in_sdk
from muse_core import sdk as sdk_seam


@pytest.fixture
def sandbox():
    """Put sys.path and the musegadget modules back, whatever a test resolved."""
    saved_path = list(sys.path)
    saved_inserted = list(sdk_seam._inserted)
    saved_active = sdk_seam.ACTIVE
    saved_modules = {name: module for name, module in sys.modules.items()
                     if name == "musegadget" or name.startswith("musegadget.")}
    yield
    sys.path[:] = saved_path
    sdk_seam._inserted[:] = saved_inserted
    sdk_seam.ACTIVE = saved_active
    for name in [n for n in sys.modules
                 if n == "musegadget" or n.startswith("musegadget.")]:
        del sys.modules[name]
    sys.modules.update(saved_modules)


def test_the_active_seam_names_its_branch():
    seam = sdk_seam.ACTIVE
    seam.verify()  # the claim matches reality, or this raises

    summary = seam.summary()
    assert summary.startswith("muse-core SDK seam:")
    for part in seam.parts():
        assert f"{part.name}={part.branch}" in summary, summary

    for part, line in zip(seam.parts(), seam.reports()):
        assert line.startswith(f"{part.name}: "), line
        if part.branch == sdk_seam.REAL:
            assert f"real {sdk_seam.MODULE_NAMES[part.name]}" in line, line
        else:
            # A stand-in always says why; which kind of why is the next test.
            assert line.startswith(part.name + ": stand-in"), line
            assert part.detail, line


def test_a_chosen_stand_in_says_it_was_a_choice_and_not_a_broken_install():
    """Two stand-ins read alike and mean opposite things; the report separates them."""
    # A stand-in reason this build can still produce: the bundle carries every
    # part now, so the split being tested is "chosen" vs "broken", not a
    # particular part's fate.
    reason = ("not bundled: this build ships a reduced subset; --sdk-src with "
              "an SDK checkout gives the real module")
    part = sdk_seam.Part("description", None, sdk_seam.STAND_IN, reason)
    line = part.report()

    assert "not bundled" in line, line
    assert "--sdk-src" in line, line      # the way to get the real thing
    assert "unavailable" not in line, line


def test_a_real_part_that_ships_a_patch_names_it_in_its_report():
    """``real`` stays two values; the patch is an object, not a caveat."""
    part = sdk_seam.ACTIVE.executor
    assert part.branch == sdk_seam.REAL, part.detail
    assert [p.path for p in part.patches] == ["musegadget/executor.py"]

    line = part.report()
    assert line.startswith("executor: real musegadget.executor"), line
    assert "patched" in line, line
    assert "musegadget/executor.py" in line, line


def test_a_present_module_that_cannot_import_names_the_distribution(
        sandbox, tmp_path):
    """A checkout whose tree needs an absent wheel: the reason names that wheel."""
    package = tmp_path / "checkout" / "musegadget"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        chr(95) * 2 + "version" + chr(95) * 2 + " = " + chr(34) + "9.9.9"
        + chr(34) + chr(10),
        encoding="utf-8")
    (package / "fileops.py").write_text("MAX_CHUNK_BYTES = 1" + chr(10),
                                        encoding="utf-8")
    for name in ("executor.py", "link_client.py"):
        (package / name).write_text("import no_such_distribution_xyz" + chr(10),
                                     encoding="utf-8")

    resolved = sdk_seam.load(str(tmp_path / "checkout"))

    # One part failing does not take the part beside it down.
    assert resolved.fileops.branch == sdk_seam.REAL

    detail = resolved.executor.detail
    assert detail.startswith(
        "real musegadget.executor unavailable (missing "
        "no_such_distribution_xyz:"), detail
    assert "No module named" in detail, detail
    assert "ran against the stand-in" in detail, detail

    # A labelled stand-in is a true claim, not a failure.
    resolved.verify()


def test_a_stand_in_claiming_the_real_sdk_is_rejected():
    """The red proof, kept as a test: force the claim, verification fails."""
    forged = stand_in_sdk.seam(executor=True)
    forged.executor.branch = sdk_seam.REAL  # stand-in module, real-SDK claim
    with pytest.raises(sdk_seam.SeamMismatch):
        forged.verify()


def test_a_real_module_claiming_to_be_a_stand_in_is_rejected():
    """Underclaiming is a lie too: it would hide that the real branch ran."""
    real_part = sdk_seam.ACTIVE.fileops
    if real_part.branch != sdk_seam.REAL:
        pytest.skip("musegadget.fileops did not import here")
    forged = sdk_seam.Part("fileops", real_part.impl, sdk_seam.STAND_IN,
                           "pretending to be a stand-in")
    with pytest.raises(sdk_seam.SeamMismatch):
        forged.verify()
