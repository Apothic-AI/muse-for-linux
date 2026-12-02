# muse-core lifecycle — the TUI owns the core

**Bead:** `swarm-erj.25` · **Half:** `muse-tui` (drives) + `muse-core` (obeys)
**Status:** design, 2026-12-01 · **Predecessor of record:** `docs/planning.md` §3
**Worktree:** `lane/lifecycle-design`, base `cc031f0`

This document answers the six numbered questions in `swarm-erj.25` in order. Every
claim about current behaviour carries a `file:line`. Anything I could not settle
from the code is marked **UNKNOWN** with the experiment that settles it, in §9.

> **Mock/live rule.** Everything below about `real` Link is a reading of the code
> and the installed SDK, at mock-mode evidence level. Nothing here is a hardware
> result. No lane produced a live-Link observation for this document.

---

## 0. Decisions in one screen

| # | Question | Decision |
|---|---|---|
| 1 | Which core runs | bundled artifact → app-managed install → explicit developer override. The override is consulted only when asked for, never as a fallback. |
| 2 | Supervision | one `initialize` handshake with a timeout, a periodic `core/ping`, a process-exit watcher, fail-fast on every in-flight call, restart with bounded backoff, and a TUI that keeps its transcript through all of it. |
| 3 | Lifecycle | one core per TUI, in its own process group, killed on clean exit, self-reaped on crash, and a second TUI instance refuses to start while the first holds the lock. |
| 4 | Version compatibility | `initialize` carries `_meta["ai.apothic/muse"]{protocol, core_version}`; the TUI compares a required range and says one sentence plus a repair action. No ACP error ever reaches the user. |
| 5 | Environment | the TUI stops passing `os.Environ()`; the core takes four flags (`--transport`, `--state-dir`, `--sdk-src`, `--endpoint`) and the parent passes an OS-minimum allowlist. Mock is selected by `--mock`, never by an unset variable. |
| 6 | Acceptance | `TestLifecycleCleanEnvMock` — `env -i`, empty state root, conversation held, core `SIGKILL`ed mid-turn, recovered, clean exit leaves no process. |

---

## 1. What exists today

The whole lifecycle is four lines of `main()`.

| Fact | Evidence |
|---|---|
| The TUI resolves a core path by looking at three relative paths and then `$PATH` | `muse-tui/main.go:136-156` |
| The `--core` flag bypasses resolution entirely | `muse-tui/main.go:32`, `:137-139` |
| The child inherits the TUI's **entire** environment | `muse-tui/main.go:35` (`acp.Spawn(argv, os.Environ())`), `internal/acp/client.go:99-101` |
| The child's stderr is discarded, not captured | `internal/acp/client.go:110` (`cmd.Stderr = nil`) |
| `initialize` is sent once, with `protocolVersion: 1`, and the result is accepted unchecked | `internal/acp/client.go:240-266`; consumer `muse-tui/main.go:41-44` |
| The core stores no reply to `initialize` beyond capabilities and `agent_info` | `muse-core/src/muse_core/agent.py:76-93` |
| The core echoes the client's protocol version without validating it | `agent.py:84` |
| Version `"0.1.0"` is hardcoded on both sides | `client.go:250` (`clientInfo`), `agent.py:91` (`agent_info`) |
| Nothing watches the child for exit while the TUI runs | `client.go:147-153`: `readLoop` returns silently on EOF; no signal to anyone |
| Every `Call` blocks unconditionally on its response channel | `client.go:200-220`, in particular `:217` (`msg := <-ch`) — no context, no timeout, no exit channel |
| `Close` kills the direct child and waits | `client.go:136-145` |
| Clean exit is a `defer` on `Close` | `main.go:39` |
| `run.sh` `exec`s python, so the child pid *is* the interpreter | `muse-core/run.sh:12`, `:25` |
| There is no lock, no pid file, and no second-instance check | no occurrence of `flock`, `Lstat`, or a lock path in `muse-tui/` |
| There is no log file; core output vanishes | `client.go:110`, `main.go:184-187` (only the TUI's own `fatal` reaches stderr) |

**Consequence, stated plainly:** if the core dies today the TUI does not notice. The
reader goroutine returns (`client.go:149-151`), the update channel is never closed
(`client.go:125-128`), and the in-flight `Call` waits on a channel nothing will ever
write (`client.go:217`). The user is left on a spinner that cannot end, with no
sentence and no recovery. That is the defect this design removes.

---

## 2. Q1 — Resolution order for the core

Three sources, checked in this order. The first two are production; the third is a
developer convenience that must never be reached by accident.

### R1 — Bundled artifact (the normal path)

An immutable, version-stamped core tree shipped with, or installed by, the app:

```
<app data root>/core/<version>-<sha8>/     # extracted, read-only by convention
<app data root>/core/current -> <version>-<sha8>
```

where `<app data root>` is `$XDG_DATA_HOME/muse-for-linux`
(`docs/design/provisioning.md` §1 defines it, mode `0700`).

**Exact startup check** (all must pass, in order, and each failure has its own
sentence):

1. `os.Stat(<root>/core/current)` follows to a directory, not a dangling link.
2. `<root>/core/current/manifest.json` parses and contains `version`, `artifact_sha256`,
   `core_protocol` (int), `source_commit` (the commit the artifact was built from, or
   null when built outside a git tree; `-dirty` appended when the tree was modified).
3. Recomputing the tree hash matches `artifact_sha256` — cheap because the artifact is
   versioned and flat, and it is the only defence against a half-written upgrade.
4. The TUI's `requiredCoreProtocol` equals `manifest.core_protocol` (§5).
5. `<root>/core/current/bin/muse-core` is executable.

Check 3 is deliberately *not* run on every launch for large artifacts (**UNKNOWN**:
how long a 40 MB tree hash takes on the slowest supported machine — experiment in
§9.2). If it exceeds 150 ms, step 3 becomes "verify once per version, record the
result in `<root>/core/current/.verified`, and re-verify when the mtime of the
versioned directory changes".

### R2 — App-managed install (single-binary distributions)

If R1 finds nothing, the app looks for a core **it installed itself** under the same
root in the same versioned layout. There is no separate marker file and no second
layout: an app-managed install *is* an artifact, produced by the provisioning
pipeline instead of shipped in a package (`provisioning.md` §1). The same five checks
apply. If R2 finds nothing either, the launch goes to the wizard's install step
(`swarm-erj.27`), not to an error dialog.

### R3 — Developer override (explicit only)

Two ways to say it, both explicit, both one-shot-or-config, **never a fallback**:

- `muse-tui --core /path/to/muse-core/run.sh` — replaces today's resolution entirely
  (`main.go:137-139` already behaves this way and is kept).
- `[core] path = "/path/to/muse-core/run.sh"` in
  `$XDG_CONFIG_HOME/muse-for-linux/config.toml`.

A developer override that fails its checks is **not** silently downgraded to R1: the
user asked for that core, so the sentence names the path and the failed check. Silent
downgrade is how a lane spends an hour debugging the wrong binary.

### Why this differs from the bead's listed order

The bead lists "embedded/extracted artifact, then a managed install, then a developer
override". Read as a **fallback chain** that is exactly what R1 → R2 does. Read as
**precedence** it would mean an explicit `--core` loses to a bundled artifact, which
would make the flag useless. So: precedence is *explicit override > bundled >
managed > wizard*; the fallback chain is *bundled → managed → wizard*. The developer
path is never the default path either way, and today it is the *only* path
(`main.go:141-155`).

### Failure sentences (no stack traces, no paths the user cannot act on)

| Situation | Shown |
|---|---|
| R1 manifest unreadable / hash mismatch | "The app's own copy of muse-core is damaged. Press `r` to repair it." |
| R1 `core_protocol` too old for this app | §5's repair sentence |
| R3 path missing | "No muse-core at `<path>` (from `--core`). Remove the flag to use the app's own copy." |
| R3 path present but not runnable | "`<path>` is not executable. `chmod +x` it, or drop `--core`." |
| Nothing found and provisioning not yet possible (offline) | "muse-core isn't installed yet and can't be downloaded right now. Retry when you're online." |

---

## 3. Q2 — Supervision

Four mechanisms, each with a defined failure and a defined thing on screen.

### 3.1 Startup handshake

```
spawn → send initialize{protocolVersion: 1, clientInfo:{name:"muse-tui",version:X}}
      → require a response within 5 s
      → parse agentCapabilities._meta["ai.apothic/muse"]   (already advertised:
        muse-core/src/muse_core/extensions.py:147-156, wired at agent.py:89)
      → check protocol + core_version (§5)
      → session/new or session/load (unchanged: main.go:45-70, internal/session/session.go:156-190)
```

Today's code sends this with no timeout (`client.go:240-256`) and reads only
`transport` out of `_meta` (`main.go:163-172`). A core that starts and then hangs
before answering `initialize` hangs the TUI at `main.go:41` with no output at all.
The timeout is the fix; on expiry the failure is treated as a crash (§3.3) rather
than as a fatal startup error.

### 3.2 Health signal

A new ACP extension `_ai.apothic/muse/core/ping` (muse-core half, one small handler
beside the existing ones in `extensions.py:23-140`) returning
`{pid, uptime_s, transport, protocol, started_at}`. It touches nothing else — no SDK,
no Link, no disk — so it answers even when the Link is broken, which the existing
`link/status` cannot promise (it calls into the pairing file and session state,
`link.py:625-644`; and `device/health` goes through the SDK seam,
`device.py:185-191`).

Cadence: **every 5 s while idle, every 15 s while a prompt is in flight** (the prompt
itself is the health signal then). Three consecutive misses = §3.3. The ping is not
how a crash is *detected* — exit detection is — it is how a core that is alive but no
longer serving is detected. Without it, a core deadlocked in an SDK call looks
identical to a slow Muse reply.

### 3.3 Crash detection

Two independent signals, because either can be absent:

1. **Process exit.** `cmd.Wait()` runs in its own goroutine from the moment of spawn
   (today `Wait` is only called from `Close`, `client.go:144`), and posts
   `coreExited{code, signal, stderrTail}` to the Bubble Tea loop.
2. **Pipe EOF.** `readLoop`'s `ReadBytes` error (`client.go:149-151`) must stop being
   a silent `return` and must notify the same place. Pipe EOF without process exit is
   a core that closed its stdout and kept running — still a dead core from the TUI's
   point of view.

Every in-flight and future `Call` must fail fast instead of blocking at
`client.go:217`. `Client` gains a `done` channel already declared for the update
queue (`client.go:68-84`) but *not* consulted by `Call`; `Call` becomes:

```go
select {
case msg := <-ch:            // as today
case <-c.exited:             // typed ErrCoreExited{code, signal}
}
```

and every caller that turns that error into a UI message must say "muse-core stopped",
never "ACP error".

**`Client` also needs a `stderr` ring buffer.** `cmd.Stderr = nil` (`client.go:110`)
throws away the only diagnostic the core produces; for `--core` runs in particular
that is the difference between a one-line fix and an afternoon. Capture the last 64
lines, show them behind a "details" toggle in the crash banner, and write them to
`<state root>/logs/core-<timestamp>.log` (`provisioning.md` §1).

### 3.4 Bounded restart with backoff

```
attempt 1: 0.5 s   attempt 2: 1 s   attempt 3: 2 s   attempt 4: 4 s   attempt 5: 8 s
window: 60 s, max 5 attempts
```

Restart means: re-resolve (§2 — the artifact may have been repaired meanwhile),
re-spawn with the same arguments, re-handshake (§3.1), and **re-open the same session
id** by `session/load` (`session.go:156-190`) so the conversation continues.

The honest part: **a turn that was in flight is not resumed.** It is marked
interrupted in the transcript — "muse-core stopped during this turn; your message may
or may not have reached Muse" — using the same honesty machinery that already exists
for abandoned updates (`client.go:104-110`, `Client.Dropped`). On a mock-Link
transport (`link.py:206-420`) the interrupted turn is provably not delivered; on real
Link it is genuinely ambiguous, and the sentence must not pretend otherwise.

After 5 failures in 60 s the TUI **stops restarting** and stays up, with a persistent
banner: "muse-core keeps stopping. What to do: [show log] [repair install] [quit]".
A restart loop is worse than a dead core, because it destroys the crash evidence and
animates forever.

### 3.5 What the user sees

| State | Line | Notes |
|---|---|---|
| starting | "starting muse-core…" (animated) | first launch and every restart |
| restarting | "muse-core stopped — restarting (2/5)…" | attempt counter visible, not hidden |
| recovered | "muse-core is back. Your earlier turn was interrupted." | one line in the transcript, dismissal-free |
| gave up | banner: "muse-core keeps stopping" + log/repair/quit | input disabled, transcript intact |
| version mismatch | §5 sentence | no restart attempted |

The animation itself belongs to `swarm-erj.28` (waiting states). This document fixes
the *states and words*; that bead fixes the *motion*.

**The TUI never exits because the core did.** `fatal` (`main.go:184-187`) stays
reserved for "no TUI could be built" — a missing core, a failed handshake after
retries, and every mid-run crash are UI states, not `os.Exit(1)`.

---

## 4. Q3 — Lifecycle: one core per TUI

### 4.1 Ownership

- **One core per TUI.** The core is started by the TUI and by nothing else; there is
  no `systemd --user` unit for muse-core and no daemon mode.
- **Own process group.** `cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}`, and
  kill with `syscall.Kill(-pgid, SIGTERM)` then `SIGKILL` after a 2 s grace. Today
  `Close` kills only the direct child (`client.go:142`). That happens to be safe
  today because `run.sh` `exec`s python (`run.sh:12`, `:25`) so no shell wrapper
  survives — but that is a property of a shell script, not of the spawn code, and a
  bundled artifact may launch through a launcher. Do not rely on `exec`.
- **Killed on clean exit.** Already a `defer` (`main.go:39`); the change is that it
  kills the group and reaps (below).
- **Reaped on crash.** `cmd.Wait()` always runs (§3.3), so no zombie. If the TUI
  itself is `SIGKILL`ed the core is orphaned, and the contract becomes: **the core
  exits when its stdin closes.** The ACP python SDK's `run_agent` reads stdio until
  EOF (`muse-core/src/muse_core/__main__.py:9-12` calls it), so this is probably
  already true — **UNKNOWN**, §9.1 says how to prove it. If it is not true, muse-core
  gains a stdin-EOF watchdog; it must never rely on the parent's goodwill.
- **Stale cores are reaped, not pattern-killed.** The TUI records
  `<runtime root>/core.pid` (pid + process start time + the artifact path) when it
  spawns. On launch, a recorded pid is only signalled after
  `stat /proc/<pid>` confirms the same start time **and** `/proc/<pid>/cmdline`
  contains the recorded artifact path. Never a name match, never `pkill -f` — a
  pattern that matches `muse-core` matches every other lane's core on the machine.

### 4.2 A second instance refuses

A second `muse-tui` takes an exclusive `flock` on `<runtime root>/tui.lock`. If it
cannot, it prints:

```
muse-tui: Muse is already running in another terminal (pid 1234).
          Use that window, or press q there. Start a second, separate instance with --new-instance.
```

and exits **without spawning a core** (exit code 2, so a script can tell this apart
from a crash).

Why refuse rather than share:

1. **Reply correlation is per chat and replies do not name the message they answer.**
   The SDK serialises one waiter per chat for exactly this reason
   (`musegadget/service.py:99-101`, mirrored in `link.py:571-580`). Two processes on
   one chat steal each other's replies; the failure looks like Muse answering the
   wrong message.
2. **The session id is a single shared file.** `session.Store.Write` replaces
   `last-session` atomically (`session.go:102-125`); with two instances the last
   writer wins and both may then `session/load` the *same* chat, which is case 1 with
   extra steps.
3. One core per TUI is a resource claim the user can reason about; "why are there two
   Muses" is not.

`--new-instance` exists for developers and for mock mode only: it takes a distinct
state subdirectory (`state/instance-<pid>/`) so it cannot collide on the session file,
and it is refused outright when `transport == real`.

---

## 5. Q4 — Version compatibility

### 5.1 Today

| Side | Sends | Checks |
|---|---|---|
| TUI | `protocolVersion: 1`, `clientInfo{name:"muse-tui",version:"0.1.0"}` (`client.go:240-256`) | nothing but `_meta.transport` (`main.go:163-172`) |
| core | echoes the client's `protocol_version` (`agent.py:84`), `agent_info{name:"muse-core",version:"0.1.0"}` (`agent.py:91`), `_meta` with `transport`/`link`/`device` (`extensions.py:147-156`) | nothing |

A mismatched pair therefore produces a *protocol* failure at the first call that
depends on the difference — surfacing as `ACP error -32601: Method not found` or a
JSON decode failure (`client.go:270-277`), which is precisely the "protocol error
instead of a sentence" the bead forbids.

### 5.2 Negotiation

`_meta["ai.apothic/muse"]` gains two fields in `capability_meta`
(`extensions.py:147-156`):

```json
{"protocol": 1, "core_version": "0.3.0", "transport": "mock"}
```

- `protocol` is an **integer** and changes only on an incompatible extension-surface
  change. The TUI's `requiredCoreProtocol` is a compiled constant.
- `core_version` is **semver** and is compared against the TUI's `minCoreVersion`
  only for diagnostics; it is not a gate. Gates on semver are how a rebuild becomes
  mandatory for a cosmetic change.

Check order matters: `protocol` mismatch is fatal-but-repairable; `core_version`
drift is shown, never fatal.

### 5.3 The two sentences

```
core too old:
  This app needs a newer muse-core (protocol 2, found 1). Press r to update it.

core too new:
  This app is older than its muse-core (protocol 2, app speaks 1). Press r to update the app.
```

`r` runs the repair path: for R1/R2, reinstall the artifact from the last good
`previous` symlink or re-download (`provisioning.md` §2 upgrade/rollback); for R3, it
prints "this core came from `--core`; update that checkout" and does nothing else.

An `initialize` result with **no** `_meta["ai.apothic/muse"]` block is treated as "core
too old, protocol unknown" — the same first sentence. Absence is not compatibility.

---

## 6. Q5 — Environment: every variable on the spawn path, and its replacement

### 6.1 The mechanism is the problem

`main.go:35` passes `os.Environ()` and `client.go:99-101` installs it verbatim. So the
list below is not "variables we set" — it is "variables we set *or silently inherit
and depend on*". The second category is the dangerous one: a developer's exported
`MUSE_LINK_TRANSPORT=real` reaches the child, `pyproject.toml`'s declared deps
(`muse-core/pyproject.toml:11-14`) do not mention anything the SDK needs, and a
`.env` (`README.md`, gitignored 2026-12-01) can put an SDK token in the child's
environment by accident.

### 6.2 The table

`SET` = the spawn path writes it. `INH` = inherited and depended on. `OPT` = inherited,
optional, absent outside its owner's context.

| # | Variable | Where read | Set | What it does today | Replacement | Proved clean by |
|---|---|---|---|---|---|---|
| 1 | `PYTHONPATH` | `run.sh:12,17,18,25` | SET | prepends `muse-core/src` and `~/Code/acp-python/src` so `muse_core` and `acp` import | **gone.** The artifact is a self-contained tree; nothing is added to `sys.path` by a shell wrapper. `acp` and `pydantic` are installed into the artifact's own venv. | `T-L2` / `T-L1`: `env -i`, import both, assert `sys.path` has no entry containing `Code/` |
| 2 | `MUSE_LINK_TRANSPORT` | `link.py:666` (default `"mock"`), validated `:671`, read once at construction `agent.py:59` | INH | selects mock vs real Link | **`--transport mock\|real` flag** on the core; TUI selects it from `--mock`/`--real` or `config.toml`. Absent flag = `real`, so a user cannot land in mock by accident. | `T-L3`: `env -i` mock run reaches a mock reply; assert core logged no `MUSE_*` read |
| 3 | `MUSE_MOCK_STATE_DIR` | `mockstore.py:41`, `:56` | INH | mock chat store location | **`--state-dir <path>`** (app-computed: `<state root>`). Remove the `MUSE_` override. | `T-L3` asserts chats land under `<state root>/mock/chats` |
| 4 | `XDG_STATE_HOME` | `mockstore.py:59`; `session.go:64` | INH | base of the state path | app-computed root passed as `--state-dir`; the TUI resolves XDG itself (`provisioning.md` §1) and never relies on the child re-deriving it | `T-P1`: unset XDG in `env -i`, assert both roots resolve under `~/.local` |
| 5 | `MUSE_TUI_STATE_DIR` | `session.go:30`, read `:65` | INH | test-only override of the session file dir | **`--state-dir`** on the TUI too (tests pass a temp root); delete the `MUSE_` name | `T-L4`: no `MUSE_*` in the tree's non-test code (grep gate) |
| 6 | `MUSE_GADGET_SDK_SRC` | `config.py:40`, `:47`, `:153` (the only reader); used in the direct transport's error text `link.py:716-719` | INH | path to a `muse-gadget-sdk` checkout | **`--sdk-src <path>`** flag. Default is the bundled SDK subset inside the artifact (`provisioning.md` §2.2), never a home directory; the developer override is the flag, not the variable. | `T-L5`: bundled subset resolves (`sdk.py:415-448`); `--sdk-src` resolves; with neither, a chosen stand-in says `not bundled: ...` (`sdk.py:204-222`) and `verify()` still passes (`sdk.py:319-340`) |
| 7 | `MUSEGADGET_STATE_DIR` | `musegadget/config.py:25`, `:56` (read by the SDK, not by us) | INH | redirects the SDK's identity/pairing dir | **removed from the design entirely.** Under the service-socket transport muse-core never reads pairing state (`provisioning.md` §3). This is the Dec 1 probe workaround `planning.md` §3 forbids. | `T-L6`: no `MUSEGADGET_STATE_DIR` anywhere in either half; grep gate |
| 8 | `MUSEGADGET_SOCKET` | `musegadget/config.py:26`, `:57` | INH | socket the service listens on | **`--endpoint <path>`** flag, default `/run/musegadget/musegadget.sock` (the SDK default, `config.py:28`) | `T-L6`: connect with the endpoint flag and with the default; assert identical behaviour |
| 9 | `HOME` | `run.sh:11` (`$HOME/.venvs/…`), `sdk.py:66` (`expanduser`), `mockstore.py:59` (`Path.home()`), `session.go:66` (`os.UserHomeDir`) | INH | the venv and the default state bases | the TUI resolves the app root itself and passes it explicitly. When `HOME` is unset, resolve via `os/user` (`getpwuid`), because **`os.UserHomeDir` fails when `HOME` is empty** — `session.go:66-70` is a real `env -i` bug today. | `T-L7`: `env -i` with `HOME` unset still opens a session |
| 10 | `PATH` | `run.sh:24` (`python3`), `main.go:152` (`exec.LookPath("muse-core")`) | INH | finds the interpreter and a core on PATH | **absolute paths only.** The artifact names its own interpreter; resolution never consults `PATH`. A fixed `PATH=/usr/bin:/bin` is passed to the child for tools *it* runs (`system.run`, `device.py:112-145`), never for finding the core. | `T-L1`: `env -i` run with no `PATH` resolves and spawns |
| 11 | `HERDR_PANE_ID`, `HERDR_BIN_PATH` | `herdr.py:24`, `:28` | OPT | lane self-reporting; a no-op outside a herdr pane (`herdr.py:24` returns False, `:44-45` exits quietly) | **unchanged, on purpose.** Not configuration, not needed in production, and the no-op path is already correct. Documented here so a future grep does not mistake it for a leak. | no test needed; absence is the tested path |
| 12 | *everything else* | `main.go:35` → `client.go:100` | INH | the whole inherited environment, including any exported `MUSE_SDK_TOKEN` | **allowlist, not inheritance.** The child env is built explicitly: `HOME`, `PATH=/usr/bin:/bin`, `TMPDIR`, `LANG`/`LC_*`, `HERDR_*` when already present. Nothing else. | `T-L8`: assert the child's `/proc/<pid>/environ` contains no key outside the allowlist |

### 6.3 The invariant, stated so it can be tested

> The user sets no variable. The parent passes an OS-minimum ambient set. Every
> value the core needs arrives as an **argument** (four flags) or is **computed by
> the app** from XDG. Mock is reached by `--mock` on the TUI, never by a variable
> being unset.

Four flags, no config file on the core side, because a config file the core reads is
a second source of truth for "which state dir am I using" — the exact class of bug
`MUSE_TUI_STATE_DIR` already demonstrates (`session.go:30` vs `mockstore.py:41`
choosing different roots for the same launch today).

`--version` on both binaries prints `name semver protocol`, so a bug report can carry
it without a second command.

**The same environment verifies and runs (swarm-7jr2).** A staged core is checked by
running its `--version` before it may become `current`, and that check must run under
the **child's** environment — `coreinstall.VerifyEnv`, built by `lifecycle.ChildEnv` —
not the caller's. Three environments once decided this one fact: the release build
installed dependencies with the builder's `PATH`, coreinstall verified with the
caller's, and the app spawned with `FixedPATH`. On one machine that made a tree pass
verification under python 3.14 and exit 78 under `/usr/bin:/bin`, so the app reported a
release it had just accepted as "muse-core isn't installed yet".

A verifier whose environment differs from the runtime decides a different fact, and it
fails in both directions: it refuses a tree the app would run, or — worse — accepts one
that dies at launch, where the fault then looks like a broken install rather than a
build. Verification is therefore not a separate opinion about the artifact; it is the
same launch, performed once, early.

And when the launcher refuses, the person is shown **its sentence**, not the exit code:
`muse-core: this core was built for python 3.14 and this machine has python 3.13.
[reinstall]: reinstall Muse, or install python 3.14.` The launcher writes that to
stderr, so the probe reads stderr; `exit status 78` names nothing a person can act on.

### 6.4 `env -i` acceptance, concretely

```
env -i ./muse-tui --headless --mock --prompt "hello Muse"
```

must print a session UUID, `stopReason: end_turn`, a mock-labelled reply, and
`device.health hostname:` — with no `HOME`, no `PATH`, no `XDG_*`, and no `MUSE_*`
set. This single command is the whole of `T-L9` and the first half of `Q6`.

---

## 7. Q6 — The acceptance test

**Name: `TestLifecycleCleanEnvMock`** — `muse-tui/internal/lifecycle/lifecycle_test.go`,
plus the same scenario as an operator-runnable script
`muse-tui/scripts/clean-env-lifecycle.sh` (the script is what a human runs to see it;
the Go test is what CI gates on).

Design of the test, in order:

1. **Clean environment.** Build `muse-tui` and the core artifact into a temp dir.
   Run with `env -i`, an empty `<tmp>/state`, and no XDG variables. Assert the
   process starts (§6.4). *This step fails today* — `session.go:66` refuses with
   `HOME` unset.
2. **Conversation.** `--headless --prompt "hello Muse"`; assert a UUID session id,
   `stopReason: end_turn`, and a reply carrying the mock label
   (`link.py:337-343`). The run is described as **mock**, never as live.
3. **Kill the core mid-turn.** Start an interactive (non-headless) instance with the
   core's mock ask scripted to `stall` (`link.py:214-224` — `mode="stall"`,
   `delay_s` long enough to be deterministic), send a prompt, then `SIGKILL` the core
   process group. Assert, within 2 s:
   - the TUI process is **still alive** and its exit status is not set;
   - the UI reports "muse-core stopped — restarting (1/5)";
   - a new core process exists with a *different* pid and the same `--state-dir`;
   - the interrupted turn is marked interrupted in the transcript and is **not**
     answered;
   - a following prompt on the same session id succeeds.
4. **Exhaustion.** Kill the core 6 times in 60 s; assert the TUI stops restarting,
   shows the give-up banner, and keeps its transcript.
5. **Clean exit.** `SIGINT` the TUI; assert the core's pid is gone within 2 s, no
   child in the group survives, and no `core.pid` remains.

Companions, cheap and separate:

- `TestLifecycleCoreMissing` — no artifact, no override: one sentence, exit code 1,
  no core spawned.
- `TestLifecycleVersionMismatch` — a fake core answering `protocol: 2`: the §5.3
  sentence appears, no restart loop, no `ACP error` string anywhere in the UI.
- `TestLifecycleNoEnvLeak` — `/proc/<pid>/environ` allowlist (§6.2 row 12).
- `TestLifecycleSecondInstance` — second launch exits 2 with the §4.2 sentence and
  spawns nothing.

The real-mode half of this test (`env -i`, linked gadget, kill, recover) **cannot be
written by a lane**: it needs a paired gadget, which is the operator's alone. It is
named `TestLifecycleCleanEnvReal` and is **BLOCKED** until `provisioning.md` §6's real
variant can run. Nothing in this document claims that test passes.

---

## 8. Corrections for `docs/planning.md`

The doc is the leader's; these are corrections to hand over, not edits I made.

1. **§3 "No environment variables in production"** is right as a goal and wrong as a
   description of the code. The spawn path currently depends on **twelve** environment
   entries (§6.2), including a whole-environment passthrough (`main.go:35`). Replace
   the sentence with a pointer to §6.2 of this document.
2. **§3 "`MUSEGADGET_STATE_DIR` was a probe workaround only"** — accurate, and it
   understates the problem: the workaround also produced `~/.musegadget-state`, a
   whole-directory copy of root-only state, which cannot be refreshed because token
   *rotation* replaces both `access_token` and `refresh_token`
   (`musegadget/service.py:262-291`, `config.py:141-160`). `provisioning.md` §3 has
   the durable answer; §6 item 4 of the plan is superseded by it.
3. **§2's "Live Link proven Dec 1, 02:05 EST"** stays true but must not be reused as a
   lifecycle result: the passing end-to-end run in this document's scope is
   **mock**-Link (§7).
4. **§6 item 3 (websockets missing)** becomes narrower: with the service-socket
   transport (`provisioning.md` §3) muse-core no longer imports `websockets` or
   `cryptography` at all. `swarm-erj.23` is still right to demand declared
   dependencies; the set it must declare shrinks to `agent-client-protocol`,
   `pydantic`, and whatever the bundled `executor`/`fileops` subset imports (stdlib
   only, verified).
5. **§6 item 2 (identity API drift)** is on the real-Link path that this design
   retires: `Identity.load_or_create` is called from `link.py:511`, inside the code
   that builds its own `LinkSession`. Under §3 of `provisioning.md` that call moves
   into the service, which already does it (`musegadget/service.py` builds
   `Identity` before any session). The patch must still be landed if the direct
   transport survives as a developer path — do not lose it, but it stops being a
   shipping blocker.

---

## 9. UNKNOWNs and the experiments that settle them

Each is a bounded experiment, not a research task.

**9.1 Does muse-core exit when its stdin closes?**
Spawn the core, `kill -9` the parent (or close the pipe), then
`ps -o pid,stat,cmd -p <corepid>` at 0.5 s, 1 s, 2 s. **Pass:** gone by 2 s.
**Fail:** add a stdin-EOF watchdog to the core. Needed because an orphaned core holds
a Link session, and under the service-socket design it would also hold a
subscription.

**9.2 How long does tree-hash verification take?**
`env -i /usr/bin/time -f %e python3 -m muse_core --verify-artifact <dir>` on a
40 MB tree on the slowest target (a Pi-class disk, not vici). **Pass:** < 150 ms →
verify on every launch. **Fail:** verify once per version, cache the result.

**9.3 Does the ACP python SDK treat a killed *client* as a clean EOF?**
Related to 9.1 but distinct: send a malformed/truncated JSON line and confirm
`run_agent` exits rather than spinning (`muse-core/src/muse_core/__main__.py:9-12`).
**Pass:** exit code 0 within 1 s.

**9.4 Does the installed SDK's local socket support everything muse-core's real
transport needs?**
Installed `musegadget` **0.1.0** on vici has `serve_local`
(`/opt/musegadget/venv/lib/python3.13/site-packages/musegadget/service.py`), and
`/run/musegadget/musegadget.sock` exists, `srw-rw---- root:bitnom`. Whether a
*distributed* release the installer would fetch also has it is **UNKNOWN**:
experiment — `musegadget doctor` plus `grep -l serve_local` in the venv of a fresh
container install of `linux@main`. Landing code on this socket before that check is
how a design becomes a patch against the wrong SDK version.

**9.5 Bubble Tea + a killed child: is a `tea.Msg` from `cmd.Wait`'s goroutine
delivered on the next tick, or only after an input event?**
A 20-line spike: spawn `sleep`, kill it, assert the banner appears with no keystroke.
If delivery needs a tick, a periodic `tea.Tick` is already wanted for the health
ping (§3.2), so piggy-back and add no timer.

---

## 10. Implementation beads

Filed under `swarm-erj`, one per buildable step, each naming its half. The full list
with acceptance criteria lives in the design beads' notes; the ids are recorded in
`swarm-erj.25`'s closing note.

| Step | Bead | Half |
|---|---|---|
| Resolution + zero-env spawn | (filed: L1) | muse-tui |
| Core flags | (filed: L2) | muse-core |
| Supervision | (filed: L3) | muse-tui |
| `core/ping` + version meta | (filed: L4) | muse-core |
| Version negotiation | (filed: L5) | muse-tui |
| Lifecycle UX (lock, reap, banner) | (filed: L6) | muse-tui |
| Clean-env lifecycle acceptance | (filed: L7) | both halves, test only |
