#!/usr/bin/env python3
"""fs.read_range — numbered lines of a file, bounded (swarm-e4cl).

Same drop-in contract as fs_edit: params JSON on stdin, a JSON object on
stdout, non-zero exit is an error.

Params: path (str), offset (int, 1-based line, default 1), limit (int, default
200, capped at 5000).

The result carries the total line count and a truncated flag, so a caller can
tell "this is the whole file" from "there is more past what was returned".
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

DEFAULT_LIMIT = 200
MAX_LIMIT = 5000
#: Ceiling on the returned payload, so a huge file cannot produce a huge reply.
MAX_BYTES = 262144


def read_range(path: str, offset: int = 1, limit: int = DEFAULT_LIMIT) -> dict:
    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": "no such file: " + str(path)}
    if not p.is_file():
        return {"ok": False, "error": "not a regular file: " + str(path)}
    if offset < 1:
        return {"ok": False, "error": "offset is 1-based and must be >= 1, got " + str(offset)}
    if limit < 1:
        return {"ok": False, "error": "limit must be >= 1, got " + str(limit)}
    limit = min(limit, MAX_LIMIT)
    try:
        text = p.read_text(encoding="utf-8", newline="")
    except UnicodeDecodeError as exc:
        return {"ok": False, "error": "not utf-8 text: " + str(exc)}
    except OSError as exc:
        return {"ok": False, "error": "cannot read: " + str(exc)}

    lines = text.splitlines()
    total = len(lines)
    start = offset - 1
    window = lines[start:start + limit]
    truncated = start + len(window) < total

    payload = {"ok": True, "path": str(path), "offset": offset, "limit": limit,
               "total_lines": total, "returned": len(window),
               "file_ends_with_newline": text.endswith("\n"),
               "truncated": truncated,
               "lines": [{"n": start + i + 1, "text": line} for i, line in enumerate(window)]}
    if len(json.dumps(payload).encode("utf-8")) > MAX_BYTES:
        # Cut whole lines until the payload fits, and say so.
        while window and len(json.dumps(payload).encode("utf-8")) > MAX_BYTES:
            window.pop()
            payload["lines"] = [{"n": start + i + 1, "text": line} for i, line in enumerate(window)]
            payload["returned"] = len(window)
            payload["truncated"] = True
    return payload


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
    if "path" not in params:
        print(json.dumps({"ok": False, "error": "missing required param: path"}))
        return 1
    if not isinstance(params["path"], str):
        print(json.dumps({"ok": False, "error": "path must be a string"}))
        return 1
    offset = params.get("offset", 1)
    limit = params.get("limit", DEFAULT_LIMIT)
    for name, value in (("offset", offset), ("limit", limit)):
        if not isinstance(value, int) or isinstance(value, bool):
            print(json.dumps({"ok": False, "error": name + " must be an integer"}))
            return 1
    result = read_range(params["path"], offset, limit)
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
