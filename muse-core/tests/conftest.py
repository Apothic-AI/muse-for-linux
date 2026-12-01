"""Shared fixtures, and the one place a run says which SDK branch it took.

The suite cannot choose the real branch by wishing it: the venv has no
``cryptography``, so ``musegadget.executor`` and ``musegadget.link_client`` do
not import and :mod:`muse_core.sdk` resolves those parts to a stand-in. Tests
that exercise the SDK code path use :func:`stand_in_sdk.seam`, which labels
itself, and :func:`pytest_terminal_summary` below prints every part's branch at
the end of each run — green or red — so a future green cannot hide which one
ran.
"""

import pytest

import stand_in_sdk
from muse_core import sdk as sdk_seam


@pytest.fixture
def seam(monkeypatch):
    """Make a labelled stand-in seam the active one for the test, and return it."""
    def use(**parts):
        resolved = stand_in_sdk.seam(**parts)
        resolved.verify()  # the seam's own claim == what is loaded
        monkeypatch.setattr(sdk_seam, "ACTIVE", resolved)
        return resolved

    return use


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Name the branch each SDK part took, in every run."""
    active = sdk_seam.ACTIVE
    terminalreporter.write_sep("=", "muse-core SDK seam (branch that ran)")
    terminalreporter.write_line(active.summary())
    for line in active.reports():
        terminalreporter.write_line("  " + line)
