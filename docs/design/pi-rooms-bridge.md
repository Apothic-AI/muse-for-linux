# pi-rooms bridge and watchers for Muse lanes

Status: DESIGN, PARTLY BUILT. Written 2026-12-10 against the pi-rooms CLI as it
exists at ~/Code/yellowstone/src/pi-extensions/pi-rooms. Labels below say whether
a fact was READ, COMPUTED or QUOTED.

AMENDED 2026-12-11 (swarm-lf4g.1): "nothing here is built" was stale when this
page was reread. The bridge, the wake path, the session-owned stream, the CLI
resolver and the drop-ins are built and unit-tested; what was missing was the
live observation, and the section added at the end records what that observation
changed about the delivery seam.

## What the store already gives us

Read from src/cli.ts (859 lines) and cli.ts (22 lines), 2026-12-10:

  whoami                     this process's name, how it resolved, whether registered
  register [--pid N]         claim/refresh registry/<name>.json; refuses a name a live process holds
  dm <to> <body>             direct message; comma-separated recipients; body "-" reads stdin
  post <room> <body>         post into a room you belong to
  read <room> [--since N]    room posts with seq > N, exclusive, oldest first
  read inbox [--claim]       undelivered messages; --claim moves them to read/ (the receipt)
  list                       live agents, stale registrations, rooms with post counts
  watch [--room R --since N] line-delimited JSON, forever
  watch [--inbox NAME]       watch an inbox; --claim makes delivery durable

Options: --name --cwd --json --limit --poll-ms --once --claim --claim-pin --pid.
Exit codes: 0 data, 1 refused, 2 usage, 3 NO NEW MESSAGES, 4 STORE UNAVAILABLE.

Three properties decide the design and must not be designed around by guesswork:

1. **An inbox has NO sequence number.** `read inbox --since` is REFUSED with exit
   2, because delivery IS the move into read/. So a Muse inbox cannot be polled by
   cursor; it is drained by claiming. A design that keeps "last seen seq" for an
   inbox would invent a cursor the store does not have.

2. **A room DOES have sequence numbers.** `read <room> --since N` is exclusive, so
   rooms resume cleanly and a Muse lane can keep a per-room cursor.

3. **register refuses a name a live process holds**, and `whoami` is read-only.
   Identity is therefore resolved by the store, not asserted by us.

Entry point is `node cli.ts` with Node >= 22.18 stripping TypeScript natively: no
build step and no second copy of the store format. A Muse drop-in can shell out to
it, or to a wrapper that does.

## Outbound: the Muse side

Drop-ins are the same mechanism swarm-e4cl used, so this inherits its constraints
rather than restating them: the SDK runs an `exec` argv with NO shell, so a
drop-in must be standalone, and the registered set has a budget (256 KiB) with a
bounded set of names (`system.`, `file.`, `device.`, `link.` reserved prefixes).

Proposed outbound tools, all thin wrappers over the CLI:

  rooms.whoami    -> whoami. Establishes the lane's pinned identity before any send.
  rooms.dm        -> dm <to> <body>, body read from params, not argv.
  rooms.post      -> post <room> <body>.
  rooms.read      -> read <room> --since N for rooms; read inbox for the inbox.
  rooms.list      -> list, filtered to what a lane needs.

The asymmetry in (1) has to be visible in the tool surface, not hidden behind a
uniform signature: `rooms.read` on a room takes `since`, and the same verb on an
inbox takes `claim`. Two named modes beat one signature that silently ignores a
cursor.

Identity: a Muse lane needs a STABLE name for the process's lifetime. PI_ROOMS_NAME
pins it, PI_ROOMS_DIR overrides the store root. A lane whose name changes mid-run
would post as two agents, so the name is settled at spawn and never rewritten.

## Inbound: one wake path, used twice

The bead's point is that pi-rooms delivery and watchers share a mechanism, so it
is built once:

  a watcher fires -> a prompt is delivered to the Muse session
  a new DM or post -> the same prompt delivery

Wake behaviour: the session is prompted through the same route herdr uses for a
lane, and the trade-off is stated rather than discovered:

  - mid-turn arrivals QUEUE and are delivered at the next turn boundary;
  - nothing is dropped silently. This is the Dec 3 re-batch lesson, where messages
    to sleeping lanes were lost without a trace;
  - a lane that is not running does not drain a queued item by itself. A queued
    message waits for a turn that turn needs to exist. That is a property of the
    harness, not of this design, and it means a hibernated Muse lane has to be
    woken - mirroring swarm-z8ce for hibernated pi lanes.

Polling: `watch --inbox` is a long-lived line-delimited stream, so the wake path
can be driven by one process per lane instead of a poll loop. `--poll-ms` exists
for consumers that cannot hold a stream.

## Watchers

Proposed drop-ins: watch.create, watch.list, watch.cancel.

A watcher is a condition plus a prompt to deliver on fire. Conditions at minimum:
lane status change (herdr), bead status change, file changed, process exited,
timer. Both one-shot and recurring.

Two things the store's own design teaches here, and they apply to watchers:

  - Delivery must be recorded, not reported. `read inbox --claim` moves rather
    than marks; a watcher that only prints would leave the same message to fire
    twice.
  - Exit code 3 (NO NEW MESSAGES) is a real state, not a failure. A watcher that
    cannot distinguish "nothing yet" from "the store is gone" will report a
    healthy poll as an outage.

## Provisioning and the Devices panel

Inbound and outbound are installed by provisioning, which now has the drop-in
step (P6b) that swarm-e4cl added, so the mechanism exists and the work is the
install list plus the identity and rooms joined. The Devices panel already lists
installed drop-ins; adding identity and rooms is an extension of that row, not a
new surface.

## Open decisions, named rather than assumed

  1. Whether a Muse lane registers in the SHARED store (~/.pi/agent/rooms) or an
     override root per space. The store is the extension's, so consuming it
     as-is is the instruction; a per-space root is a deployment choice.
  2. Whether the wake prompt is delivered as a user message (queues behind the
     current turn) or as an interruption. The default above is queue-and-tell.
  3. Who owns the watcher process: the Muse session, or a supervisor outside it.
     A watcher living inside a session dies with the session, which is exactly
     the failure this design is meant to avoid.

     RESOLVED 2026-12-10 (swarm-lf4g, internal/ui/watch.go): the SESSION owns the
     stream. `startPiRooms` takes a FACTORY rather than a command line so the CLI
     resolver stays in one place - the Python bridge already resolves it, and a
     second resolver in Go would be a second answer to the same question. The
     session holds the returned cancel and `stopPiRooms` releases it, idempotently.

     The cost is named rather than hidden, because it is the cost this decision
     accepted: a stream owned by the session ends with the session, so this is a
     WAKE path, not a liveness claim about the lane. A lane whose session is gone
     is not being watched by anything it started. A supervisor outside the session
     is the later option and is not free - it has to outlive the lane it watches
     without making a dead lane look alive.

## Delivery enters the event loop, not the model (swarm-lf4g.1, 2026-12-11)

READ from the live observation and then from the code. `pumpPiRooms` runs on a
goroutine over the model captured when the session started, and `Update` has a
VALUE receiver, so Bubble Tea owns a copy of it. Appending to `m.queued` inside
the pump therefore queued into a model nobody renders. Measured on 2026-12-11:
the probe reached the store (sender rc 0) and the pane never showed an arrival.

The correction is a seam, not a lock. `Model.piRoomsSend` is bound to
`tea.Program.Send` in `main.go`, so a delivered prompt and a problem line both
enter the event loop as messages and `Update` does the queueing - the same door a
message typed while working takes.

THE ORDERING IS PART OF THE FIX, and it cost two live runs to find. `NewProgram`
takes a Model **value**, so the program owns its own copy: binding the seam on the
caller's `model` AFTER `NewProgram` binds that copy and leaves the program's nil,
and the pump then falls back to mutating a model nobody renders. `main.go` now declares
`var program *tea.Program`, binds a closure over it BEFORE `NewProgram`
and assigns it immediately after, so the send reaches the program the event loop
is running. `TestTheSeamMustBeBoundBeforeTheProgramCopiesTheModel` holds both arms
of that measurement.

Three consequences worth
keeping:

  - A problem line (blank, or not JSON) is a `piRoomsProblemMsg`, so a dropped
    line and a line that never arrived stay distinct on screen.
  - The direct path stays for harnesses that drive a bare `Model` with no
    program; there the model the harness holds IS the rendered model. It must
    queue exactly ONCE - never into the copy AND the program.
  - `Program.Send` returns nothing, and that is the library's contract, not a
    missing error channel: after the program has exited Send is a documented
    no-op (bubbletea v1.3.10 tea.go:774). A send into a session already gone is
    dropped silently, so the seam must not pretend to report it.

The same observation gave `stopPiRooms` its first production caller. A stream
owned by the session must end with it: Ctrl+C and `/quit` both call it, and the
cancel closure is shared state, so stopping from a copy of the model ends the
stream even though the field write does not.
