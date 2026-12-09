# Probe: deterministic reads under `/api/gadget/` (swarm-2i4t)

**Date:** 2026-12-09 · **Host:** vici · **Bead:** swarm-2i4t
**Authority:** Tom asked for this probe (bead description). Boundaries from Tom, Dec 1:
read-only probing of his own account's API surface; no auth-breaking, no credential
extraction, no interception; GET only.

**Transport:** direct Link (`musegadget.LinkSession`, `service="gadget"`), because the
service socket cannot issue arbitrary requests. The session was **unregistered**
(`register_device=False`) with a probe-only identity, so it did not displace the
running `musegadget` service (unit up since 2026-12-03; no journal entries in the
probe window).

## Verdict

| Question | Answer |
|---|---|
| Deterministic chat-history read? | **YES** — `GET /api/gadget/chat/history` → `200 application/json` |
| Deterministic spaces/feed/ideas/goals/library read? | **NO** — `/spaces` and `/feed` are real routes denied by credential scopes; the rest are outside the Noise path allowlist |
| Chat history over the **service socket** (swarm-931)? | Still no. The read exists over direct Link; history remains an upstream socket ask |

`/api/gadget/chat/history` shape:

```
{ok: bool,
 result: {has_more: bool, next_seq: number,
          messages: [{message_id, occurred_at_ms, reply_to_message_id, role, seq, text}]}}
```

- 20 messages by default; `?limit=1` → 1 message (813 B).
- `?session_id=<uuid>` is a real parameter; a nonexistent UUID → `400 invalid_params`.
- The response carries message text. Only key names, lengths and types were recorded;
  no body was written.

## Two layers of 403, and what they mean

| Body | Bytes | Meaning |
|---|---|---|
| `path not allowed via noise` | 26 | exact-path allowlist in the Noise layer; route not reachable |
| `route not allowed for this credential's scopes` | 46 | path allowed, route exists, credential lacks the scope — seen on `/api/gadget/spaces` and `/api/gadget/feed` only |

No escalation past 403 was attempted.

## Not undocumented

`musegadget` 0.1.0 METADATA ("History and user-VM files") documents
`GET /chat/history?limit=1` for device-token operations on servers that enable it.
The gadget service mounts the same route as `/api/gadget/chat/history`. The new
facts are the mount, the measured shape, and the scope gate.

## Integration (report only, not built)

- `muse-core`: `RealLinkTransport.history(session_id)` can issue the deterministic
  read on its own unregistered Link session instead of replaying live-subscription
  buffers; `session/load` then replays real history.
- `muse-tui`: panels read through an ACP extension under `ai.apothic/muse/...`
  (e.g. `ai.apothic/muse/history`), fed deterministically by the core.
- To verify at build time: that the ACP session UUID (already sent as `session_id`
  to `send_chat`) is the Muse side-chat id the endpoint selects by.
- Spaces/feed need a scope grant (upstream) or the scheduled bulk-dump fallback.

## Residual unknowns

1. `session_id` semantics against a live side-chat id (left for build time).
2. The parameter that consumes `next_seq` (pagination beyond `limit`).
3. Who can grant the `/spaces` and `/feed` scopes.
4. Long-lived/reconnect behaviour of the read session.

**Evidence (outside the repo):** `~/.local/state/muse-for-linux/probe-2i4t/`
(`probe.py`, `results.json` with 53 candidate rows, `followup.json`, `README.md`).
