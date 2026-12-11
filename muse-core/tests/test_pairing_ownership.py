"""save_json ownership across a rotation (swarm-8msj).

The defect was that os.replace swapped in a fresh inode owned by the writer, and
the service runs as root, so every rotation undid the P5b repair. These arms run
as the ordinary user, which makes them honest about ONE thing only: that the
carry-over path runs and the mode is never widened. The root case cannot be
measured from here without root, and is stated rather than claimed.
"""

import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
CONFIG = CORE / "src" / "muse_core" / "_vendor" / "musegadget" / "config.py"


def load_config():
    spec = importlib.util.spec_from_file_location("vendor_config", CONFIG)
    mod = importlib.util.module_from_spec(spec)
    # Register before exec: dataclasses looks a module up in sys.modules.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


config = load_config()
PAIRING = {"access_token": "***", "refresh_token": "r", "access_token_saved_at": 1}


def write_initial(path: Path, mode: int) -> None:
    path.write_text(json.dumps(PAIRING), encoding="utf-8")
    os.chmod(path, mode)


def test_fresh_write_still_works(tmp_path):
    """Positive control: with no previous file there is nothing to carry over."""
    path = tmp_path / "pairing.json"
    config.save_json("pairing.json", PAIRING, directory=tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["access_token"] == PAIRING["access_token"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_rotation_keeps_the_owner(tmp_path):
    path = tmp_path / "pairing.json"
    write_initial(path, 0o600)
    before = path.stat()
    config.save_json("pairing.json", dict(PAIRING, access_token="b"), directory=tmp_path)
    after = path.stat()
    assert after.st_uid == before.st_uid
    assert after.st_gid == before.st_gid
    assert stat.S_IMODE(after.st_mode) == 0o600


def test_rotation_never_widens_past_0600(tmp_path):
    path = tmp_path / "pairing.json"
    write_initial(path, 0o640)
    config.save_json("pairing.json", PAIRING, directory=tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_rotation_leaves_no_temp_file(tmp_path):
    path = tmp_path / "pairing.json"
    write_initial(path, 0o600)
    config.save_json("pairing.json", PAIRING, directory=tmp_path)
    leftovers = [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []


def test_contents_survive_the_rotation(tmp_path):
    path = tmp_path / "pairing.json"
    write_initial(path, 0o600)
    config.save_json("pairing.json", dict(PAIRING, refresh_token="new"), directory=tmp_path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["refresh_token"] == "new"
    assert saved["access_token"] == PAIRING["access_token"]
