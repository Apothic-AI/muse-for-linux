"""The seam must name the branch it took, and a false claim must fail.

The defect this covers: ``musegadget.executor`` and ``musegadget.link_client``
cannot be imported in ``~/.venvs/muse-core`` (``cryptography`` is absent), so
the SDK branches are exercised against ``tests/stand_in_sdk.py``. A suite that
passed without saying so would keep passing if the real SDK changed shape.

So: :meth:`muse_core.sdk.Sdk.verify` checks every part's branch claim against
what Python actually loaded, and these tests fail if a claim goes false.
"""

import re

import pytest

import stand_in_sdk
from muse_core import sdk as sdk_seam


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
            assert "stand-in" in line, line
            assert "unavailable" in line, line
            assert "ran against the stand-in" in line, line


def test_a_missing_real_module_names_the_import_and_the_package():
    """Where the venv lacks the SDK, the report says exactly what is missing."""
    part = sdk_seam.ACTIVE.executor
    if part.branch == sdk_seam.REAL:
        pytest.skip("real musegadget.executor imported here; nothing missing")

    assert part.detail.startswith(
        "real musegadget.executor unavailable (missing "), part.detail
    missing = re.search(r"unavailable \(missing ([A-Za-z0-9_.]+):", part.detail)
    assert missing, part.detail
    # Named for the operator, without needing a traceback.
    assert "No module named" in part.detail, part.detail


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
