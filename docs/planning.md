# Muse for Linux — Planning

> Owner: muse-for-linux-leader (keeps this doc current; it is the plan of
> record for the space). Written by Muse, Dec 1, 2026. Status is as of
> Dec 1, 2026, 02:17 EST unless a section says otherwise.

## 1. Vision

A Muse desktop app for Linux, cross-platform by nature. The user runs one
app — the TUI — and everything just works. No multiple binaries to run, no
manual install steps, no environment variables, no hand-run installer.

The UX bar is the official Muse app, and the goal is a nearly 1:1 TUI replica of it. Tom calls its UI/UX gold. Bubble Tea can do this - it is a world of UI possibilities - so the TUI must reproduce the app's layout, surfaces, and behaviour as closely as a terminal allows (section 6 is the replica spec). Every state is explained, every wait is animated, every failure says what failed and how to fix it.

## 2. What exists today

Monorepo: `Apothic-AI/muse-for-linux` (`/home/bitnom/Code/muse-for-linux`
on vici), git-subrepo monorepo. Main `c4d029a` (2026-12-08); the pins in the table
are the subrepo commits that main carries. Corrected against the tree on 2026-12-08 —
the claim-by-claim audit is `docs/audit/2026-12-08-planning-claims.md`.

| Component | Repo | Pin | Tests |
| --- | --- | --- | --- |
| muse-core | `Apothic-AI/muse-core` | `32828d6` | 182 passed |
| muse-tui | `Apothic-AI/muse-tui` | `29b7524` | 12 packages, 657 test functions |

- **Real mode works end to end** — and both live transports are proven,
  not inferred: the direct Link (`.22`/`.24`/`.67`, section 7) and the
  musegadget **service socket**, which is the ordinary path since `.45`
  and which `exists()` now answers over as well (`.46`). A flagless core
  means **live**, never mock; mock is `--mock`/`--transport mock`.
- **Installable** (`.42`): the wheel builds into a throwaway venv and
  `muse-core --version` prints the version that the artifact's own metadata
  and `manifest.json` carry. The build is not network-free: the test that
  proves the install says "Needs the network the first time (it resolves the
  wheel's real dependencies)", so "offline" was never the claim to make.
- **Versioned install** (`.73`): `core/<version>-<sha8>` with
  `current`/`previous`, one-motion rollback, GC that keeps `current`,
  `previous` and the newest unreferenced version. Written to
  [docs/design/managed-core-seam.md](design/managed-core-seam.md) —
  a READER (`muse-tui`) and a WRITER (`muse-core`) sharing one handshake:
  the core's own `--version` must exit 0 and print
  `muse-core <version> protocol <int>`. A directory is not a core until
  that line comes back.
- **The app root resolves with no environment** (`.41`): one XDG
  category, `0700`, HOME-unset safe. `env -i` is a passing acceptance
  command, not an aspiration.
- **The wait grammar is one source** (`.64`) and the width contract is
  one module (`.51`): no view composes its own waiting words, and no
  rendered line is wider than the terminal.
- **The core is supervised** (`.36`): exit detection, in-flight calls failing
  `ErrCoreExited` instead of blocking, a bounded restart with the crash
  sentence inside 2 s, a give-up banner after six crashes with the transcript
  intact, and no zombies. Closed by `swarm-njji`: the core is spawned in its own process group and the
  group is killed on quit, so a SIGINT quit no longer leaves the core running.
- **The wizard route is data** (`.56`): one step table derives the count, an
  atomic `0600` `wizard.json`, resume that demotes at the first failed check,
  cancel as a recorded state, and a document with no field a token could be
  written into. It is mounted from `model.go:766` (`openWizardMsg`); `.65` owns the frames.
- **One golden recorder** (`.55`): tier required at the call site, the lipgloss
  profile pinned from the tier (under `go test` it resolved to Ascii, so no
  recording had proved colour), `UPDATE_GOLDEN` strict, over-width frames
  refused before a byte is written. `swarm-mueb` closed the gap that exposed:
  panel icons, rules, notice borders and prose punctuation now fold through one
  ASCII table at the mono draw site, and the harness fails any `tier=mono` frame
  containing a byte above `0x7F`. Borders come from one helper: `tokens.go:527 borderFor(tier)` returns a mono-safe
  border at mono and a rounded one at the colour tiers — a `.33` decision, not an oversight.
- **The lifecycle wall is measured from outside** (`.40`, test only): `env -i`,
  mid-turn `SIGKILL` with its sentence, and the clauses still owed by `.38`,
  `.39` and `swarm-njji` kept red behind `-tags wall` rather than skipped. The
  restart budget and the give-up banner were the wall's two skips; `swarm-ldb4`
  promoted them into the default suite by driving `internal/supervisor` with
  scripted fake cores, so the wall now has no skips at all.
- **The core dies with its app** (`swarm-njji`) and **one instance per state
  root** (`.39`): the child is spawned into its own process group and the group is
  signalled, SIGTERM then SIGKILL after a bounded grace that a test observes
  rather than assumes; a `tui.lock` refusal names the holder pid, and `core.pid`
  carries pid + the kernel's start time + artifact so a reused pid is not
  signalled. One `.39` clause stays open on a flake, not a doubt: see below.
- **A protocol mismatch is one sentence** (`.38`): negotiation reads the handshake
  meta, both directions, a missing block is "too old" rather than a default, and a
  disagreement is refused after initialize and before `session/new` with the two
  numbers plus the repair state.
- **No raw JSON on screen** (`.54`): one decoder per reply, `unknown` for a field
  the reply did not carry, `ok:false` through the four-field Notice anatomy, and
  `/raw` as the only caller of the envelope. Fixtures are captured CLI output.
- **Every tier that is claimed is recorded** (`swarm-jrbn`, `.69`): mono, 16, 256 and
  truecolor all carry frames, the colour tiers must agree modulo colour with a
  difference naming its own byte, and mono keeps its stronger rule — no frame under
  `testdata/mono` may contain a byte above `0x7F`. A family that is not yet recorded
  at all four tiers is not exempt: it appears in a **debt ratchet** that names the
  owning bead, cannot grow, and fails the day the family becomes fully recorded, so
  the list can only shrink to empty before v1. As of 2026-12-08 the ratchet is EMPTY (0 entries).
- **Provisioning has an acceptance wall** (`.49`, test only): five green clauses
  proved with `env -i` and an empty app root (0700 tree, no secret in argv or
  environ read back from the kernel, artifact untouched, HOME-free resolution) and
  six clauses red on purpose, each naming `.47`, so the gate stays red until the
  journal lands. The real variant is one operator-blocked skip that every plain
  run reports.
- **Diagnostics survive the process** (`.72`): one append-only log per
  core process, `0700`/`0600`, last five kept, plus a bounded in-memory
  ring whose tail is attached to every failed ACP request — so a bare
  `-32603` is no longer the whole report.
- **Five Muse-app surfaces are honestly absent** (`swarm-72k`): Feed,
  Ideas, Goals, Library, Spaces have no read on the gadget Link at all —
  no path, no event kind, no service op. The capability map says so
  once, per surface, with the evidence checked, and a sentinel test
  goes red the day the SDK grows a path.

- **muse-core**: Python ACP server over the Link channel (official ACP
  Python SDK 0.8.1). One ACP session = one Muse side-chat UUID.
  Extensions `_ai.apothic/muse/link/*` and `_ai.apothic/muse/device/*`.
- **muse-tui**: Go + Bubble Tea ACP client. Sessions, streaming, slash
  commands `/health /status /history /run /read /write /voice /new /help`.
- **Work package delivered Nov 30–Dec 1**: scaffold verified end to end
  (mock), SDK audits for both halves, sixteen backlog items landed
  (`.6`–`.21`: voice notes, paged/decoded `/read`, transcript honesty,
  scriptable mock transport, real session/cancel, device envelope,
  registration identity + guide, collected stdio e2e, SDK seam,
  `/write` safety, `/info` + `/doctor`, payload-first reads, flat-key
  retirement, mock chat persistence, resume via session/load).
- **Live Link proven Dec 1, 02:05 EST**: gadget paired, service
  registered as `homelink-b6d2af`, Noise session established. A direct
  SDK-level probe (send first, then subscribe) got a real live reply:
  "Live Link is working — hello back, Tom." (model Muse Spark).

## 3. Architecture — the TUI drives the core

Two components are fine: the TUI plus muse-core. The shape is fixed:

- The user runs **only the TUI**. The TUI spawns, manages, and restarts
  muse-core. The user never runs muse-core directly and never runs a
  second binary.
- **Anything that needs installing is installed automatically when the
  user runs the app**: SDK, venv, dependencies, pairing state. No manual
  install steps, ever.
- **No environment variables in production.** `MUSEGADGET_STATE_DIR`
  was a probe workaround only (Dec 1) and must not ship. Same for any
  other env-var workaround: if the app needs a path or a token, it finds
  it or asks for it inside the TUI.
  *Status, measured (swarm-erj.25, updated Dec 1 10:30 EST).* Half of
  this is code now and half is still the goal:

  - **The core takes flags** (.34): `--transport`, `--state-dir`,
    `--sdk-src`, `--endpoint`, `--version`; exactly one function reads a
    `MUSE_*`/`MUSEGADGET_*` variable and it warns on stderr. With no flag
    and no variable the transport is **live** (the service socket), never
    mock — a missing flag must not hand a user a mock conversation.
  - **The app root resolves with no environment** (.41): `env -i` now
    passes, which is what caught `run.sh` dying on an unset HOME while the
    TUI blocked forever on a dead child.
  - **Still the goal** (.35): `main.go` passes `os.Environ()` and
    `client.go` installs it verbatim, so the TUI still sets and inherits
    the twelve-variable table (PYTHONPATH, MUSE_LINK_TRANSPORT,
    MUSE_MOCK_STATE_DIR, XDG_STATE_HOME, MUSE_TUI_STATE_DIR,
    MUSE_GADGET_SDK_SRC, MUSEGADGET_STATE_DIR, MUSEGADGET_SOCKET, HOME,
    PATH, the herdr pair, and the passthrough itself). The replacement is
    the flag form plus an explicit allowlist; the table with its proving
    tests is [docs/design/lifecycle.md](design/lifecycle.md) 6.2, and the
    acceptance command is
    `env -i ./muse-tui --headless --mock --prompt 'hello Muse'`.
- muse-core stays an ACP server over stdio; the TUI stays the ACP
  client. That boundary does not change — only who owns setup does.

## 4. Linking wizard (in the TUI)

First run, or any run that finds the app unlinked, opens the wizard
inside the main TUI — not a separate tool, not a README, not a shell
command. Steps, in order:

1. **Bluetooth check** — is Bluetooth LE available? If not, say so
   plainly and say what is needed.
2. **SDK install** — install the Linux Device SDK automatically
   (into `/opt/musegadget`, service started). No user command.
3. **Token entry** — the user pastes their SDK token (`mgst_…`, from
   gadgets.muse.ai → Account → SDK tokens) inside the TUI. The token
   is stored securely, never printed, never logged, never committed.
4. **Pairing** — open Bluetooth pairing and show the device name
   (`MuseGadgetXXXXXX`). Guide the user: Muse app → Settings →
   Devices → Developer mode → Add Device → pick the shown device.
   Pairing stays open 10 minutes; re-opening is a button, not a
   command (`sudo musegadget pair` is what it does underneath).
5. **Live verification** — send a real test message over Link and wait
   for the real reply before declaring success. A wizard that ends
   without a live reply is not done.
6. **Done state** — the main TUI opens, linked, with status visible.

Every step shows clear state, progress, and what to do next. Every
failure says what failed and how to fix it — never a bare error code.

## 5. Waiting-state animations

Anything that requires wait time has nice TUI animations. This covers
auto-install steps, the pairing wait, Link connecting, waiting on a
Muse reply, and any other slow step. Rules:

- No frozen screen, no bare spinner on a blank page, no dead silence
  while something runs.
- Lively, polished animation plus clear state: what is happening, how
  far along it is where that is knowable, and what the user can do
  meanwhile.
- This is acceptance criteria for every waiting state in the wizard
  and the main TUI, not a garnish. It is part of matching the official
  Muse app UX bar.

## 6. Replica target - nearly 1:1 of the official Muse app

The TUI is a nearly 1:1 replica of the official Muse app's UI and UX,
rebuilt in Bubble Tea for the terminal. This is the design reference. The current TUI already carries the icon rail, the
chats column and the conversation (`internal/ui/shell.go`); what it does not yet
carry is the agent's face above the conversation.
Layout, left to right, top to bottom:

- **Icon rail (far left, narrow):** Chats, Search, Feed, Ideas, Goals,
  Library, Devices - icons, with a dot on Chats while the agent works
  and a dot on Feed for unseen posts. Hamburger at the foot (Settings
  and other panels behind it). Light, dark, and system themes; flat
  tones one step from their neighbour, nothing decorative.
- **Chats column:** **Main chat** pinned at the top, then **Side chats**
  with a `+`. Each chat has a menu: Make main chat, Pin, Rename (inline),
  Archive. A blank session reads "New chat"; a dot marks a running chat,
  a mark marks one waiting for the user. The column collapses to the rail
  alone. **Search is a column you invoke, not a permanent field:** ctrl+F
  (later, the rail's Search icon) opens a search view in the column's place
  — the query, the search field's menu (archived chats) and the matching
  chats, filtered as you type — and enter or esc closes it and puts the chat
  list back. Below the full-layout threshold the search view takes the
  conversation pane's place instead, so the key never draws into a pane with
  no width (swarm-dv5g).
- **Conversation (middle):** the agent's face and name pinned above the
  conversation with a one-line status that changes as it works:
  connected / thinking... / waiting for you, plus what it is doing and
  which step it is on. A Stop button beside it while a turn runs.
  Messages stream in as generated. Tool calls appear as chips (open
  one for arguments and output). Files the agent writes show as
  artifact cards. Approval cards appear when a decision is needed;
  question cards when the agent needs information.
- **Composer (bottom):** stays open while the agent works; anything sent
  is folded into the running turn. The send disc becomes a stop square
  while a turn runs.
- **Other surfaces:** Feed (daily briefing), Ideas, Goals, Library,
  Spaces - reachable from the rail/tabs the way they are in the app,
  with pinned spaces in the sidebar. These are Muse-app surfaces, not
  ACP primitives: where the Link/ACP channel cannot supply one, the TUI
  reproduces its layout and says plainly what it cannot do yet, rather
  than faking the content.

What "nearly" means: the replica covers layout, navigation, states,
and interactions. It does not pretend to be the Muse app - it is the
same experience rebuilt for a terminal, driven by muse-core over ACP
and Link. Anything the app does that the Link channel cannot yet do is
a named gap in this doc, not a silent omission.

## 7. Open work (as of Dec 1, 09:10 EST)

**Real mode works end to end.** `MUSE_LINK_TRANSPORT=real` with a built
binary produced three live Muse replies through ACP on Dec 1, the first
quoted here: session `3e5fd22f`, stopReason `end_turn`, reply "Hello back,
Tom — got you loud and clear from the built binary." The three beads that
got there are closed with their pins: .22 (follow-before-send), .24
(stream-failure classification) and .67 (assemble replies from
`payload.text` deltas — the one nobody predicted, found by running the
live check rather than trusting a green suite).

1. **Real `ask()` fresh-chat handling (muse-core) — DONE (.22).** The 404
   is no longer reported as Muse's reply: subscribe with `opened`, treat a
   404 on a fresh chat as expected, send (which creates the chat),
   re-subscribe. Two later runs also proved the reply assembly (.67):
   Muse's text arrives as `payload.text` fragments on `delta.text_append`,
   one fragment per event, completed by `delta.message_done`.
2. **Identity API drift (muse-core) — DONE (.22).** The module-level
   `load_or_create()` patch is landed with a test that resolves the
   construction path against a stubbed SDK, so a rename fails a test
   rather than a live run.
3. **`websockets` dependency — needed only by the direct-Link fallback.**
   Missing from `~/.venvs/muse-core` (installed 17.4 by hand Dec 1). It
   is declared by swarm-erj.23. **Updated Dec 1:** .44 landed and the
   socket is now the ordinary path (.45), so `websockets` is imported only
   when the direct transport is chosen — which it still is, deliberately,
   because it is the only path with voice notes until .46 closes the
   socket gaps. .23's durable value is the import-versus-declared test,
   not the line.
4. **Durable pairing-state access — DECIDED (swarm-erj.26).**
   muse-core stops touching pairing state at all and becomes a client of
   the already-running musegadget service over
   `/run/musegadget/musegadget.sock` (measured `srw-rw----` root:bitnom,
   created 0660 by the SDK's service). The service is the single Link
   session and the sole token refresher, so the app's credential is a
   socket, not a token: there is no copy to go stale and no propagation
   window. The `~/.musegadget-state` copy is rejected because rotation
   replaces BOTH `access_token` and `refresh_token`, so the copy holds a
   spent refresh token and cannot heal. Also rejected: an ACL on
   `/var/lib/musegadget` (the SDK rewrites the file as a fresh 0600 inode
   on every rotation, so the ACL dies exactly when it matters) and two
   Link sessions (replies do not name their message). Full reasoning:
   [docs/design/provisioning.md](design/provisioning.md) 3.
   **LANDED Dec 1** (.44, live-verified: session 527eb7b7, end_turn,
   "got you loud and clear over the service socket") and made the
   ordinary path by .45 - flagless means the socket. The direct Link stays
   as an explicit, tested fallback because it is the only path with voice
   notes until .46. The stale ~/.musegadget-state copy is now *offered*
   by exact path and removed only on explicit consent (.45 legacy.py),
   never silently.
5. **256 KiB subscribe event — DONE (.24).** Classification was decided
   from the SDK code: an oversized event is terminal, so it is recorded on
   the subscription and in `status().detail` while every event already
   received is kept, and no path appends a synthetic reply. Recoverable
   transport errors reconnect with bounded attempts.
6. **swarm-erj.17 - closed Dec 1.** `cryptography` was missing from
   `~/.venvs/muse-core`, so SDK parts ran against a labelled stand-in.
   Installed 50.0.2; seam now reports executor/fileops/description all
   real; suite 64 passed, 1 skipped. Bead closure is with the leader.
7. **Installable core - core half DONE (.42), TUI half open (.73).** The
   wheel builds, installs into a throwaway venv and runs from it:
   --version prints "muse-core 0.1.0 protocol 1", which is simultaneously
   importlib.metadata, manifest.json and version.py. Two defects the build
   surfaced, both now held by tests: agent-client-protocol>=0.8.1 resolves
   to 1.1.0, and 1.0.0 deleted acp/helpers.py, so an *installed* core died
   on import (pinned <1, since migrated to 1.1.0 in .8); and the install proof was silently testing the
   source tree until it asserted the package landed in the venv's
   site-packages. What remains is the versioned layout
   core/<version>-<sha8> with current/previous, rollback and GC (.73),
   whose seam with the TUI's resolution order is
   [docs/design/managed-core-seam.md](design/managed-core-seam.md) -
   written before either side landed, reader (.35) and writer (.73), with
   one handshake (--version) as the only acceptance.

## 8. Verification criteria

- `go run .` from a clean machine state reaches a linked, working TUI
  with no manual steps beyond the wizard (token + phone Add Device).
- `go run . --headless --prompt "hello"` returns a real Muse reply, not
  mock, not an error - the service socket is the default path since .45.
  `MUSE_LINK_TRANSPORT=real go run . --headless --prompt "hello"` still
  checks the direct-Link fallback, and `--transport real` is the
  supported spelling of it.
- Mock mode still works end to end for development without pairing -
  now with an explicit flag: `go run . --mock`. Mock is *not* the default;
  an unset transport means live, so a bare `go run .` on an unpaired
  machine fails rather than pretending.
- Full test suites green for both components; pins proven by filtered
  content comparison, never by tree-sha.
- No env vars required to run the app in production.

## 9. Tom-only steps

These cannot be automated and stay with Tom:

- Getting the SDK token (gadgets.muse.ai → Account → SDK tokens).
  Note: Meta blocks Muse's own browsers from gadgets.muse.ai (org
  policy block page, both cloud environments, Dec 1) — Tom uses his
  own browser for this.
- The phone side of pairing (Muse app → Developer mode → Add Device).
- The token lives in `/home/bitnom/Code/muse-for-linux/.env` as
  `MUSE_SDK_TOKEN` (gitignored, never committed).

## 10. Non-goals

- No official Meta Muse desktop app exists for Linux; this is a
  community-built client, not a Meta product.
- No proxying or bypassing of the Factory subscription into Pi, and no
  pairing/token handling outside the wizard's secure storage.
- No invented features: the app supports what the Linux Device SDK
  supports, plus the ACP extensions already defined.

## 11. What v1 does not prove

A claim this document makes is only worth the sentence proving it, so the honest limits are
listed here rather than left to be discovered. Each one is a thing the space has NOT shown, and
none of them is upgraded by anything that has merged since.

| Not proven | Why, and where the work lives |
| --- | --- |
| **A live first run** — *closed 2026-12-03* | A release tree built from main, run with NO FLAGS under `env -i` with an empty HOME, reached real Muse over the musegadget service socket: session `29b02249`, `stopReason: end_turn`, reply "Hey Tom, hello back. I'm here, what's up?", `device.health hostname: vici`. Re-measured after the build-hermeticity fix (`swarm-0oja`), so the claim covers the current build path. Re-proven again on `c4d029a` (2026-12-08) and retained with its transcript in `docs/audit/2026-12-08-clean-env-acceptance.md` — session `aed6f75a`, reply "Hey Tom. What are we getting into today?". The Dec 3 run has no retained artifact of its own; that is why it was re-proven rather than cited. Pairing was Tom's; no lane can pair, and this is evidence about the paired device on `vici`, not a compatibility claim. |
| **The polkit dialog actually appearing** | No polkit agent process is running on the build machine (`ps` shows only `polkitd`), but do NOT read that as proof that pkexec cannot obtain root here: on 2026-12-08T20:11:25Z a test process was granted one-shot authorization for `org.freedesktop.policykit.exec` (session 9) with nobody at the keyboard and no agent process visible, and the mechanism is unexplained. The absent agent is not a safety property, which is why tests must never be able to name the real escalation prefix (`swarm-l47d.11`). What is proven is the app's behaviour for every documented outcome (declined, no agent, exit 78) — not the OS dialog. This stays attached to `.48` and must not be described as "privileged install works". |
| **A live P3 (the SDK service install)** | Same reason: it runs through polkit. The journal's blocked/resume logic is proven; the install itself has never run on a real machine. |
| **Muse Spaces, Feed, Ideas, Goals, Library** | The Link exposes no read for any of them (`swarm-72k`, sentinel test armed). The app says so in each panel, with the bead that would close it, instead of rendering an empty list. |
| **Voice notes, chat history over the socket** | Chat history is **present** over a separate, unregistered direct-Link read (`GET /chat/history?session_id=<ACP uuid>`, daemon mount) and is replayed on `session/load`; the ordinary send/subscribe path stays the service socket. The read needs the service's pairing file, so provisioning's `P5b` makes it readable by the account that runs the app (`0600`, user-owned; the directory gains traverse only — §11c). The socket still has no history op, so `swarm-931` is narrowed to that op. Voice notes still need direct Link on this path. See `docs/design/chat-history.md`. |
| **A pointer path** — *reversed 2026-12-09* | It was a deliberate keyboard-only decision (`swarm-iocg`, 2026-12-02), and it is now reversed (`swarm-7x2p`): Tom used the app and said "I also noticed I couldn't click anything. Let's ensure it supports mouse interactions." See §11b for what is clickable and how it was verified. The keyboard is unchanged — a click sends the key message the same action already had. |
| **A core that wedges without exiting** | Crash detection is exit-based; a core that stops answering while alive is not detected. There is **no health ping**: `internal/supervisor/supervisor.go:15` states the ping of section 3.2 is not sent because muse-core has no `core/ping` method, and counting a "method not found" answer as a miss would report a healthy core as dead. Only exit detection and the bounded handshake narrow the wedge. Filed as `swarm-l47d.10`: implement `core/ping` or drop the claim. |
| **Live-Link behaviour under a real gadget's quirks** | Both live transports were proven against the paired device on `vici` on Dec 1, which is evidence about that device, not a compatibility claim for others. |

### 11b. The pointer decision, reversed (2026-12-09)

For 2026-12-02 through 2026-12-09 this app was deliberately keyboard-only, and a structural test
(`muse-tui/pointer_test.go`) failed if any file wired a mouse message. The reason was written down at
the time: a clickable control on one screen would be the app's only mouse target, and a partial
pointer path teaches a person to reach for the mouse where it will not work.

**Reversed 2026-12-09 by Tom, from direct use of the app:** "I also noticed I couldn't click
anything. Let's ensure it supports mouse interactions." The original decision is kept here, and in
`docs/design/design-system.md` §13, because a reversed decision that is quietly rewritten reads as if
it had never been made.

What landed (`swarm-7x2p`): clicks on the icon rail (all seven entries and the hamburger), a chat row
(opens that chat) and `+ new`, the column's search row and archived menu, the per-chat menu's items,
the composer and the send/stop control, the approval card's option rows, and the wizard footer's
action words; the wheel scrolls the conversation and the chats column. Hit regions are derived in
`composeFrame`, the same pass that draws the frame, so they move with the layout instead of being
coordinates that a resize would leave behind. Reporting is **cell motion**, not all motion: no hover
or pressed state is drawn, so the keyboard-only golden frames are unchanged and per-cell movement
would be reported and discarded.

The keyboard is not deprecated by any of this: every clickable names the key, typed command or menu it
stands in for, and `TestEveryClickHasAKeyboardPath` fails when one is added without that.

### 11c. The pairing posture: readable by the owning user, `0600` (2026-12-09)

For history replay the app has to open the Muse SDK service's pairing file
(`/var/lib/musegadget/pairing.json`). On `vici` it was `0600 root:root` inside a
`0700 root:root` directory, so a user-run core could not resolve the path at all and every
resume showed no earlier messages. Tom's decision on `swarm-okq9` — "Just change the
permissions of the file" — is implemented as product behaviour, not as a one-off chmod:

- **the posture is the SSH-key posture.** The pairing is `0600`, owned by the account
  that runs the app, readable by nobody else. It is never copied, never printed, and
  never group- or world-readable. The directory keeps its `root` owner and gains the
  other-execute bit only (`0701`) — traverse, no listing — and only when the user cannot
  already traverse it. That mode is the measured least widening, not a guess.
- **provisioning catches the change, the launch catches the regression.** `P5b` makes
  the file readable through the existing elevation path and journals exactly the commands
  it ran; every launch re-asks the cheap question (an `open()`) and reopens that journal
  record when the ownership has been reset. A machine that is already correct spawns
  nothing.
- **the reset is frequent, and it is the rotation, not only a reinstall.** The SDK
  service runs as root and `config.save_json` replaces the pairing with a fresh temp
  inode without preserving ownership (`service.py:287`; measured on `vici` 2026-12-09:
  rotation at 15:04:25, `P5b` re-chown at 15:39:49, healthy record at 15:40:19). So
  after each rotation — `TOKEN_REFRESH_AGE_S = 3 * 3600`, a few times a day in practice —
  the next launch asks once. The directory's `0701` survives, so only the file is
  re-repaired. The durable cures are upstream: `save_json` preserving the owner, or the
  `swarm-931` socket history op. `docs/design/provisioning.md` §4.4 has the table.
- **the proof is an open, not an exit code.** After the elevated child finishes, the app
  opens the file again and requires owner-only metadata. If the repair is declined or
  fails, history replay degrades to the live buffer with the reason, and the sentence
  names the repair that is still available.

What this does **not** prove: no lane applied it (the leader did, on `vici`, through the
product), and the elevation dialog itself is still OS-owned and unphotographed — see the
`polkit` row above. `docs/design/provisioning.md` §4.4 is the mechanism;
`docs/design/chat-history.md` is the read it unblocks.

### 11a. What the first live runs found (2026-12-03)

The appended table lists gaps. This one lists what the live run *exposed*: the app worked and was still
wrong in five places, one screen deeper each time — every one invisible to the suite and visible in the
first seconds of using the thing.

| what a person saw | why | closed by |
| --- | --- | --- |
| nothing — the service socket was never tried | every flagless run spawned `--transport real`, the developer fallback; a doc comment claimed that was the default and had been false since `.45` | `swarm-q9h5` |
| "the transport is not real, so Muse cannot see this machine" | transport compared to the literal string `"real"` | `swarm-jrzb` |
| header `paired: yes` beside the wizard's `Missing: a pairing` | one field filled only inside `if d.read`; two readers, two answers | `swarm-ch33` |
| `* registering this machine` forever, on a record saying P3 is blocked | the frame read `m.provJournal`, which only the provision screen filled | `swarm-bl5y` + `swarm-xnpp` |
| a screen no disk could reach | the empty-journal screen needed a zero record list, which only a fixture produced | `swarm-9e5v` |

Two rules came out of it, both in `docs/design/testing.md`: **a guard inherits the blindness of what it
measures** — every one of those five had a green test that constructed the value it passed in — and
**a residue check that does not clear first measures history**.

The build path was the same shape, found by an evidence run for an unrelated flake: `release.Build` was
not hermetic, setuptools built in the checkout, two concurrent builds raced in `build/`, and a *failed*
build poisoned the next one. `swarm-0oja` builds in a temporary copy — the checkout is never the build
tree, so nothing can be left behind to poison it — and `swarm-tp3r`/`swarm-30hs` gave the caller a
refusal naming its step, interpreter and log, plus a clause that proves it against the real checkout.

The rule behind this table: an absence becomes a **failing sentinel test** or a **named gap**, never a
deletion and never a guess. The two walls and the debt ratchet exist for the same reason — a gate
nobody runs is decoration.

## 12. Roadmap

- **Done:** scaffold, SDK audits, backlog `.6`–`.21`, live-Link docs,
  pairing, live Link proven.
- **Now:** real-ask fix + durable state access + deps (section 6,
  items 1–5).
- **Next:** linking wizard + auto-install + TUI-drives-core packaging
  (sections 3–5).
- **Then:** UX pass against the official Muse app as reference;
  whatever the SDK audits' P1s demand next.
- **Deferred, post-v1 (bead swarm-jlu, P4):** Muse Spaces in the TUI —
  render interactive spaces like the mobile app, using the unblock
  technique (local HTTP server + pixel terminal browser in a split pane).
  Gate: do not start until v1 is stable — every currently planned v1
  feature done AND Tom has tested the app and confirmed it works.
  Feasibility (verified Dec 1, 2026): the rendering half transfers
  directly; the hard dependency is content — the Link has no spaces
  read, so Meta's Spaces content cannot be fetched today (swarm-72k).
  Phase 2 of the bead must answer content acquisition first (Link
  spaces read, file-write delivery, or local-only spaces) and stop
  rather than fake it if none yields real Spaces content. Added Dec 1:
  phase 2 opens with a reverse-engineering attempt — probe for
  undocumented spaces APIs via custom requests through the SDK
  (LinkSession.request / stream_request take an arbitrary method and
  path) or around it, plus the agent-side path: Muse itself can read
  all spaces, so if it can send data to the harness it could enumerate
  them and send their source through the harness, a tool call, or chat
  content. Caveats:
  pixel is its own terminal app in a separate pane, not embedded in
  the Bubble Tea layout, and it is 282 MB of Electron.
