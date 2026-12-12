# Relay, vici side

> Bead swarm-7zjr. Scope split (Tom, 2026-12-09): Muse owns the dump, the staging
> tree and the sync script. This document covers **only** the vici side: where the
> tree lands, how it is verified, how it is rendered, and what the TUI says when it
> has nothing. The format contract lives on the bead; Muse owns changes to it.

## What is actually being synced

Muse's sync pushes a *staging tree* to vici and returns. Nothing on this side
fetches, so a relay that has never run is a directory that does not exist, and
that is a normal state rather than an error.

```
<state>/relay/
  manifest.json            <- the commit point
  spaces/<slug>/index.html
  spaces/<slug>/space.json
  spaces/<slug>/icon.webp
  feed.json                <- Muse's feed dump (verified against surfaces.feed)
```

`<state>` is the app's resolved XDG state root (`~/.local/state/muse-for-linux`
by default; `--state-dir` moves it, and `MUSE_RELAY_DIR` overrides just this
directory for tests). Confirmed by Muse's first real sync, 2026-12-09
03:19 EST: 46 spaces, 4.4 MB, exactly three files per space.

## Manifest as the commit point

The rule the whole reader is built around: **no manifest update, no new data**.
That is what makes a partially-synced tree safe — a space directory can appear
before the manifest names it, and it stays invisible. Concretely:

- The snapshot's identity is the sha256 of `manifest.json`'s bytes. Re-reading is
  skipped unless that digest changes, so a running TUI re-reads on tick and
  produces no churn while the writer is idle.
- A space is renderable only if the manifest names it *and* every file it needs
  exists with the manifest's `bytes` and `sha256`. A mismatch drops that space
  from the renderable set and is counted and said out loud; it is never rendered
  from whatever bytes happen to be on disk.
- `icon.webp` is optional at render time (a missing icon is a row without an
  icon); `index.html` and `space.json` are required for a space to open.
- Half-written is therefore unrenderable by construction rather than by timing:
  the manifest is written last, so the window in which it names files that are
  not yet present is the only race, and the hash check closes it.

## Rendering a space

The unblock technique, unchanged (swarm-jlu phase 1):

1. a local HTTP server on `127.0.0.1` with an ephemeral port serves the relay
   tree, one path per space (`/s/<slug>/...`), and refuses to serve a file whose
   hash disagrees with the manifest — the check is on the request, not only at
   snapshot time;
2. opening a space asks herdr to split a pane and runs pixel in it through
   unblock's entry app — `node <pixel> <plugin>/pixel-app.cjs -- <url>`, with
   `UNBLOCK_PIXEL_MODULE` when the binary lives outside the plugin root and
   the caller's `DISPLAY`/`WAYLAND_DISPLAY` forwarded. A bare `pixel <url>`
   can never work: pixel's bin path-resolves its first argument as an entry
   app and rejects a URL before Electron starts. A pixel whose app entry is
   not beside it, or with no node to run it, falls back to the URL and says why;
3. `pixel` is **optional and never installed by this app**, resolved in unblock's
   order: `$MUSE_PIXEL`, `pixel` on `PATH`, the unblock plugin's
   `node_modules/.bin/pixel`, then absent. Absent is not an error: the TUI prints
   the URL and says pixel is not installed, exactly as unblock falls back.
4. **teardown is by pane id.** This side does not start pixel on the TUI's own
   terminal — that would hand the whole interface to a renderer — and it never
   signals a pixel process by name. When herdr runs the command, herdr owns the
   pane's process tree and closing the pane ends it; `Opener.Close(paneID)` is
   the only teardown this side has.

A half-block (`cells`) render is never acceptable as "the space". Opening sets
`UNBLOCK_PIXEL_REPORT` (unblock's own switch) and then verifies the pane with
positive evidence only: the app's own report line (`[unblock] info`/`page`/`key`
or a `renderer` field), pixel as the pane's foreground process, or a crash
marker. A pane that reports a degraded renderer, or shows a crash marker, is
**closed** and the URL kept; a pane with no evidence either way is left alone
and the note says rendering was not confirmed. An absent report is not treated
as degradation: claiming a failure the instrument did not see is the same
defect as claiming success it did not see. The host tracks the last pane it
opened, closes the previous one when a new space opens, and closes the last
one at shutdown — teardown stays by pane id (`Opener.Close`), never by
signalling a pixel process by name.

When no pane can be split (no herdr, or no pane id in the environment) the note
gives the URL and names where pixel was found, so the fallback is actionable
rather than a shrug.

## Feed, ideas, goals, library

Ideas, goals and library still have no read leg, so their panels keep the
honest gap sentences. The feed read leg landed on 2026-12-12 (swarm-2bom6):
Muse's agent dump writes `feed.json` beside the spaces, and the manifest
carries `surfaces.feed = {count, sha256}` for it. The shipped document is
{`generated_at`, `days[]`}; each day is {date, label, units[]} and each unit
carries exactly attachment, body_md, category, kicker, position, stats, title,
unit_id and why_shown. The panel renders the newest three days, newest day
first, units in position order, with the day heading (date — label), then per
unit the kicker/category line, the title, the body_md text, a labelled
why_shown line, and stats as label: value pairs when the writer recorded any.
An attachment badge is drawn only when attachment is a non-empty string;
null or empty draws none and no badge is ever invented. Stats that are absent
or empty are omitted, never fabricated.

The manifest stays the commit point for the feed exactly as for spaces: the
feed entry must carry a sha256, and feed.json is rendered only when its bytes
hash to that value. A hash mismatch, a missing feed.json, or a feed entry with
no sha256 renders nothing new and the panel says which of those it saw. The
absent-key form is canonical not-synced: a manifest with no `surfaces.feed`
key at all draws `not synced yet` with the `has no feed key` sentence and no rows;
an explicit null (the 2026-12-09 sync) draws the same heading with its own
`surfaces.feed is null` sentence. `Snapshot.FeedPresent` keeps the two apart. A
verified `feed.json` in a shape this build does not know is still reported as
verified-but-unshaped — the manifest's count is shown and no rows are invented.
The older generic array/`items` shapes are still accepted for the same reason
they were before: a verified document is rendered as written, never reshaped.

## Sync age

Rendered on the spaces and feed panels from `manifest.generated_at`, not from
file mtimes (an rsync changes mtimes without changing content, and the manifest
is the writer's own statement of when the data was produced):

| age | line |
|---|---|
| < 6 h | `synced 12m ago · 2026-12-09 08:19Z` |
| 6 h – 24 h | `synced 9h ago · last sync 2026-12-09 08:19Z` |
| > 24 h | `last sync 3d ago — stale: Muse's sync has not run since 2026-12-06 08:19Z` |
| no manifest | `never synced — no relay tree at <path>` |

The panels are windowed and clamped to the frame: a space costs two lines, so a
46-space sync would otherwise draw 62 lines into a 38-line pane and push its own
counters, request line and key hints out of view. The window says `… N more ·
j/k moves` at the edge, and the footer (the way out, the keys the panel owns) is
what the clamp preserves.

The threshold is a display decision, not a promise about Muse's cadence: the
bead's 6-hour cadence was superseded by the file-based read leg (Muse, Dec 9),
which makes minutes possible. Stale output says *stale*, never "empty".

## Refresh request

The TUI writes `<state>/relay-refresh.request` containing one line:
`requested <RFC3339 UTC> by muse-tui`. Muse's side checks for the file; the
semantics (on-demand run vs next scheduled run) are Muse's and unconfirmed, so
the TUI says **when it asked** and never that a sync is in progress, running, or
coming in N minutes. If a manifest newer than the request appears, the request
has been answered and the panel says so; otherwise it keeps saying "requested at
… — Muse has not synced since".

The write is create-or-truncate and is the only thing vici writes into the relay
directory tree's parent. It does not touch the synced tree itself.

## Contract deltas found against the shipped sync

Recorded on the bead, and built to the actual data rather than to the contract's
prose:

| contract | shipped (2026-12-09) |
|---|---|
| `surfaces.spaces[] = {slug, title, updated_at, sha256, bytes}` | per-file hashes nested: `files: {"index.html": {bytes, sha256}, …}`; also carries `kind` (null today) and a `files` object |
| `surfaces.feed = {count, sha256}` | present in the 2026-12-12 feed sync (`{count: 7, sha256}`); key absent in the immediately preceding sync, `null` in the 2026-12-09 sync; `feed.json` is the `{generated_at, days[]}` document described above |
| `manifest.dump = {routine_run_id, token_cost_estimate}` | absent — the read leg is a script, so there is no routine and no token cost |

The reader accepts the shipped shape and treats the missing pieces as absent
rather than inventing them. `kind` is read when present so that
`web_fullstack` spaces can be marked as static shells once Muse populates it;
today every value is `null`, and the panel says nothing it cannot support.

## What this side does not do

- It never walks the 2.8 GB source tree; it reads only what the manifest names.
- It never writes into `spaces/`, `manifest.json` or `feed.json`.
- It does not decide when Muse syncs, and it makes no claim about a request
  being honoured beyond "requested at".
