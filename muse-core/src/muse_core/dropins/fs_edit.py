#!/usr/bin/env python3
"""fs.edit — one anchored replacement, Pi edit semantics (swarm-e4cl).

The Muse SDK runs a drop-in command as exec with no shell, its declared
parameters as one JSON object on stdin, and takes a JSON object on stdout as
the result; a non-zero exit is an error (musegadget.commands).

Params: path (str), old_text (str), new_text (str).

Failure is reported, not raised. The result always carries ok, an error on
failure and match_count either way, so an absent anchor and an ambiguous one
say how many matches were found instead of merely failing. Exit status is 0 on
success and 1 on failure.
"""

from __future__ import annotations

import difflib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

#: The diff is a courtesy, not a payload. Past this it is cut and labelled.
MAX_DIFF_BYTES = 8192

REQUIRED = ("path", "old_text", "new_text")


def edit(path: str, old_text: str, new_text: str) -> dict:
    """Replace one unique occurrence of old_text in path."""
    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": "no such file: " + str(path), "match_count": 0}
    if not p.is_file():
        return {"ok": False, "error": "not a regular file: " + str(path), "match_count": 0}
    try:
        before = p.read_text(encoding="utf-8", newline="")
    except UnicodeDecodeError as exc:
        return {"ok": False, "error": "not utf-8 text: " + str(exc), "match_count": 0}
    except OSError as exc:
        return {"ok": False, "error": "cannot read: " + str(exc), "match_count": 0}

    count = before.count(old_text)
    if count == 0:
        return {"ok": False, "error": "old_text is not present", "match_count": 0}
    if count > 1:
        return {"ok": False, "error": "old_text is not unique", "match_count": count}

    after = before.replace(old_text, new_text, 1)
    mode = stat.S_IMODE(p.stat().st_mode)

    # newline="" on the read keeps CRLF verbatim, so an edit does not silently
    # rewrite a CRLF file to LF.
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".fs-edit-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(after)
        os.chmod(tmp, mode)
        os.replace(tmp, str(p))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

    diff = "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=str(path) + " (before)", tofile=str(path) + " (after)"))
    # Two counts, because "lines changed" is ambiguous and a bare number
    # answers the wrong question half the time: diff_lines counts the +/- rows
    # in the diff, lines_replaced counts the lines of the replaced span.
    diff_lines = sum(1 for line in diff.splitlines()
                     if line[:1] in ("+", "-") and line[:3] not in ("+++", "---"))
    if old_text:
        lines_replaced = old_text.count("\n") + (0 if old_text.endswith("\n") else 1)
    else:
        lines_replaced = 0
    if len(diff.encode("utf-8")) > MAX_DIFF_BYTES:
        diff = (diff.encode("utf-8")[:MAX_DIFF_BYTES].decode("utf-8", "replace")
                + "\n[diff truncated at %d bytes]\n" % MAX_DIFF_BYTES)

    return {"ok": True, "match_count": 1, "lines_replaced": lines_replaced,
            "diff_lines": diff_lines, "diff": diff,
            "old_ends_with_newline": before.endswith("\n"),
            "new_ends_with_newline": after.endswith("\n")}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    raw = argv[0] if argv else sys.stdin.read()
    try:
        params = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": "params are not one JSON object: " + str(exc)}))
        return 1
    if not isinstance(params, dict):
        print(json.dumps({"ok": False, "error": "params must be a JSON object"}))
        return 1
    missing = [k for k in REQUIRED if k not in params]
    if missing:
        print(json.dumps({"ok": False, "error": "missing required params: " + ", ".join(missing)}))
        return 1
    wrong = [k for k in REQUIRED if not isinstance(params[k], str)]
    if wrong:
        print(json.dumps({"ok": False, "error": "params must be strings: " + ", ".join(wrong)}))
        return 1
    result = edit(params["path"], params["old_text"], params["new_text"])
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
