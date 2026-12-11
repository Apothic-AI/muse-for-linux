#!/usr/bin/env python3
"""rooms.* — pi-rooms participation for a Muse lane (swarm-lf4g).

Same drop-in contract as fs_edit and fs_read_range: params JSON on stdin, a JSON
object on stdout, non-zero exit is an error. This one is not the store itself —
the pi-rooms extension owns the format — so every verb shells out to its CLI and
reports what the CLI reported.

Verbs: whoami, dm, post, read, list, watch.

The CLI's exit codes are NOT all failures, and collapsing them would destroy the
distinction the store was built to make:

  0  data            -> ok
  1  refused         -> refused, a verdict, not a fault
  2  usage           -> our mistake, so it says which verb and which params
  3  NO NEW MESSAGES -> ok and empty. An inbox with nothing in it is not an outage.
  4  STORE UNAVAILABLE -> the store is the thing that failed

That split is the whole reason this is a wrapper and not a reimplementation: an
inbox has no sequence number, so read inbox --since is refused by the store with
exit 2, and a wrapper that invented a cursor would migrate the format.

The CLI path is resolved at run time, never hardcoded: MUSE_PI_ROOMS_CLI wins,
then PI_ROOMS_CLI, then the yellowstone checkout. Node >= 22.18 strips the
TypeScript natively, so there is no build step and no second copy of the parser.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

#: Env overrides, in the order they are tried. Named as constants rather than
# spelled inline, following dropins/install.py: tests/test_cli_flags.py gates
# literal MUSE_* reads to config.py, so a second module names its variables.
CLI_ENV = ("MUSE_PI_ROOMS_CLI", "PI_ROOMS_CLI")
#: Interpreter override. An explicit value wins over a PATH lookup.
NODE_ENV = "MUSE_NODE"
#: Where the CLI lives when nothing overrides it.
CLI_CANDIDATES = (
    Path.home() / "Code/yellowstone/src/pi-extensions/pi-rooms/cli.ts",
    Path("/usr/local/share/pi-rooms/cli.ts"),
)

#: The CLI's documented exit codes.
RC_DATA = 0
RC_REFUSED = 1
RC_USAGE = 2
RC_EMPTY = 3
RC_STORE = 4

#: Ceiling on the returned payload, matching the other drop-ins.
MAX_BYTES = 262144

#: Verbs that take a body, and the params each one accepts.
BODY_VERBS = ("dm", "post")


def resolve_cli() -> tuple[Path | None, str]:
    """The CLI path and how it was resolved. Returns (None, reason) when absent."""
    for var in CLI_ENV:
        value = os.environ.get(var)
        if value:
            path = Path(value).expanduser()
            return (path, var) if path.is_file() else (None, var + " is set but is not a file: " + str(path))
    for candidate in CLI_CANDIDATES:
        if candidate.is_file():
            return (candidate, "default " + str(candidate))
    return (None, "no pi-rooms CLI found; set MUSE_PI_ROOMS_CLI or PI_ROOMS_CLI")


def node() -> str | None:
    """An explicit MUSE_NODE wins over a PATH lookup, so an override is honoured.

    Looking the PATH up first would make MUSE_NODE dead whenever node is already
    installed, which is every real machine - the override would be set and ignored.
    """
    explicit = os.environ.get(NODE_ENV)
    if explicit:
        return explicit
    return shutil.which("node")


def classify(returncode: int, stdout: str, stderr: str, verb: str) -> dict:
    """Map a CLI exit code onto a result, keeping empty distinct from broken."""
    text = stdout.strip()
    detail = stderr.strip() or text
    if returncode == RC_DATA:
        payload: object = text
        if text:
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                payload = text
        return {"ok": True, "data": payload}
    if returncode == RC_REFUSED:
        return {"ok": False, "refused": True, "detail": detail}
    if returncode == RC_USAGE:
        return {"ok": False, "error": "usage error from " + verb, "detail": detail}
    if returncode == RC_EMPTY:
        # Nothing to deliver. This is the healthy answer for an empty inbox.
        return {"ok": True, "empty": True, "note": "no new messages"}
    if returncode == RC_STORE:
        return {"ok": False, "store_unavailable": True, "detail": detail}
    return {"ok": False, "error": verb + " exited " + str(returncode), "detail": detail}


def argv_for(verb: str, params: dict) -> tuple[list[str], dict]:
    """Build the argv for one verb, and report a params problem as a result."""
    if verb == "whoami":
        # The verb IS passed. An empty argv makes runCli print USAGE and exit 0,
        # because it answers a missing verb with help rather than a usage error —
        # so the help text arrives as exit 0 and classify() reports it as data.
        # Found against the LIVE store: every test was green and whoami was wrong.
        return (["whoami"], {})
    if verb == "list":
        return (["list"], {})
    if verb in BODY_VERBS:
        target = params.get("to") if verb == "dm" else params.get("room")
        if not isinstance(target, str) or not target:
            key = "to" if verb == "dm" else "room"
            return ([], {"error": verb + " requires a non-empty " + key})
        body = params.get("body")
        if not isinstance(body, str):
            return ([], {"error": verb + " requires a string body"})
        return (["dm" if verb == "dm" else "post", target, body], {})
    if verb == "read":
        target = params.get("target", "inbox")
        if target == "room":
            room = params.get("room")
            if not isinstance(room, str) or not room:
                return ([], {"error": "read target=room requires a room name"})
            since = params.get("since", 0)
            if not isinstance(since, int) or isinstance(since, bool) or since < 0:
                return ([], {"error": "read since must be an integer >= 0"})
            # An inbox has no sequence number, so 'since' belongs to a room only.
            return (["read", room, "--since", str(since)], {})
        if target == "inbox":
            return (["read", "inbox", "--claim"] if params.get("claim", True) else ["read", "inbox"], {})
        return ([], {"error": "read target must be 'room' or 'inbox', got " + str(target)})
    return ([], {"error": "unknown verb: " + verb})


#: The streaming verb. Every verb except this one prints exactly ONE compact
#: JSON object, while `watch` prints one object per LINE. Decoding the whole
#: payload of a multi-event stream as one object would fail and then report the
#: raw text as the data, so the two shapes cannot share one decoder.
STREAM_VERB = "watch"


def argv_for_watch(params: dict) -> tuple[list[str], dict]:
    """Build the argv for `watch`, and report a params problem as a result."""
    target = params.get("target", "inbox")
    if target == "inbox":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return ([], {"error": "watch target=inbox requires a name"})
        args = ["watch", "--inbox", name]
        # --claim makes delivery DURABLE: the move into read/ is the receipt, so
        # a second poll cannot fire on the same message. Recording rather than
        # reporting is the point, and the flag is the whole mechanism.
        if params.get("claim", True):
            args.append("--claim")
        since = params.get("since")
        if since is not None:
            # Passed THROUGH rather than dropped. The store refuses --since on an
            # inbox, and a wrapper that quietly discards the parameter would
            # answer a question the store was about to refuse - so the refusal
            # reaches the caller instead of a silent cursor.
            if isinstance(since, int) and not isinstance(since, bool) and since >= 0:
                args += ["--since", str(since)]
            else:
                return ([], {"error": "watch since must be an integer >= 0"})
    elif target == "room":
        room = params.get("room")
        if not isinstance(room, str) or not room:
            return ([], {"error": "watch target=room requires a room name"})
        args = ["watch", "--room", room]
        since = params.get("since", 0)
        if not isinstance(since, int) or isinstance(since, bool) or since < 0:
            return ([], {"error": "watch since must be an integer >= 0"})
        args += ["--since", str(since)]
    else:
        return ([], {"error": "watch target must be 'room' or 'inbox', got " + str(target)})
    if params.get("once"):
        args.append("--once")
    return (args, {})


def decode_stream(stdout: str) -> list[object]:
    """Decode `watch` output: one JSON object per line, nothing else on stdout."""
    items: list[object] = []
    for line in stdout.splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            items.append(json.loads(text))
        except json.JSONDecodeError:
            # A line that is not JSON is still a line the CLI said, so it is
            # kept as text rather than dropped and made invisible.
            items.append(text)
    return items


def classify_stream(returncode: int, stdout: str, stderr: str, verb: str) -> dict:
    """The same exit-code meanings as classify(), with per-line decoding.

    Exit 3 stays a healthy empty answer here too, and more so than anywhere else:
    on a long-lived stream "nothing yet" is the answer most polls give, so a
    wrapper that collapsed it would report a healthy watcher as an outage.
    """
    events = decode_stream(stdout)
    detail = stderr.strip() or stdout.strip()
    if returncode == RC_DATA:
        return {"ok": True, "stream": True, "events": events}
    if returncode == RC_REFUSED:
        return {"ok": False, "refused": True, "detail": detail}
    if returncode == RC_USAGE:
        return {"ok": False, "error": "usage error from " + verb, "detail": detail}
    if returncode == RC_EMPTY:
        return {"ok": True, "empty": True, "note": "no new messages", "stream": True}
    if returncode == RC_STORE:
        return {"ok": False, "store_unavailable": True, "detail": detail}
    return {"ok": False, "error": verb + " exited " + str(returncode), "detail": detail}


def run(params: dict, verb: str, timeout: float = 30.0) -> dict:
    cli, resolved_by = resolve_cli()
    if cli is None:
        return {"ok": False, "error": "no pi-rooms CLI", "detail": resolved_by}
    binary = node()
    if binary is None:
        return {"ok": False, "error": "no node on PATH", "detail": "Node >= 22.18 strips the CLI's TypeScript natively"}
    if verb == STREAM_VERB:
        args, problem = argv_for_watch(params)
    else:
        args, problem = argv_for(verb, params)
    if problem:
        return {"ok": False, "error": problem["error"], "cli": str(cli), "resolved_by": resolved_by}
    argv = [binary, str(cli)] + args
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": verb + " timed out after " + str(timeout) + "s", "argv": argv}
    except OSError as exc:
        return {"ok": False, "error": "cannot run " + str(cli) + ": " + str(exc)}
    if verb == STREAM_VERB:
        result = classify_stream(completed.returncode, completed.stdout, completed.stderr, verb)
    else:
        result = classify(completed.returncode, completed.stdout, completed.stderr, verb)
    result["argv"] = argv
    result["cli"] = str(cli)
    result["resolved_by"] = resolved_by
    text = json.dumps(result)
    if len(text.encode("utf-8")) > MAX_BYTES:
        return {"ok": False, "error": verb + " returned more than " + str(MAX_BYTES) + " bytes", "bytes": len(text.encode("utf-8"))}
    return result


def main(argv: list[str]) -> int:
    if len(argv) < 1:
        print(json.dumps({"ok": False, "error": "usage: rooms.py <verb>"}))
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
    sys.exit(main(sys.argv[1:]))
