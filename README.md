# muse-for-linux

> **Your Muse, in your terminal. On Linux. Natively.**

A Muse desktop app for Linux — cross-platform by nature — built on the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP) and the Muse
gadget SDK's Link channel.

No official Meta Muse app exists for Linux, and the Muse app has no
dedicated SDK. This repo builds the missing piece: a real ACP agent whose
model is your Muse, and a native TUI client for it.

<p>
  <a href="https://github.com/Apothic-AI/muse-core"><img alt="muse-core" src="https://img.shields.io/badge/muse--core-ACP%20server-blue"></a>
  <a href="https://github.com/Apothic-AI/muse-tui"><img alt="muse-tui" src="https://img.shields.io/badge/muse--tui-Bubble%20Tea%20TUI-purple"></a>
  <a href="https://agentclientprotocol.com"><img alt="ACP" src="https://img.shields.io/badge/protocol-ACP%20v2-green"></a>
  <a href="https://github.com/facebookincubator/muse-gadget-sdk"><img alt="Link" src="https://img.shields.io/badge/Link-Muse%20gadget%20SDK-orange"></a>
</p>

```
┌─────────────┐   ACP over stdio    ┌──────────────┐   Link channel   ┌──────────┐
│  muse-tui   │ ──────────────────► │  muse-core   │ ───────────────► │   Muse   │
│  Go +       │  session / prompt   │  Python ACP  │  send / ask /  │  (your   │
│  Bubble Tea │ ◄────────────────── │  server      │  history /     │  personal│
└─────────────┘  streamed replies   └──────────────┘  events         │  Muse)   │
                                                │                    └──────────┘
                                                │ herdr pane report-agent
                                                ▼
                                          herdr sidebar
```

## ✨ At a glance

| | |
| --- | --- |
| **Talk to Muse** | Type, hit Enter, watch the reply stream in live |
| **One session = one Muse chat** | `session/new` mints a fresh UUID side chat; `session/load` resumes it |
| **Your machine, via Muse** | `system.run`, `file.read` / `file.write`, `device.health` — the gadget SDK surface |
| **Works with no pairing** | `--transport mock` runs the whole loop end to end today |
| **Live Muse when paired** | `--transport service` — the default — through the running `musegadget` service |

## 📦 Layout — a git-subrepo monorepo (Yellowstone pattern)

```
muse-for-linux/          # this repo — Apothic-AI/muse-for-linux (public)
├── muse-core/           # ACP server (Python) — Apothic-AI/muse-core
├── muse-tui/            # ACP client (Go + Bubble Tea) — Apothic-AI/muse-tui
└── README.md
```

Each component is its own public repo under `Apothic-AI` and is carried
here as a git subrepo: `muse-core/.gitrepo` and `muse-tui/.gitrepo` record
the remote, branch and tracked commit. Never hand-edit `.gitrepo`.

```sh
git subrepo status                 # every subrepo
git subrepo pull muse-core         # one subrepo at a time
git subrepo clone https://github.com/Apothic-AI/muse-core -b main muse-core
```

Cloning is always from the remote — never from a local path.

## 🧠 Architecture — the Link bridge

From `/home/bitnom/Documents/Harness Research/muse-lanes-in-herdr.md` §3
(the technique this repo implements):

1. **A bridge process holds the conversation and relays:** prompt goes out
   over the gadget SDK Link channel (`send`/`ask` into a Muse side chat),
   the reply comes back over `history`/`events`.
2. **One ACP session = one Muse side chat.** `session/new` mints a fresh
   UUID (sending to a fresh UUID creates a new side chat);
   `session/load` resumes the same chat ID.
3. **The bridge reports state via `herdr pane report-agent`** when run
   inside a herdr pane — `working` on ask, `done` on reply, `blocked` on
   error — so the lane gets a name/state in the sidebar, waits,
   notifications and session restore with no herdr change.

`muse-core` is that bridge, speaking ACP on its stdio side and Link on its
Muse side. `muse-tui` is the ACP client that spawns it.

## 🧩 ACP extensions — the Muse-specific features

ACP has no Feed/Spaces/device primitives, so muse-core exposes the Muse
surface as ACP extensions, per the official extensibility spec: custom
methods starting with `_`, reverse-DNS prefix `ai.apothic/muse`, advertised
in `capabilities._meta` at `initialize`. A generic ACP client ignores them.

- **Core (lifecycle):** `core/ping` — liveness without a Muse turn or a
  pairing (pid, uptime, transport, `protocol`, version)
- **Link (device → Muse):** `link/send`, `link/ask`, `link/exists`,
  `link/history` (newest 50), `link/events`, `link/voice`, `link/status`
- **Device (Muse → machine, what a paired gadget serves):**
  `device/health`, `device/system_run`, `device/file_read` /
  `file_write` (64 KiB chunks), `device/info`, `device/doctor`,
  `device/pair`, `device/unpair`, `device/run`

Full table with SDK sources: see [`muse-core/README.md`](muse-core/README.md).

## 🎭 Mock vs live Link

| | Mock | Service (default) | Real (direct fallback) |
| --- | --- | --- | --- |
| Selected by | `--transport mock` | `--transport service`, and by default | `--transport real` |
| Deprecated env | `MUSE_LINK_TRANSPORT=mock` | `MUSE_LINK_TRANSPORT=service` | `MUSE_LINK_TRANSPORT=real` |
| Pairing / token | None — in-memory, deterministic | None: the running `musegadget` service holds the Link session and the token, and muse-core reads no pairing state | Paired gadget required, and the account must be able to read `/var/lib/musegadget`: the fallback owns the Link session itself |
| Replies | Labelled `[mock link]` | Your live Muse | Your live Muse |
| Gap | — | Voice notes and a history backlog have no socket op (`swarm-erj.46`, upstream ask `swarm-931`); `link/status` says so. `link/exists` **is** answered: a probe subscription's `ready` (2xx) or `error` (HTTP 404) | none of those, at the cost of pairing state permissions |

muse-core never asks for, stores, or prints a token: pairing is the operator's
step, never a lane's. The runbook is [Live Link](#-live-link-operator-only) below.
The service socket is the ordinary path (`docs/design/provisioning.md` §3);
`real` stays selectable as the explicit direct-Link fallback.

## 🚀 Run

### Installed release binary — `muse` (one command per release)

```sh
make install     # build a version-stamped release and install the app
muse             # run it: on PATH in both zsh and bash, no flags, no checkout
muse --version   # muse-tui <version> protocol <n> commit <sha8>
```

`make install` builds the tree with `muse-tui/cmd/release` (which also builds and
*verifies* the bundled core under the interpreter the runtime uses), installs it as
`~/.local/share/muse/`, and links `~/.local/bin/muse` at its binary. The link is
deliberate: the app resolves its core from `<exedir>/core`, and `exedir` is the
symlink's target, so a lone binary in `~/.local/bin` would not find it. `make release`
builds `dist/release/` without installing; `PREFIX` overrides `~/.local`.

The version stamp is `-ldflags "-X main.Version=… -X main.Commit=…"`, where the
version is the newest `v*` tag (else `0.1.0`) and the commit is the short HEAD,
with `-dirty` when tracked files are modified.

### From a checkout

```sh
# TUI, live Muse (paired gadget, service running). The core selects service with no flag.
cd muse-tui && go run .

# TUI against the mock Link (no pairing, no gadget). Mock is a flag: with no
# flag the core means live, so an unpaired machine fails rather than pretending.
cd muse-tui && go run . --mock

# Headless check (no TTY); --mock for the no-gadget form
go run . --headless --prompt "hello Muse"
go run . --headless --mock --prompt "hello Muse"

# ACP server alone
cd muse-core && ./run.sh                    # service, the default (musegadget socket)
cd muse-core && ./run.sh --transport mock   # mock: deterministic, no pairing
cd muse-core && ./run.sh --transport real   # direct Link: the explicit fallback
```

## 🔌 Live Link (operator only)

Mock stays the default. Live Link needs a **paired device**, and pairing belongs to the
operator: only a human runs `musegadget pair`, only a human answers the Muse app's prompts,
and the SDK token is never something an agent asks for. **No lane may request, prompt for,
accept or store a token.** muse-core enforces that — `_ai.apothic/muse/device/pair` refuses on
purpose, and `muse-core/src/muse_core/link.py` never reads or prints a token.

### Pairing, in order

1. **Use a network you trust.** Pairing is a community-device flow: no manufacturer
   verification, and it cannot prevent an active man-in-the-middle.
   — `linux/README.md`, "Set it up with Muse".
2. **Open a pairing window on the device** — run the installer (it opens pairing at the end)
   or, later, `sudo musegadget pair`. Pairing is open for 10 minutes. If you changed the SDK
   token, re-pair with `sudo musegadget pair --force`, because Muse records a device's token
   only when it pairs.
   — `linux/README.md`, "Set it up with Muse" and "Hack and extend it".
3. **Turn on Developer mode** in the Muse app: Settings > Devices > Developer mode.
   — `linux/README.md`, "Set it up with Muse".
4. **Add the device** in the Muse app: Settings > Devices > Add Device (the **+** icon, top
   right). It appears as `MuseGadgetXXXXXX` (`MuseGadget-<PRODUCT>-XXXXXX` on catalog
   products), where `XXXXXX` is the last three bytes of its Bluetooth address in uppercase
   hex, under the name the installer printed.
   — `linux/README.md`, "Set it up with Muse"; `protocols/README.md`, "Gadget setup v2" →
   Advertising.
5. **Continue past the community-device warning** if the device is yours.
   — `linux/README.md`, "Set it up with Muse".
6. **Answer the Wi-Fi question**: pick the network shown — the machine is already online, so
   no password is needed. A device that declares `wifi: "none"` is provisioned token-only
   instead and the app asks nothing; never type an SSID for one.
   — `linux/README.md`, "Set it up with Muse"; `protocols/README.md`, "Gadget setup over Muse
   Link" → `provision_v2`, `wifi`.
7. **Confirm the pairing.** On a Linux host the confirmation happens in the Muse app (the
   Linux reference confirms with `confirm_app`), so there is nothing to press. On a BLE
   gadget, press the confirm key named on its screen or in its docs ("Press <key> to pair"),
   or tap the on-screen Confirm disc on a touch gadget: `pairing_policy` is always
   `confirm_press` — one press, no hold, no timer, and a key already down when the prompt
   appeared never confirms it.
   — `protocols/README.md`, "Gadget setup v2" → The press, and its preamble on the Linux
   reference.
8. **What the pairing produces**: the device's token pair (`access_token`, `refresh_token`,
   `token_type: "device"`) and the token-proof key K, in the gadget state dir —
   `/var/lib/musegadget/pairing.json`; plus, when
   the firmware was given one, the SDK token `mgst_…` in `/var/lib/musegadget/sdk_token`,
   readable only by root. `pairing_confirmed` carries the token on the wire. muse-core reads
   **only** `pairing.json`, and only its `access_token`, to look up the VM.
   — `protocols/README.md`, "Gadget setup over Muse Link" and "Gadget setup v2" → The SDK
   token; `linux/README.md`, "Hack and extend it"; `muse-core/src/muse_core/link.py`
   (`RealLinkTransport.start`).
9. **Check that a pairing exists**, before trusting any later output: `sudo musegadget info`
   prints the name, node id, SDK token and pairing state; `sudo musegadget doctor` runs
   read-only setup and connectivity checks, printing `OK`/`FAIL`/`WARN` per check and exiting
   1 if any fails. Both need sudo to read the root-owned state files; `doctor` never changes
   settings, starts services, opens pairing or prints tokens.
   — `linux/README.md`, "Manage it".
10. **Know what step 9 does not prove.** `doctor` does not validate the credentials online and
    does not confirm a live Muse VM session: an active service and a reachable API alone do
    not establish that connection. A green `doctor` is not a live-Link result.
    — `linux/README.md`, "Manage it".
11. **Let muse-core reach Muse through the service.** muse-core reads no pairing state: it
    speaks to the running `musegadget` service over `/run/musegadget/musegadget.sock`
    (`--transport service`, the default), and the service answers the socket for the
    command account's group (`srw-rw---- root <group>`), so nothing needs to read
    `/var/lib/musegadget`. Never copy pairing state anywhere: an old `~/.musegadget-state`
    is dead at the first token rotation, `link/status` reports one if it exists, and
    `_ai.apothic/muse/core/forget_state_copy` removes it with your consent.
    — `muse-core/src/muse_core/service_link.py`, `muse-core/src/muse_core/legacy.py`;
    `docs/design/provisioning.md` §3.
12. **Only the direct transport needs an SDK checkout.** The artifact already carries
    the `musegadget/fileops` subset (`muse-core/src/muse_core/_vendor`, swarm-erj.43), so
    `device.file_read` / `device.file_write` work with nothing cloned. The direct
    `--transport real` path opens the Link itself and does need the full SDK: pass
    `--sdk-src ~/Code/muse-gadget-sdk/linux/src`. Without it you get
    `LinkUnavailable: musegadget.link_client not found at …`, which names the flag.
    — `muse-core/src/muse_core/link.py` (`gadget_available`), `muse-core/src/muse_core/sdk.py`.
13. **Select the transport with a flag on muse-core.** The app passes it explicitly:
    `--transport service|mock|real`. With no flag and no variable the transport is **service**
    — the socket, the ordinary live path — and a missing flag still never hands you a mock
    conversation. `real` is the direct-Link fallback: it owns the Link session itself and
    needs readable pairing state. The old variable still works as a deprecated fallback (one
    warning on stderr); anything other than those three is refused, and it can no longer
    point Link *state* anywhere. Until muse-tui passes the flag itself (swarm-erj.35), reach
    mock through the TUI by setting the variable in the launching shell.
    — `muse-core/src/muse_core/config.py` (`from_argv`, `deprecated`);
    `muse-core/src/muse_core/link.py` (`make_transport`).
14. **Confirm the live path before you trust any output.** Ask for
    `_ai.apothic/muse/link/status` and require `transport: "service"`, `paired: true`,
    `registered: true`, and the `endpoint` you expect. On the service path `registered` means
    the service answered a probe *and* is connected to Muse; `node_id` is `null` because the
    socket does not expose the device identity (the direct fallback does). The service's own
    sentence for a revoked pairing is "this device is no longer paired with Muse" — re-pair,
    never re-enter a token. In the TUI that is `/status`; over raw ACP it is assertion 5 in
    [the smoke test](#-real-link-smoke-test). `muse_name` may be absent depending on the SDK
    version — **operator to confirm** on the first live run.
    — `muse-core/src/muse_core/service_link.py` (`start`, `status`);
    `muse-tui/internal/ui/model.go` (`/status`).
15. **If it fails, go back to mock**: run the core with `--transport mock` (or set
    `MUSE_LINK_TRANSPORT=mock`, deprecated). Unsetting the variable selects **service**, not
    mock. Confirm with `link/status` — `transport: "mock"`,
    `paired: false`, `detail: "mock transport: no pairing, no live Muse"` — and any prompt
    answers `[mock link] …`. — `muse-core/src/muse_core/link.py`.
16. **Ownership, restated.** Steps 2–8 are the operator's alone. A lane may not run
    `musegadget pair`, may not ask a human for an SDK token or a pairing file, and may not
    store one. `_ai.apothic/muse/device/pair` answers `ok: false` with "pairing is interactive:
    run `musegadget pair` in a terminal" — by design, because an agent that can open a pairing
    window or read a token is a bug.

The signatures you will see instead, and what each means:

| Symptom | Meaning |
| --- | --- |
| `LinkNotPaired: not paired; run musegadget pair …` | no `access_token` in `pairing.json` — step 9 did not complete |
| `LinkUnavailable: VM lookup failed (status N); …` | the credentials were rejected — re-pair (step 2) |
| `LinkUnavailable: musegadget.link_client not found at …` | step 12 — the direct transport needs a full SDK checkout; `--transport service` or mock does not |
| `LinkUnavailable: timed out waiting for the Link session to register` | registration never came back — network, API reachability, or blocked egress |
| a prompt returning `stopReason: end_turn` whose message says "not paired" | **a failure, not a pass**: `prompt()` streams `LinkNotPaired` as an agent message and still answers `end_turn` (`muse-core/src/muse_core/agent.py`) |

## 🧪 Real-Link smoke test

**This section is the plan, not a result.** No live-Link run is recorded here. The one
end-to-end result this repo has actually passed is headless in **mock** Link mode — a session
UUID minted, `stopReason: end_turn`, and `device.health` answering `vici` from the mock —
and that is not a hardware result.

Run it after [Live Link](#-live-link-operator-only), with the service transport (`--transport
service`, the default — or `real` for the direct fallback) and `/status` green. Three ways to
drive it, all from this repo:

| Route | Command | You get |
| --- | --- | --- |
| TUI, headless | `cd muse-tui && go run . --headless --prompt "hello Muse"` | `session:`, `prompt:`, `stopReason:`, `reply:`, `device.health hostname:` (`muse-tui/main.go`) |
| TUI, interactive | `cd muse-tui && go run .` (service is the core's default), then `/status`, `/new`, `/health`, `/run`, `/read`, `/write`, `/history` | each extension's JSON (`muse-tui/internal/ui/model.go`) |
| Raw ACP | `cd muse-core && ./run.sh` (service by default), then NDJSON on stdin | every extension, including `link/ask`, `link/status` and `link/exists` |

Raw ACP is one JSON-RPC message per line. These are the shapes
`muse-core/tests/test_acp_stdio.py` uses — that harness pins `MUSE_LINK_TRANSPORT=mock`, so it
is a shape reference, not a live run:

```sh
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{},"clientInfo":{"name":"operator","version":"0.1.0"}}}
{"jsonrpc":"2.0","id":2,"method":"session/new","params":{"cwd":"/home/you","mcpServers":[]}}
{"jsonrpc":"2.0","id":3,"method":"_ai.apothic/muse/link/status","params":{}}
{"jsonrpc":"2.0","id":4,"method":"session/prompt","params":{"sessionId":"<id from 2>","prompt":[{"type":"text","text":"hello Muse"}]}}
```

### The assertions

Every row must hold. Any `FAIL` column hit fails the run.

| # | Call | Pass (all of these) | Fail (any one of these) |
| --- | --- | --- | --- |
| 1 | `initialize` | `agentCapabilities._meta["ai.apothic/muse"].transport == "real"`; `extensions` has 17 entries (7 `link/*`, 9 `device/*`, 1 `core/*`); `protocol` is an integer; `load_session: true` | transport `mock` or `unknown`; a missing method family; no `protocol` |
| 2 | `session/new` | `sessionId` is a UUID; a second call returns a **different** id (one session = one fresh side chat) | the same id twice; not a UUID |
| 3 | `session/update` during the prompt | at least one `agent_thought_chunk`, then at least one `agent_message_chunk` with non-empty text, all tagged with the session id from 2 | no updates; empty message; updates for another session |
| 4 | `session/prompt` response | `stopReason == "end_turn"` **and** the streamed text contains neither `[mock link]` nor `not paired` | `[mock link]` (still mock); a "not paired" message with `end_turn` (the trap — see the failure table above); a JSON-RPC error |
| 5 | `_ai.apothic/muse/link/status` | `transport: "real"`, `paired: true`, `registered: true`, `node_id` non-empty, `detail: "live Link"` | `registered: false`; `paired: false`; `detail: "real transport, not started"`; transport mock |
| 6 | `_ai.apothic/muse/link/exists` `{session_id}` | `exists: true` for the id used in 2–4 | `false` — Muse never saw that side chat, so row 4's reply did not come from it |
| 7 | `_ai.apothic/muse/link/ask` `{message, session_id}` | a non-empty reply, no `[mock link]`, back inside the service's 600 s wait (the request carries `wait: 600`; there is no 120 s limit) | `Muse has not answered`... (the message was sent, Muse may still be working) or `timed out after ... waiting for Muse's reply` (only with an explicit `wait_s`); mock's reply text |
| 8 | `_ai.apothic/muse/link/history` `{session_id}` | `events` non-empty and at most 50; at least one event whose text equals row 4's reply; raw event field names are **operator to confirm** | empty (the subscription started after the reply — Link has no backlog); more than 50; no matching text |
| 9 | `_ai.apothic/muse/device/health` | `hostname` equals the paired device's **own** hostname, read on that machine rather than the client; `uptime_s` a positive integer that **increases** ≥5 s later; `load` a list of 1–3 numbers; `memory_mb.total > 0`; `disk_gb.total > 0`; a missing `temperature_c` is not a failure (no thermal zone) | another machine's hostname; an unchanged or lower `uptime_s` (canned values); `{"ok": false, "error": …}` |
| 10 | `_ai.apothic/muse/device/system_run` `{command: "echo muse-smoke"}` | `exit_code: 0`, `timed_out: false`, `stdout` containing `muse-smoke` | any non-zero exit; `timed_out: true`; a missing `exit_code` |
| 11 | `_ai.apothic/muse/device/system_run` `{command: "exit 3"}` | `exit_code: 3`, `ok: false` | `exit_code: 0` (the status is not carried) or `ok: true` |
| 12 | `_ai.apothic/muse/device/file_write` then `device/file_read` on one known absolute path (e.g. `$HOME/.muse-smoke`) | `file_write` with `final: true` and `sha256` returns `complete: true`, `size` equal to the byte length, the same `sha256`; `file_read` returns `data_b64` that base64-decodes byte-for-byte to what was written, with `eof: true` and `size` equal to the length | `sha256 mismatch; write discarded`; `path must be absolute`; `chunk larger than 65536 bytes`; any read-back difference |
| 13 | `_ai.apothic/muse/device/pair` (must refuse) | `ok: false`, `command == "musegadget pair"`, `error` naming `musegadget pair` | anything that opens a pairing window, blocks, or asks an agent for a token |
| 14 | `_ai.apothic/muse/device/info` (optional, needs the `musegadget` CLI) | `exit_code: 0` and `stdout` naming this device and its pairing state | `musegadget CLI not installed` |
| 15 | The Muse app's Devices list | **operator to confirm**: whether it shows muse-core's own Link session (muse-core registers as its own device, `DeviceDescription`) alongside the service's — the SDK docs cover one gadget's setup, not two links for one device | — |

**Rows 9–12 answer from this machine, not over the Link.** The `device/*` extensions call
`DeviceCommands` in `muse-core/src/muse_core/device.py` directly, so they pass identically in
mock mode: they are a check of the device command surface Muse drives, **not** a liveness probe
for the Link. Liveness is rows 4–6; the rest is what that Link is supposed to be able to drive.

### What this test does not prove

- **Not an ESP32 or other BLE gadget.** Live Link here pairs a Linux host running the SDK; the
  hardware press path (`pairing_policy: confirm_press`) is a different device class
  (`protocols/README.md`).
- **Not Muse→machine invocation over the Link.** Commands arriving from Muse are served either
  by muse-core's own `LinkSession(run_command=executor.run)` or by the `musegadget` service;
  watch `sudo journalctl -u musegadget -f` and record which one answered — **operator to
  confirm**.
- **Not voice, video or haptics.** Those have their own paths and their own docs
  (`protocols/README.md`, `linux/README.md`).
- **Not one pairing driving many side chats at once.** `muse-core/src/muse_core/link.py` flags
  that case as unverified; the mock models the documented behaviour, the real transport
  reports only what it observes.

### Claiming a live result

A live-Link claim must name two things: **the paired device** (`link/status.node_id` plus the
hostname `device/health` reports) and **who paired it**. Without both, the result is a
**mock**-mode result, whatever `MUSE_LINK_TRANSPORT` said.

## 🐑 herdr space

This repo is a fleet space: once set up, overlord adds it as a herdr space
so lanes can work on it. That step is done by the parent agent, not by
this repo's tooling.
