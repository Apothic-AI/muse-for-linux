# Chat history: a deterministic read beside the ordinary transport

> Bead: `swarm-okq9`. Measured on `vici`, 2026-12-09. Probe evidence:
> `docs/audit/2026-12-09-probe-gadget-api.md` and `~/.local/state/muse-for-linux/probe-2i4t/`.

## Decision

**The ordinary path stays on the service socket. The history read is a separate,
unregistered direct-Link session, used only for that read.**

| Path | Transport | Why |
|---|---|---|
| send, subscribe, reply | the `musegadget` **service socket** (the ordinary live path since `swarm-erj.45`) | the service already owns the one live Link session and the device-token refresh; `muse-core` reads no pairing file on this path |
| read a chat's stored history | `muse-core`'s own **direct-Link** `LinkSession`, `register_device=False` | the socket protocol has no history op (`swarm-931`, upstream); an unregistered session is read-only and does not displace the running service |

The private session is opened lazily, is bounded (one connect, at most two
pages), and is closed with the transport. It never registers as a device and
never touches the service's identity or pairing state.

## The route that actually selects a side chat

The build-time re-check corrected the probe's open question. There are **two**
mounts and they are not the same read:

| Mount | Shape | Side chat by id? |
|---|---|---|
| `GET /api/gadget/chat/history` (gadget service) | `result.messages` with `role`/`seq`/`text` | **No** — a side-chat `session_id` is rejected with `400 invalid_params`, even for a chat that exists and has just received a reply. This route serves the **main** chat. |
| `GET /chat/history` (daemon service) | `result.chat_events` with `event_name`/`role`/`seq`/`display_text`/`display_text_ready`/`chat_context` | **Yes** — `?session_id=<uuid>` returns that side chat's events. |

Measured on a freshly sent side chat: the send response carried
`response.session_id` **equal to the request's UUID**, so the ACP session id
*is* the side-chat id; the gadget mount rejected it with `400 invalid_params`
while the daemon mount returned exactly the two events (our probe text and the
reply). That is why the reader uses `/chat/history` on `service="daemon"`,
not the gadget mount the probe first found.

Page semantics, measured:

- one page is the **newest** `limit` events, ordered by ascending `seq`;
- `has_more` means older events exist;
- `before_seq=<oldest seq in page>` fetches the previous (older) page;
- the server caps `limit` at **200** (a `limit=250` request returned 200).

## Bounds and failure behaviour

- `HISTORY_PAGE_SIZE = 100`, `HISTORY_CAP = 200` messages, `HISTORY_MAX_PAGES = 20`.
  A huge chat cannot stall a resume: at most two pages are read for the cap.
- Pages are prepended (older first) and the replayed list is ascending by `seq`,
  which is the ACP `session/load` order.
- Only complete message text is replayed: `event_name` must be
  `message.user`/`message.assistant` and `display_text_ready` must be true.
  Presentation deltas and half-written text are not messages.
- `400 invalid_params` is **not** an empty chat and **not** an exception: it is
  reported as "no upstream history for this chat yet", non-authoritative.
- Any other failure (no SDK, unreadable pairing, VM lookup, timeout, HTTP
  status) degrades to the live buffer **with the reason attached**. The TUI
  renders "earlier messages could not be read — <reason>", never "nothing was
  said in it yet". An unreadable pairing's reason names the repair that is
  available (approve the launch's one-time permission change and relaunch),
  because this reader cannot perform it (`swarm-okq9`).
- "Nothing was said in it yet" is reserved for an authoritative read that
  returned zero events (the mock store, or a 200 with no messages). A measured
  but unreplayed history (`Messages > 0`, `History == 0`) says the messages did
  not reach the client — a filtered replay is not an empty chat.

## Rejected alternatives

1. **Move the ordinary path onto direct Link.** It would put the pairing file,
   the device identity and token refresh into the app, which the service owns
   today (`docs/design/provisioning.md` §3). One ordinary transport is the
   contract; a second one for reads does not change that.
2. **Wait for a service-socket history op (`swarm-931`).** That is still the
   right long-term shape (the service already holds the live session), but it is
   an upstream change. It is now narrowed: the socket needs a *history op*, not
   a whole new read stack. Until it lands, the direct-Link read is the only
   deterministic source.
3. **Read the pairing as the normal user (copying it).** Copying the token, or
   pointing the core at a private `MUSEGADGET_STATE_DIR`, is the workaround
   `planning.md` §3 forbids: it dies on the next rotation and it is a credential
   copy. What the product does instead is make the service's own file readable by
   the account that runs the app, through the elevation path, on the file the
   service keeps (`provisioning.md` §4.4). The core still elevates nothing,
   copies nothing and guesses nothing — it opens the file, or it says why not.
4. **Use the gadget mount and accept the main chat.** It would show the wrong
   conversation on resume. Never.

## Product consequence (stated, not hidden)

The deterministic read works wherever the core can import the full SDK and read
the pairing. On `vici` the system service owns the pairing, and until
2026-12-09 it was `0600 root:root` inside a `0700 root:root` directory, so a
**user-run** app degraded to the live buffer. Tom's decision on `swarm-okq9`
changed that as product behaviour: provisioning's `P5b` makes the pairing
readable by the account that runs the app, and the launch re-checks and repairs
it when an SDK reinstall resets it (`provisioning.md` §4.4).

**The posture is the SSH-key posture.** `/var/lib/musegadget/pairing.json` is
`0600`, owned by the user who runs the app, and readable by nobody else; the
directory keeps its `root` owner and gains only the other-execute bit (`0701`),
so the file can be resolved by name and not listed. The device token is never
copied, never made group- or world-readable, and never printed.

The posture has to be re-applied, and that is measured rather than assumed: the
SDK service runs as root and its token refresh replaces the pairing with a fresh
temp inode without preserving ownership (`service.py:287` → `config.save_json`), so
every rotation leaves the file `0600 root:root` again — a few times a day at the
`3 * 3600` cadence. `P5b` re-applies it on the next launch (the directory mode
survives, so only the file is repaired), which is why the launch check exists at
all. `provisioning.md` §4.4 has the instants and the evidence.

If the repair is declined or fails, the read degrades exactly as before — the
live buffer plus the reason — and the reason names the repair that is still
available. That is a visible degradation, not a silent one.

The earlier verification for this bead ran the app as root against a **copy** of
the user's state to prove the read end-to-end; that is evidence that the read
works, not evidence about the user path. The user path is proven by the launch
check's own post-check (it opens the file after the repair) and by the live
resume on `vici` after the leader applied it. `swarm-931` (the service-socket
history op) remains the long-term shape, and no lane may pair a gadget.

## Waiting state and replay in the TUI

`session/load` is deferred until the first frame (`session.Prepare` →
`ResumePlan`), because the measured read is ~1.9 s. The first frame names the
actor and the chat ("muse-core is reading earlier messages from chat …"), the
status line uses the existing `WaitRestoring` grammar (pulse + elapsed after
2 s + "nothing to do: it finishes on its own"), and the composer keeps a typed
message in the box instead of sending it to a session that is not open yet.
When the read finishes, the wait block is replaced in place by the restored
block; later output is kept. The banner's source is the core's
`link/history_state` report, not this build's memory.

One ordering detail is load-bearing: the model's live update pump reads the
**same** ACP channel `session/load` drains. With the load deferred, starting
both at `Init` let the pump steal replayed chunks — measured live: the core
replayed 3 events and the TUI showed 2, the first labelled "Muse". The pump
now starts only after the load has drained (or immediately when there is no
load), and the relaunch after the fix showed all 3 events and the `you` line.

## Live evidence

- pty (not headless), root, a **copy** of the state root under
  `/tmp/okq9-home`; the real `~/.local/state/muse-for-linux` was never written.
- launch 1: send over the **service socket**; `you  okq9 live history check
  okq9-…`, `Muse  Checking what …`, `this session is recorded - relaunching
  resumes this chat`.
- relaunch: the deferred wait (`muse-core is reading earlier messages from
  chat 6cff3cee…`), then `restored history · session 6cff3cee… · 3 event(s)`,
  `replayed, not received now · read from Muse's stored chat history (direct
  Link)`, and `you  okq9 live history check okq9-…` visible in the transcript.
  The history read is the direct Link; the ordinary path is the service socket.

## Tests

- core: `tests/test_history_reader.py` against recorded daemon shapes (mapping,
  `before_seq` paging, cap, no-progress guard, 400, refusal, filtering,
  dedupe); `tests/test_history_seam.py` (load replay, history_state without a
  second read, service fallback, mock authoritative).
- TUI: `internal/ui/resume_test.go` (replay, source arms, unavailable/unknown
  never claim empty, measured-but-unreplayed, deferred wait replace) and
  `internal/session/session_test.go` (`Prepare` does not load; `ResumeStored`
  finishes the decision).
- goldens: `resume-reading-120x40` and `resume-history-120x40` at 16/256/
  truecolor/mono.
