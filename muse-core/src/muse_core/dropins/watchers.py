#!/usr/bin/env python3
"""watch.* — condition watchers for a Muse lane (swarm-lf4g).

A watcher is a CONDITION plus a PROMPT to deliver when it fires. This module owns
the conditions and their state; the delivery is rooms.* and the prompt route, so
the two are not tangled together here.

Two lessons from the pi-rooms store are applied directly, and both are about the
difference between reporting and recording:

  - Firing must be recorded, not reported. A watcher that only prints would leave
    the same condition to fire again on the next check, so every fire writes
    `fired_at` and disarms a one-shot. That write is the receipt.
  - "Nothing yet" is not "broken". A condition whose probe is unavailable reports
    `unmeasurable` with the reason, so a healthy watcher waiting on a tool that is
    merely absent does not read as a fault, and an absent probe is never silently
    rendered as "not due".

Conditions:

  timer          fires once a moment has passed (at / after_epoch)
  file           fires when a path's mtime moves past the moment the watcher armed
  process        fires when a pid stops being alive
  lane-status    fires when a herdr lane's status becomes `value`
  bead-status    fires when a bead's status becomes `value`

The last two need an external probe. Where the probe cannot answer, the watcher
answers `unmeasurable` naming what is missing, rather than reporting a verdict it
did not measure.

State is a single JSON file so that `watch.list` can report every watcher with its
own state, which is what makes a non-firing distinguishable from a broken one.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

#: Where the watcher state lives. An override wins over the default.
STATE_ENV = "MUSE_WATCH_STATE"
STATE_DEFAULT = Path.home() / ".local" / "state" / "muse-for-linux" / "watchers.json"

#: Condition kinds this module evaluates.
KINDS = ("timer", "file", "process", "lane-status", "bead-status")

#: Probes for the conditions that need one. Both are looked up, never assumed.
HERDR = "herdr"
BD = "bd"

#: Ceiling on the returned payload, matching the other drop-ins.
MAX_BYTES = 262144


def state_path(explicit: str | None = None) -> Path:
    """The watcher state file: the argument, then the env var, then the default."""
    if explicit:
        return Path(explicit).expanduser()
    return Path(os.environ.get(STATE_ENV) or STATE_DEFAULT)


def load_state(path: Path) -> dict:
    if path.is_file():
        try:
            parsed = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return {"watchers": {}}
        return parsed if isinstance(parsed, dict) else {"watchers": {}}
    return {"watchers": {}}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def create(params: dict) -> dict:
    """Arm a watcher and record it. Returns the stored record."""
    kind = params.get("kind")
    if kind not in KINDS:
        return {"ok": False, "error": "kind must be one of " + ", ".join(KINDS) + ", got " + str(kind)}
    prompt = params.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        return {"ok": False, "error": "a watcher needs a non-empty prompt to deliver on fire"}
    body = params.get("params")
    if not isinstance(body, dict):
        return {"ok": False, "error": "params must be a JSON object describing the condition"}
    problem = checkable(kind, body)
    if problem:
        return {"ok": False, "error": problem}
    record = {
        "id": params.get("id") or uuid.uuid4().hex[:12],
        "kind": kind,
        "params": body,
        "prompt": prompt,
        "recurring": bool(params.get("recurring", False)),
        "armed": True,
        "armed_at": time.time(),
        "fired_at": None,
        "fires": 0,
    }
    state = load_state(state_path(params.get("state_dir")))
    state["watchers"][record["id"]] = record
    save_state(state_path(params.get("state_dir")), state)
    return {"ok": True, "watcher": record}


def checkable(kind: str, body: dict) -> str | None:
    """Whether the condition carries what its own kind requires."""
    if kind == "timer":
        at = body.get("at")
        if not isinstance(at, (int, float)) or isinstance(at, bool) or at <= 0:
            return "timer params need 'at': epoch seconds in the future"
        return None
    if kind == "file":
        path = body.get("path")
        if not isinstance(path, str) or not path:
            return "file params need 'path'"
        return None
    if kind == "process":
        pid = body.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            return "process params need 'pid'"
        return None
    if kind in ("lane-status", "bead-status"):
        value = body.get("status")
        if not isinstance(value, str) or not value:
            return kind + " params need 'status'"
        if kind == "lane-status" and not isinstance(body.get("lane"), str):
            return "lane-status params need 'lane'"
        if kind == "bead-status" and not isinstance(body.get("id"), str):
            return "bead-status params need 'id'"
        return None
    return "unknown kind: " + str(kind)


def _probe(argv: list[str]) -> tuple[str, str]:
    """Run a probe and report (stdout, reason). A missing tool is a reason."""
    binary = argv[0]
    try:
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=20.0, check=False)
    except FileNotFoundError:
        return ("", binary + " is not installed")
    except (subprocess.TimeoutExpired, OSError) as exc:
        return ("", binary + " did not answer: " + str(exc))
    if completed.returncode != 0:
        return (completed.stdout.strip(), binary + " exited " + str(completed.returncode))
    return (completed.stdout.strip(), "")


def alive(pid: int) -> bool:
    return Path("/proc/" + str(pid)).is_dir()


def evaluate(watcher: dict) -> dict:
    """Whether one watcher would fire now, and why if it cannot be told."""
    kind = watcher["kind"]
    body = watcher["params"]
    if kind == "timer":
        due = time.time() >= float(body["at"])
        return {"due": due, "detail": "at " + str(body["at"])}
    if kind == "file":
        path = Path(body["path"]).expanduser()
        if not path.exists():
            return {"due": False, "detail": str(path) + " does not exist yet"}
        try:
            mtime = path.stat().st_mtime
        except OSError as exc:
            return {"due": False, "unmeasurable": True, "detail": "cannot stat " + str(path) + ": " + str(exc)}
        return {"due": mtime > float(watcher["armed_at"]), "detail": "mtime " + str(mtime)}
    if kind == "process":
        pid = int(body["pid"])
        return {"due": not alive(pid), "detail": "pid " + str(pid)}
    if kind == "lane-status":
        out, reason = _probe([HERDR, "agent", "list", "--json"])
        if reason:
            return {"due": False, "unmeasurable": True, "detail": reason}
        want = body["status"]
        found = want in out
        return {"due": found, "detail": "lane " + str(body["lane"]) + " contains " + str(want) + ": " + str(found)}
    if kind == "bead-status":
        out, reason = _probe([BD, "show", str(body["id"]), "--json"])
        if reason:
            return {"due": False, "unmeasurable": True, "detail": reason}
        found = str(body["status"]) in out
        return {"due": found, "detail": "bead " + str(body["id"]) + " carries " + str(body["status"])}
    return {"due": False, "unmeasurable": True, "detail": "unknown kind: " + str(kind)}


def check(params: dict) -> dict:
    """Evaluate every armed watcher. Nothing is fired by this call."""
    state = load_state(state_path(params.get("state_dir")))
    watchers = state.get("watchers", {})
    # Sorted by arming time rather than iterated as loaded. The state file is
    # written with sort_keys=True, so dict order is by the random id, which makes
    # the report's row order arbitrary and makes any positional reading of it
    # meaningless. Creation order is the order a reader means by 'the list'.
    ordered = sorted(watchers.values(), key=lambda record: float(record.get("armed_at") or 0))
    rows = []
    for record in ordered:
        if not record.get("armed"):
            rows.append({"id": record["id"], "kind": record["kind"], "armed": False, "detail": "disarmed"})
            continue
        verdict = evaluate(record)
        rows.append({"id": record["id"], "kind": record["kind"], "armed": True, **verdict})
    return {"ok": True, "watchers": rows}


def fire(params: dict) -> dict:
    """Record a fire. The write is the receipt, so a condition cannot fire twice."""
    path = state_path(params.get("state_dir"))
    state = load_state(path)
    record = state.get("watchers", {}).get(params.get("id", ""))
    if record is None:
        return {"ok": False, "error": "no watcher " + str(params.get("id"))}
    record["fired_at"] = time.time()
    record["fires"] = int(record.get("fires", 0)) + 1
    if not record.get("recurring"):
        record["armed"] = False
    save_state(path, state)
    return {"ok": True, "watcher": record, "prompt": record["prompt"]}


def cancel(params: dict) -> dict:
    path = state_path(params.get("state_dir"))
    state = load_state(path)
    name = params.get("id", "")
    if name not in state.get("watchers", {}):
        return {"ok": False, "error": "no watcher " + str(name)}
    removed = state["watchers"].pop(name)
    save_state(path, state)
    return {"ok": True, "removed": removed["id"], "kind": removed["kind"]}


#: Verbs this drop-in answers. The rest are reported by name.
VERBS = ("create", "list", "check", "fire", "cancel")


def run(params: dict, verb: str) -> dict:
    handlers = {"create": create, "list": check, "check": check, "fire": fire, "cancel": cancel}
    handler = handlers.get(verb)
    if handler is None:
        return {"ok": False, "error": "unknown verb: " + verb}
    result = handler(params)
    text = json.dumps(result)
    if len(text.encode("utf-8")) > MAX_BYTES:
        return {"ok": False, "error": verb + " returned more than " + str(MAX_BYTES) + " bytes"}
    return result


def main(argv: list[str]) -> int:
    if len(argv) < 1:
        print(json.dumps({"ok": False, "error": "usage: watchers.py <verb>"}))
        return 2
    verb = argv[0]
    raw = sys.stdin.read().strip()
    params: dict = {}
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(json.dumps({"ok": False, "error": "params are not JSON: " + str(exc)}))
            return 2
        if not isinstance(parsed, dict):
            print(json.dumps({"ok": False, "error": "params must be a JSON object"}))
            return 2
        params = parsed
    result = run(params, verb)
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    main(sys.argv[1:])