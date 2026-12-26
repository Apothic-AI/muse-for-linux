"""Drop-in tools: contract and semantics arms (swarm-e4cl).

Loaded by file path rather than by package import, because the installed copies
must work with nothing but the standard library. The subprocess arms run them
the way the SDK does: exec with no shell, params JSON on stdin, JSON object on
stdout.

The first test is a positive control: a known-good edit must pass before any
absence or failure arm is believed, so a broken instrument cannot read as a
clean result.
"""

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
DROPINS = CORE / "src" / "muse_core" / "dropins"


def load(name):
    path = DROPINS / (name + ".py")
    spec = importlib.util.spec_from_file_location("dropin_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    # Register before exec: dataclasses looks the class's module up in
    # sys.modules, and an unregistered module answers None.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


fs_edit = load("fs_edit")
fs_read = load("fs_read_range")


def run_exec(name, params):
    return subprocess.run([sys.executable, str(DROPINS / (name + ".py"))],
                          input=json.dumps(params), capture_output=True, text=True, timeout=30)


def write(path: Path, text: str, mode: int = 0o644) -> Path:
    path.write_text(text, encoding="utf-8", newline="")
    os.chmod(path, mode)
    return path


# -- fs.edit ------------------------------------------------------------

def test_unique_anchor_replaces_and_reports(tmp_path):
    """Positive control: the known-good case, before anything is trusted."""
    f = write(tmp_path / "a.txt", "alpha\nbeta\ngamma\n")
    result = fs_edit.edit(str(f), "beta", "BETA")
    assert result["ok"] is True
    assert result["match_count"] == 1
    # Both counts, named: one replaced line produces two diff rows.
    assert result["lines_replaced"] == 1
    assert result["diff_lines"] == 2
    assert result["old_ends_with_newline"] is True
    assert "+BETA" in result["diff"] and "-beta" in result["diff"]
    assert f.read_text(encoding="utf-8") == "alpha\nBETA\ngamma\n"


def test_absent_anchor_reports_zero_and_leaves_file(tmp_path):
    f = write(tmp_path / "a.txt", "alpha\n")
    result = fs_edit.edit(str(f), "missing", "X")
    assert result["ok"] is False
    assert result["match_count"] == 0
    assert f.read_text(encoding="utf-8") == "alpha\n"


def test_ambiguous_anchor_reports_count(tmp_path):
    f = write(tmp_path / "a.txt", "dup\ndup\n")
    result = fs_edit.edit(str(f), "dup", "one")
    assert result["ok"] is False
    assert result["match_count"] == 2
    assert f.read_text(encoding="utf-8") == "dup\ndup\n"


def test_mode_is_preserved(tmp_path):
    f = write(tmp_path / "m.txt", "alpha\n", mode=0o640)
    fs_edit.edit(str(f), "alpha", "A")
    assert stat.S_IMODE(f.stat().st_mode) == 0o640


def test_crlf_survives_an_edit(tmp_path):
    f = write(tmp_path / "c.txt", "one\r\ntwo\r\n")
    result = fs_edit.edit(str(f), "two", "TWO")
    assert result["ok"] is True
    assert f.read_text(encoding="utf-8", newline="") == "one\r\nTWO\r\n"


def test_missing_trailing_newline_is_reported(tmp_path):
    """The file ends mid-line, and the tool says so on both sides."""
    f = write(tmp_path / "n.txt", "alpha\nbeta")
    result = fs_edit.edit(str(f), "beta", "BETA")
    assert result["ok"] is True
    assert result["lines_replaced"] == 1
    assert result["old_ends_with_newline"] is False
    assert result["new_ends_with_newline"] is False
    assert f.read_text(encoding="utf-8") == "alpha\nBETA"


def test_missing_file_is_an_error(tmp_path):
    result = fs_edit.edit(str(tmp_path / "nope.txt"), "a", "b")
    assert result["ok"] is False
    assert result["match_count"] == 0


def test_failed_edit_leaves_no_temp_files(tmp_path):
    write(tmp_path / "a.txt", "dup\ndup\n")
    fs_edit.edit(str(tmp_path / "a.txt"), "dup", "x")
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".fs-edit-")]
    assert leftovers == []


def test_multiline_span_counts_its_lines(tmp_path):
    f = write(tmp_path / "a.txt", "one\ntwo\nthree\n")
    result = fs_edit.edit(str(f), "two\nthree", "TWO")
    assert result["ok"] is True
    assert result["lines_replaced"] == 2
    assert f.read_text(encoding="utf-8") == "one\nTWO\n"


def test_subprocess_contract_edit_success(tmp_path):
    f = write(tmp_path / "a.txt", "alpha\n")
    proc = run_exec("fs_edit", {"path": str(f), "old_text": "alpha", "new_text": "A"})
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and payload["match_count"] == 1


def test_subprocess_contract_edit_failure_exits_nonzero(tmp_path):
    f = write(tmp_path / "a.txt", "alpha\n")
    proc = run_exec("fs_edit", {"path": str(f), "old_text": "zzz", "new_text": "Z"})
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False and payload["match_count"] == 0


def test_subprocess_missing_param_is_reported(tmp_path):
    proc = run_exec("fs_edit", {"path": str(tmp_path / "a.txt"), "old_text": "a"})
    assert proc.returncode == 1
    assert "new_text" in json.loads(proc.stdout)["error"]


# -- fs.read_range -------------------------------------------------------

def test_read_range_returns_numbered_window(tmp_path):
    f = write(tmp_path / "a.txt", "one\ntwo\nthree\nfour\n")
    result = fs_read.read_range(str(f), 2, 2)
    assert result["ok"] is True
    assert result["total_lines"] == 4
    assert result["returned"] == 2
    assert result["truncated"] is True
    assert [line["n"] for line in result["lines"]] == [2, 3]
    assert [line["text"] for line in result["lines"]] == ["two", "three"]


def test_read_range_whole_file_is_not_truncated(tmp_path):
    f = write(tmp_path / "a.txt", "one\ntwo\n")
    result = fs_read.read_range(str(f), 1, 500)
    assert result["truncated"] is False
    assert result["returned"] == 2
    assert result["total_lines"] == 2


def test_read_range_offset_past_end_returns_empty(tmp_path):
    f = write(tmp_path / "a.txt", "one\n")
    result = fs_read.read_range(str(f), 99, 10)
    assert result["ok"] is True
    assert result["returned"] == 0
    assert result["truncated"] is False
    assert result["lines"] == []


def test_read_range_limit_is_capped(tmp_path):
    f = write(tmp_path / "a.txt", "\n".join("line %d" % i for i in range(6000)) + "\n")
    result = fs_read.read_range(str(f), 1, 99999)
    assert result["limit"] == fs_read.MAX_LIMIT
    assert result["returned"] == fs_read.MAX_LIMIT


def test_read_range_rejects_bad_offset(tmp_path):
    f = write(tmp_path / "a.txt", "one\n")
    assert fs_read.read_range(str(f), 0)["ok"] is False
    assert fs_read.read_range(str(tmp_path / "nope.txt"), 1)["ok"] is False


def test_read_range_byte_cap_sets_truncated(tmp_path):
    f = write(tmp_path / "big.txt", "\n".join("x" * 800 for _ in range(400)) + "\n")
    result = fs_read.read_range(str(f), 1, 5000)
    assert len(json.dumps(result).encode("utf-8")) <= fs_read.MAX_BYTES
    assert result["truncated"] is True


def test_subprocess_contract_read_range(tmp_path):
    f = write(tmp_path / "a.txt", "one\ntwo\n")
    proc = run_exec("fs_read_range", {"path": str(f), "offset": 1, "limit": 5})
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and payload["total_lines"] == 2


# -- fs.patch -----------------------------------------------------------

fs_patch = load("fs_patch")

PATCH_MODIFY = """--- a/a.txt
+++ b/a.txt
@@ -1,3 +1,3 @@
 alpha
-beta
+BETA
 gamma
"""


def test_patch_modify_applies_and_reports(tmp_path):
    f = write(tmp_path / "a.txt", "alpha\nbeta\ngamma\n")
    result = fs_patch.apply_patch(PATCH_MODIFY, str(tmp_path))
    assert result["ok"] is True
    assert result["files"] == [{"path": "a.txt", "action": "modify", "added": 1, "removed": 1}]
    assert f.read_text() == "alpha\nBETA\ngamma\n"


def test_patch_context_mismatch_writes_nothing(tmp_path):
    f = write(tmp_path / "a.txt", "alpha\nWRONG\ngamma\n")
    result = fs_patch.apply_patch(PATCH_MODIFY, str(tmp_path))
    assert result["ok"] is False
    assert "context mismatch" in result["error"]
    assert f.read_text() == "alpha\nWRONG\ngamma\n"


def test_patch_create_and_delete(tmp_path):
    write(tmp_path / "old.txt", "gone\n")
    patch = """--- /dev/null
+++ b/new.txt
@@ -0,0 +1 @@
+hello
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-gone
"""
    result = fs_patch.apply_patch(patch, str(tmp_path))
    assert result["ok"] is True
    assert (tmp_path / "new.txt").read_text() == "hello\n"
    assert not (tmp_path / "old.txt").exists()


def test_patch_rejects_escape_and_binary(tmp_path):
    escape = "--- a/../x.txt\n+++ b/../x.txt\n@@ -1 +1 @@\n-a\n+b\n"
    assert fs_patch.apply_patch(escape, str(tmp_path))["ok"] is False
    assert fs_patch.apply_patch("GIT binary patch\n", str(tmp_path))["ok"] is False


def test_patch_exec_contract(tmp_path):
    write(tmp_path / "a.txt", "alpha\nbeta\ngamma\n")
    proc = run_exec("fs_patch", {"patch": PATCH_MODIFY, "base_dir": str(tmp_path)})
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["ok"] is True
