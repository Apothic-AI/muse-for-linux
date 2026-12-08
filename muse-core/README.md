# muse-core — ACP server for Muse, over the gadget SDK Link channel

> **An ACP agent whose "model" is your personal Muse.**

An [Agent Client Protocol](https://agentclientprotocol.com) (ACP) agent
reached through the Muse gadget SDK's Link channel — the technique from
`/home/bitnom/Documents/Harness Research/muse-lanes-in-herdr.md`.

<p>
  <a href="https://agentclientprotocol.com"><img alt="ACP" src="https://img.shields.io/badge/protocol-ACP%20v2-green"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="Link" src="https://img.shields.io/badge/Link-Muse%20gadget%20SDK-orange">
</p>

```
  ACP client (muse-tui)                muse-core                    Muse
  ─────────────────────  stdio JSON-RPC  ──────────  Link channel  ──────────
  session/new  ─────────►  mint UUID chat ID  ─────►  new side chat
  session/prompt ───────►  Link ask           ─────►  Muse replies
  session/update ◄───────  streamed chunks    ◄─────  history/events
```

## 🧠 How it works (the bridge)

- **One ACP session = one Muse side chat.** `session/new` mints a fresh
  UUID as the chat ID (sending to a fresh UUID creates a new side chat —
  documented SDK behaviour); `session/load` resumes the same chat ID.
- **`session/prompt` sends the prompt over Link (`send`/`ask`)** and
  streams the reply back as ACP `session/update` agent-message chunks,
  correlated over the chat's live event stream.
- **When running inside a herdr pane** (`HERDR_PANE_ID` set), the agent
  reports state with `herdr pane report-agent`: `working` on ask, `done`
  on reply, `blocked` on error. Best-effort only — herdr is never required.
- **Muse-specific features are ACP extensions** (spec:
  `protocol/extensibility`): custom methods starting with `_`, advertised
  in `capabilities._meta` at `initialize`. A generic ACP client ignores
  them; this repo's `muse-tui` uses them.

## 🎭 Transports

| | Mock | Service (default) | Real (direct fallback) |
| --- | --- | --- | --- |
| Env | `MUSE_LINK_TRANSPORT=mock` | `MUSE_LINK_TRANSPORT=service` | `MUSE_LINK_TRANSPORT=real` |
| Pairing / token | None — in-memory, no Bluetooth | None — the running `musegadget` service holds the session and refreshes the token; muse-core reads no pairing or token state | Paired gadget required, and the account must be able to read the state dir: this path owns the Link session itself |
| Use for | Development and tests — the ACP handshake and prompt loop work end to end, mock replies labelled as mock | Live Muse through the service socket `/run/musegadget/musegadget.sock` (design: `docs/design/provisioning.md` §3). `link/exists` is answered from the service: a probe subscription's `ready` (2xx) or `error` (HTTP 404). Gap: voice notes and a history backlog have no socket op (`swarm-erj.46`); `link/status` says so | Live Muse when the service is not the right answer — kept selectable and tested, not the default |

muse-core never asks for, stores, or prints a token — pairing is Tom's
step, done with the official installer/CLI. The service transport reads no
pairing state at all: the service is the only owner of pairing and token state,
so the app's credential is a socket connection. The direct fallback still
reads the SDK's own state; without a `pairing.json` it fails fast with
`LinkNotPaired` and tells you how to pair.

### The retired pairing copy

`~/.musegadget-state` — the Dec 1 probe workaround — is never read
(`docs/design/provisioning.md` §3.2: rotation spends both tokens, so a copy
dies at the first rotation). If one exists, `link/status` reports it with its
exact path (`stale_state_copy`), and
`_ai.apothic/muse/core/forget_state_copy` removes it only when called with that
exact path and `confirm: true`. muse-core never deletes it on its own.

## 🧩 Muse features exposed

### Muse → machine — what a paired gadget serves Muse, exposed here as ACP extensions so the TUI can invoke them

| ACP extension | SDK source |
| --- | --- |
| `_ai.apothic/muse/device/system_run` | `Executor.system_run` (`/bin/bash -c`, timeout) |
| `_ai.apothic/muse/device/file_read` | `fileops.read` — 64 KiB chunks, `data_b64` |
| `_ai.apothic/muse/device/file_write` | `fileops.write` — 64 KiB chunks, partial + sha256 finalise |
| `_ai.apothic/muse/device/health` | `executor.device_health` — uptime, load, memory, disk, temp |
| `_ai.apothic/muse/device/guide` | muse-core's own guide (`identity.GUIDE`), also registered as the Link's `device.guide` command |
| `_ai.apothic/muse/device/info` | `musegadget info` — identity, pairing state |
| `_ai.apothic/muse/device/doctor` | `musegadget doctor` — setup checks |
| `_ai.apothic/muse/device/pair` | `musegadget pair` — opens the BLE setup window |
| `_ai.apothic/muse/device/unpair` | `musegadget unpair` — forgets the pairing |
| `_ai.apothic/muse/device/run` | `musegadget run` — how to serve commands (daemon, not a call) |

#### The `device.*` reply envelope — one schema regardless of SDK import

Every `device.*` extension answers with the same four keys, whether the
`musegadget` package is importable (the SDK branch) or not (the local
fallback):

| Key | Type | Meaning |
| --- | --- | --- |
| `ok` | bool | the command succeeded |
| `method` | string | the SDK-style command name, e.g. `device.file_read` |
| `payload` | object | the command's own fields; always an object, `{}` on failure |
| `error` | string or null | why it failed; `null` on success |

A reply carries exactly these four keys. The payload's fields are not
repeated at the top level, and the older per-method spellings (`has_more`,
`final`, `sha256` for `file.read`/`file.write`; `stdout`, `exit_code` for
`system.run`) exist only inside `payload`.

`device.health` — no params

```json
{"ok": true, "method": "device.health", "error": null,
 "payload": {"version": "muse-core/0.1.0", "hostname": "vici", "uptime_s": 428915,
             "load": [2.29, 3.13, 3.68],
             "memory_mb": {"total": 31723, "available": 10611},
             "disk_gb": {"total": 963.3, "free": 172.4}, "temperature_c": 86.0}}
```
`device.system_run` — `{"command": "uname -r"}`

```json
{"ok": true, "method": "device.system_run", "error": null,
 "payload": {"stdout": "6.16.3\n", "stderr": "", "exit_code": 0,
             "timed_out": false, "truncated": false, "duration_ms": 6}}
```
`device.file_read` — `{"path": "/etc/hostname"}`

```json
{"ok": true, "method": "device.file_read", "error": null,
 "payload": {"path": "/etc/hostname", "size": 5, "offset": 0,
             "next_offset": 5, "eof": true, "data_b64": "dmljaQo="}}
```
`device.file_write` — `{"path": "/tmp/note.txt", "offset": 0, "data_b64": "YWJj", "final": true}`

```json
{"ok": true, "method": "device.file_write", "error": null,
 "payload": {"path": "/tmp/note.txt", "size": 3,
             "sha256": "ba7816bf…", "complete": true}}
```
A non-final chunk's payload is `{"path", "received", "complete": false}`.

`device.info` — no params

```json
{"ok": true, "method": "device.info", "error": null,
 "payload": {"exit_code": 0, "stdout": "node_id: …\n", "stderr": ""}}
```
`device.doctor` — no params

```json
{"ok": true, "method": "device.doctor", "error": null,
 "payload": {"exit_code": 0, "stdout": "all checks passed\n", "stderr": ""}}
```
`device.run` — no params

```json
{"ok": true, "method": "device.run", "error": null,
 "payload": {"running": false,
             "how_to": "musegadget run   (or: sudo systemctl start musegadget)",
             "note": "The service stays connected to Muse and serves system.run / file.read / file.write / device.health."}}
```
`device.guide` — no params

```json
{"ok": true, "method": "device.guide", "error": null,
 "payload": {"format": "markdown", "guide": "# Apothic Muse Core\n\n…"}}
```
The same guide is attached to `link.register` as `commands_v2["device.guide"]`,
so Muse can fetch it from either side.

A failure keeps the same four keys and an empty payload, e.g.
`{"ok": false, "method": "device.file_read", "payload": {}, "error": "[Errno 2] No such file or directory: '/nope'"}`.

### Lifecycle — liveness and the wire contract

| ACP extension | Answers |
| --- | --- |
| `_ai.apothic/muse/core/ping` | process liveness: `pid`, `uptime_s`, `started_at`, `transport`, `protocol`, `version`, `started`. Reads nothing outside the process — no Link, no SDK, no disk — so it answers while the gadget is unpaired. |

`initialize` advertises the contract a client compares against, in
`agentCapabilities._meta["ai.apothic/muse"]`:

* **`protocol`** (integer, currently `1`) is the **only** compatibility gate.
  It changes only for an incompatible change to the extension surface.
* **`core_version`** (semver) is **diagnostic**: show it, do not refuse to talk
  over a difference in it.

Both come from `src/muse_core/version.py`, the one place the version string is
written (packaging reads it via `dynamic = ["version"]`).

### Device → Muse — Link chat primitives (`LinkSession`)

| ACP extension | SDK source |
| --- | --- |
| `_ai.apothic/muse/link/send` | `LinkSession.send_chat` |
| `_ai.apothic/muse/link/ask` | `send_chat` + correlate reply over `subscribe_chat` events |
| `_ai.apothic/muse/link/exists` | `LinkSession.open_side_chat` |
| `_ai.apothic/muse/link/history` | newest 50 events (live-subscription buffer; Link has no backlog) |
| `_ai.apothic/muse/link/events` | live `subscribe_chat` event stream (buffered) |
| `_ai.apothic/muse/link/voice` | `LinkSession.send_voice` (WAV ≤ 2 MiB) / `stream_tts` |
| `_ai.apothic/muse/link/status` | transport + pairing + registration state |

At most 4 gadget commands run at once (`MAX_CONCURRENT_INVOKES = 4` in the
SDK); muse-core enforces the same limit with a semaphore.

### The five panels Link cannot fill (swarm-72k)

Feed, Ideas, Goals, Library and Spaces are **Muse-app** surfaces, and the Link
carries no read for any of them: the SDK's client paths (`/chat/subscribe`,
`/chat/stream`, `/api/gadget/me`, `/voice/…`), its chat events
(`agent.status`, `task.status`, `delta.*`) and the service socket's three ops
(message, `subscribe_chat`, `muse_name`) name none of them. `LinkSession.request`
would carry a path if Muse had one — inventing one is not an option.

`_ai.apothic/muse/core/surfaces` answers that plainly, per surface: `supported`
and, for the unreadable five, a `reason`, the `evidence` that was checked and
what `would_close_it` (an upstream ask on the Link protocol). It carries no
content — never an empty list dressed as an answer — and
`tests/test_surfaces.py` asserts the SDK boundary against the clone itself, so
the day upstream adds one of these paths that test fails and points back here.

## 🚀 Run

```sh
./run.sh                     # service socket (the default), ACP over stdio
./run.sh --transport mock    # deterministic mock Link, no pairing
./run.sh --transport real    # direct Link fallback (needs readable pairing state)
./run.sh --version           # name, version and protocol, then exit
```

Configuration is the command line: `--transport`, `--state-dir`, `--sdk-src` and
`--endpoint` (see `src/muse_core/config.py`). The old `MUSE_*` variables still
work as a deprecated fallback and warn once on stderr.

`run.sh` adds `~/Code/acp-python/src` to `PYTHONPATH` if the `acp` package
is not already importable (a checkout of the official ACP Python SDK at
`~/Code/acp-python`). Or install it once: `pip install -e ~/Code/acp-python`.

### Build the artifact

```sh
python3 scripts/build_artifact.py
# dist/muse_core-<version>-py3-none-any.whl  +  dist/manifest.json
```

The build fails rather than lying: the wheel's own METADATA version must equal
`src/muse_core/version.py`, and its console script must point at
`muse_core.__main__:main`. `manifest.json` carries `version`,
`artifact_sha256`, `core_protocol`, `requires_python` and the exact
`Requires-Dist` set — the values an installer checks before installing.

`agent-client-protocol` is pinned `>=1.1.0,<2` in `pyproject.toml`. The history
is kept because it explains the code: up to 0.12.1 the SDK shipped
`acp/helpers.py` (`text_block`, `update_agent_message`, …) and 1.0.0 deleted
it, so an unbounded spec installed a wheel that then could not import. The
migration to 1.1.0 (swarm-l47d.8) absorbed that break by defining those four
one-line constructors in `src/muse_core/agent.py`; the chunk models they build
never moved, so the wire JSON is byte-identical to 0.8.1's. The ceiling stays
so the next break cannot install itself silently.

`tests/test_installed_package.py` proves the artifact is a real package: it
builds the wheel, installs it into a throwaway venv, and runs `--version` and a
mock headless conversation from that venv with the source tree off `sys.path`.

### The gadget SDK ships inside the artifact (swarm-erj.43, swarm-erj.76)

Nothing has to be cloned for `device.file_read` / `device.file_write` /
`system.run` / `device.health`: the wheel carries the SDK modules muse-core
actually imports under `muse_core/_vendor/`, with the upstream **LICENSE**
beside them and a **PROVENANCE.json** recording the upstream repo, the commit
(`11995aab`), the sha256 of every file copied, and — for the one file that is
modified rather than copied — the diff itself.

Cost, measured: **70,414 bytes** uncompressed across the nine bundled files plus
the two that are muse-core's own (`PROVENANCE.json`, `__init__.py`), and the
0.1.0 wheel is **87,534 bytes**. There is no download and no network step: the
subset travels in the artifact or not at all.

| Seam part | Branch in a shipped install | Why, and what it means |
| --- | --- | --- |
| `fileops` | **real** | Bundled: stdlib-only, so it costs nothing to carry. |
| `executor` | **real, patched** — `musegadget/executor.py` | Upstream imports `musegadget.link_client` at module scope (`executor.py:41`), and that reaches `cryptography` + `websockets`. The patch moves that import into `Executor.specs`, its only user, and changes nothing else — so `Executor.run`, which is every command this app makes, needs no crypto stack. This is **one named modification of an upstream file** (Apache-2.0 §4(b)), recorded in `PROVENANCE.json` with the upstream digest, the patched digest and the diff. |
| `description` | **stand-in** (`not bundled: ...`) | It *is* `link_client`. Under `--transport service` the running `musegadget` service owns the Link session, so muse-core never builds a `LinkSession` and never needs `DeviceDescription`; `muse_core.identity` registers the same payload itself. |

`real` stays exactly two values, and a modification is an object rather than a
caveat: a part resolved out of `_vendor` carries `Part.patches`, and
`Part.verify` reads the file, requires its sha256 to be the recorded one,
requires the patch set to be the set the provenance names, and replays each diff
**in reverse** — the result must hash to the recorded upstream digest. So
"upstream plus the named patch, and nothing else" is a property of the bytes, and
a hand edit fails even if someone doctors the recorded digest
(`tests/test_bundled_sdk.py::test_a_silently_patched_bundle_file_cannot_be_real`).

So the shipped runtime dependency set is exactly **`agent-client-protocol` +
`pydantic`** — `muse-core` declares nothing else, and a fresh venv with only
those two imports the core and resolves `executor` and `fileops` as real, with no
`cryptography` and no `websockets` in `sys.modules` or in site-packages
(`tests/test_installed_package.py`). `tests/test_declared_dependencies.py`
asserts the negative (no `musegadget`, `cryptography` or `websockets` in
`[project].dependencies`) and asserts the bundle's closure stays stdlib-only, so
the two cannot drift apart.

### What the app asks for at first run instead

Two things, and both are the *service*'s, not this package's:

1. **The musegadget service**, for anything live. Its own installer installs
   it into `/opt/musegadget` and that is where `cryptography`, `websockets`,
   BlueZ and root live. Mock mode needs none of it.
2. **A developer checkout**, only for `description` (and for `Executor.specs`,
   which needs the Link names to measure the registration envelope) and only via
   the explicit flag: `--sdk-src PATH` (or the deprecated `MUSE_GADGET_SDK_SRC`,
   which warns once on stderr). Without it those report `stand-in` and say why;
   no code silently reaches for a clone in somebody's home, `PYTHONPATH`, or a
   directory that happens to exist.

The direct `--transport real` path still needs a full SDK, because it opens
the Link itself. When it is missing, the error names what to install and the
flag to pass instead of pointing at a repo to clone.

`tests/test_declared_dependencies.py` fails when a shipped module imports
something nobody declared, and when `websockets` is missing or below the
SDK's floor.

## ✅ Test

```sh
python3 -m pytest tests/ -q
python3 tests/test_acp_stdio.py   # headless end-to-end over stdio
```
