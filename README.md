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
| **Works with no pairing** | Mock Link transport by default, so the whole loop runs end to end today |
| **Live Muse when paired** | Flip `MUSE_LINK_TRANSPORT=real` after `musegadget pair` |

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

- **Link (device → Muse):** `link/send`, `link/ask`, `link/exists`,
  `link/history` (newest 50), `link/events`, `link/voice`, `link/status`
- **Device (Muse → machine, what a paired gadget serves):**
  `device/health`, `device/system_run`, `device/file_read` /
  `file_write` (64 KiB chunks), `device/info`, `device/doctor`,
  `device/pair`, `device/unpair`, `device/run`

Full table with SDK sources: see [`muse-core/README.md`](muse-core/README.md).

## 🎭 Mock vs real Link

| | Mock (default) | Real |
| --- | --- | --- |
| Env | `MUSE_LINK_TRANSPORT=mock` | `MUSE_LINK_TRANSPORT=real` |
| Pairing / token | None — in-memory, deterministic | Paired gadget required: `musegadget pair` in the Muse phone app, with an SDK token |
| Replies | Labelled `[mock link]` | Your live Muse |

muse-core never asks for, stores, or prints a token — pairing is Tom's
step.

## 🚀 Run

```sh
# TUI (mock Muse)
cd muse-tui && go run .

# TUI, live Muse (paired gadget required)
MUSE_LINK_TRANSPORT=real go run .

# Headless end-to-end check (no TTY)
go run . --headless --prompt "hello Muse"

# ACP server alone
cd muse-core && ./run.sh
```

## 🐑 herdr space

This repo is a fleet space: once set up, overlord adds it as a herdr space
so lanes can work on it. That step is done by the parent agent, not by
this repo's tooling.
