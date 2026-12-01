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
from muse_core.mockstore import ENV_STATE_DIR


@pytest.fixture(autouse=True)
def mock_state_dir(monkeypatch, tmp_path):
    """Give every test its own mock chat state dir.

    Mock chats are durable by design, so the default state dir is a *user*
    directory — shared, and therefore a channel between runs: without this
    fixture the suite would leave mock chats in ``~/.local/state``, and one
    test's chat could be found by the next run's ``exists()``. Each test gets a
    fresh tmp dir instead. A test that needs one chat in two transports points
    both at the same path inside that tmp dir, which is how the restart test
    proves durability without sharing anything across tests.
    """
    state = tmp_path / "mock-link-state"
    monkeypatch.setenv(ENV_STATE_DIR, str(state))
    return state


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
