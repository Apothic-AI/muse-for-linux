"""The stand-in for the optional musegadget SDK, in one place.

Under ``~/.venvs/muse-core`` the real modules cannot all be imported:

=============================  ==========================================
``musegadget.executor``        ``ModuleNotFoundError: No module named
                               'cryptography'``
``musegadget.link_client``     ``ModuleNotFoundError: No module named
                               'cryptography'``
``musegadget.fileops``         imports (no cryptography dependency)
=============================  ==========================================

:mod:`muse_core.sdk` records those facts per part at import time. Tests that
exercise the SDK code path therefore run against the shapes below: they mirror
``musegadget/executor.py``, ``musegadget/fileops.py`` and
``musegadget/link_client.DeviceDescription`` closely enough for the call
shapes and the reply keys to be the real ones. Every part built here is
labelled ``stand-in`` in the seam, whose ``detail`` carries the real failure —
nothing here claims to be the real SDK.
"""

import base64
from dataclasses import dataclass
from typing import ClassVar

from muse_core import identity as identity_module
from muse_core import sdk as sdk_seam

#: Appears in test ids, so a pytest run says which modules backed the SDK path.
BRANCH_LABEL = "stand-in-modules"

FAKE_HEALTH = {
    "version": "9.9.9",
    "hostname": "fake-host",
    "uptime_s": 1,
    "load": [0.0, 0.0, 0.0],
    "memory_mb": {"total": 1024, "available": 512},
    "disk_gb": {"total": 1.0, "free": 1.0},
    "temperature_c": 40.0,
}


class Executor:
    """Mirrors musegadget.executor.Executor.run's instance-call shape."""

    def run(self, command, params, timeout_ms=None):
        return {"ok": True, "payload": {
            "stdout": "fake sdk\n", "stderr": "", "exit_code": 0,
            "timed_out": False, "truncated": False, "duration_ms": 1}}


class ExecutorModule:
    Executor = Executor

    @staticmethod
    def device_health():
        return dict(FAKE_HEALTH)


class FileopsModule:
    """Mirrors musegadget.fileops.read / .write return shapes."""

    @staticmethod
    def read(request):
        data = b"fake sdk bytes"
        return {"path": request["path"], "size": len(data),
                "offset": 0, "next_offset": len(data), "eof": True,
                "data_b64": base64.b64encode(data).decode()}

    @staticmethod
    def write(request):
        if request.get("final"):
            return {"path": request["path"], "size": 3,
                    "sha256": "0" * 64, "complete": True}
        return {"path": request["path"], "received": 3, "complete": False}


@dataclass
class Description:
    """Mirrors musegadget.link_client.DeviceDescription, field for field."""

    node_id: str
    display_name: str
    version: str
    commands: dict
    model_id: str = identity_module.MODEL_ID
    model_name: str = identity_module.MODEL_NAME
    guide: str | None = None

    #: Every instance built, so a test can tell the SDK branch ran without
    #: each test inspecting types. Class-level, reset in the test that counts.
    constructed: ClassVar[list] = []

    def __post_init__(self) -> None:
        identity_module.check_identity(self.model_id, self.model_name, self.guide)
        Description.constructed.append(self)

    def register_params(self) -> dict:
        commands = dict(self.commands)
        if self.guide is not None:
            commands[identity_module.GUIDE_COMMAND] = identity_module.GUIDE_SPEC
        return {
            "node_id": self.node_id,
            "display_name": self.display_name,
            "platform": "linux",
            "version": self.version,
            "device_family": identity_module.DEVICE_FAMILY,
            "model_id": self.model_id,
            "metadata": {"model_name": self.model_name},
            "is_wakeup_supported": False,
            "commands_v2": commands,
        }

    @classmethod
    def reset(cls) -> None:
        """Forget every instance built so far, so a test can count its own."""
        cls.constructed.clear()


def _why(name: str) -> str:
    """Why the real module is not the one this test runs against."""
    active = sdk_seam.ACTIVE.part(name)
    if active.branch == sdk_seam.STAND_IN:
        return active.detail
    return (f"real {sdk_seam.MODULE_NAMES[name]} is importable here, but this "
            "test runs against a stand-in")


def _part(name: str, impl) -> sdk_seam.Part:
    if impl is None:
        return sdk_seam.Part(name, None, sdk_seam.STAND_IN,
                             f"local implementation ({_why(name)})")
    return sdk_seam.Part(name, impl, sdk_seam.STAND_IN,
                         f"test stand-in from tests/stand_in_sdk.py ({_why(name)})")


def seam(*, executor: bool = False, fileops: bool = False,
         description: bool = False) -> sdk_seam.Sdk:
    """A seam whose asked-for parts are the stand-ins and whose rest are absent.

    It is never the real SDK, and it says so: every part is ``stand-in`` with
    the real import failure in ``detail``.
    """
    return sdk_seam.Sdk(
        executor=_part("executor", ExecutorModule if executor else None),
        fileops=_part("fileops", FileopsModule if fileops else None),
        description=_part("description", Description if description else None),
        source=sdk_seam.source_path(),
    )
