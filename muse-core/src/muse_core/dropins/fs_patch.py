#!/usr/bin/env python3
"""fs.patch — apply a unified diff, all-or-nothing (swarm-v00q0).

Same drop-in contract as fs.edit: exec with no shell, params as one JSON
object on stdin, JSON object on stdout, non-zero exit on failure.

Params: patch (str, unified diff, git-style a/ b/ prefixes optional),
base_dir (str, optional; paths resolve under it, default cwd).

The whole patch is validated in memory before anything is written: every
hunk's context and removed lines must match the current file exactly.
Multi-file and multi-hunk patches, file creation and deletion via
/dev/null, and "\\ No newline at end of file" are supported. Binary
patches, absolute paths, and paths escaping base_dir are rejected.
Writes are atomic per file and preserve mode.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

REQUIRED = ("patch",)
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _clean_path(raw: str) -> str | None:
    raw = raw.strip().split("\t")[0].strip()
    if raw == "/dev/null":
        return None
    if raw.startswith(("a/", "b/")):
        raw = raw[2:]
    return raw


def parse(patch: str):
    """Return (files, error). files: [{old, new, hunks:[(ostart, lines)]}]"""
    if "GIT binary patch" in patch or "Binary files" in patch:
        return None, "binary patches are not supported"
    lines = patch.split("\n")
    files, i = [], 0
    while i < len(lines):
        if not lines[i].startswith("--- "):
            i += 1
            continue
        if i + 1 >= len(lines) or not lines[i + 1].startswith("+++ "):
            return None, "malformed patch: --- without +++"
        entry = {"old": _clean_path(lines[i][4:]), "new": _clean_path(lines[i + 1][4:]),
                 "hunks": []}
        i += 2
        while i < len(lines) and lines[i].startswith("@@"):
            m = HUNK_RE.match(lines[i])
            if not m:
                return None, "malformed hunk header: " + lines[i]
            ostart, ocount = int(m.group(1)), int(m.group(2) or 1)
            ncount = int(m.group(4) or 1)
            i += 1
            body, seen_old, seen_new = [], 0, 0
            while i < len(lines) and (seen_old < ocount or seen_new < ncount):
                line = lines[i]
                if line.startswith("\\"):
                    if body:
                        body[-1] = (body[-1][0], body[-1][1].rstrip("\n"))
                    i += 1
                    continue
                tag = line[:1] if line else " "
                if tag not in " +-":
                    return None, "malformed hunk line: " + line
                text = line[1:] + "\n"
                body.append((tag, text))
                if tag in " -":
                    seen_old += 1
                if tag in " +":
                    seen_new += 1
                i += 1
            if i < len(lines) and lines[i].startswith("\\"):
                if body:
                    body[-1] = (body[-1][0], body[-1][1].rstrip("\n"))
                i += 1
            if seen_old != ocount or seen_new != ncount:
                return None, "hunk line counts do not match header"
            entry["hunks"].append((ostart, body))
        if not entry["hunks"]:
            return None, "file entry without hunks: " + str(entry["new"] or entry["old"])
        files.append(entry)
    if not files:
        return None, "no file entries in patch"
    return files, None


def apply_patch(patch: str, base_dir: str = ".") -> dict:
    files, error = parse(patch)
    if error:
        return {"ok": False, "error": error, "files": []}
    base = Path(base_dir).resolve()
    planned = []  # (target Path, new_text or None for delete, report)
    for entry in files:
        rel = entry["new"] if entry["new"] is not None else entry["old"]
        if rel is None or Path(rel).is_absolute():
            return {"ok": False, "error": "absolute or empty path: " + str(rel), "files": []}
        target = (base / rel).resolve()
        if base not in target.parents and target != base:
            return {"ok": False, "error": "path escapes base_dir: " + rel, "files": []}
        creating = entry["old"] is None
        deleting = entry["new"] is None
        if creating:
            if target.exists():
                return {"ok": False, "error": "create target exists: " + rel, "files": []}
            before_lines = []
        else:
            if not target.is_file():
                return {"ok": False, "error": "no such file: " + rel, "files": []}
            try:
                before_lines = target.read_text(encoding="utf-8", newline="").splitlines(keepends=True)
            except (UnicodeDecodeError, OSError) as exc:
                return {"ok": False, "error": "cannot read " + rel + ": " + str(exc), "files": []}
        out, cursor, added, removed = [], 0, 0, 0
        for ostart, body in entry["hunks"]:
            start = ostart - 1 if ostart > 0 else 0
            if start < cursor:
                return {"ok": False, "error": "overlapping hunks in " + rel, "files": []}
            out.extend(before_lines[cursor:start])
            cursor = start
            for tag, text in body:
                if tag == "+":
                    out.append(text)
                    added += 1
                else:
                    if cursor >= len(before_lines) or before_lines[cursor] != text:
                        return {"ok": False,
                                "error": "context mismatch in %s at line %d" % (rel, cursor + 1),
                                "files": []}
                    if tag == " ":
                        out.append(text)
                    else:
                        removed += 1
                    cursor += 1
        out.extend(before_lines[cursor:])
        action = "create" if creating else "delete" if deleting else "modify"
        planned.append((target, None if deleting else "".join(out),
                        {"path": rel, "action": action, "added": added, "removed": removed}))
    for target, text, _report in planned:
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".fs-patch-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            os.chmod(tmp, mode)
            os.replace(tmp, str(target))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return {"ok": True, "files": [r for _t, _x, r in planned]}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    raw = argv[0] if argv else sys.stdin.read()
    try:
        params = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": "params are not one JSON object: " + str(exc)}))
        return 1
    if not isinstance(params, dict) or not isinstance(params.get("patch"), str):
        print(json.dumps({"ok": False, "error": "missing required string param: patch"}))
        return 1
    base_dir = params.get("base_dir", ".")
    if not isinstance(base_dir, str):
        print(json.dumps({"ok": False, "error": "base_dir must be a string"}))
        return 1
    result = apply_patch(params["patch"], base_dir)
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
