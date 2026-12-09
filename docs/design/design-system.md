# Design system — the Muse replica in a terminal

> Owner: muse-wizard-ux (design lane). Bead: `swarm-erj.29`.
> Design reference: `docs/planning.md` section 6 (nearly 1:1 replica of the official
> Muse app). Section 6 is the target; the single-column chat in
> `muse-tui/internal/ui/model.go` today is **not** the target.
> Status: spec. No code in this lane. Buildable steps are filed as beads under
> `swarm-erj` (see §15).

This document defines **how the replica looks and reads** in a terminal: space,
type, colour, glyphs, state semantics, components, the width rule, copy, motion,
and honesty markers. It is the vocabulary the shell (`swarm-erj.30`), the
conversation (`swarm-erj.31`), the other surfaces (`swarm-erj.32`), the wizard
(`swarm-erj.27`) and the waiting states (`swarm-erj.28`) must all speak.

## 0. What this system is for

Two goals, in this order:

1. **Obvious.** A person who has never seen the app can tell what it is doing, what
   is waiting, what needs them, and what to press next — from the screen alone,
   in a terminal with no colour and no unicode.
2. **Lively.** Motion and state changes signal progress, not decoration. Nothing
   sits frozen; nothing spins on a blank page (see `waiting-states.md`).

The official Muse app is the bar for *feel*: calm, sparse, one clear action per
region, status always visible, motion only where work is happening. We reproduce
that feel with terminals' constraints (cells, no fonts, unreliable colour,
variable width) rather than by faking pixels.

## 1. Principles

1. **One status line owns the truth.** The whole app has exactly one place that
   says what is happening now: the agent's status line above the conversation.
   Panels, chips and cards may *elaborate*; none may contradict it.
2. **Text first, colour second.** Every state is legible with `NO_COLOR=1` and
   `TERM=dumb` (see §2). Colour and glyphs are reinforcement only.
3. **Nothing decorative.** No borders for their own sake, no gradients, no
   shadows, no full-width rules in the conversation body. One accent colour.
4. **Never clip a sentence.** Body text wraps; only single-line labels in
   constrained columns may truncate, with `…` (§9).
5. **Raw payloads never reach the screen.** JSON, envelopes, stack traces and
   exit codes are developer objects. A surface renders a sentence, numbers with
   units, or a card (§10, §8.3). Today's `/health` and `/status` dump the whole
   envelope (`muse-tui/internal/ui/model.go:950` `jsonBody`, used by the default
   extension renderer at `model.go:849`) — that is the defect this rule retires.
6. **Place is stable.** A region does not move or resize because its content
   changed. Streaming text grows downward inside a fixed pane; a card appears in
   order; the composer never jumps.
7. **Say what it cannot do.** Where the Link/ACP channel cannot supply a surface
   (no server-side chat list, no live Muse backlog), the replica shows the layout
   and one plain sentence naming the gap (`docs/planning.md` §6, "What nearly
   means"). No invented content, ever.

## 2. Terminals: capability tiers and the no-colour contract

The app must be correct at four tiers. Tier is detected **once at startup** and
is a named value, not scattered `if`s:

| Tier | Detection | Colour | Glyphs |
| --- | --- | --- | --- |
| `truecolor` | `COLORTERM=truecolor\|24bit` | 24-bit | unicode |
| `256` | `TERM` contains `256color` | ANSI 256 | unicode |
| `16` | otherwise, when stdout is a TTY | ANSI 16 | unicode |
| `mono` | `NO_COLOR` set, `TERM=dumb`, or not a TTY | none | ASCII only |

Rules:

- **`mono` is a supported mode, not an error path.** It is the tier every golden
  fixture is also generated for, so it cannot rot.
- **Colour never carries meaning alone.** Removing all colour must leave every
  state readable — validated by generating the `mono` fixture for each golden.
- In `mono`, bold/underline/dim are also dropped; state is carried by words and
  ASCII markers (`[working]`, `!`, `ok`, `X`).
- Light terminals: the default palette is tuned for dark backgrounds. A light
  variant is a theme, not an auto-detection guess (we cannot reliably detect
  background colour). Settings exposes `theme: dark | light | system`.
  `system` means "dark until the terminal tells us otherwise", because it cannot.
- Never key meaning off a colour *pair* that fails on one background.

## 3. Space and the grid

- **Unit:** one terminal cell. Vertical rhythm is one blank row between regions;
  two blank rows never occur.
- **No pixel ratios.** Proportions are column counts with a minimum.

Layout metrics (from `docs/planning.md` §6; the shell bead may tune numbers, not
the rules):

| Region | Wide (≥ 120 cols) | Medium (100–119) | Narrow (80–99) | Minimal (< 80) |
| --- | --- | --- | --- | --- |
| Icon rail | 4 cols + 1 gap | 4 + 1 | 4 + 1 | collapsed to a `⌗` header affordance |
| Chats column | 28–34 cols | 24–28 | collapsed | hidden |
| Conversation | remainder, min 44 | remainder, min 44 | remainder | full width |
| Composer | conversation width | conversation width | full | full |
| Status line | one row, always | always | always | always |

Rules:

- **Named thresholds, one place.** `wide ≥ 120`, `medium ≥ 100`, `narrow ≥ 80`,
  `minimal < 80`; vertical: full layout needs `≥ 20` rows, below that the
  conversation keeps a 5-row minimum and the composer is always one row.
- **No zero-height and no zero-width pane at any size.** Below a threshold a pane
  *collapses* into a named next layout; it never renders empty. (This is a
  hard acceptance criterion in `swarm-erj.30`; today `model.go:202` computes
  `max(height-8, 5)` for the viewport, which is the one place that already
  honours the minimum.)
- Bubbles and cards are inset by 2 cols from the conversation edges, so text
  never touches a border or a scrollbar.
- Long tables (tool output) scroll horizontally inside their card only, never the
  whole screen.

## 4. Type

There are no fonts. Type is expressed by **weight, case, indent, glyph and
colour**, in that order of preference (indent survives `mono`; colour does not).

| Role | Spec | Example |
| --- | --- | --- |
| Section title | bold, sentence case, 1 blank row above | `Devices` |
| Region label | dim, lowercase, no punctuation | `link · real · paired` |
| Body | plain | message text |
| Meta | dim, 1 space after a `·` | `· 12:04 · 3s` |
| Marker | glyph + space + word, never glyph alone | `↺ restored history` |
| Input placeholder | dim, ends with the affordable next action | `Message Muse…  ( /help for commands )` |
| Command | plain, `/` prefix, aligned in a column | `/read <path> [offset] [limit]` |

- Sentence case everywhere. No ALL CAPS words except the two honest tags
  (`MOCK`, `LIVE`) which are never the only signal.
- Never bold more than one span per row; bold means "this is the subject of the
  row".

## 5. Colour: roles, not hues

Code never writes a colour; it writes a **role**. One palette table maps roles to
each tier. (Today `muse-tui/internal/ui/styles.go:1-47` writes raw lipgloss
colours `8,9,10,11,12,13,53` inline — that file becomes `tokens.go` in the
design-system implementation bead.)

| Role | 256 | 16 | Meaning |
| --- | --- | --- | --- |
| `ink` | 252 | default fg | body text |
| `ink-dim` | 245 | bright black | meta, labels, placeholders |
| `ink-faint` | 240 | bright black | disabled |
| `accent` | 141 | magenta | Muse's own name/face, selection, focus ring |
| `accent-soft` | 53 (bg) | — | app title bar background only |
| `ok` | 114 | green | verified success |
| `warn` | 179 | yellow | attention, non-failure |
| `error` | 203 | red | failure |
| `restored` | 109 | cyan | replayed history, not live |
| `mock` | 108 | cyan | mock transport |
| `surface` | 236 (bg) | — | cards, chips |
| `surface-edge` | 240 | — | card edge, absent in `mono` |

Rules:

- `ok` is **reserved**: it may only appear next to something that was actually
  verified (see §12). A green check next to an unverified claim is a lie with a
  colour.
- `error` and `warn` differ in word and glyph as well as colour
  (`✗ failed` vs `! attention`).
- Selection is a reverse-video row plus a text marker; never accent-colour text
  alone.

## 6. Glyphs and their ASCII fallbacks

Every glyph has a fallback the code selects by tier. A glyph is never the only
carrier of a state.

| Concept | Unicode | ASCII | Always paired with |
| --- | --- | --- | --- |
| Muse / app | `✦` | `*` | the word `muse` or `Muse` |
| working / running | `●` (pulsing) | `o` | `[working]` in status, `running` in chat rows |
| waiting for a decision | `◐` | `~` | `needs you` |
| done / verified | `✓` | `ok` | `verified` |
| failed | `✗` | `X` | `failed` |
| attention | `!` | `!` | the sentence itself |
| restored | `↺` | `^` | `restored history` |
| mock | `◇` | `m` | the word `mock` |
| menu | `›` | `>` | the menu title |
| stop | `■` | `[]` | `stop` label |
| progress bar | `▊▁` | `##--` | `3/8` counter |
| elapsed | `·` | `-` | the number and unit |

Never introduce a glyph without an ASCII fallback row here in the same change.

## 7. The state palette — seven states, one meaning each

These seven states are the whole vocabulary. Every surface renders a state by
this table; a new state needs an entry here before it needs code.

| State | Text form (always present) | Colour | Glyph | In the chat list | In the status line | In a card |
| --- | --- | --- | --- | --- | --- | --- |
| **idle** | `ready` | `ink-dim` | — | no dot | `ready · enter to send` | — |
| **working** | `[working]` + phase | `accent` | `●` | pulsing dot | `Muse is thinking… · 4s · esc to stop` | spinner row |
| **blocked** (needs you) | `needs you` | `warn` | `◐` | `◐` | `waiting for you · approval needed` | approval/question card |
| **failed** | `failed` | `error` | `✗` | `✗` | `failed · <sentence> · <next action>` | red-edged card with the sentence |
| **restored** | `restored history` | `restored` | `↺` | — | `restored N events · not received now` | — |
| **live** | `live` | `ink` (never green) | — | — | `link: real · paired · registered` | — |
| **mock** | `mock` | `mock` | `◇` | — | `link: mock · nothing verified` | — |

Notes that matter:

- **`live` is not a success colour.** It states transport facts. `ok` (green) is
  reserved for the single line that a real reply actually arrived (§12).
- **`mock` is the default transport** (`MUSE_LINK_TRANSPORT` unset or `mock`;
  `muse-core/src/muse_core/link.py:418-420` returns
  `transport="mock", paired=False, detail="mock transport: no pairing, no live Muse"`).
  It must therefore never look like an error *or* like success: it is a quiet,
  permanent tag in the status line and in the app header.
- **`restored` is its own colour and its own word** because restored history is
  replayed, not received now (mock keeps a backlog on disk; a live Muse side chat
  has none — `muse-tui/internal/ui/model.go:151-181`).

## 8. Components

Every component is specified as: anatomy → states → behaviour → failure. All are
built from the tokens above; none may hard-code a colour or a glyph.

### 8.1 Message bubble

```
Muse   <body, wrapped to conversation width - 8>
you    <body>
```

- **Anatomy:** 6-column role gutter (`Muse `, `you  `, dim), body, optional meta
  row (`· 12:04 · 3s`) in `ink-dim`.
- **States:** streaming (body + `▌` caret while chunks arrive), complete, failed
  (a failure bubble is `✗ failed` in the gutter and the sentence body).
- **Behaviour:** author line breaks are preserved; long unbroken tokens
  (paths, URLs, base64) break at the container edge rather than scroll the pane;
  the streaming caret disappears when `stopReason` arrives so "done" is visible.
- **Never:** raw JSON, a bare `map[...]`, or a clipped single-line reply. The
  width contract in §9 is the fix for the reported defect (long single-line
  replies clip at viewport width).

### 8.2 Tool chip

`› system.run · ok · 0.4s` — one line, collapsed. Enter expands into a card with
arguments and output, bounded to 200 lines with `… 180 more lines (o to open)`,
never dumped unbounded into the transcript. Failed chips read
`› system.run · failed · exit 1` with the sentence on the card. A chip is
scannable; the card is complete.

### 8.3 Artifact card (files the agent writes or reads)

```
┌ read     /etc/hostname                        512 B
│ vici
└ sha256 9f2c…  · 1 chunk · 12 ms
```

- Header: verb (`read` / `write`), path (middle-ellipsised in the middle of the
  path, never the end, so the filename survives), size.
- Body: `read` shows a bounded preview (first 12 lines) with `… 180 more lines`;
  `write` shows the diff-ish summary (bytes, sha256), not the content.
- Failure: `✗ write · refused — /etc/hostname is not writable by this account`.
- Every number carries a unit. Every card names what was **not** changed when it
  failed.

### 8.4 Approval card (a decision is needed)

```
◐ needs you · file.write
  Replace /home/vici/notes.md (1.2 KiB → 1.4 KiB)?
  y yes · n no · esc cancel          nothing is written until you answer
```

- The card owns the next keystroke, and the composer placeholder says so
  (today's `writeConfirmMsg` path already does this in word:
  `model.go:637-685`).
- One sentence question, the options on one line, the consequence on the last
  line, in `ink-dim`.
- Approval cards are the only place where a `y`/`n` is read from the input box.

### 8.5 Question card (the agent needs information)

Same anatomy as 8.4 with `◐ needs you · question` and a free-text answer typed in
the composer. The status line changes to `waiting for you · answer the question`
so a glance at the top is enough.

### 8.6 Status line

One row, always present, directly under the agent's face/name. Grammar:

```
<state marker> <what is happening> · <progress or elapsed> · <what you can do>
```

Examples, both tiers:

| Situation | Status line |
| --- | --- |
| idle | `ready · enter to send · /help for commands` |
| thinking | `● Muse is thinking… · 4s · esc to stop` |
| streaming | `● Muse is replying · 128 chars · esc to stop` |
| tool call | `● running system.run · 3s · esc to stop` |
| needs you | `◐ needs you · overwrite /home/vici/notes.md? · y or n` |
| failed | `✗ failed · Link is not registered · press r to retry` |
| mock | `◇ mock link · nothing verified · /status for detail` |
| restored | `↺ restored 12 events · replayed, not received now` |

The status line is the only animated region while a turn runs. A second animation
elsewhere (the chats-column dot) is allowed because it is a different scope
(which chat is busy), and it pulses at a slower, softer cadence.

### 8.7 Progress row (determinate and indeterminate)

```
▊▊▊▊▊▁▁▁▁▁  5/8 · installing musegadget · 1m12s · nothing to do
● ● ● ○ ○ ○  step 3 of 6 · token · 12s · nothing to do
```

- **Determinate** when a real counter exists (steps completed, bytes, chunks,
  files). Never synthesise a percentage from elapsed time — that is fake progress
  and it is banned (see `waiting-states.md` R10).
- **Indeterminate** when it is not knowable: an animated 3-dot pulse plus the
  phase name and elapsed. The pulse animates the *dots*, not the sentence.
- The bar is 10 cells wide, fixed, so the row does not jitter.

### 8.8 Notice line

Three classes, one sentence each, never a bare error string:

| Class | Shape | Example |
| --- | --- | --- |
| info | dim sentence | `mock link keeps a backlog on disk; a live Muse has none` |
| attention | `! ` + warn + sentence + next action | `! pairing window closed · r to reopen` |
| failure | `✗ ` + error + what failed + what to do + what was not changed | `✗ pairing failed · Muse rejected the SDK token · check it at gadgets.muse.ai, then r to try again · nothing was paired` |

Failure anatomy is fixed: **what failed → why (if known) → what to do → what
was not changed.** A failure that omits "what was not changed" is incomplete.

### 8.9 Empty state

An empty region teaches the next action in at most three lines: what this is, the
one thing to do, the key that does it.

```
No chats yet.
Type a message to start one, or /help for commands.
```

```
No devices linked.
Press l to link a gadget, or keep using mock link for development.
```

Never a blank pane inside a frame: an empty region either says the above or
collapses (§3).

### 8.10 Tag (mock / live / restored)

A tag is a word, optionally with a glyph, placed at the end of the row it
qualifies: `◇ mock`, `↺ restored`. Tags never appear alone in a region and never
appear more than once per row. `LIVE` as a tag is allowed only after a real reply
was received (§12).

### 8.11 Wizard step frame

The wizard reuses the shell inside the conversation pane:

```
✦ muse   link: unlinked        step 4 of 6 · token
─────────────────────────────────────────────────
  Heading: what this step needs from you
  Body: 2–4 lines, one fact per line
  <the field / the device name / the progress row>
  what happens next · esc to go back · ctrl+c to quit
```

- Step header: `step N of 6 · <name>` — always visible, so a person knows how far
  along they are.
- One primary action per step; secondary actions are keys named in the footer.
- The rail and chats column stay (the wizard is a route, not a modal takeover),
  and the rail's Chats item is marked `linking` rather than `running`.
- Footer always names Esc (back/cancel) and Ctrl+C (quit), because those are the
  two exits a person looks for.

## 9. Width, wrapping and truncation — the contract

This section exists because two lanes independently reported that long single-line
replies clip at viewport width, and because a terminal cannot scroll gracefully.

1. **Body text wraps at content width** (conversation width − role gutter −
   2-column inset), and re-wraps on resize. Wrapping is done on grapheme
   clusters, not bytes, and never mid-escape-sequence.
2. **Author line breaks are preserved**; a single long paragraph is re-wrapped,
   a poem is not.
3. **Unbreakable tokens break:** URLs, hashes, base64 and paths longer than the
   content width are broken at the container edge with a hard wrap (no `…`) in
   body text, and with a middle ellipsis (`/very/long/…/file.txt`) in single-line
   labels.
4. **Truncation is only for single-line labels** in constrained columns (rail
   labels, chat titles, chip titles): clip with `…`, always keeping the start.
   Never truncate a sentence, a failure, or a command.
5. **Tables and tool output get their own horizontal scroll** inside their card;
   the screen itself never scrolls horizontally.
6. **The composer wraps** to at most 6 rows, then scrolls internally, so the
   conversation keeps its height while a long prompt is typed.
7. **Every layout is tested at 60×18, 80×24, 100×30, 120×40, 200×60** and for
   the `mono` tier. A golden that clips a sentence is a failing golden.

## 10. Copy rules

- Second person, present tense, sentence case, no exclamation marks, no shouting.
- **Every message names an action**, even when the action is "nothing to do".
- **No error codes, no stack traces, no exit codes on screen.** `exit 1` may
  appear inside an expanded tool card (it is the tool's output); it may never be
  the whole answer.
- **No raw JSON.** Envelopes are decoded to fields; unknown fields are dropped,
  not printed.
- Words we use consistently: **Muse** (the agent), **gadget** (the paired
  hardware), **Link** (the transport), **chat** (a Muse side chat), **session**
  (the ACP identifier behind a chat), **mock link** / **live link**.
- Units always: `1m12s`, `512 B`, `1.2 KiB`, `3 events`, `step 4 of 6`. Never
  `71.23`, `0.5`, or a bare timestamp without context.
- Numbers that are unknown are not printed. `—` is used only where a column
  exists and the value is genuinely absent, never instead of an explanation.
- Secrets: never on screen in any form except the SDK's own fingerprint shape
  (`48 chars, sha256 1a2b3c4d` — `musegadget/config.py:95-100`). Partial tokens,
  first-12 hints (`sdk_token_hint`, `config.py:88-93`) and masked suffixes are
  **not** displayed by the TUI at all: a hint is still token material.

## 11. Motion

Motion is governed by `waiting-states.md` in detail; the system-level rules:

- **One clock.** A single 100 ms ticker drives all animation. Components do not
  own timers. Animation stops entirely when nothing is waiting (no idle CPU, no
  idle flicker).
- **Cadence table:** spinners 100 ms; progress-bar smoothing 250 ms; streaming
  caret 500 ms; rail busy dot 800 ms.
- **Motion never blocks input.** Keys are read on every frame; the quit, cancel
  and approve keys work during every animation.
- **Motion never carries meaning alone.** Every animated element has a static
  text form (§7), used in `mono`, in reduced motion, and in golden fixtures.
- **Reduced motion:** `NO_MOTION=1`, `TERM=dumb`, or Settings → Motion off renders
  the first frame plus elapsed time, refreshed once per second. No dot pulses, no
  caret blink; progress still advances.
- **No animation over 60 s** without a state change. A wait that outlives its
  expected band changes its copy (`waiting-states.md` §6); it does not just keep
  spinning.

## 12. Honesty — mock, restored, live, verified

This is the rule set a lane gets wrong most often, so it is stated as absolutes:

1. **`mock` is visible whenever the transport is mock** — a tag in the app header
   and in the status line. Not shouting, never absent.
2. **A mock run is never described as live, working with Muse, verified on
   device, or end-to-end without the word `mock`.** Text in the UI follows the
   same rule as text in a report.
3. **`live` as a tag requires:** `transport: "real"`, `paired: true`,
   `registered: true`, `node_id` non-empty — the four facts
   `muse-core/src/muse_core/link.py:628-645` reports and the README requires.
   Fewer than four is a named intermediate state, not live.
4. **Green `ok` / `verified` requires a real reply that arrived over real Link.**
   In mock, the strongest true statement is `mock link · reply from the mock`.
5. **Restored history is marked once, above the block**, with the word
   `restored` and the reason (`replayed, not received now`), as
   `model.go:151-181` already does. Restored text is never styled like fresh
   output.
6. **A turn that ends with `stopReason: end_turn` and a body saying "not paired"
   is a failure**, and renders in the failure state, not as a reply.

## 13. Accessibility and terminal realities

- **Minimum usable size: 60×18.** Below that, print one centred sentence saying
  the terminal is too small and what to press (`q` quit) — not a mangled layout.
- **The pointer path — a decision, reversed (2026-12-09, `swarm-7x2p`).**
  *The original decision, kept legible because it was reversed rather than
  merely forgotten:* on 2026-12-02 (`swarm-iocg`) the app was deliberately
  keyboard-only — no program option turned mouse reporting on, no surface
  handled a pointer message, and nothing was clickable. The reasoning was that a
  clickable control on one screen would be the app's *only* mouse target, and a
  partial pointer path teaches a person to reach for the mouse where it will not
  work. That reasoning held for a partial path; it did not survive a person
  using the whole app. **Tom, 2026-12-09, from direct use:** "I also noticed I
  couldn't click anything. Let's ensure it supports mouse interactions." The
  reversal is his call, not a spec change, and it is shell-wide exactly as the
  original decision required: one pointer model over the rail, the panels, the
  composer line and the wizard's buttons.

  What is clickable, in the words the keys use: the icon rail (all seven
  entries and the hamburger), a chat row (opens it) and `+ new`, the column's
  search row and its archived menu, the per-chat menu's items, the composer
  (focus) and the send/stop control, the approval card's option rows, and the
  action words in the wizard's footer (`enter`, `esc`, `r`). The wheel scrolls
  the conversation and the chats column; the column's list also scrolls with
  `ctrl+u`/`ctrl+d`.

  Cell motion, not all motion (`tea.WithMouseCellMotion`). Nothing draws a hover
  or pressed state — the keyboard-only goldens stay byte-identical — so all-motion
  would report every pointer movement and throw it away. Switching to
  `WithMouseAllMotion` needs a hover-state golden at every tier in the same
  commit. `muse-tui/pointer_test.go` now asserts the opposite of what it used to:
  the pointer is on and shell-wide, exactly one handler exists, no second hit-box
  library is used, and every clickable names its keyboard path.
- **Every clickable has a key.** A rendered affordance that only a pointer could
  reach is a bug, not a style.
- **No colour-only meaning** (§2), **no glyph-only meaning** (§6).
- **Keys are always discoverable**: the footer names the keys that work *now*,
  not a global list. `/help` lists the rest.
- **Screen readers:** a `--plain` mode renders the same states as linear text
  without cursor movement (the headless transcript is the closest existing
  thing, `muse-tui/main.go` `runHeadless`), and every animated region has an
  equivalent sentence there.
- **Copy/paste:** the transcript is selectable text; nothing depends on cursor
  position for meaning; no content is drawn with background-only cells.

## 14. Golden fixtures and tests

Fixtures are the enforcement mechanism; a design rule without a fixture becomes
folklore.

- **Determinism:** fixed width/height, injected clock (`now`), fixed spinner
  frame index, fixed colour tier, seeded ids (`session 01a2307b…`), no ambient
  filesystem reads.
- **Required fixture set per component:** `mono`, `16`, `256` at 80×24; plus
  `wide` at 120×40 and `minimal` at 60×18.
- **Named fixtures the beads must land:**
  `status_idle`, `status_thinking`, `status_tool`, `status_needs_you`,
  `status_failed`, `status_mock`, `chat_empty`, `chat_running_dot`,
  `chat_needs_mark`, `bubble_wrap_long_line`, `chip_collapsed`,
  `chip_expanded`, `artifact_read`, `artifact_write`, `approval_card`,
  `question_card`, `wizard_step_header`, `progress_determinate`,
  `progress_indeterminate`, `too_small_terminal`.
- **Failure mode of a golden** is a diff in plain text, produced by
  `go test ./... -run Golden -update=false`, so a reviewer can see the clipped
  sentence rather than a colour delta.
- **Advertising-width guard:** a test asserts no rendered line exceeds the
  terminal width at any of the five sizes (today the viewport clips silently).

## 15. Adoption — which bead builds what

| Part of this system | Bead |
| --- | --- |
| Tokens, tiers, `mono` contract, state palette, glyph fallback table | design-system implementation (filed: "Design tokens: colour roles, tiers, glyph fallbacks") |
| Width/wrapping contract, viewport wrap fix, advertising-width test | filed: "Width contract: wrap body text, stop clipping long replies" |
| Components 8.1–8.6 (bubble, chip, artifact, approval, question, status line) | filed: "Conversation components: bubble, chip, artifact, approval, question, status line" |
| Components 8.7–8.11 (progress, notice, empty, tag, wizard frame) | filed: "Waiting-state and wizard components: progress row, notice, empty state, tags, step frame" |
| Decode envelopes instead of printing JSON (`/health`, `/status` and every `m.ext` default) | filed: "No raw JSON on screen: decode health/status/info/doctor envelopes" |
| Fixtures, `mono` goldens, too-small screen | filed: "Golden fixtures for the design system and the too-small screen" |
| Shell layout per §3 and §6 (rail, chats column, thresholds) | `swarm-erj.30` |
| Conversation and composer | `swarm-erj.31` |
| Other surfaces and named gaps | `swarm-erj.32` |

## 16. Non-goals

- No font, image, or true-pixel rendering; no sixel/kitty protocols in v1.
- No animation that requires a frame rate above 10 fps.
- No theming engine beyond the role table and three themes.
- No reproduction of Muse-app content we cannot source (Feed posts, Ideas,
  Goals): layout plus a named gap, never fabricated (`docs/planning.md` §6).
