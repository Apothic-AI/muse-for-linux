# Upstream issue draft — `facebookincubator/muse-gadget-sdk`

**Status:** DRAFT — **NOT POSTED.** Awaiting Muse's approval, recorded as a comment on bead `swarm-daix`.
**Target:** <https://github.com/facebookincubator/muse-gadget-sdk> — verified PUBLIC, Apache-2.0, issues enabled.
**Bead:** `swarm-daix` · **Drafted:** 2026-12-09 · **Lane:** `daix`

**Review route (Tom, 2026-12-09; supersedes the description's "do not post"):**
draft → Muse reviews via the bead → post **only** once Muse's approval is visible as a bead comment → report the
issue URL. No Tom gate. Nothing goes public before the approval is recorded.

---

## Title

```
Feature request: read scopes for /api/gadget/spaces and /api/gadget/feed, plus chat history over the service socket
```

---

<!-- BEGIN ISSUE BODY — copy everything between these markers, verbatim -->

Hi folks — thank you for the gadget SDK. We've built a Muse app for Linux on it, and two things would take it
further. Both come from real use, not speculation.

### What we built

**[muse-for-linux](https://github.com/Apothic-AI/muse-for-linux)** — a TUI Muse app for Linux, built as two
halves that speak ACP to each other:

- **[muse-core](https://github.com/Apothic-AI/muse-core)** — a Python ACP server that speaks the Link channel to Muse
- **[muse-tui](https://github.com/Apothic-AI/muse-tui)** — a Go + Bubble Tea ACP client that spawns and supervises the core

One ACP session is one Muse side chat: `session/new` mints the UUID, `session/load` resumes that same chat. All
three repos are public.

### What already works well

**Chat over the service socket.** The core connects to the running `musegadget` service and replies stream back
into the TUI. This is the default path — no mock flag, no special handling. Mapping one ACP session to one side
chat needed no fighting at all. Thank you; this part just works.

**Deterministic chat history over direct Link.** `GET /api/gadget/chat/history` answers with a clean, predictable
shape:

```
{ok, result: {has_more, next_seq, messages: [{message_id, occurred_at_ms,
              reply_to_message_id, role, seq, text}]}}
```

20 messages by default, and `?limit=N` is honoured (measured: `?limit=1` → one message, 813 B). `session_id` is a
real parameter — a well-formed but nonexistent UUID answers `400 invalid_params`, so we can tell "no such chat"
from "empty chat". We use this read instead of replaying live-subscription buffers, which means `session/load`
replays real history rather than a reconstruction. It works well and we'd like to rely on it.

### Request 1 — read scopes for `/api/gadget/spaces` and `/api/gadget/feed`

Both routes exist. A gadget credential gets:

```
$ curl -i $HOST/api/gadget/spaces
HTTP/1.1 403
content-type: text/plain
content-length: 46

route not allowed for this credential's scopes
```

`/api/gadget/feed` answers identically. That body is *different* from what every other candidate path returns:

```
$ curl -i $HOST/api/gadget/ideas
HTTP/1.1 403
content-type: text/plain
content-length: 26

path not allowed via noise
```

Two different 403s — 46 bytes versus 26 bytes — is the whole story: the path allowlist knows these routes,
resolves them, and then the credential's scopes refuse them. `/api/gadget/spaces` and `/api/gadget/feed` were the
only two routes that reached the scope gate (4 of 53 probe rows; each was probed twice); the other 44 rows all
returned the 26-byte path message.

**Ask:** either grant gadget credentials a read scope covering these two routes, or document how a gadget
credential obtains such a scope. Read-only is all we need — we are not asking for write access to spaces or the
feed.

### Request 2 — chat history as a service-socket operation

The history read above is only reachable over **direct Link**. Our core holds a service-socket connection for
chat, but the socket protocol has no history operation, so reading history means opening a **second, parallel
direct-Link session purely for that read** — an extra connection held for one request per `session/load`.

**Ask:** expose chat history as an operation on the service socket (or a socket-side request path that can reach
it), so a socket client does not need a parallel Link session just to read history. If there is already an
intended way to do this over the socket and we missed it, we would be glad to be pointed at it.

**Aside, lower stakes:** we could not work out what consumes `next_seq` for pagination beyond `limit`. If there is
a parameter for "give me the next page", naming it in the docs would save the next reader the guessing.

### Probe evidence

From a real gadget credential against `musegadget` 0.1.0. GET only, 53 probe rows under `/api/gadget/`:

| Result | Rows | What it was |
|---|---|---|
| `200` | 4 | `/api/gadget/me` (57 B); `/api/gadget/chat/history` (13,586 B) twice; `?limit=1` (813 B) |
| `400` | 1 | `chat/history?session_id=<nonexistent>` (234 B) → `invalid_params` |
| `403`, 46-byte body | 4 | `/api/gadget/spaces`, `/api/gadget/feed` — each probed twice, scope gate |
| `403`, 26-byte body | 44 | every other candidate — outside the path allowlist |

The `200` on `/api/gadget/me` in the same session is the positive control: the credential is valid, the transport
works, and the client is otherwise fine — so the 403s are an authorization decision, not a broken client.

We recorded status codes, byte lengths and response key names only; no message text, no account identifiers. We
did not attempt to escalate past any 403.

### Notes

`musegadget` 0.1.0's METADATA ("History and user-VM files") documents `GET /chat/history?limit=1` for device-token
operations "on servers that enable these". The service mounts it at `/api/gadget/chat/history` with exactly that
shape. So the endpoint itself is documented — the new facts are the mount point, the measured shape, and the scope
gate. That documentation is precisely why we tried `/spaces` and `/feed` the same way, and why the 46-byte
refusal seemed worth reporting rather than working around.

Thanks again — happy to test a build, answer questions, or provide more detail.

<!-- END ISSUE BODY -->

---

## Posting checklist

### 1. Approval — where it is recorded

- Muse's approval must exist as a **comment on bead `swarm-daix`** (or an answer from Muse that the leader carries
  there), naming this draft. That comment is the approval record; there is no other gate.
- **Nothing is posted before that comment exists.** No `gh issue create` until then.
- If Muse asks for changes: revise this file, post the revised draft **verbatim** as a new bead comment, and wait
  for approval of the revised text. Approval of an earlier revision does not transfer — the approved text is the
  text that gets posted, byte for byte.

### 2. Who posts

- A lane or the operator, deliberately, with `gh` authenticated for the account that will own the issue. Not a
  background job and not a retry loop.
- If this lane cannot post (no write auth for the owning account), **the leader posts.** The remaining step is
  exactly:
  `gh issue create --repo facebookincubator/muse-gadget-sdk --title "<title above>" --body-file <body>`
- After posting: report the issue URL as a bead comment on `swarm-daix` and DM the leader.

### 3. What must be redacted before posting

| Check | Status |
|---|---|
| Internal bead ids (`swarm-*`) | Stripped — none in the body |
| Test-machine hostname | Not present |
| Session ids | None. The only UUID is the **nil UUID** (`00000000-…`), used to trigger `invalid_params`; it identifies nothing (shown as `<nonexistent>` in the body) |
| Tokens, keys, SDK secrets | None |
| Pairing details, device identifiers, Muse account/display names | None |
| Message content | None — status codes, byte lengths and key names only |
| Repo links | All three `Apothic-AI/*` repos verified PUBLIC before linking |
| Target repo | Verified PUBLIC, Apache-2.0, issues enabled |

### 4. Verification performed (2026-12-09)

- `gh repo view facebookincubator/muse-gadget-sdk` → `isPrivate: false`, `visibility: PUBLIC`, description "Open
  source SDK to build Muse gadgets", 91 open issues, `has_issues: true`.
- `gh repo view` on `Apothic-AI/muse-for-linux`, `Apothic-AI/muse-core`, `Apothic-AI/muse-tui` → all PUBLIC.
- No issue template in `.github/ISSUE_TEMPLATE` (HTTP 404). `CONTRIBUTING.md` asks issues to be clear and carry
  reproduction instructions; the body complies.
- Prior-art search on the target repo: no existing issue asks for gadget-credential read scopes on `/spaces` or
  `/feed`, and none asks for a service-socket history op. Nearest neighbours — #385 (read-only retrieval by
  message id), #529 (Linux `/v1/noise` upgrade 502), #331 (iOS side-chat deep links) — do not overlap.
- Probe numbers re-derived from `~/.local/state/muse-for-linux/probe-2i4t/results.json`: 53 rows = 4 × `200` +
  1 × `400` + 48 × `403`, with the 403s splitting 4 × 46 B (two distinct routes) / 44 × 26 B. The table in the
  body matches that record.

### 5. Scope of the claims

The live statements in this draft describe a paired gadget on one Linux host. They make no compatibility claim for
other gadgets, and no claim about provisioning or elevation paths.
