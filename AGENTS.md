# muse-for-linux

A Muse desktop app for Linux, built as **two halves that speak ACP to each other**:

| Half | Repo | What it is |
|---|---|---|
| `muse-core/` | `Apothic-AI/muse-core` | Python ACP **server**. Speaks ACP on stdio; speaks the Muse gadget SDK **Link** channel to Muse. |
| `muse-tui/` | `Apothic-AI/muse-tui` | Go + Bubble Tea ACP **client**. Spawns `muse-core` and renders the conversation. |

`muse-tui` → ACP over stdio → `muse-core` → Link channel → Muse. One ACP session is one Muse
side chat: `session/new` mints a UUID, `session/load` resumes that same chat.

The top level is exactly `muse-core/`, `muse-tui/`, `README.md`, plus space-level material the
operator adds: `AGENTS.md`, `docs/` (`docs/planning.md` is the product/design reference) and
`.pi/` (mode deltas). Nothing else — no build output, no scratch files, no state. This is a
**git-subrepo monorepo**. Each half is its own public repo carried as a subrepo; `.gitrepo` records the
remote, branch and pinned commit. **Never hand-edit a `.gitrepo` file**, and clone a subrepo
from its remote, never from a local path. Round trips go through the `git-subrepo-skill`.

## The boundary that decides which half you are in

A change belongs to **one** half. Say which one before you start:

- ACP method handling, Link transport, the Muse surface (`system.run`, `file.read`/`file.write`,
  `device.health`), session minting/resume, the `herdr pane report-agent` state reporting —
  **`muse-core`**.
- Rendering, keybindings, streaming UI, spawning and supervising the server process, TUI-side
  error surfacing — **`muse-tui`**.
- A protocol change is the exception: it touches both halves and is a two-repo round trip, not
  one edit. The Muse-specific surface rides on **ACP extensions** — custom methods prefixed `_`
  under the reverse-DNS namespace `ai.apothic/muse` — so a new Muse feature does not require a
  protocol fork.

## The mock-vs-live distinction is contractual, and LIVE is the default

**An unset transport means live** — muse-core speaks the `musegadget` service socket — and the
whole loop runs end to end with no gadget only when mock is asked for explicitly: `--mock` (or
`--transport mock`). Mock was the default until Dec 1; it is a flag now, so a run that says
nothing is a live run (swarm-erj.45).

**Live Link requires a paired gadget, and pairing is the operator's alone** — `musegadget pair`,
then `MUSE_LINK_TRANSPORT=real` for the direct-Link fallback. **No lane can pair a gadget**, so no
lane can produce a live-Link result on its own authority.

The end-to-end result this project has actually passed was **headless in mock Link mode** —
proven by a session UUID being minted, `stopReason: end_turn`, and `device.health` answering
hostname `vici` from the mock. **That is not a hardware result.** Write it as mock, every time.

Rules that follow, and they are not stylistic:

- **Never describe a mock-mode run as "working with Muse", "verified on device", or "end-to-end"
  without the word `mock` attached.** A lane that drops the qualifier has claimed a real-gadget
  result it cannot have.
- **A live-Link claim must name the paired device and who paired it.** Anything else is
  unverified by definition.
- If a bug reproduces only against a real gadget, that is a **blocked** finding for the
  operator — not a failure to work around by editing the mock until it agrees.

## Running each half

```sh
# Live Muse, the default: the core speaks the musegadget service socket.
# This needs a paired gadget (the operator pairs; no lane can).
cd muse-tui && go run .

# Mock Link — no pairing, no gadget. MOCK IS A FLAG, NOT THE DEFAULT:
# an unset transport now means live, so a bare `go run .` on an unpaired
# machine fails instead of quietly handing you a mock conversation.
cd muse-tui && go run . --mock

# Headless check, no TTY — add --mock for the no-gadget form
cd muse-tui && go run . --headless --prompt "hello Muse"
cd muse-tui && go run . --headless --mock --prompt "hello Muse"

# ACP server alone
cd muse-core && ./run.sh                    # service socket (default)
cd muse-core && ./run.sh --transport mock   # mock
cd muse-core && ./run.sh --transport real   # direct Link (explicit fallback)

# Live Link via the direct transport, operator only, after `musegadget pair`
MUSE_LINK_TRANSPORT=real go run .
# The variable is deprecated and warns; --transport is the supported form.
```

Tests live in `muse-core/tests` (Python) and beside the Go code in `muse-tui/internal`. A change
is verified by the half's own tests plus the headless run when the change crosses the ACP
boundary; a `go build` or an import check is not a test of the conversation.

## Subrepo state is a claim, not a memory

Check it rather than trusting this file: `git subrepo status` prints each half's upstream ref and
pulled commit. A subrepo whose pulled commit differs from its upstream is mid-round-trip. When
reporting a change, name the subrepo ref you actually verified.
