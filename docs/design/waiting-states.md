# Waiting states — animation with clear state, for every slow step

> Owner: muse-wizard-ux (design lane). Bead: `swarm-erj.28`.
> Bar (Tom, 2026-12-01): anything that requires wait time must have nice TUI
> animations — auto-install, pairing, Link connecting, waiting on a reply. No
> frozen screen, no bare spinner on a blank page, no dead silence. Show what is
> happening, how far along where knowable, and what the user can do meanwhile.
> **This is acceptance criteria for every waiting state, not garnish.**
> Visual vocabulary: `docs/design/design-system.md` §7, §8.6–8.7, §11.
> Wizard flow: `docs/design/wizard.md`.

## 0. What "lively" means in a terminal

The Muse app feels alive because *the thing working is visibly the thing
working*: the agent's status changes, the message streams, the stop control
appears, and nothing else on screen moves. We reproduce that, not a screensaver.

Four obligations for every wait:

1. **It is attributed.** The screen says *what* is working (core, adapter,
   musegadget, the Muse VM, a tool) — not just "loading".
2. **It is measured.** Elapsed is always shown after 2 s; a countdown where a
   real deadline exists; a real counter where a real count exists.
3. **It can be left.** Cancel/stop is always available and always honest about
   what it did (`wizard.md` §8).
4. **It changes when it is taking too long.** Past its expected band, the copy
   changes and offers the next action (§6). A spinner that keeps spinning for
   ten minutes is a defect.

## 1. Rules (testable, numbered so beads can cite them)

- **R1 — No blank page.** While a wait is active, the region contains: the phase
  name, an animated marker, and (where knowable) progress. A spinner on an
  otherwise empty pane is a failing golden.
- **R2 — Name the actor.** Every wait says who is doing the work: `muse-core`,
  `musegadget`, `Muse`, `this machine`.
- **R3 — Determinate where knowable.** Steps completed, bytes, chunks, files,
  countdowns. Never synthesise a percentage from elapsed time.
- **R4 — Indeterminate is honest.** When it is not knowable, say so through the
  shape (pulse, not bar) — never guess a number.
- **R5 — Elapsed after 2 s.** `· 3s`, `· 1m12s`. No wait older than 2 s is shown
  without a clock.
- **R6 — Meanwhile, always.** Every state over 2 s names what the user can do
  meanwhile, even if the answer is `nothing to do — this finishes on its own`
  (that sentence is reassuring and it is not silence).
- **R7 — Cancel affordance.** While a wait is active, `esc` (or the step's
  documented key) is named in the status line and does what it says.
- **R8 — Never block input.** Keys are processed every frame. Quit, cancel and
  approval keys work during any animation.
- **R9 — No fake progress.** No moving bar without a counter; no percentage from
  time; no step checkmark for something that has not been verified.
- **R10 — One animation per turn.** The status line animates while a turn runs;
  the chats-column dot may pulse slower (different scope). Nothing else moves.
- **R11 — Timeouts are states, not silence.** Every wait has a timeout or a
  defined long-wait state, with its own sentence.
- **R12 — Reduced motion is a first-class rendering**, not a degraded one:
  static marker + elapsed, still satisfying R1–R6.
- **R13 — Sub-perceptual waits do not animate.** Anything expected under 200 ms
  renders its result directly (no flash of spinner). A spinner that appears and
  vanishes in one frame is noise.

## 2. The motion vocabulary

One ticker, 100 ms, drives all of it (`design-system.md` §11).

| Element | Cadence | Rendering | Reduced motion |
| --- | --- | --- | --- |
| Pulse dots (`● ● ● ○ ○ ○`) | 400 ms cycle | three states cycling | static `● ● ●` + text |
| Spinner (existing `spinner.Dot`, `model.go:109-110`) | 100 ms | replaced by the pulse where a phase name exists | static frame |
| Determinate bar `▊▊▊▊▁▁▁▁▁▁` | 250 ms smoothing | 10 cells, fixed width | bar updates on change only |
| Countdown (`8m48s left`) | 1 s | text | same |
| Streaming caret `▌` | 500 ms | after the last streamed character | caret absent |
| Rail busy dot | 800 ms | slow pulse | static `●` |
| Chat-row running dot | 800 ms | slow pulse | static `●` |

Rules: never two spinners in one region; never animate a region that is not
waiting; stop the ticker when no state is active (battery, and it prevents
"the screen is moving but nothing is happening" confusion).

## 3. Inventory — every waiting state

Durations: **measured** numbers were taken on this machine (vici, 2026-12-01)
with the built mock path; **estimated** numbers are engineering estimates and are
marked as such, per the bead. Nothing here is a live-Link measurement.

| ID | State | Where | Trigger | Duration band | Determinate? | Cancel | Meanwhile |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W-01** | App start: spawn core + ACP initialize + link status | shell, first frame | launch | **measured 504–533 ms** for the whole mock headless path (spawn → initialize → session/new → prompt → health), 3 runs; spawn+init alone **estimated 120–250 ms** | no | `ctrl+c` | nothing; it is under 1 s |
| **W-02** | Readiness probes (adapter, version, state dir) | wizard S0 | wizard open | **estimated 50–300 ms** | phases | esc | nothing |
| **W-03** | Bluetooth adapter read | wizard S1 | step enter | **estimated 20–150 ms** | no | esc | nothing (R13: usually not animated) |
| **W-04** | Runtime provisioning (packages, wheels, service) | wizard S2 | first run / version change | **estimated 30 s – 5 min** (network-bound; phases from `swarm-erj.26`) | by phase (9 phases) | esc | nothing; log path shown |
| **W-05** | Token validation | wizard S3 | enter | **under 5 ms** (local regex) | no | esc | nothing (R13: not animated) |
| **W-06a** | Elevation approval (OS dialog) | wizard G1 | privileged step | **estimated 3–60 s** (human) | no | esc | "approve in the dialog"; fallback command shown |
| **W-06b** | Pairing window open, waiting for the phone | wizard S4 | window opened | **bounded: 600 s** (`pair.py:32`) | countdown | esc stops window | steps to follow on the phone |
| **W-06c** | Device provisioning after confirm (phone-side) | wizard S4 | pairing confirmed | **estimated 2–30 s** | no | esc | "nothing to do"; phone steps repeated after 90 s |
| **W-07** | Link registration | wizard S5 / shell | after pairing | **bounded: 10 s** (`link.py` `start()` waits 10 s for registration) | timeout only | esc | nothing |
| **W-08** | Prompt in flight / first token | conversation | `enter` on a message | **first token estimated 0.3–3 s on live; mock ~0 s** | no | `esc` → `session/cancel` | type the next message (composer stays open) |
| **W-09** | Streaming reply | conversation | chunks arriving | **estimated 2–30 s** | character count | `esc` | read; stop square available |
| **W-10** | Long tool call (`/run`, `/read`, `/write`, `/doctor`, `/info`) | conversation | command | **estimated 20 ms – 60 s**; `/doctor` up to several s; `/run` unbounded | no (elapsed only) | `esc` (cancel best-effort) | the command is echoed so the user knows what is running |
| **W-11** | History restore (`session/load`) | launch | resumed session | **measured ~1 ms per replayed event** in mock; **estimated 5–500 ms** for a long chat | by event count | esc skips (starts new) | nothing |
| **W-12** | Core crash → restart / reconnect | shell | core exits | **estimated 0.5–5 s** with backoff | attempt number | `/quit` | the composer says the core is restarting |
| **W-13** | Cancellation in flight | conversation | `esc` during W-08/W-09/W-10 | **estimated 50 ms–3 s** | no | none (already stopping) | nothing; must show `stopping…` then `stopped` |
| **W-14** | Voice note upload (`/voice`, ≤ 2 MiB) | conversation | command | **estimated 1–15 s** | bytes | `esc` | the file size is shown |
| **W-15** | Quit / shutdown flush | shell | `ctrl+c`, `/quit` | **estimated < 500 ms** | no | — | — |
| **W-16** | Waiting for the human (approval/question) | conversation | agent asks | unbounded | n/a | `esc` cancels the turn | the question itself |

W-16 is listed because it *looks* like a wait and must not be rendered as one:
it is a **blocked** state (`design-system.md` §7), with a card and a changed
status line. It never animates as if work were happening.

## 4. Per-state specification

Each entry: screen shape, animation, copy, slow-state change, exit, failure.

### W-01 App start

```
✦ muse   link: mock · nothing verified                 starting…
────────────────────────────────────────────────────────
● starting muse-core…            (elapsed after 2 s)
```

- Determinacy: none; do not invent a bar. The measured band is well under 1 s,
  so normally the user sees the transcript without any spinner (R13).
- If it exceeds **3 s**: `● starting muse-core · 3s · first run may take longer`.
- If it exceeds **15 s**: `✗ muse-core did not start · press l for the log · nothing has been sent`. Never a bare hang.
- On failure: the shell still opens, with a failure status line and a retry key.

### W-04 Runtime provisioning

```
Installing what Muse needs. This runs once.

▊▊▊▊▊▊▁▁▁▁▁  6/7 · installing musegadget · 1m12s
● python environment        ok   8s
● musegadget + wheels       ok   41s
● Bluetooth settings        ok   2s
● service unit              running…
○ token location            next step
○ pairing                   next step
○ connecting                next step
```

- Determinate by **phase**, never by percentage of time.
- Elapsed on the header row; per-phase durations when done.
- Slow state (> 2 min in one phase): `still installing musegadget · 2m10s · this is one large download · nothing to do`.
- Cancel: stops the phase, keeps completed phases, reports
  `stopped after 6 of 7` (see `wizard.md` §8).

### W-06b Pairing window

```
In the Muse app: Settings → Devices → Developer mode → Add Device (+)
Choose:          MuseGadgetA1B2C3

● ● ● ○ ○ ○   waiting for your phone · 1m12s · 8m48s left
```

- **This is the longest human wait in the product (10 minutes).** It gets the
  richest treatment: a fixed countdown, a slow pulse that changes cadence, and a
  short set of phone steps that stays on screen.
- Determinate: countdown from 600 s (`pair.py:32`). Updated once per second —
  not per frame — so it does not flicker.
- At **5 minutes left**, the pulse slows (from 400 ms to 800 ms) and one line
  changes to `5 minutes left · if the phone can't find the device, keep the app open and press r to reopen`.
- At **60 s left**: `! pairing closes in 1 minute · r reopens it for another 10 minutes`.
- On close without pairing: the `WINDOW_CLOSED` screen (`wizard.md` §4 S4), with
  `r` to reopen. Never a silent return to a blank step.
- Cancel (`esc`): stops the advertisement and says
  `pairing window closed · nothing was paired`.

### W-06c Device finishing setup

```
● Paired. Muse is finishing the device setup on the phone.
  Answer any prompt the Muse app shows, then come back here.
  ● ● ● ○   finishing setup · 8s · nothing to do
```

- Indeterminate. At **90 s**: repeat the phone steps and add
  `taking longer than usual · check the phone screen`. At **5 min**: offer
  `r to start over` and `l for the log`.
- This state must never claim to know what the phone is showing.

### W-07 Link registration

```
● talking to Muse · ● registering as homelink-a1b2c3 · ○ ready
● ● ● ●   connecting · 6s · 10s timeout · esc to stop
```

- The 10 s bound is real (`link.py` `RealLinkTransport.start` waits 10 s for
  registration). Show the timeout so the wait has an end.
- At timeout: the registration failure copy (`wizard.md` §4 S5), not a spinner.

### W-08/W-09 Prompt in flight and streaming

```
● Muse is thinking… · 4s · esc to stop
Muse   ▌
```

then

```
● Muse is replying · 128 chars · esc to stop
Muse   The link is up. Here's what I see…
```

- **This is the state the main TUI gets wrong today**: `model.go:350` renders
  `● Muse is thinking…` with the stock dot spinner and nothing else, so a slow
  reply is silent and unattributed. Replace it with the status-line grammar
  above.
- Streaming: append characters, keep the caret at the tail, keep the viewport
  pinned to the bottom unless the user has scrolled up (then show
  `↓ new text · end to follow`).
- `esc` → `session/cancel`; render **W-13** immediately so pressing stop has
  feedback within one frame.
- Long single-line replies must wrap (`design-system.md` §9), not clip.

### W-10 Long tool call

```
● running system.run · 12s · esc to stop
  $ systemctl is-active musegadget
```

- Echo the command/path before the spinner so the user knows the subject.
- After **30 s**: `still running · 30s · some commands take a while · esc to stop`.
- After **2 min**: `this is taking unusually long · esc to stop · the command may be waiting for input` (a `system.run` child that reads stdin cannot finish; say so).
- On completion, the chip replaces the wait row; output goes into the expanded
  card only.

### W-11 History restore

```
↺ restoring 12 events · 3/12 · 120ms
```

- Determinate by event count. On completion the marker line replaces it
  (`model.go:151-181` already renders the marker; this adds the in-flight form).
- If `session/load` is slow (> 2 s), keep the counter and add
  `large chat · you can keep typing`.

### W-12 Core crash and reconnect

```
! muse-core exited (signal 9) · restarting attempt 2 · 1s · chats are kept
```

- Attempt counter, backoff shown, and an explicit statement that the session
  record survives. After 5 failed attempts: the lifecycle banner takes over
  (`lifecycle.md` §3.5: "muse-core keeps stopping") and the wizard's one-line
  wait becomes a persistent blocked state.
- **Division with `docs/design/lifecycle.md` §3.5:** that document owns the
  states and the words (attempt numbering, "your earlier turn was interrupted",
  the give-up banner). This document owns the motion and the grammar — the row
  is animated per §2 of this file, never a moving screen with a dead sentence.
- The composer is disabled while it restarts (the only time it is), with the
  placeholder `waiting for muse-core…` so the input cannot silently swallow a
  message.

### W-13 Cancellation in flight

```
● stopping · 0.4s
```

then

```
reply cancelled (stopReason: cancelled) · 0.4s
```

- Always two phases: `stopping…`, then a terminal sentence. Never leave the
  spinner running after `session/cancel` returns.

### W-14 Voice note

```
● posting voice note · 412 KiB · 2s · esc to stop
```

Determinate by bytes; cap 2 MiB (`model.go` `maxVoiceBytes`), shown before
upload so an oversized file is refused before it leaves the client.

### W-16 Waiting for the human

```
◐ needs you · file.write
  Replace /home/vici/notes.md (1.2 KiB → 1.4 KiB)?
  y yes · n no · esc cancel        nothing is written until you answer
```

- **Static**: no pulse, no caret, no clock. It is the user's turn; animating
  here is a lie. The chats-column mark changes from running to waiting.

## 5. Status-line grammar (the only place a wait is described)

```
<marker> <actor + action> · <progress|elapsed> · <what you can do>
```

| Wait | Status line |
| --- | --- |
| start | `● starting muse-core… · 1s` |
| provisioning | `▊▊▊▊▊▊▁▁▁▁ 6/7 · installing musegadget · 1m12s · nothing to do` |
| elevation | `● waiting for system approval · 8s · esc to cancel` |
| pairing | `● waiting for your phone · 1m12s · 8m48s left · r reopens` |
| registration | `● connecting · 6s · 10s timeout · esc to stop` |
| thinking | `● Muse is thinking… · 4s · esc to stop` |
| streaming | `● Muse is replying · 128 chars · esc to stop` |
| tool | `● running system.run · 12s · esc to stop` |
| stopping | `● stopping · 0.4s` |
| restore | `↺ restoring 12 events · 3/12` |
| reconnect | `! muse-core exited · restarting attempt 2 · 1s` |
| needs you | `◐ needs you · answer the card · y or n` |
| mock | `◇ mock link · nothing verified` (always appended in mock) |

Rules: one status line; ≤ 3 segments plus the mock tag; never wraps; when the
terminal is narrow, drop the action segment before the actor segment (a person
must always know *what* is happening, even if not the key hint).

## 6. Thresholds and degraded copy

| Age | What changes |
| --- | --- |
| < 200 ms | nothing animated (R13) |
| 200 ms – 2 s | marker + phase |
| > 2 s | add elapsed + "what you can do" |
| > expected band × 3, or the table's slow-state point | change the sentence: `this is longer than usual…` and name the next action |
| timeout reached (where one exists) | terminal failure state, not a spinner |

The slow-state sentence is **not** optional polish: it is the difference between
"working" and "hung" from the user's seat.

## 7. Determinism and tests

- **Injectable clock** (`now func() time.Time`) in the model; every elapsed and
  countdown fixture pins it.
- **Frame pinning**: the ticker's frame index is a field, so a fixture renders
  frame 0, 1, 2 deterministically.
- **Named golden frames** (per component, per `design-system.md` §14):
  `wait_start`, `wait_provision_phase6`, `wait_elevation`, `wait_pairing_90s`,
  `wait_pairing_60s_left`, `wait_pairing_closed`, `wait_registering`,
  `wait_thinking_4s`, `wait_streaming`, `wait_tool_12s`, `wait_tool_slow`,
  `wait_stopping`, `wait_restore_3of12`, `wait_reconnect_2`, `wait_needs_you`,
  `wait_mock_tagged`. Each generated in `mono` and `256` at 80×24.
- **Property tests**: (a) every active wait line contains an action segment or
  `nothing to do`; (b) after 2 s every line contains a time; (c) no line exceeds
  terminal width; (d) with reduced motion, no frame differs from frame 0 except
  the clock.
- **A test that the ticker stops**: when no wait is active, no tick command is
  scheduled.

## 8. Anti-patterns found in today's code (record, not rediscover)

| Today | Why it fails the bar |
| --- | --- |
| `model.go:350` `spinner.View() + " Muse is thinking…"` — no elapsed, no phase, no stop hint beyond a footer line that is replaced | silent after 2 s; no attribution; the cancel affordance disappears exactly when it is needed |
| `model.go:341-352` status line has three mutually exclusive branches (working / error / key hints) | a wait and a failure cannot coexist, and `mock` never appears in the status line (only in the header) |
| `/health`, `/status`, `/info`, `/doctor` dump raw JSON (`jsonBody`, `model.go:950`) with no wait row at all | the screen appears frozen while the reply is in flight, then shows a wall of JSON |
| Pairing, registration and provisioning have no UI at all yet | the whole wizard inventory is new work |
| Long single-line replies clip at viewport width | a wait that ends in invisible text is worse than a spinner |

## 9. Acceptance criteria

A waiting state is **done** when all of these hold:

1. It renders the four obligations of §0 — attributed, measured, escapable,
   slow-state aware.
2. It has a golden frame in `mono` and `256` at 80×24, named per §7.
3. `R1–R13` each have a test or a fixture asserting them where the state is
   involved (a table in the bead records which).
4. Its timeout or long-wait state is specified and tested.
5. It is cancellable, and cancellation has its own tested terminal sentence.
6. In mock mode it carries the `mock` tag and makes no live claim.
7. Input is never blocked: a test presses `esc`/`ctrl+c` during each wait.
8. With `NO_MOTION=1`, the state still satisfies 1 and 5.

## 10. Out of scope

- Animation above 10 fps; sixel/kitty graphics; sound.
- Progress for work whose phases are not exposed by the provisioner or the SDK —
  those stay indeterminate, and we say so rather than invent a bar.
- Any animation whose purpose is decoration rather than signalling work.
