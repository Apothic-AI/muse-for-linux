#!/usr/bin/env python3
"""Install the drop-in tools into the SDK's commands directory (swarm-e4cl).

The commands directory (musegadget.config.commands_dir, default
/etc/musegadget/commands.d) is read ONCE, when the service starts, so an
install only takes effect after a service restart. install() reports
restart_needed rather than claiming the tools are live.

The SDK's own rule decides ownership: commands.load() skips a directory that
is not root-owned and not group/other-writable, when the service runs as root.
status() reports that verdict without writing anything, which is what a drift
check needs.

Executables are installed as standalone stdlib-only scripts under
<commands_dir>/bin and the JSON definitions point at those absolute paths, so
a drop-in needs no PYTHONPATH and no package import to run.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

COMMANDS_DIR_ENV = "MUSEGADGET_COMMANDS_DIR"
DEFAULT_COMMANDS_DIR = Path("/etc/musegadget/commands.d")

DIR_MODE = 0o755
BIN_MODE = 0o755
FILE_MODE = 0o644
EXEC_MODE = 0o755

#: Replaced with the absolute bin path when a definition is written.
PLACEHOLDER = "__BIN__"

#: Shipped with this package; installed verbatim into <commands_dir>/bin.
EXECUTABLES = ("fs_edit.py", "fs_read_range.py", "fs_patch.py", "rooms.py", "watchers.py")
#: Shipped definitions; installed into <commands_dir> with the placeholder resolved.
DEFINITIONS = (
    "fs.edit.json",
    "fs.read_range.json",
    "fs.patch.json",
    "rooms.whoami.json",
    "rooms.dm.json",
    "rooms.post.json",
    "rooms.read.json",
    "rooms.list.json",
    "rooms.watch.json",
    "watch.create.json",
    "watch.list.json",
    "watch.cancel.json",
)


def commands_dir(explicit: str | None = None) -> Path:
    """Where drop-ins go: the argument, then the env var, then the SDK default."""
    if explicit:
        return Path(explicit)
    return Path(os.environ.get(COMMANDS_DIR_ENV) or DEFAULT_COMMANDS_DIR)


def _source_dir() -> Path:
    return Path(__file__).resolve().parent


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _expected() -> dict:
    """Every file an install must place, keyed by its destination."""
    src = _source_dir()
    expected = {}
    for name in EXECUTABLES:
        expected["bin/" + name] = (src / name, EXEC_MODE)
    for name in DEFINITIONS:
        expected[name] = (src / "definitions" / name, FILE_MODE)
    return expected


def _want_bytes(dest: str, src: Path, directory: Path) -> bytes:
    want = src.read_bytes()
    if dest.startswith("bin/"):
        return want
    return want.decode("utf-8").replace(PLACEHOLDER, str(directory / "bin")).encode("utf-8")


def _root_verdict(directory: Path) -> dict:
    """The ownership rule commands.load() applies, read without writing."""
    try:
        st = os.stat(directory)
    except OSError as exc:
        return {"exists": False, "root_ok": None, "why": "cannot stat: " + str(exc)}
    if not stat.S_ISDIR(st.st_mode):
        return {"exists": True, "root_ok": False, "why": "not a directory"}
    wrong_owner = st.st_uid != 0
    open_writable = bool(st.st_mode & 0o022)
    facts = {"exists": True, "uid": st.st_uid, "mode": oct(stat.S_IMODE(st.st_mode))}
    if os.geteuid() != 0:
        # The SDK only enforces this when the service is root. Report the facts
        # either way and name which branch measured them.
        facts.update({"root_ok": not (wrong_owner or open_writable), "enforced": False,
                      "why": "not measured as root: the SDK enforces this only for a root service"})
        return facts
    facts.update({"root_ok": not (wrong_owner or open_writable), "enforced": True,
                  "why": "root service: must be root-owned and not group/other-writable"})
    return facts


def status(explicit: str | None = None) -> dict:
    """What an install would do. Writes nothing."""
    directory = commands_dir(explicit)
    files = []
    for dest, (src, mode) in sorted(_expected().items()):
        target = directory / dest
        want = _want_bytes(dest, src, directory)
        entry = {"file": dest, "present": target.exists(), "want_mode": oct(mode)}
        if target.exists():
            try:
                have = target.read_bytes()
            except OSError as exc:
                entry["action"] = "unreadable"
                entry["why"] = str(exc)
                files.append(entry)
                continue
            entry["mode"] = oct(stat.S_IMODE(target.stat().st_mode))
            entry["action"] = "unchanged" if have == want else "drift"
            if have != want:
                entry["sha256_have"] = _sha(have)
                entry["sha256_want"] = _sha(want)
        else:
            entry["action"] = "missing"
        files.append(entry)
    return {"commands_dir": str(directory), "ownership": _root_verdict(directory),
            "files": files,
            "drift": [f["file"] for f in files if f["action"] in ("drift", "missing", "unreadable")]}


def install(explicit: str | None = None) -> dict:
    """Place the definitions and executables, writing only what differs."""
    directory = commands_dir(explicit)
    bin_dir = directory / "bin"
    for path, mode in ((directory, DIR_MODE), (bin_dir, BIN_MODE)):
        if not path.exists():
            path.mkdir(parents=True, mode=mode, exist_ok=True)
        os.chmod(path, mode)

    placed = []
    for dest, (src, mode) in sorted(_expected().items()):
        target = directory / dest
        want = _want_bytes(dest, src, directory)
        have = target.read_bytes() if target.exists() else None
        action = "unchanged" if have == want else ("installed" if have is None else "updated")
        if action != "unchanged":
            fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".dropin-", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(want)
                os.chmod(tmp, mode)
                os.replace(tmp, str(target))
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        placed.append({"file": dest, "action": action,
                       "mode": oct(stat.S_IMODE(target.stat().st_mode))})

    report = status(str(directory))
    report["placed"] = placed
    report["restart_needed"] = any(p["action"] != "unchanged" for p in placed)
    report["restart_note"] = (
        "the service reads the commands directory at start; restart it to pick these up"
        if report["restart_needed"] else "nothing changed; no restart needed")
    return report


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("status", "--status"):
        print(json.dumps(status(argv[1] if len(argv) > 1 else None), indent=2))
        return 0
    report = install(argv[0] if argv else None)
    print(json.dumps(report, indent=2))
    return 0 if report["ownership"]["root_ok"] is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
