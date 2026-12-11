# Provisioning — the app installs what it needs, on first run, by itself

**Bead:** `swarm-erj.26` · **Half:** `muse-tui` (drives everything) + `muse-core` (ships in the artifact)
**Status:** design, 2026-12-01 · **Companion:** `docs/design/lifecycle.md`
**Worktree:** `lane/lifecycle-design`, base `cc031f0`

Answers the six numbered questions in `swarm-erj.26` in order, with `file:line` for
every claim about current behaviour. Anything I could not settle from the code is
**UNKNOWN** with the experiment that settles it (§8).

> **Mock/live rule.** Everything below about live Link and pairing is a reading of the
> code and of this machine's installed SDK, at mock-mode evidence level. Nothing here
> is a hardware result. No lane can pair a gadget, so no lane can produce a real-mode
> provisioning result; the real half of the acceptance test is **BLOCKED** on the
> operator (§6).

---

## 0. Decisions in one screen

| # | Question | Decision |
|---|---|---|
| 1 | What is provisioned, and where | one app root per XDG category under `muse-for-linux`, all `0700`; artifact in `XDG_DATA_HOME`, mutable state in `XDG_STATE_HOME`, downloads in `XDG_CACHE_HOME`, prefs in `XDG_CONFIG_HOME`, lock/pid in `XDG_RUNTIME_DIR`. Versioned immutable artifacts with a `current`/`previous` symlink pair. |
| 2 | How the SDK arrives | **not bundled as a whole and never cloned by the user.** The *service* (with the full SDK) is installed by the SDK's own Apache-2.0 installer into `/opt/musegadget` by root; muse-core bundles only the **three stdlib-only modules it actually imports**. `MUSE_GADGET_SDK_SRC` becomes a developer flag. Licence verified: Apache-2.0. |
| 3 | Token and pairing state | **the app does not own the token, and does not read it.** muse-core talks to the already-running `musegadget` service over its local Unix socket; the service is the single Link session and the sole refresher of the token. A rotated token therefore has no path *into* the app and cannot invalidate it. |
| 4 | Progress and failure | a resumable journal, seven named steps, one animated state per step, and a written sentence plus a fix action per failure class. No stack traces, no bare exit codes. |
| 5 | Offline and partial states | six named states, each with a detection, a sentence and a self-repair action. |
| 6 | Acceptance | `TestCleanEnvProvisionMock` — `env -i`, empty app root, run the TUI, reach a mock conversation with no user-side install step. `TestCleanEnvProvisionReal` is **BLOCKED** on pairing. |

---

## 1. Q1 — What must be provisioned, and where it lives

### 1.1 What exists today

| Thing | Where it is now | Evidence |
|---|---|---|
| muse-core source | a git subrepo next to the TUI executable or on `PATH` | `muse-tui/main.go:141-155` |
| its interpreter | `~/.venvs/muse-core/bin/python` if present, else system `python3` | `muse-core/run.sh:11-12`, `:22-25` |
| its import path | `PYTHONPATH=src` (plus `~/Code/acp-python/src` in the fallback) | `run.sh:12`, `:15-21`, `:25` |
| its declared deps | `agent-client-protocol>=0.8.1`, `pydantic>=2` | `muse-core/pyproject.toml:11-14` |
| deps it *actually* needs | `cryptography`, `websockets` are used by the SDK seam's transitive imports but are **not declared** — installed by hand | `musegadget/linux/pyproject.toml` (`cryptography>=3.3.2`, `websockets>=15`); `muse-core/pyproject.toml:11-14`; `planning.md` §6 item 3 |
| the SDK | a clone at `~/Code/muse-gadget-sdk/linux/src`, added to `sys.path` at import time | `muse-core/src/muse_core/sdk.py:118-135` (`source_path`, `_add_source_to_path`) - **before swarm-erj.43**; that bead moves the default source to the bundled subset and leaves the checkout to `--sdk-src` |
| the SDK service | installed by root into `/opt/musegadget`, unit `/etc/systemd/system/musegadget.service` | `muse-gadget-sdk/linux/install.sh` (`PREFIX`, `VENV`, `UNIT` at the top of the file) |
| pairing + identity | `/var/lib/musegadget/{pairing,identity}.json`, root-only, and the SDK can be redirected with `MUSEGADGET_STATE_DIR` | `musegadget/config.py:25-30`, `:56`; measured `drwx------ root root /var/lib/musegadget` |
| the stale copy | `~/.musegadget-state/` (identity 32 B, pairing 1067 B, copied 2026-12-01 02:02) | measured; this is the `MUSEGADGET_STATE_DIR` probe workaround `planning.md` §3 forbids |
| last-session id | `$XDG_STATE_HOME/muse-tui/last-session` | `muse-tui/internal/session/session.go:52-79` |
| mock chats | `$XDG_STATE_HOME/muse-core/mock/chats/` | `muse-core/src/muse_core/mockstore.py:53-60` |
| logs | **none.** The core's stderr is discarded | `muse-tui/internal/acp/client.go:110` (`cmd.Stderr = nil`) |

Four different roots, three different owner conventions, one secret directory root
cannot read, and no logs. That is the actual starting point.

### 1.2 One app root, per XDG category

XDG separates *data* (installable, backed up) from *state* (mutable, expendable) from
*cache* (disposable) from *config* (user-edited) for exactly the reasons this app
needs. "One root" is therefore honoured as **one name, `muse-for-linux`, under each
XDG base**, each created `0700`:

```
$XDG_DATA_HOME/muse-for-linux/            default ~/.local/share/muse-for-linux   0700
├── core/
│   ├── 0.1.0-9f2a1c33/                   immutable artifact (see §1.3)
│   │   ├── bin/muse-core                 launcher, absolute interpreter path
│   │   ├── venv/                         interpreter + agent-client-protocol + pydantic
│   │   ├── lib/.../muse_core/_vendor/    the SDK subset, verbatim from the pinned commit (swarm-erj.43)
│   │   │   ├── musegadget/__init__.py    the SDK's own version literal
│   │   │   ├── musegadget/fileops.py     file.read / file.write - stdlib only
│   │   │   ├── musegadget/LICENSE        Apache-2.0 text, verbatim
│   │   │   └── PROVENANCE.json           upstream repo + commit + sha256 per file
│   │   └── manifest.json                 version, artifact_sha256, core_protocol, source_commit
│   ├── current -> 0.1.0-9f2a1c33
│   └── previous -> 0.0.9-1b7e44d0
$XDG_STATE_HOME/muse-for-linux/           default ~/.local/state/muse-for-linux   0700
├── last-session
├── mock/chats/<session-id>.json
├── logs/core-<timestamp>.log             bounded ring, last 5 kept
└── provision.json                        the resumable journal (§4)
$XDG_CACHE_HOME/muse-for-linux/           default ~/.cache/muse-for-linux         0700
└── downloads/<artifact>-<sha8>.tar.zst{,.sha256}
$XDG_CONFIG_HOME/muse-for-linux/          default ~/.config/muse-for-linux        0700
└── config.toml                           transport, core path override, theme
$XDG_RUNTIME_DIR/muse-for-linux/          fallback: <state root>/runtime          0700
├── tui.lock                              single-instance flock (lifecycle §4.2)
└── core.pid                              pid + start time + artifact path
```

Rules that make this a design and not a directory listing:

- **`0700` on every directory the app creates**, matching the one precedent that is
  already right: `session.go:111` creates its directory with `0o700`.
- **Nothing in the artifact is written after install.** A mutable file inside
  `core/<version>/` is a bug: it is what makes checksum verification and rollback
  meaningless.
- **`XDG_*` are honoured and never required.** With all of them unset the paths
  resolve under `~/.local` / `~/.config` exactly as above. `HOME` itself may be
  unset: resolve it with `getpwuid`, because `os.UserHomeDir` **fails** without
  `HOME` (`session.go:66-70`) and that is the `env -i` bug in `lifecycle.md` §6.
- **`XDG_RUNTIME_DIR` may be absent** (not set on every shell, not set under `env
  -i`). Fall back to `<state root>/runtime` and note the weaker guarantee: the pid
  file is then not guaranteed to be cleaned by the OS on logout, which is why the
  stale-core reap validates the pid's start time before signalling (`lifecycle.md`
  §4.1).
- **The state root is the only mutable root**, so "reset the app" is one `rm -rf` of
  `XDG_STATE_HOME/muse-for-linux`, and "uninstall" additionally removes the data root.

Why not literally one directory: a single directory would put a 40 MB immutable
artifact and a session id in the same tree, so a user clearing state loses the
install, and an upgrade writes into a directory that is also user-writable state. The
XDG split is the standard answer and costs one variable per category — and the app
supplies them, not the user (`lifecycle.md` §6.3).

### 1.3 Upgrade and rollback

- Install writes a **new** versioned directory, fully, and verifies `artifact_sha256`
  and the venv's imports (`python -c "import muse_core, acp, pydantic"`).
- Only then does it `rename(2)` a temp symlink over `current`, and move the old
  `current` to `previous`. A crash before the rename leaves junk in the data root,
  never a broken `current`.
- **Rollback** is the same operation in reverse: `current -> previous`. It is the `r`
  action behind every "the app's own copy is damaged" sentence
  (`lifecycle.md` §2.6, §5.3).
- **GC** keeps `current`, `previous`, and the version named in `provision.json`; it
  deletes older versioned directories at the *end* of a successful launch, never
  during one.
- The mock store and `last-session` live outside the artifact, so an upgrade never
  touches a conversation.

---

## 2. Q2 — How the SDK arrives without the user cloning a repo

### 2.1 The licence, verified

- `muse-gadget-sdk/LICENSE` line 1: **"Apache License / Version 2.0, January 2004"**.
- `linux/pyproject.toml` declares `license = "Apache-2.0"`.
- No `NOTICE` file exists at the repo root or under `linux/` (measured; a NOTICE is
  optional, and its absence means §4(d) obligations do not apply).

**Bundling is therefore permitted**, with the standard obligations: ship the licence
text verbatim, and mark modified files. §4(b) **does** trigger: `swarm-erj.76` patches
one bundled file (`musegadget/executor.py` - the Link import moved into the one
function that uses it, see §2.2), so that file is marked in `PROVENANCE.json` with
the reason, the upstream digest, the patched digest and the diff, and the seam fails
a patch it was not told about.

### 2.2 What is actually bundled — a subset, not the SDK

muse-core imports three things from `musegadget` (resolved in `load()`,
`muse-core/src/muse_core/sdk.py:415-448`):

| Seam part | Module | What it imports, measured on the pinned clone |
|---|---|---|
| `fileops` | `musegadget/fileops.py` | **stdlib only** (`base64, contextlib, errno, hashlib, json, os, stat, sys`) — bundle it |
| `executor` | `musegadget/executor.py` | stdlib for its own names, but `executor.py:41` imports `musegadget.link_client` at module level → `musegadget.noise` → **cryptography + websockets** — do not bundle |
| `description` | `musegadget/link_client.py` | `musegadget.noise` (`link_client.py:52`) → **cryptography + websockets** — do not bundle |

> **Correction, swarm-erj.43.** The first draft of this section — and the bead's own
> description — said `executor.py` imports stdlib only. That is true of the names it writes
> and false of its *closure*: `executor.py:41` imports `link_client`, so bundling the executor
> would drag the Noise client, `cryptography` and `websockets` into a shipped install — exactly
> what bundling a subset exists to avoid. The grep behind the bead's claim read `executor.py`'s
> own import lines and stopped there. So the artifact bundles **`fileops` only**; `executor` and
> `description` are labelled stand-ins, and a full checkout passed as `--sdk-src` still upgrades
> both to `real`. `tests/test_bundled_sdk.py` asserts the bundled subset is stdlib-only, so the
> claim can only ever be true of what actually ships.

#### Acceptance criterion 2 of swarm-erj.43 — met by swarm-erj.76

The bead asks that a clean venv with only `agent-client-protocol` and `pydantic`
resolve **both** `executor` and `fileops` as `real`. `swarm-erj.43` left
`executor` a labelled stand-in and recorded why; `swarm-erj.76` closed it, and the
two halves of that were never separable:

1. **The lazy import.** The closure of `executor.py` is measured, not guessed.
   `commands.py`, `device_guide.py`, `reaper.py` and `config.py` are stdlib-only,
   so bundling them costs nothing. **One** import in the closure is third-party:
   `executor.py:41`, `from musegadget.link_client import (...)`, which reaches
   `musegadget.noise` and therefore `cryptography` + `websockets`. All six names it
   binds are used inside `Executor.specs`, the registration-envelope budget check,
   so the import now lives there. `Executor.run` - which is all `muse_core.device`
   calls (`system.run`, `file.read`, `file.write`, `device.health`) - never touches
   those names, so the patch is behaviour-preserving for every path this app takes.
2. **The seam that can say so.** `real` still means exactly two values, and a
   modification is an object rather than a caveat: `Part.patches`, a tuple of
   `sdk.Patch`. `PROVENANCE.json`'s `modifications` records the path, why, the
   upstream sha256, the patched sha256 and the unified diff itself. `Part.verify`
   now, for a part resolved out of `_vendor`: reads the file, requires its sha256 to
   be the recorded one, requires the set of patches to be the set the provenance
   names, and for each patch replays the diff **in reverse** and requires the result
   to hash to the recorded upstream digest. So "shipped = upstream + the named
   patch, and nothing else" is a property of the bytes, not of a comment. A hand
   edit that is not in the patch fails the digest check; a doctored digest still has
   to survive the replay. Both are tests, not claims
   (`test_a_silently_patched_bundle_file_cannot_be_real`).

Measured, in a throwaway venv installed from the wheel with only the declared
dependencies: `executor=real fileops=real description=stand-in`, `executor` resolved
from site-packages, `executor_patches == ["musegadget/executor.py"]`, no
`cryptography` or `websockets` in `sys.modules` and none in site-packages
(`test_installed_package.py`).

`description` stays a **stand-in** and that is not a divergence to close: it *is*
`link_client`, and under the service transport the musegadget service owns the Link
session, so muse-core never builds one. `muse_core.identity` registers the same
payload itself.

`specs()` is consequently the one call that still needs the full SDK's Link names.
Under the service transport the service owns registration, so this is a named
boundary rather than a regression; it is asserted, not left to be discovered
(`test_the_bundled_executor_serves_device_commands_without_the_link_stack`).

So:

- **Bundle** `musegadget/__init__.py`, `fileops.py`, `commands.py`,
  `device_guide.py`, `reaper.py`, `config.py`, `data/guide.md`, `LICENSE`, the patched
  `executor.py`, and `PROVENANCE.json` naming the upstream commit
  (`11995aabfb415dd3818a0ab62234b8e0b6da4c46`, 2026-11-30, measured in the clone).
  Measured cost after `swarm-erj.76`: **70,414 bytes** uncompressed across the nine
  bundled files plus the two that are muse-core's own, and the 0.1.0 wheel is
  **87,534 bytes** (it was 65,154 with `fileops` alone). Nothing is downloaded at
  first run.
- **Do not bundle** `link_client.py` or anything that reaches the Noise stack. That
  is where `cryptography` and `websockets` come from, and those two are the entire
  reason a fresh install needs wheels at all (`planning.md` §6 item 3).
- **Retire the `description` part under the service transport**
  (`§3`): when the service registers the device, muse-core never builds a
  `LinkSession` and never needs `DeviceDescription`. The seam keeps three part names
  so its contract does not change; `description` reports `stand-in` with the reason
  "provided by the musegadget service", which is *true* rather than a degradation
  (`muse_core/sdk.py:204-222` records exactly that kind of reason, and
  `Part.verify` at `sdk.py:319-340` makes a false claim fail a test).

Net dependency set for a shipped core: **`agent-client-protocol` + `pydantic` + the
standard library**. That is a `pip install` into a venv that fits in a few megabytes,
and it makes `python3-venv` the only system prerequisite for mock mode.

### 2.3 The service still gets the whole SDK — from its own installer

Real Link needs the SDK *service*, which needs `cryptography`, `websockets`,
`python3-dbus`, `python3-gi`, BlueZ and root. That is upstream's installer's job, not
ours (`install.sh` installs distro packages, a pinned checksum-verified `uv`, the venv
in `/opt/musegadget`, the systemd unit, and the BlueZ MTU drop-in). Our step is to run
it **automatically and without a user command** (`planning.md` §4 step 2), through a
privilege dialog, with its progress surfaced in the TUI (§4, §5).

Two consequences worth stating because they shape the failure text:

1. The installer needs the network and root; both can be absent. Both have a sentence
   and a retry (§5).
2. The installer is the *only* thing that writes `/var/lib/musegadget` (mode `0700`,
   root-owned — measured). Nothing else in this app may try.

### 2.4 If bundling were disallowed

Then the fallback is a pinned release with checksum verification into
`<data root>/sdk/<version>/`, verified against a hash embedded in the TUI, with the
same `previous`/rollback discipline as §1.3. It is not preferred: it adds a download
dependency to a step that currently has none, and puts a network failure between a
user and a working mock conversation. Recorded for completeness only.

---

## 3. Q3 — Token and pairing state: the app does not own it

This is the durable answer the bead asks for, and it consumes `planning.md` §6 item 4
rather than inventing a second one. `planning.md` offers two options; this is the
second, with the reasoning that eliminates the first.

### 3.1 The facts

| Fact | Evidence |
|---|---|
| Pairing state is root-only | measured `drwx------ root root /var/lib/musegadget`; `pairing.json` written `0600` (`musegadget/config.py:141-160`) |
| A *service* already owns the Link session | `/etc/systemd/system/musegadget.service`, `ExecStart=/opt/musegadget/venv/bin/musegadget run`; running on vici since 2026-12-01 01:40 (measured `systemctl status`) |
| That service refreshes the token itself | `musegadget/service.py:262-291` (`_maybe_refresh`), rotation cadence `TOKEN_REFRESH_AGE_S = 3 * 3600` |
| Rotation replaces **both** tokens | `service.py:283-289` rewrites `access_token` *and* `refresh_token`, then `config.save_json` |
| On a rejected token the pairing is deleted | `service.py:290-291` (`delete_json`) |
| The service exposes a local Unix socket with exactly the primitives muse-core needs | `service.py:297-312` (`serve_local`: one JSON line in, one out; `wait` for the reply), `:314-390` (`{"op":"subscribe_chat"}` NDJSON stream), `:305-308` (`{"op":"muse_name"}`) |
| The socket is group-readable by the command account | `service.py:307-312` `chown(root, account.gid)` + `chmod 0o660`; measured `srw-rw---- root bitnom /run/musegadget/musegadget.sock` |
| Default socket path | `musegadget/config.py:27-28` (`/run/musegadget/musegadget.sock`) |
| The CLI is a socket client, so this is a supported public surface | `musegadget/cli.py:145-190` (`send-user-msg` opens the socket, one request line, optional wait) |
| muse-core today reads the pairing file directly and builds its own session | `muse-core/src/muse_core/link.py:470-525` (`config.load_json(config.PAIRING_FILE)`, `fetch_vms_with_status`, `LinkSession(...)`) |
| Replies do not name the message they answer; the SDK serialises one waiter per chat | `service.py:99-101`; mirrored in `link.py:571-580` |

### 3.2 Why `~/.musegadget-state` goes stale — the precise mechanism

It is not "the copy ages". Rotation is **destructive on both fields**
(`service.py:283-289`): a refresh hands back a *new* refresh token, so the old one is
spent. Copy the directory at 10:00, let the service rotate at 12:00, and the copy now
holds:

- an `access_token` the API has already rejected, and
- a `refresh_token` already redeemed — it cannot refresh itself into validity again.

There is no self-healing path. The copy is dead the moment the service rotates, and
the service rotates on a 3-hour timer whether or not anything is watching. That is
why `planning.md` §6 item 4 calls it a probe workaround: it worked for one afternoon.

### 3.3 The decision

> **muse-core never reads pairing or identity state. It speaks to the running
> `musegadget` service over `/run/musegadget/musegadget.sock`, which is the single
> Link session and the single owner of the token.**

A new transport, `ServiceLinkTransport` (bead P4), implements the existing
`LinkTransport` interface (`link.py:93-160`) over that socket:

| Primitive | Socket request | Notes |
|---|---|---|
| `ask(message, session_id)` | `{"message": …, "session_id": …, "wait": N}` | the service already implements send-then-wait; this is the SDK's own `send_and_wait` pattern, which is also what `swarm-erj.22` wants for fresh chats |
| `send(message, session_id)` | `{"message": …, "session_id": …}` (no `wait`) | |
| live events | `{"op":"subscribe_chat","session_id":…}` → NDJSON `ready` / `chat_event` / `error` | replaces `_ensure_subscriber` (`link.py:601-624`) |
| Muse's name | `{"op":"muse_name"}` | replaces the identity-heavy `link/status` path (`link.py:625-644`) |

### 3.4 How a refreshed token reaches the app — it does not, and that is the point

The app's only credential is a **socket connection**, not a token. Concretely:

1. The service rotates the token in place (`service.py:283-289`). The live
   `LinkSession` is unaffected; no file the app could read ever changes.
2. If the service restarts or its connection drops, the socket stream emits a terminal
   `{"type":"error", …}` record and closes (`service.py:414-421`). muse-core sees EOF,
   reports "Link reconnecting" to the TUI, and reconnects with backoff — the same
   behaviour `musegadget send-user-msg` has (`cli.py:145-190`).
3. If the pairing is revoked, the service deletes the pairing file
   (`service.py:290-291`) and every socket request answers `{"ok": false, "error":
   "not connected to the Muse"}`. muse-core turns that into one sentence — "This
   device is no longer paired with Muse" — and the wizard's re-pair step, never into
   "refresh your token".

**There is no propagation window, no copy to invalidate, and no file whose staleness
can break the chat.** The refresh problem stops existing rather than being solved.

### 3.5 Why the alternatives are rejected

| Option | Why not |
|---|---|
| Shared group / ACL on `/var/lib/musegadget` | `config.save_json` **replaces** the file with a fresh `0600` inode on every rotation (`config.py:141-160`: `os.open(…, 0o600)` + `os.replace`). An ACL on the file is destroyed at exactly the moment it matters, so it needs a systemd path-unit that races the service. It also widens a deliberately root-only secret to a user-readable file for no functional gain — the same data is available through the socket without exposing the refresh token. |
| Copy the directory and set `MUSEGADGET_STATE_DIR` | §3.2: dead after one rotation. This is the workaround the plan forbids shipping (`planning.md` §3). |
| Keep both sessions (service *and* muse-core) | Two clients on one chat steal replies, because Muse's replies do not name their message and the SDK serialises one waiter per chat (`service.py:99-101`). The service would also have to know which of its registrations is answering, and the device identity is registered twice. |
| Ask the user for the token again | The token is not the pairing. Re-entering an SDK token does not restore a pairing, and `config.sdk_token_hint` (`config.py:100-108`) warns that a changed token only takes effect after pairing again. |

### 3.6 What muse-core loses, and what it says about it

The socket exposes four operations, not the whole `LinkSession`. Each gap gets an
honest behaviour and a filed bead (P6), never an invented one:

| Gap | Honest behaviour |
|---|---|
| `open_side_chat` / `exists` (used by `link.py:616-619`) | answer "unknown" for the real transport; **never claim a real-Link resume**. `session.go:10-17` already documents that a live chat has no replayable backlog, so this matches reality instead of papering over it. |
| `history` (Link keeps no backlog — `link.py:20-24`, `:621-624`) | empty list plus a note; the TUI already reports restored-vs-live (`session.go:170-177`). |
| `voice` (`link.py:153-160`) | "voice notes need the direct Link and are not available on this transport yet" — a sentence, not an error code. |
| device commands (`system.run`, `file.read`/`file.write`, `device.health` — `muse-core/src/muse_core/device.py:112-191`) | unaffected: they run in-process against the bundled `executor`/`fileops` subset (§2.2), not through the Link. |

Two of those four are candidates for an upstream ask on the SDK's socket protocol
(`open_side_chat`, `voice`); the bead files it as an upstream gap, not as our work.

---

## 4. Q4 — Progress and failure

### 4.1 The steps, named

Every step is a record in `provision.json`, written atomically after completion
(atomic write is already the house pattern: `musegadget/config.py:141-160`,
`session.go:102-125`). A crash resumes at the first record that is not `done`, which
is what "resumable" means here — no re-downloading, no re-pairing.

| Step | What it does | Needs | Skipped when |
|---|---|---|---|
| `P1 preflight` | OS/distro, free disk (≥ 200 MB), network reachability, BlueZ presence | nothing | never |
| `P2 core artifact` | resolve or install the versioned artifact (§1.3) | network **only if** not already resolved | artifact already verified |
| `P3 sdk service` | run `install.sh` (pinned, from the vendored copy) into `/opt/musegadget`, enable+start the unit | root, network, BlueZ, **the SDK token from S3** | service already active and enabled (by evidence, not a remembered flag) |
| `P4 sdk token` | prompt in the TUI; hand to the privileged step; store in `/var/lib/musegadget/sdk_token` | operator paste | token already present |
| `P5 pairing window` | open Bluetooth pairing, show `MuseGadgetXXXXXX`, 10-minute window, re-openable | root, the operator's phone | already paired |
| `P5b pairing access` | make `/var/lib/musegadget/pairing.json` readable by the account that runs the app: `chown` it to that account, `chmod 0600`, and `chmod 0701` on the state directory when the user cannot traverse it (§4.4) | the account's own privileges, plus the elevation path for the chown/chmod | no pairing yet, or the file already opens for that account and is owner-only (by an `open()`, not a stat) |
| `P6 verify` | socket connect → `muse_name` → one real round trip | paired device | never (this is the pass condition) |
| `P7 finalize` | write `config.toml` (`transport = "real"`), mark journal complete, GC old artifacts | nothing | never |

`P2` is the only step mock mode needs. That is deliberate: a developer without a
gadget reaches a working conversation after one step, and the user with a gadget sees
the same progress machinery for the other seven.

**Correction, swarm-8jdb: P3 is not a launch step.** This document had P3 in the launch
run, and .48's `RunInstaller` carries the SDK token in the privileged child's
environment — but the token only exists after the person supplies it at S3, which is
inside the TUI, and the launch run happens before the TUI exists. On a machine with no
token the ordering is impossible, and the failure was the one .59 exists to prevent: a
second `Provision` call skips P3 and the token is silently dropped while the sink
reports success.

So the journal stops at P3 in a named state, `blocked` / "waiting for the SDK token",
and resumes there once S3 hands the token over. `blocked` is deliberately not `skipped`:
a skipped step has nothing to do, a blocked one has something it cannot do yet, and a
journal that confused them would report a machine as provisioned with no SDK service.
The token's only consumer is the P3 installer; it is not a pairing input, the app does
not store it, and the service is its sole owner and refresher afterwards (§3.4).

**A bad journal names which fact it is (swarm-h8tp, ruled by the leader).** One error
for two different situations made a person guess which recovery is safe, and the remedies
differ:

| The file | The error | What it means | The next action |
|---|---|---|---|
| is a version this build does not speak | `ErrJournalVersion` | a different Muse wrote it; the records may be perfectly good | newer: install the newer Muse, or start over (the record is kept). older: start over, or use the older build |
| is not a journal | `ErrJournalDamaged` | the bytes are broken | re-provision; never trust it |

Two properties hold this split together, and both are tested:

- **The version is decided before any record is read.** A newer journal is expected to
  name steps and statuses this build has never heard of, so a version check that ran after
  the record loop would report a good record as *damaged* — and damage means "throw it
  away". That ordering is the property, not an implementation detail.
- **The sentence names only actions this build has.** There is no in-app update path, so
  the newer case says *install the newer Muse, or start this machine's setup over* — it
  does not say "update the app", because a sentence naming a mechanism the app does not
  have is the same defect as a button whose label disagrees with its kind. Whatever the
  sentence names, the catalogue may offer: both version facts carry `ResetJournal`, so a
  person is never told about an option they cannot take. Starting over *archives* the
  record, so choosing it on a newer record keeps that record's evidence rather than
  clearing it — which is what "never auto-cleared" forbids, not a deliberate press.
- **A version mismatch is never auto-cleared.** Clearing a record from a newer Muse can
  discard the history of a working install, so the only safe action is to stop and let the
  person update. Damage, by contrast, is never resumed either — the run stops before any
  step writes, and the unreadable file is left exactly as it was.

The direction is data, not prose: the version error unwraps to a `VersionMismatch{Found,
Want, Newer}`, so a screen picks its remedy from `Newer` and its two numbers from the
struct without parsing a sentence. The sentence carries both numbers anyway, because a
person forwarding a bug report needs them.

Both still match `ErrCorrupt`, which remains the umbrella for a caller that only knows
"this record cannot be trusted". `ErrCorrupt` is returned directly only when the file
cannot be **read** at all — neither a version fact nor damage, and calling unread bytes
"damaged" would claim knowledge of contents nobody saw.

**Starting over archives the record (swarm-ca6x).** The remedy is a class of its own,
`JournalUnusable`, and its action is `ResetJournal`: the journal is **renamed** to a
timestamped `.reset` sibling, never unlinked, and an earlier archive is never
overwritten, so two resets leave two records. The install record is the evidence of what
was done on this machine; a person pressing "start the install over" must still be able
to read what it said. A run then starts from nothing, which is what the button promises,
and nothing else in the state root moves.

The words are the catalogue's, not the screen's. `KindLabel` is the one place an action
is named, `JournalFailureFor(err)` returns the sentence and the action together, and each
remedy's label is produced by `RemedyFor` — so a screen chooses how to draw, never what to
say. That closes the defect this section was written about: a screen had wired "start the
install over" to `DeleteCacheEntry`, an action that removes a download cache entry and
would have left the damaged record exactly where it was.

The unreadable case offers **no action at all**, and the catalogue says so rather than
inventing one: the bytes were never seen, so there is nothing to archive, reset or delete,
and no button this build can honestly offer. The record's location is a **field on the failure**
(`Failure.File`, filled by `JournalFailureForAt`), never part of the sentence: a path
inside prose wraps with it, and at 60 columns that produced two half-paths pointing at
neither. The catalogue owns the fact, the screen owns the row (middle-clipped, one row,
pinned at 80/60/40). `Validate` allows an empty remedy list for this one class only.
### 4.2 What the user sees

Each step emits `progressMsg{step, done, total, detail}`; the TUI renders a step list
with the current step animated (the motion is `swarm-erj.28`'s scope — this document
fixes the *state machine and words*). Rules:

- The current step is always named in words, not in a step number alone: "Installing
  the Muse SDK (this needs your password)…".
- Where progress is knowable, it is shown (bytes for a download, step count for the
  installer); where it is not, say so: "Working — the installer doesn't report
  progress."
- Nothing waits silently for more than 300 ms without a visible change.
- A step that needs the operator (password, token paste, phone pairing) says exactly
  what to do and what happens next, and leaves a "why" line for the security-minded:
  "the token is stored root-only by the Muse SDK installer; this app never keeps a
  copy."

### 4.3 Failure classes, each with one sentence and one action

| Class | Detected by | Sentence | Action |
|---|---|---|---|
| no network | DNS/connect error during `P2`/`P3` | "Can't reach the internet to finish setup." | `[retry]` (resumes at the same step) |
| privilege declined | polkit returns `not authorized` / `dismissed` | "Setup needs administrator permission to install the Muse SDK." | `[ask again]` + a text fallback for a machine with no polkit agent |
| no space | `ENOSPC` during extract | "Not enough free disk space: 200 MB needed, 40 MB free." | `[free space]` + `[choose another location]`? no — a single app root; instead `[retry]` |
| checksum mismatch | `artifact_sha256` mismatch | "The downloaded copy of muse-core is damaged." | `[download again]` (deletes that cache entry first) |
| artifact half-extracted | `current` dangling or manifest missing | "The app's copy of muse-core is incomplete." | `[repair]` → rollback to `previous`, then retry |
| service won't start | unit failed after install | "The Muse service didn't start: `<first line of journal>`." | `[show log]` `[retry]` |
| Bluetooth unavailable | no controller / BlueZ absent | "This machine has no Bluetooth adapter, so it can't connect to a Muse." | `[quit]`, with a link to the mock/dev mode for developers |
| token rejected | `config.sdk_token` raises `ValueError` (`config.py:66-79`) | "That token isn't a Muse SDK token (it should start with `mgst_` and be 48 characters)." | re-open the paste field |

Never a stack trace (the core's tracebacks currently go nowhere at all —
`client.go:110`), never a bare exit code (`exit 78` from the installer's trust-store
check becomes "Setup refused to continue because this machine's CA certificates are
not trusted", with the installer's own line quoted).

### 4.4 P5b — the pairing has to be readable by the user who runs the app (`swarm-okq9`)

The deterministic history read opens `/var/lib/musegadget/pairing.json` to start the
direct-Link session (`chat-history.md`). The SDK installer creates that file
root-owned, and on `vici` the directory above it is `0700 root:root` — measured
2026-12-09: `namei -l` stops at `musegadget` ("Permission denied") and an `open()` as
the account that runs the app returns `EACCES`. So a user-run core could not read
history at all, and every resume degraded to the live buffer.

Tom's decision (2026-12-09, `swarm-okq9`): make it readable by the user who runs the
app, as **product behaviour** rather than a one-off `chmod`. `P5b` does exactly that,
and nothing else:

| what | value | why |
|---|---|---|
| the file's owner | the account that runs the app (`SUDO_USER` → `PKEXEC_UID` → this process) | the same resolution the installer's `choose_account()` uses (`swarm-l47d.5`) |
| the file's mode | `0600` | owner-only, like an SSH private key; never group- or world-readable |
| the directory's mode | `0701`, and only when the user cannot traverse it | the least widening that resolves a known name: traverse, no listing. Measured in a two-uid test (2026-12-09): `0700`, `0710` and `0750` all fail; `0701` and `0711` both work, so `0701` is the least |
| the directory's owner | unchanged (`root`) | the user is given traversal, never the directory |

Detection is an `open()`, never a `stat`: `ReadPairingAccess` opens the file as the
user and closes it without reading a byte. "It opens" is the only fact that predicts
the core's own read, and a file that stats cleanly can still refuse to open.

The repair is **one** elevated child, because each spawn is a separate privilege
prompt. Its argv is `[<escalation>] /bin/sh -c "<commands>"`, where the commands are,
in order:

```
/usr/bin/chmod 701 /var/lib/musegadget
/usr/bin/chown <account>:<group> /var/lib/musegadget/pairing.json
/usr/bin/chmod 600 /var/lib/musegadget/pairing.json
```

Every word is single-quoted, `set -e` comes first, and the utilities are absolute
paths: this runs as root, so `PATH` must not decide which binary runs. When the
directory is what hid the file, the two file commands are wrapped in
`if [ -e <path> ]` — that is what keeps an installed-but-unpaired machine from being
asked to `chown` a file that is not there. The journal sentence names the same
commands, so the record says what was done rather than that something was.

Four outcomes, and only one of them is silent:

| outcome | journal | what a person sees |
|---|---|---|
| already readable | `skipped`, "nothing had to change" | nothing on a healthy launch, and **no child** is spawned |
| no pairing yet | `skipped`, "there is nothing to make readable" | nothing |
| repaired | `done`, naming every command | "Made the Muse pairing readable by …" |
| declined / no dialog / full post-check | `done`, naming the repair still available | "Earlier messages will not be replayed: … Relaunch Muse and approve it" |

The post-check is the evidence: after the child exits 0 the app opens the file again
and requires success **and** owner-only metadata. A child that reports success and
changed nothing is a failure with its own sentence — an exit code is not evidence.

The wait is never silent. In the wizard the step row is the animated state ("Making the
Muse pairing readable", heartbeat every 300 ms). At a launch that happens before the
TUI exists, `Provision` prints one line first — "making the Muse pairing readable by
<account>; your system will ask for permission" — because a privilege dialog with no
line above it reads as a hung start, and writing behind the alt screen would garble it.

**Regressions are detected on every launch, not only on the first run — and the
frequent one is the token rotation.** `Provision` asks the cheap question (an `open()`,
nothing else) at every launch and reopens the `P5b` record when the answer says the work
is needed again; the step then runs and journals afresh. That is also why the step is
named `P5b` rather than renumbering `P6`/`P7`: a step name is what the journal holds,
and renaming a step that a machine already recorded as done would make that record
unreadable.

Two things reset the ownership, and the second is the frequent one:

1. **An SDK reinstall or update** recreates the directory and file root-owned, so a
   journal that says `P5b` is done can describe a machine where it is no longer true.
2. **Every token rotation.** `musegadget/service.py:287` calls
   `config.save_json(config.PAIRING_FILE, pairing)`; `save_json` writes a temp in the
   same directory with `os.open(..., 0o600)` and `os.replace`s it over the pairing, and
   it never `fchown`s the temp to the file's existing owner. The service runs as root
   (`ps -o user` → `root`; the unit sets no `User=`), so every rotation leaves
   `pairing.json` `0600 root:root` again. Measured on `vici` 2026-12-09:

   | instant (local) | what | evidence |
   |---|---|---|
   | 15:04:25.962 | the rotation rewrote the file as root | journal "device token rotated"; file **mtime** |
   | 15:39:49.633 | `P5b` repaired it: `chmod 701` on the dir, `chown` + `chmod 600` on the file | dir **ctime** + mode `0701`; file **ctime** + owner `bitnom:bitnom` |
   | 15:40:19 | the next launch found it healthy | journal record: `P5b pairing access · skipped · "The Muse pairing is already readable by bitnom; nothing had to change."` |

   `TOKEN_REFRESH_AGE_S = 3 * 3600`, applied lazily on use; the rotations observed on
   `vici` were 22:16, 02:44, 11:24 and 15:04 — a few times a day. So `P5b` is **not a
   one-time fix**: the first launch after a rotation finds the ownership reset and asks
   once. Only the FILE changes back — the directory's `0701` survives, because the SDK's
   `mkdir(..., mode=0o700, exist_ok=True)` does not re-mode an existing directory — so
   later repairs are exactly the `chown` + `chmod 600` pair, with no directory command
   and no existence guard.

The durable cures are upstream: `save_json` preserving the file's ownership across its
atomic replace (an `fchown` of the temp to the current owner/group before `os.replace` —
`swarm-8msj`), or the service socket growing the history op the app needs (`swarm-931`)
so nothing opens the file at all. Until one of those lands, the recurring
prompt is the honest cost of option (a), and declining it degrades history replay with
the reason rather than failing silently.

What the app does **not** do: it never reads the pairing's contents, never copies it,
never makes it group- or world-readable, and never `chown`s the directory to the user.

---

## 5. Q5 — Offline and partial states

| State | Detection | Sentence | Self-repair |
|---|---|---|---|
| offline, nothing installed | `P1` network probe fails and `current` is absent | §4.3 row 1 | retry; progress kept |
| offline, core installed, service install pending | network probe fails at `P3` | "The app works, but live Muse needs the SDK — that download needs internet." | `[continue in mock]` **labelled as mock** or `[retry]` |
| corrupt cache | `artifact_sha256` mismatch, or a `.part` file older than the manifest | §4.3 row 4 | delete that one cache entry, re-fetch |
| half-extracted artifact | `core/current` dangling, or `manifest.json` unreadable | §4.3 row 5 | flip to `previous`, re-extract; if `previous` is also bad, re-install |
| stale SDK | `PROVENANCE.json`'s commit != `11995aab...` (the commit the artifact was built from), or the seam reports `stand-in` for `fileops` (`sdk.py:204-222`) - never for `executor`/`description`, which are stand-ins by design | "The bundled Muse SDK is out of date." | reinstall the artifact (P2) |
| stale pairing copy | `~/.musegadget-state/` exists | "An old copy of pairing data is on this machine and is no longer used." | `[delete it]` — a one-click cleanup, offered once, never silently deleted (it contains credentials; deleting someone's file without asking is not a repair) |
| service down, paired before | socket `ECONNREFUSED` but `/var/lib/musegadget` readable-existence check says a pairing exists | "The Muse service isn't running." | `[start it]` (systemctl via polkit), then reconnect |

The stale-pairing-copy row is the one that closes `planning.md` §6 item 4 in the
user-visible sense: the workaround stops being load-bearing (§3), and the leftover is
cleaned up with consent.

---

## 6. Q6 — The acceptance test

**Mock variant — `TestCleanEnvProvisionMock`** (`muse-tui/internal/provision/provision_test.go`):

1. `env -i`, empty app root, no `XDG_*`, no `HOME`, no `MUSE_*`, network disabled at
   the test's own seam (a fake fetcher that returns an error).
2. Run the TUI with `--headless --mock --prompt "hello Muse"`.
3. Assert: the core artifact resolved from the *bundled* path (no fetch attempted),
   a session UUID was minted, `stopReason: end_turn`, a mock-labelled reply, and
   `device.health hostname:` printed — with **no user-side install step**.
4. Assert the resulting tree: `<state root>` exists `0700`, nothing created under
   `$HOME` outside the XDG defaults, nothing written into `core/<version>/`, and
   `last-session` **unchanged** when a sentinel was already there.
5. `last-session` is NOT written by a headless run, and that is the product's
   decision rather than a test convenience: `--headless` is a diagnostic prompt,
   and writing the resume pointer would hijack the session the TUI opens next
   (`muse-tui/main.go`). Resume-into-the-same-session is therefore covered as
   interactive-path behaviour, not here — `TestProvisionHeadlessLeavesLastSessionAlone`
   asserts the invariant this wall actually owns.

   (Corrected after `swarm-erj.49`: this section previously required a headless
   run to write `last-session` and a second run to resume it, which contradicted
   the shipped behaviour. The product was right; the sentence was stale.)

**Real variant — `TestCleanEnvProvisionReal`**: the same, except `P1`–`P7` run for
real against a paired gadget and the pass condition is one live round trip
(`planning.md` §4 step 5: a wizard that ends without a live reply is not done).

> **This test is BLOCKED and no lane can unblock it.** It needs `musegadget pair`
> plus the phone side of pairing, which are the operator's alone (`planning.md` §8;
> `AGENTS.md`: no lane can pair a gadget). It is named so it can be run the day a
> paired machine exists, and nothing in this document or its beads may describe it as
> passing.

Companions:

- `TestProvisionResumeAfterCrash` — kill the provisioner between `P2` and `P3`;
  relaunch resumes at `P3` and does not re-download.
- `TestProvisionOfflineMock` — §5 row 1 and 2, including the labelled mock mode.
- `TestProvisionCorruptCache` — truncate a cached artifact; assert re-fetch, not a
  crash.
- `TestProvisionRollback` — corrupt `current`; assert `previous` is promoted and the
  conversation in `<state root>` is untouched.
- `TestProvisionRootPermissions` — every created directory is `0700` and no file the
  app creates is group- or world-readable.
- `TestProvisionNoSecretInArgv` — the token is never present in a child's
  `/proc/<pid>/cmdline` (§7).

### 6.1 The escalation seam: a test cannot reach the real binary (`swarm-l47d.11`)

On 2026-12-08T20:11:25Z a provisioning unit test that had defaulted to the real
`PkexecPrefix()` spawned `/usr/bin/pkexec`. `polkitd` recorded "successfully
authenticated … ONE-SHOT authorization for action
`org.freedesktop.policykit.exec`" for the test process (`…/provision.test`,
`-test.run=TestInstallerArgvNamesTheAccountPkexecCannotSupply|TestChooseAccountSurvivesEuidZeroWithSudoUserUnset`),
with nobody at the keyboard and no polkit agent process visible, and `pkexec`
then executed the fixture installer **as root**. The lane's first instrument was
its own disclosure — "no installer ran" — and it could not see this: the
authorization and the root child exist only in the auth log, not in the test's
own output. The root child died at the `/dev/tty` write it reached before any
install step (`choose_account` and the SDK-token prompt both run before
`install_packages`), so nothing was installed: `/var/log/dpkg.log` has no entry
near 20:11Z, and `/var/lib/musegadget/sdk_token`,
`/var/lib/musegadget/identity.json`, `/etc/systemd/system/musegadget.service`
and `/opt/musegadget` all still carry their 1 December dates, with no
root-owned file under `/tmp` in 20:10–20:16Z. A brief sentence saying "no polkit
interaction" did not prevent it, because the hazard was a **default**, not a
mistake.

The seam is two halves in `muse-tui/internal/provision/priv.go`, because either
one alone leaves the incident reachable. `PkexecPrefix()` is now a constructor
with a guard: inside a test process (`testing.Testing()`) it returns an error
naming `/usr/bin/pkexec` and why it refused, and the real value is reachable
only through the explicit `MUSE_ALLOW_REAL_ESCALATION=1` override, which nothing
in this repo sets. And `SDKInstaller.RunInstaller`, `RunPairing` and
`PairWindow.Start` call `guardEscalation` before building an argv, so a test
that writes the literal `[]string{"pkexec"}` — which this repo's own tests did
in a dozen places — is refused before a child exists. The launch path resolves
through `Environment.EscalationPrefix`: a test injects a stand-in, and a test
that injects nothing gets the refusal instead of a real prefix, so the default
now fails loudly instead of escalating. The red proof is the constructor
returning `["pkexec"]` from a test process, asserted without executing anything
(a red proof that spawned the binary would re-run the incident); the regression
is `TestTheRealEscalationPrefixIsUnreachableFromATestProcess`, with
`TestAPrivilegedRunRefusesTheRealPrefixBeforeAnyChildExists`,
`TestThePairWindowRefusesTheRealPrefixBeforeItsRecordExists` and
`TestTheLaunchPathCannotFallBackToTheRealEscalation` covering the three spawn
sites. This seam does not explain how polkit authorized a process with no agent
visible in session 9; that question stays with the dialog work and is not made
safer by this guard.

---

## 7. The token, specifically

The one secret the app handles is the SDK token the operator pastes in the wizard
(`planning.md` §4 step 3). Handling rules, and why:

- **Never in argv.** `install.sh` accepts `--sdk-token TOKEN` (`usage()`), but argv is
  world-readable through `/proc/<pid>/cmdline`. Do not use it.
- **Never in a file we own.** A second copy of a secret is the §3.2 bug again.
- **Pass it in the privileged child's environment, for that one process.** The SDK
  reads `MUSEGADGET_SDK_TOKEN` (`musegadget/config.py:33`, `sdk_token()`), and a
  child's `/proc/<pid>/environ` is readable only by the same uid and root. This is a
  variable *the app* sets on a child it spawns — not a variable the user sets, so it
  does not violate "no env vars in production" (`lifecycle.md` §6.3); the user-facing
  invariant is untouched. It is recorded here because it is the one place where a
  variable is the *safer* transport, and a future reader will otherwise "clean it up".
- **Never logged.** Display only `config.sdk_token_fingerprint`'s form (length + SHA-256
  prefix, `config.py:110-118`); never a character of the token.
- **Never in the transcript.** The TUI's paste field is masked and the value is
  dropped from the model when the step completes.

If the installer's copy is not vendored, `P3` fetches `install.sh` from the pinned
upstream URL and verifies a hash embedded in the TUI — the installer itself is
supply-chain-relevant, and "curl | bash" from an unverified URL is not something this
app does.

---

## 8. UNKNOWNs and the experiments that settle them

**8.1 Is the SDK's local socket in a *released* SDK, not just this machine's install?**
On vici, `musegadget 0.1.0` at `/opt/musegadget/venv/.../site-packages/` contains
`serve_local`, and the socket exists (`srw-rw---- root bitnom`). **UNKNOWN** whether
the commit the installer would fetch (`git+…@main#subdirectory=linux`) has it.
Experiment: install into a clean container from that URL and
`grep -rl serve_local /opt/musegadget/venv/lib/python*/site-packages/musegadget/`.
Settles whether P4 can land before any upstream change.

**8.2 Does the installer run unattended with a token in the environment?**
`install.sh` prompts on `/dev/tty` for the token unless `--sdk-token` is given, and
reads confirmations from `/dev/tty`. **UNKNOWN** whether it reads
`MUSEGADGET_SDK_TOKEN`. Experiment: `env MUSEGADGET_SDK_TOKEN=mgst_… bash install.sh
--yes --no-pair` in a container, then check `/var/lib/musegadget/sdk_token`. If it
does not, the fix is ours (a small wrapper that supplies the token through the
installer's documented `--sdk-token` **inside a pty**, which is not world-readable) or
an upstream ask — not argv.

**8.3 Does the socket survive a service restart without musegadget's own client
reconnecting?**
`serve_local` unlinks and rebinds on start (`service.py:309-311`). Experiment: hold a
`subscribe_chat` open, `systemctl restart musegadget`, assert EOF then successful
reconnect. Settles the "Link reconnecting" path in §3.4.

**8.4 How large is the artifact, really?**
`du -sh` a built `<data root>/core/<version>/` with only `acp` + `pydantic` +
the bundled subset. Settles the 200 MB preflight number in `P1` and the 40 MB example
in §4.3 (both are placeholders today, marked as such).

**8.5 Does `python3 -m venv` exist on every supported distro?**
`python3-venv` is a separate package on Debian/Ubuntu. Experiment: a matrix of the
six distro families `install.sh` already handles (`install.sh`'s `*_PACKAGES`
arrays), checking `python3 -m venv --help`. Settles whether `P1` must be able to
install a system package before `P2` can run — which would make a system package the
first privileged step, not the SDK.

---

## 9. Corrections for `docs/planning.md`

The doc is the leader's; these are corrections to hand over, not edits I made.

1. **§4 step 2 ("SDK install — into `/opt/musegadget`, service started")** is right
   and should add that this is the *only* privileged install step, and that it is the
   SDK's own installer, pinned and hash-checked (§7).
2. **§4 step 3 (token entry)** should say *where the token ends up*: root-only in
   `/var/lib/musegadget/sdk_token`, never in the app's own tree (§3.3, §7). As
   written, a reader could reasonably implement an app-side store — which is the
   `~/.musegadget-state` mistake again.
3. **§6 item 4 (durable pairing-state access)** is superseded by §3 here: the answer
   is the service socket, and the ACL option is eliminated for a concrete reason
   (rotation replaces the inode, `config.py:141-160`). Item 4 can close against this
   document.
4. **§6 item 3 (`websockets` dependency)** — with §2.2 and §3, muse-core's declared
   dependencies become `agent-client-protocol` + `pydantic` only; `websockets` and
   `cryptography` belong to the service's own install. `swarm-erj.23` should be
   re-scoped to "no undeclared imports in muse-core" rather than "add websockets".
5. **§7 "Verification criteria" (`go run .` from a clean machine reaches a linked,
   working TUI`)** — add the mock-qualified criterion this document can actually
   verify (`TestCleanEnvProvisionMock`), and keep the linked one explicitly
   operator-blocked.

---

## 10. Implementation beads

Filed under `swarm-erj`, one per buildable step, each naming its half; ids recorded in
`swarm-erj.26`'s closing note.

| Step | Bead | Half |
|---|---|---|
| App root resolution (XDG, 0700, `HOME`-less) | (filed: P1) | muse-tui |
| Versioned artifact, manifest, symlink flip, rollback, GC | (filed: P2) | muse-tui |
| Bundle the SDK subset + LICENSE + provenance | (filed: P3) | muse-core (packaging) |
| `ServiceLinkTransport` over the service socket | (filed: P4) | muse-core |
| Delete the `~/.musegadget-state` / `MUSEGADGET_STATE_DIR` workaround | (filed: P5) | muse-core |
| Honest gaps on the service transport | (filed: P6) | muse-core |
| Journal, resume, per-step failures, self-repair | (filed: P7) | muse-tui |
| Privileged steps (installer, service, pairing) with a safe token path | (filed: P8) | muse-tui |
| Clean-env provisioning acceptance | (filed: P9) | both halves, test only |
