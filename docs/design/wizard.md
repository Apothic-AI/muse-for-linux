# Linking wizard — unlinked first run to verified live reply

> Owner: muse-wizard-ux (design lane). Bead: `swarm-erj.27`.
> Source of record: `docs/planning.md` §4 (steps) and §6 (the replica shell the
> wizard lives inside). Waiting-state detail: `docs/design/waiting-states.md`.
> Look and feel: `docs/design/design-system.md`.
> Status: spec. No code in this lane; buildable steps are filed as beads under
> `swarm-erj` (§11).

The wizard takes a machine from **unlinked** to **a verified live reply from
Muse**, entirely inside the TUI, with no shell commands for the user to type, no
environment variables, and no step that sits at an unexplained prompt.

## 0. Non-negotiables

These are acceptance criteria for the whole wizard, not qualities we hope for:

1. **Resumable.** Crash, `Ctrl+C`, power loss or a closed laptop at any step; the
   next launch continues from the first step whose evidence no longer holds,
   without re-asking for anything already proven.
2. **Cancellable at every step.** `Esc` always does something honest: it stops
   the running operation, says what was and was not changed, and leaves a
   resumable state. It never leaves a Bluetooth pairing window open, never leaves
   a half-written credential, and never leaves the user on a dead screen.
3. **Mock-safe.** With the default mock transport (`MUSE_LINK_TRANSPORT` unset or
   `mock`) nothing the wizard says may imply a real device, a real pairing or a
   real reply. Every success line is tagged `mock`, and the terminal state is
   `mock link · not linked`, never `linked`.
4. **No TUI password field, ever.** Elevation is the operating system's dialog or
   an install-time grant; the wizard never draws one itself and never pipes a
   password to `sudo` (§5).
5. **No lane asks for a token.** The wizard is the only component that accepts an
   SDK token, and it accepts it **only from the human at the keyboard**. An agent
   asking a human for a token on its own behalf is out of bounds; the wizard
   prompting its own user is the sanctioned path (`README.md`, "Live Link
   (operator only)"; `AGENTS.md`).

## 1. Where the wizard lives

- **Inside the replica shell.** The rail and the chats column stay on screen; the
  wizard occupies the conversation pane. It is a route
  (`route: chats/link-wizard`), not a second binary, not a modal takeover, not a
  separate TUI the user has to find.
- **The status line belongs to the wizard** while it runs: `step 4 of 6 · token`
  in place of the agent status, so the one-status-line rule
  (`design-system.md` §1) still holds.
- **Keys, always shown in the footer:** `enter` continue · `esc` back or cancel ·
  `r` retry / reopen · `ctrl+c` quit. No pointer, here or anywhere else in the
  shell — that is a decision, not a wait (`design-system.md` §13, `swarm-iocg`).
- **Alternate screen** is already in use (`muse-tui/main.go` `tea.WithAltScreen`).
  On quit, the final state paragraph is printed to the normal screen so a shell
  user sees what happened.
- **Accessible path:** `muse-tui --link` runs the wizard in a plain linear mode
  (same copy, no cursor movement) for screen readers, CI and debugging.

## 2. Linked or unlinked — the exact decision

A wizard that guesses wrong either nags a linked user or silently strands an
unlinked one. Evidence, strongest first:

| Level | Evidence | Meaning | Wizard |
| --- | --- | --- | --- |
| **L3 linked-live** | `_ai.apothic/muse/link/status` → `transport: "real"`, `paired: true`, `registered: true`, `node_id` non-empty | Live Link, usable | does not open; status line shows `link: real · paired · registered` |
| **L2 paired, not registered** | `transport: "real"`, `paired: true`, `registered: false` | The service reports a pairing; the Link session has not registered | opens at **S6 registration**, skipping token and pairing |
| **L1 transport not started** | status `detail: "real transport, not started"` with `paired: true` | Same as L2, earlier | opens at **S6** |
| **L0 unlinked** | `transport: "real"` with `paired: false`, the service answering "not connected", `LinkNotPaired`, or the status call failing | No pairing | opens at the first unmet step from **S0** |
| **M mock** | `transport: "mock"` (`link.py:418-420`) | No gadget by design; development path | **never auto-opens**; reachable from the rail, labelled rehearsal (§8) |

Facts that are **not** evidence of linked:

- **Anything in `/var/lib/musegadget`.** The app never reads `pairing.json` or
  `identity.json`. Per `docs/design/provisioning.md` §3.3 that root-owned state
  has one owner (the running `musegadget` service) and one reader (that service);
  the app talks to it over `/run/musegadget/musegadget.sock`. So file presence
  proves nothing, and the status answer is the only evidence.
- A `stopReason: end_turn` reply whose text says "not paired". `prompt()` streams
  `LinkNotPaired` as an agent message and still answers `end_turn`
  (`README.md`, Live Link symptom table) — that is a failure, and the wizard must
  treat it as L0.
- `doctor` printing all `OK`. It does not validate credentials online or confirm a
  live VM session (`README.md` step 10).

**When the wizard opens by itself:** at startup in **real** mode when evidence is
below L3, and on a later launch when a live probe has failed. It does **not** open
by itself in mock mode — mock is the default developer path and everything is
"unlinked" there, so auto-opening would trap every developer in a pairing flow
they cannot complete. Mock mode instead shows one quiet line and an invitation
(`design-system.md` §7, `§8.9`).

**When the user opens it:** rail → Devices → `Link a gadget`, or `Ctrl+L`, at any
time. Re-running the wizard while linked is allowed: it verifies and offers
re-pair, it does not destroy a working pairing without an explicit confirmation.

## 3. State machine

Six numbered user-visible steps, then verification and done (both unnumbered), plus
one internal gate. Order follows `planning.md` §4; the elevation gate is an
attribute of the steps that need it, not a step the user sees twice.

| ID | Step | Depends on | Can be skipped on resume when | Cancellable | Mock form |
| --- | --- | --- | --- | --- | --- |
| **S0** | Readiness scan | — | always runs (fast) | yes | runs, reads mock status |
| **S1** | Bluetooth check | S0 | adapter present + powered recorded < 5 min ago | yes | runs, mock-safe copy |
| **S2** | Runtime and SDK provisioning | S1 | provisioning manifest version matches the app's expected version | yes | dry-run summary only |
| **G1** | Elevation grant (internal) | S2 | a valid pre-authorised unit exists, or the state dir is user-writable | yes | not needed |
| **S3** | SDK token entry | S2, G1 | stored token fingerprint matches the pairing's `sdk_token_hint` and pairing is valid | yes | rehearsal: never accepts token from an agent, field is real |
| **S4** | Pairing window | S3 | the service reports a pairing through `link/status`, or the helper's exit status says `PAIRED` | yes (stops window) | simulated window, clearly labelled |
| **S5** | Link registration | S4 | `registered: true` | yes | mock transport reports itself |
| **S6** | Live verification | S5 | a real reply verified in this state dir within the last 7 days | yes | mock reply, tagged not-verified |
| **S7** | Done / handoff | S6 | — | n/a | mock done state |

Transitions are `next`, `back` (only within a step's own inputs), `retry`,
`cancel`. There is no forward skip except by evidence, and no state where the
screen shows nothing.

### Evidence re-check on resume

Resume reads `wizard.json` (schema in §7) and then **re-verifies the last
completed step's evidence** before trusting it. Stale evidence demotes the start
point. Concretely:

| Recorded | Re-check before skipping | If the re-check fails |
| --- | --- | --- |
| `bled` | adapter present and powered now (cheap D-Bus property read) | re-run S1 |
| `provisioned` | probe version + service active | re-run S2 |
| `token_handed` | the privileged step reported the token saved and its fingerprint matches the recorded one (the app keeps no copy) | return to S3 |
| `paired` | the service reports `paired: true` through `link/status` | return to S4 |
| `registered` | `link/status` says registered | return to S5 |
| `verified_live` | timestamp < 7 days **and** `transport: "real"` | return to S6 |

## 4. Step-by-step specification

Each step below gives: **detection**, **screen** (exact copy), **action**,
**success evidence**, **failure copy**, **waiting state** (ID in
`waiting-states.md`), **resume/cancel**, **mock behaviour**.

### S0 — Readiness scan

- **Detection:** ACP `initialize` capabilities (`_meta.ai.apothic/muse.transport`),
  `_ai.apothic/muse/link/status`, the app state dir, `wizard.json`,
  `musegadget --version` and service state where readable.
- **Screen**

  ```
  ✦ muse   link: unlinked                              step 1 of 6 · readiness
  ────────────────────────────────────────────────────────────────────────────
  Checking this machine.

  ● core                    running (muse-core 0.1.0)
  ● transport               real
  ● state directory         /home/vici/.local/state/muse        (writable)
  ● musegadget              installed 0.4.0 at /opt/musegadget
  ● previous attempt        none

  continuing…
  ```

- **Action:** none (fast). `esc` cancels the whole wizard.
- **Success evidence:** every row resolved to `ok` or to a *named gap* that a
  later step owns.
- **Failure:** none at this step; a failed row becomes that step's failure.
- **Waiting state:** W-01 (startup), W-02 (probes). Under 200 ms nothing animates.
- **Resume/cancel:** nothing to resume; cancel writes `wizard.json` with the
  current step and returns to the shell with `not linked`.
- **Mock:** identical screen with `transport mock` and the footer line
  `rehearsal — mock link, nothing here is verified on a device`.

### S1 — Bluetooth check

- **Detection:** BlueZ over the system D-Bus: adapter present
  (`org.bluez` `GetManagedObjects`), `Powered` true, `Discoverable` not required.
  The same calls `ble_server.py` makes (`ble_server.py:31-34,68-75`).
- **Screen (ok)**

  ```
  ✦ muse   link: unlinked                          step 2 of 6 · bluetooth
  ────────────────────────────────────────────────────────────────────────────
  Bluetooth is ready.

  adapter   hci0 · powered · LE supported
  name      MuseGadgetA1B2C3

  Pairing uses this adapter for about ten minutes. Keep the machine awake and
  within a few metres of the phone.
  ```

- **Screen (no adapter)**

  ```
  ✗ This machine has no Bluetooth adapter.

  Muse pairs over Bluetooth LE, so the wizard needs one. USB Bluetooth adapters
  work; a desktop without one cannot link a gadget.

  You can keep using mock link for development: press m.        esc to go back
  ```

- **Screen (adapter present, powered off)**

  ```
  ! Bluetooth is switched off.

  Turn Bluetooth on (rfkill unblock bluetooth, or the desktop's Bluetooth
  switch), then press r.                                        esc to go back
  ```

- **Success evidence:** adapter present and powered.
- **Failure copy:** the two above; a permission error becomes
  `✗ Can't read Bluetooth state · this account cannot talk to BlueZ · press r after Bluetooth is enabled · nothing was changed`.
- **Waiting state:** W-03 (sub-perceptual, no animation).
- **Resume/cancel:** the adapter facts are cached for 5 minutes only.
- **Mock:** runs for real (it is a local read) and never blocks the rehearsal;
  a machine without Bluetooth can still rehearse in mock.

### S2 — Runtime and SDK provisioning

- **Detection:** provisioning manifest written by `swarm-erj.26`: version,
  components (`musegadget` package, wheels, service unit, state dir), and the app's
  expected version. Mismatch or absence ⇒ provision.
- **Screen (in progress)**

  ```
  ✦ muse   link: unlinked                    step 3 of 6 · installing runtime
  ────────────────────────────────────────────────────────────────────────────
  Installing what Muse needs. This runs once.

  ▊▊▊▊▊▊▁▁▁▁▁  6/7 · installing musegadget · 1m12s
  ● python environment
  ● musegadget package and wheels
  ● Bluetooth service settings
  ● system service unit
  ○ SDK token location          (next step)
  ○ pairing                     (next step)
  ○ connecting to Muse          (next step)

  Nothing to do — this finishes on its own. Logs: ~/.local/state/muse/logs/
  ```

- **Action:** none. `esc` cancels and reports honestly what was installed.
- **Success evidence:** manifest written with the expected version; the service
  probe answers; a version probe prints the provisioned version.
- **Failure copy (one class per real cause; never a stack trace):**

  | Cause | Sentence + next action |
  | --- | --- |
  | no network | `✗ No network connection · Muse's runtime is downloaded once · connect, then press r · nothing was installed` |
  | partial download | `✗ The download stopped at 41% · press r to resume; nothing was left half-installed` |
  | corrupt cache | `✗ A cached file is damaged · press c to clear the cache and start this step again` |
  | permission denied (no elevation) | see §5; never "permission denied" alone |
  | service fails to start | `✗ The Bluetooth service did not start · press l to open the log; nothing is paired yet` |

- **Waiting state:** W-04 (determinate: named phases, no fake percentage).
- **Resume/cancel:** phases completed are recorded; resume continues at the first
  incomplete phase. Cancel reports `stopped after 6 of 7 steps · press l to link when you're ready`.
- **Mock:** provisioning still runs (the app needs a core even for mock) but the
  screen says `installing runtime — mock link stays available the whole time` so a
  developer is never blocked from the mock path.
- **Boundary:** the *decisions* (paths, manifest, cache, rollback) are
  `swarm-erj.26`'s. The wizard owns only the screen, the progress rows, the
  cancel semantics and the resume edges.

### G1 — Elevation grant (internal gate, not a numbered step)

See §5. It is entered only when S2, S3 or S4 needs a privileged write, and it
never shows a password field.

### S3 — SDK token entry

- **Detection:** token present at `<state_root>/credentials/sdk_token`
  (mode 0600), valid by the SDK's own rule, and the pairing's `sdk_token_hint`
  matches its first 12 characters when a pairing exists.
- **Screen**

  ```
  ✦ muse   link: unlinked                             step 4 of 6 · token
  ────────────────────────────────────────────────────────────────────────────
  Paste your SDK token.

  Muse issues it to you at gadgets.muse.ai → Account → SDK tokens. It starts
  with mgst_ and is 48 characters. The device sends it to Muse once, when it
  pairs, so Muse knows this machine is yours.

  SDK token  ▏••••••••••••••••••••••••••••••••••••••••••••

  It is stored on this machine, readable only by you. It is never shown again,
  never written to the transcript and never logged.

  paste with ctrl+shift+v (or ctrl+v) · enter to continue · esc to go back
  ```

- **Action:** paste, `enter` to validate, `esc` back. Paste is the primary path;
  typing 48 characters is allowed but discouraged.
- **Validation, client side:** the SDK's own format rule — `mgst_` + 42 canonical
  base64url characters + one final character in `AEIMQUYcgkosw048`
  (`musegadget/config.py:41-42`, enforced at `config.py:84-86`). The TUI applies
  the same rule **before** storing so a truncated paste never reaches the pairing
  step.
- **Validation, server side: there is none until pairing.** The token is checked
  by Muse only when the gadget pairs (`pair.py:112-126` → `_verify_and_save` →
  `muse_api.fetch_vms_with_status`, failure = `ProvisionFailed("auth_failed")`).
  Therefore the wizard must **not** show a green "token valid" check. The honest
  success line is:

  ```
  ✓ Token format looks right. Muse will check it when the device pairs.
  ```

- **Storage — the app keeps no copy.** This is the one decision here that is not
  ours to make twice: `docs/design/provisioning.md` §7 settles it, and the wizard
  follows it.
  - The token is handed **once** to the privileged step, in that child's
    environment (`MUSEGADGET_SDK_TOKEN`, which the SDK reads —
    `musegadget/config.py:33,69-86`), and the installer/helper writes the SDK's
    own `/var/lib/musegadget/sdk_token` (0600, root). That file is the **single**
    copy.
  - A variable we set on one child we spawn is not a user-facing configuration
    variable, so this does not break "no env vars in production"
    (`docs/planning.md` §3; the distinction is spelled out in
    `provisioning.md` §7). No variable is required to *run* the app.
  - Never in `argv` (`/proc/<pid>/cmdline` is world-readable), never in the
    repository, never in a file the app owns, never in logs, never in the
    transcript, never in `wizard.json`. The value is dropped from the model the
    moment the handoff returns.
  - Re-pairing later reads the SDK's own copy; the wizard never asks for the
    token a second time unless the user chooses to replace it.
- **What a bad token says:**

  | Case | Copy |
  | --- | --- |
  | wrong shape | `✗ That isn't an SDK token · they start with mgst_ and are 48 characters · copy it again from gadgets.muse.ai → Account → SDK tokens` |
  | rejected at pairing | `✗ Muse rejected this token when the device paired · check it is still listed at gadgets.muse.ai → Account → SDK tokens, then enter it again · nothing was paired` |
  | changed after an earlier pairing | `! This is a different token from the one this machine paired with · Muse records a token only when the device pairs · press p to pair again now, or keep the old pairing` |

- **Success evidence:** the privileged step reports the token saved (its
  `sdk_token_hint`/`has_sdk_token` outcome) and the wizard records only the
  fingerprint shape `48 chars, sha256 1a2b3c4d` (`config.py:95-100`). The
  fingerprint is a debugging aid in `/status`, never a screen element, and the app
  holds no copy of the token to check against.
- **Waiting state:** W-05 (validation is local; under 200 ms, no animation).
- **Resume/cancel:** cancel keeps a stored valid token (it is already secure) and
  says so; it does not re-prompt on resume. If the user backs out before saving,
  nothing is written.
- **Mock:** the field and storage are real (a developer may rehearse with a real
  token, but nothing is sent anywhere in mock). The footer says
  `rehearsal — a mock pairing will not send this token to Muse`.
- **Sanctioned-path note (must be visible in the code review):** this screen is
  the one and only place a token is accepted, it is typed by the human, and no
  agent, MCP tool, script or lane may drive it. The wizard never offers a flag,
  ACP extension or file-drop path that accepts a token from anywhere else.

### S4 — Pairing window

- **Detection:** the privileged helper's state and exit status, plus the service's
  own answer — never a file read. The helper runs `musegadget pair` and its
  outcome is the SDK's `PairOutcome` (`pair.py:36-40`): `PAIRED` (exit 0),
  `ALREADY_PAIRED`, `INVALID_SDK_TOKEN`, `WINDOW_CLOSED`
  (`cli.py:44-56`). The window's own timer is 600 s (`pair.py:32`).
- **Screen (window open)**

  ```
  ✦ muse   link: unlinked                            step 5 of 6 · pairing
  ────────────────────────────────────────────────────────────────────────────
  Pairing is open. Take your phone.

  In the Muse app:  Settings → Devices → Developer mode → Add Device (+)
  Choose:           MuseGadgetA1B2C3
  Then:             continue past the community-device warning if this is yours
                    answer the Wi-Fi question by accepting the network shown
                    (this machine is already online, so no password)

  ● ● ● ○ ○ ○   waiting for your phone · 1m12s · 8m48s left

  The window closes on its own after 10 minutes. r reopens it · esc stops it
  ```

  - The device name is the SDK's naming rule, not an invention:
    `MuseGadget` + the last six hex digits of the Bluetooth address, uppercase
    (`identity.py:46,96-99`), rendered as `MuseGadget-<PRODUCT>-XXXXXX` when the
    SDK reports a catalog product name.
  - **The suffix is the discriminator, so there is no fallback name.** When six
    trailing hex digits cannot be read the mechanics return no name at all and the
    screen uses a PRONOUN: "Wait for your gadget to appear, then tap it." A
    suffix-less "MuseGadget" is name-shaped but names nothing — no phone can show
    it — so instructing someone to look for it would send them hunting a device
    that cannot exist, and invite them to tap the wrong one. `swarm-tugt`; the
    rule is `testing.md:33` applied to a name rather than to a verdict.
  - **Exactly one name is shown.** If the identity file is unreadable the wizard
    shows a failure, not a guessed name.
- **Screen (paired, provisioning the device)**

  ```
  ● Paired. Muse is finishing the device setup on the phone.
    Nothing to do — this takes a few seconds.
  ```

  (The device may ask its own Wi-Fi question via the Muse app; the wizard must
  not claim to know the answer to a phone-side question it cannot see. If it
  stays here past 90 s, `waiting-states.md` §6 slow-state copy applies and the
  phone steps are repeated.)
- **Screen (window closed, nothing paired)**

  ```
  ! The pairing window closed after 10 minutes without a device pairing.

  Nothing was paired and no credentials were written. Phones must be on the same
  account as your SDK token.

  r open pairing again · esc leave the wizard
  ```

- **Action:** phone-side steps (the user's, unautomatable — `planning.md` §8);
  `r` reopens the window (a keypress, never `sudo musegadget pair` typed by the
  user).
- **Success evidence:** the helper reports `PAIRED` (exit 0) **and**
  `link/status` over the service transport reports `paired: true`. The wizard
  never inspects `pairing.json`: the service owns that state
  (`provisioning.md` §3.3), and reading it as a user is exactly the workaround
  the plan forbids shipping.
- **Failure copy:**

  | Cause | Copy + next action |
  | --- | --- |
  | `ALREADY_PAIRED` | `! This machine is already paired · press v to verify the live link, or p to pair again with the current token` |
  | `INVALID_SDK_TOKEN` | S3's rejected-token copy, with `esc` back to the token step |
  | `auth_failed` (Muse refuses the device token) | `✗ Muse refused the pairing · the SDK token may be revoked or belong to another account · check gadgets.muse.ai, then r · nothing was paired` |
  | `error_storage` | `✗ The pairing succeeded but its credentials could not be saved · press l for the log · the device is not linked yet` |
  | trust store unsafe | `✗ This machine's certificate store is not safe to pair with · fix the CA configuration (the installer names the file), then r · nothing was paired` |
  | musegadget service unreachable | `✗ The musegadget service is not answering · pairing needs it running; press r to start it again · nothing was paired` |

- **Waiting state:** W-06 (determinate countdown + indeterminate "waiting for
  your phone"; the animation must make 10 minutes of waiting feel alive — see
  `waiting-states.md`).
- **Resume/cancel:** cancel **stops** the pairing window (security: an open
  window is a pairing surface) and says
  `pairing window closed · nothing was paired`. Resume reopens with one keypress.
  A crash leaves the window open until its own 600 s timer; resume detects an
  active helper and reattaches to it instead of opening a second one.
- **Mock:** the window is simulated (`MuseGadget` name from the mock identity,
  accelerated timer), the header keeps `mock`, and every line is prefixed by the
  rehearsal footer. A simulated pairing **never** produces `paired: true` from the
  status call: mock status reports `paired: false` by construction
  (`link.py:418-420`), which is the point.

### S5 — Link registration

- **Detection:** `link/status` → `registered`
  (`muse-core/src/muse_core/link.py:628-645`).
- **Screen**

  ```
  ✦ muse   link: real, not registered              step 6 of 6 · connecting
  ────────────────────────────────────────────────────────────────────────────
  Connecting this machine to Muse.

  ● talking to Muse
  ● registering as homelink-a1b2c3
  ● opening a Link session
  ○ ready

  ● ● ● ○   connecting · 6s · esc to stop
  ```

- **Success evidence:** `transport: "real"`, `paired: true`,
  `registered: true`, `node_id` non-empty. `muse_name` is displayed when present
  and simply omitted when absent (the SDK version may not report it —
  `README.md` step 14, "operator to confirm").
- **Failure copy:**

  | Cause | Copy + next action |
  | --- | --- |
  | registration timeout (the SDK waits 10 s) | `✗ Muse did not answer the registration in 10 seconds · this is a network or firewall problem, not a pairing problem · check that HTTPS to Muse is allowed, then r · not linked` |
  | credentials rejected | `✗ Muse rejected this machine's credentials · re-pair to refresh them · press p · not linked` |
  | package missing | `✗ The musegadget package could not be loaded · press r to repair the runtime · not linked` |

- **Waiting state:** W-07 (indeterminate success, determinate 10 s timeout).
- **Resume/cancel:** cancel leaves the registration attempt stopped and recorded;
  no credentials are removed.
- **Mock:** mock status is reported verbatim — `mock transport: no pairing, no
  live Muse` — and the step's honest result is
  `◇ mock link · nothing to register · this is not a live connection`.

### S6 — Live verification

This is the step that makes the wizard's promise real, so it is the strictest.

- **Detection:** send one real message and require a real reply over live Link.
  The message is fixed and self-describing so a reply is unambiguous:
  `Hello from the Muse for Linux app — this is its first live message.`
- **Screen (in flight)**

  ```
  ✦ muse   link: real · registered                  first message
  ────────────────────────────────────────────────────────────────────────────
  Saying hello to Muse.

  you    Hello from the Muse for Linux app — this is its first live message.
  Muse   ▏

  ● ● ● ●   waiting for a reply · 3s · esc to stop
  ```

- **Screen (verified)**

  ```
  ✓ Linked. Muse answered.

  Muse   <her actual reply>

  press enter to start chatting · /help for commands
  ```

- **Success evidence (all of it):** a reply arrived whose body is non-empty,
  `stopReason: "end_turn"`, the body does not contain "not paired", and
  `link/status` still reports the L3 set. Anything else is a failure.
- **Failure copy:**

  | Cause | Copy + next action |
  | --- | --- |
  | no reply before 60 s | `✗ Muse did not answer in 60 seconds · the link is registered but the VM is not responding · press r to try again, or /doctor for the setup checks · not verified` |
  | reply says "not paired" | `✗ Muse says this machine is not paired · that is a failure, not an answer · press p to pair again · not verified` |
  | reply arrived on mock | `◇ mock link replied · that proves the app works, not the gadget · nothing was verified on a device` (and the wizard does **not** claim linked) |
  | stream failure mid-reply | `✗ The reply stopped arriving after 214 characters · Muse's stream dropped · press r · not verified` |

- **Waiting state:** W-08 (streaming reply, first-token latency, cancel).
- **Resume/cancel:** a verified result is stamped with a timestamp and the four
  status facts; it expires after 7 days. Cancel leaves the chat open in the shell
  so nothing typed is lost.
- **Mock:** S6 always runs in rehearsal and always ends at
  `◇ mock link · not verified`; the wizard cannot reach `linked` in mock mode.
  That is deliberate: a developer must never see a claim of live success.

### S7 — Done

- **Screen (real)**

  ```
  ✓ Linked to Muse.
  · transport real · registered · node a1b2c3 · paired just now
  Starting your first chat…
  ```

- **Screen (mock)**

  ```
  ◇ Rehearsal finished — mock link.
  Nothing here was verified on a device. No gadget is paired and no message
  left this machine.
  Starting the shell in mock mode…
  ```

- **Action:** enters the shell with the wizard's facts in the status line; the
  first chat is created and resumed like any other (`session.Store`,
  `muse-tui/internal/session/session.go`).
- **Cancellation:** not applicable (terminal state). Quitting here prints the
  same paragraph to the normal screen.

## 5. Elevation — the decision

### Why elevation is needed at all

Two facts, both verified in the SDK and the platform:

1. **Bluetooth LE advertising is a privileged operation.** `musegadget pair`
   registers a GATT application and an LE advertisement on the **system** D-Bus
   bus (`musegadget/ble_server.py:31-34,68-75`). BlueZ's system-bus policy grants
   `org.bluez.LEAdvertisingManager1.RegisterAdvertisement` and
   `GattManager1.RegisterApplication` to root; there is no polkit action for
   them. Running as the logged-in user fails with an AccessDenied error, not with
   a prompt.
2. **Pairing state is root-owned.** The SDK writes `pairing.json` (device
   tokens, 0600) and `sdk_token` (0600) into `/var/lib/musegadget`, which is 0700
   root (`config.py:29,124-140`; `README.md` step 8). A user process can neither
   write nor later read that directory — which is also why
   `docs/planning.md` §7 item 4 exists.

So pairing requires exactly one privileged action, and provisioning needs
elevation for the same reason (install into `/opt`, own `/var/lib`).

### Options considered

| Option | What it means | Verdict |
| --- | --- | --- |
| **A. Run the TUI as root** | `sudo muse-tui` | **Rejected.** Root TUI, root ACP client, root prompt content, root history file; every future bug is a root bug. Also breaks the user's `$HOME` session store. |
| **B. TUI draws a password field and pipes it to `sudo -S`** | our own modal, our own askpass | **Rejected.** It trains users to type a password into any TUI that asks, the password transits our process, and it is spoofable by any full-screen program. |
| **C. OS-mediated elevation per action (`pkexec`, polkit dialog)** | the operating system draws its own authentication dialog; the TUI waits and stays animated | **Acceptable fallback.** Honest, no password in our process, but on some desktops it is modal over the terminal and it happens on every pairing, not once. |
| **D. One pre-authorised narrow helper installed by provisioning** | installed once, with the same grant that already installs to `/opt` and `/var/lib`: a oneshot unit that runs `musegadget pair` (no arguments) plus a polkit rule allowing an **active local session** to start **that one unit** (`provisioning.md` §2.3, bead `swarm-erj.48`) | **Chosen.** One password, at install time, where the user already expects it; afterwards pairing is one keypress with no prompt. The unit takes no arguments, so there is no arbitrary-command surface. |
| **E. Tell the user to run `sudo musegadget pair` in another terminal** | the exact command on screen, the wizard polls for the result | **Last resort**, when D is unavailable and C's dialog cannot appear (headless, locked session, no polkit agent). It is explicitly *not* the design; it exists so the wizard never dead-ends. |

### The decision

**Elevate once, at install time, through the provisioning step the user already
approves — never per-run and never through a field we draw.**

The **mechanism is provisioning's** (`provisioning.md` §2.3 and §7, bead
`swarm-erj.48`: a polkit prompt, or a narrow helper unit, with a copyable text
fallback). The wizard **consumes** it and owns only what that bead does not: the
copy before and after the dialog, the waiting state, the decline paths, and the
"reopen pairing" button.

- The privileged surface is **one fixed command, no arguments**: `musegadget
  pair`, opened through the provisioning path. It writes only to the SDK's own
  state dir.
- The token reaches that child in its **environment** (never `argv`, never unit
  file, never journal, never a file we own — `provisioning.md` §7).
- The TUI itself always runs as the user, including the wizard.

**Fallback chain, in order, each with its own sentence on screen:**

1. The pre-authorised path succeeds with no prompt → proceed.
2. Path absent or unauthorised → the OS dialog (`pkexec`) runs the same fixed
   command, and the OS draws it. The wizard says, before invoking it:
   `Your system will ask you to approve opening Bluetooth pairing. It runs one fixed command: musegadget pair.`
   and while waiting: `● waiting for your approval in the system dialog · 8s · esc to cancel`.
3. No polkit agent (headless, locked session) → the wizard prints the exact
   command and waits, watching for the result:
   `! This session can't show a system approval dialog. Run: sudo musegadget pair`
   `  It opens pairing for 10 minutes. This screen updates by itself when it is open. · esc to cancel`
4. Declined, or the helper failed → `! Administrator approval was declined · pairing needs it once to open a Bluetooth window · r to ask again · nothing was paired`.

Rules that follow from the decision:

- The wizard **never** shows a password input, a masked sudo prompt, or an
  "enter your password" sentence.
- An elevation gate always states **why** (open a Bluetooth window and save the
  device credentials), **what** (one fixed command), and **how to undo** (nothing
  persistent is created except pairing state, which `musegadget unpair` removes).
- If elevation is impossible (no polkit, no sudo, restricted container), the
  wizard says so plainly and offers the mock path, rather than retrying forever.

### What elevation does not solve

The state it writes is root-owned and **must not be copied to the app**:
`provisioning.md` §3.3 settles that muse-core never reads `pairing.json` or
`identity.json` and instead speaks to the running `musegadget` service over
`/run/musegadget/musegadget.sock`, which is the single Link session and the single
owner of the credential. So the wizard's success evidence is the **service's**
answer, not a file read, and a freshly paired machine is usable as soon as the
service reports `paired: true` — no shared group, no ACL, no copy, no staleness.
Until that transport lands (`swarm-erj.44`–`.46`), S5/S6 must not claim success on
the strength of a file that a user process merely hopes it can read.

## 6. Mock mode inside the wizard

Mock is the default (`MUSE_LINK_TRANSPORT` unset or `mock`). The rules:

1. The wizard does not auto-open in mock mode; it is reachable and labelled.
2. The header keeps `link: mock` on **every** wizard step; the footer keeps
   `rehearsal — mock link, nothing here is verified on a device`.
3. Pairing and registration are **simulated**: the mock identity supplies the
   name, timers are accelerated, and mock status keeps reporting
   `paired: false` (`link.py:418-420`) — so no step can observe a pairing.
4. S6 sends the hello to the mock transport and reports the reply as
   `◇ mock link replied · … · not verified on a device`.
5. The terminal state in mock is `mock link · not linked`; the word `linked`
   never appears alone, and green `✓` is never used for a mock result.
6. A developer can complete the whole wizard in mock without a gadget, without a
   token being sent anywhere, and without ever seeing a claim of live success.
7. The wizard never sets, suggests or requires `MUSE_LINK_TRANSPORT`; switching to
   live is a launch decision documented in `README.md`, not a wizard action.

## 7. Resumability and stored state

`<state_root>/wizard.json`, 0600, atomic write, no secrets:

```json
{
  "version": 1,
  "step": "S4",
  "completed": ["S0", "S1", "S2", "S3"],
  "evidence": {
    "S1": {"adapter": "hci0", "powered": true, "at": "2026-12-01T07:20:11Z"},
    "S2": {"manifest_version": "1.0.0", "at": "2026-12-01T07:21:40Z"},
    "S3": {"fingerprint": "48 chars, sha256 1a2b3c4d", "at": "2026-12-01T07:22:02Z"},
    "S4": {"paired_at": null},
    "S5": {"registered": false},
    "S6": {"verified_at": null}
  },
  "mode": "real"
}
```

Rules:

- **Never the token, never a pairing credential, never a hint prefix.** Only the
  SDK's fingerprint shape.
- `step` is a resume *hint*; §3's re-check decides the actual start.
- A `wizard.json` written by a newer version is ignored with
  `! Saved progress is from a newer version · starting the check again · nothing was changed`.
- A corrupt file is discarded with the same sentence; it can never block startup.
- Progress survives `Ctrl+C` and a crash at every step; the pairing window is a
  separate process whose own 600 s timer bounds it (§4 S4).

## 8. Cancellation

| Where | `esc` does | Screen after | Landed state |
| --- | --- | --- | --- |
| S0 scan | stops the scan | shell, `not linked` | nothing changed |
| S1 | nothing to stop | previous step | nothing changed |
| S2 provisioning | stops the current phase; never leaves a half-written artifact (the provisioner's job) | `stopped after N of 9 · press l to resume · nothing was paired` | installable state recorded |
| G1 | dismisses without asking | previous step | no grant |
| S3 token | discards the typed value (nothing written) | previous step | unchanged |
| S4 pairing | **stops the pairing window** | `pairing window closed · nothing was paired` | no pairing; window closed |
| S5 registration | stops the attempt | `connecting stopped · press r to try again · not linked` | no credentials removed |
| S6 verification | interrupts the prompt | chat left open in the shell, `not verified` | chat exists, unverified |
| S7 | n/a | — | — |

`Ctrl+C` quits the app at any point (existing behaviour,
`model.go` `tea.KeyCtrlC`), writes `wizard.json`, and prints one closing
paragraph. `Esc` never quits and never leaves a privileged process running
unattended.

## 9. Failure catalogue (whole-wizard view)

Every row is a sentence plus an action; none includes an error code or a stack
trace. Codes may appear only in the log the user can open with `l`.

| Signature | What it means | Screen copy (short) | Next action |
| --- | --- | --- | --- |
| no adapter | no Bluetooth hardware | `This machine has no Bluetooth adapter.` | mock path, or add a dongle |
| adapter off | powered false | `Bluetooth is switched off.` | turn on, `r` |
| no network | offline | `No network connection.` | connect, `r` |
| DNS/egress blocked | registration timeout | `Muse did not answer the registration in 10 seconds.` | allow HTTPS, `r` |
| token malformed | regex | `That isn't an SDK token.` | re-copy, `enter` |
| token rejected | `auth_failed` | `Muse rejected this token when the device paired.` | check account, re-enter |
| window closed | `WINDOW_CLOSED` | `The pairing window closed after 10 minutes without a device pairing.` | `r` |
| already paired | `ALREADY_PAIRED` | `This machine is already paired.` | `v` verify, `p` re-pair |
| trust store | `TrustStoreError` (raised before pairing) | `This machine's certificate store is not safe to pair with.` | fix CA, `r` |
| storage | `ProvisionFailed("error_storage")` | `The pairing succeeded but its credentials could not be saved.` | `l` log |
| service unreachable | `/run/musegadget/musegadget.sock` missing or refusing | `The musegadget service is not answering.` | `r` restart the service |
| not registered | status | `Registered link is not live yet.` | `r` |
| not paired reply | `end_turn` + "not paired" | `Muse says this machine is not paired.` | `p` |
| stream dropped | partial reply | `The reply stopped arriving after N characters.` | `r` |
| declined elevation | polkit/sudo | `Administrator approval was declined.` | `r` |

## 10. Out of scope / named gaps

- **Multi-user machines and shared accounts.** The wizard assumes the person who
  runs the app is the person pairing. A second account on the same machine is a
  named gap (state dir is root-owned; see `planning.md` §7 item 4).
- **Remote/SSH sessions.** No polkit agent, so pairing falls back to path E, and
  the phone must be physically with the machine. Named, not solved.
- **Firmware updates, re-pairing after a token rotation, unpair/repair flows** are
  designed only to the extent of the copy above; a full "Devices" management
  surface belongs to `swarm-erj.32`.
- **Muse-app-side screens** (Developer mode toggle, community-device warning,
  Add Device `+`): we can only instruct. We cannot know their state; every copy
  line here is instruction, never a claim about the phone.
- **Windows/macOS:** out of compatibility scope (`AGENTS.md`).

## 11. Buildable steps (filed as beads under `swarm-erj`)

| Bead | Scope |
| --- | --- |
| Wizard route, state machine, progress store | route + `wizard.json` + resume/cancel semantics, skeleton steps, no step bodies |
| First-run detection and entry points | L0–L3 + mock classification, auto-open rules, rail entry, `/link` command |
| Bluetooth check step | S1 detection and both failure screens |
| Provisioning screen | S2 progress rows and cancel/resume over `swarm-erj.26`'s phases |
| Token entry step | S3 masked field, SDK format rule, atomic 0600 store, no-echo guarantees |
| Elevation helper and pairing step | G1 unit/polkit plumbing + S4 window, countdown, reopen, stop-on-cancel |
| Registration and live verification | S5 + S6 against `link/status` and a real prompt, strict evidence |
| Wizard mock mode and honesty tags | rehearsal simulator, mock tags, guards that make a live claim impossible in mock |

Acceptance criteria for each are in the bead descriptions; the common ones are:
`go build ./...`/`go vet ./...`/`go test ./...` exit 0 with test counts before
and after; golden frames for each step's waiting state at 80×24 in `mono` and
`256`; a resume test per step (kill mid-step, relaunch, assert the step and its
copy); a cancellation test per step (assert what was and was not changed); and a
mock test asserting `linked` / `✓` cannot appear in mock mode.
