# Concurrent Muse instances on one machine

Status: DESIGN. Nothing here is built. Written 2026-12-10 (swarm-ht7n) against
muse-tui as it stands at c862c22/a5f0332. Labels say whether a fact was READ or
INFERRED.

## What the lock actually is

Read from internal/lifecycle/lock.go:

  - an exclusive flock (syscall.Flock, LOCK_EX|LOCK_NB) on tui.lock in the state
    root, opened O_CREATE|O_RDWR at mode 0600;
  - the holder records its pid, and a failure to write that record is NOT worth
    refusing the launch over;
  - a held lock returns *ErrAlreadyRunning carrying the holder pid, or 0 when the
    holder could not be read, and the app exits 2 so a script can tell "already
    running" from "crashed";
  - Release is idempotent and deliberately does NOT unlink the file: another
    process may already hold it, and unlinking races the next holder into a
    second, unprotected lock file.

flock rather than a pid file is the load-bearing choice: the kernel drops the lock
when the holder dies whether it exited, crashed or was SIGKILLed, so a stale file
is not mistaken for a live instance.

The reason the lock exists, in the file's own words: two TUIs sharing one state
root fight over the last-session file and over the chat's replies, which do not
name the message they answer.

## Where the contention actually is

Read, not assumed:

  - **last-session**: one path per state root. Two instances overwrite each
    other's resume pointer. This is the first-order problem.
  - **chats.json**: one index of chats, appended by each instance.
  - **provision.json**: one provisioned tree. collect.go notes the single-instance
    lock is what keeps two installs from racing (swarm-erj.39), so removing the
    lock exposes an install race that today is prevented by refusal.
  - **logs**: per-run filenames already, so this one does not contend.
  - **pairing**: one pairing for many side chats. swarm-8msj fixed the rotation
    ownership defect (f4c37c5), so a rotation no longer hands the file back to the
    writer - which matters here, because two instances can now rotate at once
    without fighting over ownership.
  - **relay cache**: read-only sharing is fine.

Core process model: each TUI spawns its own muse-core over stdio, so core
concurrency is gated by the TUI lock, not by the core. Verified by reading the
spawn path in the same package, and consistent with -core being a per-instance flag.

## Two designs, and the one I would take

**A. Per-instance state roots.** Each instance gets its own state directory, so
every file above is per-instance and the lock becomes unnecessary rather than
finer. --new-instance already mints a separate instance, which is evidence the
shape works; what it does NOT do today is share the chats index or the pairing.
Cost: no shared view of chats between instances, and provisioning work may repeat.

**B. Shared state with per-session files.** One state root, with chats.json,
last-session and provision.json replaced by per-session files plus a small
serialisation step. Cost: every read-modify-write of a shared file needs a lock of
its own, which reintroduces exactly the contention the instance lock removed, one
file at a time.

**Recommended: A, with a shared read-only view.** Per-instance state roots keep
the existing single-instance UX for the ordinary desktop launch (the lock stays,
per root, and its refusal message stays true), and concurrency becomes an explicit
mode rather than a change in behaviour for everyone. The shared view - the chat
list and the pairing - is read-only or append-only, so no instance writes another
instance's file.

Concretely: `--state-dir` already exists and is the seam. A concurrent mode would
give each pane its own state dir derived from the pane or an explicit name, and
read the shared pairing and relay cache from a fixed root.

## What has to be measured before the design is final

  1. Whether one pairing survives concurrent ask/subscribe. The bead's own
     instruction is to verify this upstream first: service socket and direct Link
     both address chats by session id, so concurrent sessions are not obviously
     blocked, but that is INFERRED from the addressing, not measured.
  2. Whether two instances can share one provisioned core without a write race,
     given that today the lock is what prevents it.
  3. Whether last-session is read at launch only, or rewritten on every turn. The
     answer decides whether A is sufficient or whether the file needs a session
     key anyway.

## Acceptance, as the bead states it

Two muse instances in two herdr panes on vici, different chats, both send and
receive concurrently, neither refusing or corrupting shared state; kill one, the
other unaffected; tests for lock and state isolation; live-verified.

The kill-one test is the one worth writing first: it is the case the flock design
already claims to handle, and it is checkable without any of the above decisions
settled.

## Measurement, 2026-12-10

Two instances launched concurrently on vici through a pty, one per state root
(`--state-dir /tmp/e4cl-two/a` and `.../b`), each with a prompt:

  A: 5013 bytes, 'already running' x 0, mock reply x 1
  B: 5014 bytes, 'already running' x 0, mock reply x 1

Both were killed by their own timeout (rc 124 each), which is the harness closing
the capture, not the instances refusing each other.

WHAT THIS PROVES: design A's premise holds on the TUI side - per-instance state
roots let two instances coexist, and neither reports the other. That is the part
the lock governs, so it is the part now measured rather than reasoned.

WHAT IT DOES NOT PROVE, and the distinction matters:

  - The transport was MOCK. Nothing crossed a real Link, so the upstream question
    in (1) above - concurrent ask/subscribe on one PAIRING - is still unmeasured.
    Two mock cores cannot contend for a pairing because there is no pairing.
  - Only the launch path is exercised. The kill-one case, shared write pressure on
    last-session, and two instances provisioning at once are untouched.
  - /run/musegadget/musegadget.sock exists on this machine, so a real transport is
    reachable; the state root holds no pairing.json at the paths checked, so the
    pairing measurement needs one to be present or a fresh one.

So the acceptance line "two instances, different chats, both send and receive
concurrently" is met for the TUI and mock layers, and NOT met for the Link.

## Measurement 2, 2026-12-10: two concurrent sessions over the REAL transport

Two headless `--real` sessions launched in parallel, one per state root, against
the one running service and its one pairing:

  A: rc 0, session bcbd51e4-a20e-4222-b39c-3534fddd387e, stopReason end_turn,
     reply "ok", device.health hostname: vici
  B: rc 0, session 26c6edb9-b276-49b6-b1d4-85999402e190, stopReason end_turn,
     reply "ok", device.health hostname: vici

CONCURRENCY IS MEASURED, NOT ASSUMED: both core logs carry the same second
(core-20261210T112950Z) with adjacent pids 2381993 and 2381994, so the two ran at
the same time rather than one after the other.

WHAT THIS SETTLES: question (1) of the first measurement. One pairing survives
concurrent sessions - two sessions addressed by their own session ids both asked
and both were answered, with no refusal and no cross-talk between them. The
"not obviously blocked upstream" reading in the bead is now a measurement.

WHAT IT DOES NOT SETTLE:

  - These are headless sessions, not two TUIs. The TUI-side concurrency measured
    earlier (measurement 1) ran on the MOCK transport. Neither half has been run
    on the real transport end to end, so "two muse instances in two herdr panes"
    is still not demonstrated as the acceptance states it.
  - The kill-one case is untouched, and it is the one the flock design already
    claims to handle.
  - Both stderr streams carried: "Setup is waiting for your Muse SDK token. The
    Muse SDK is not installed yet; paste the token in the wizard to finish this
    step." That is a claim about THIS STATE ROOT's provisioning, not about the
    service - a fresh state dir has no provisioned core - and the real transport
    worked anyway through the system service. Do not read that line as the service
    being absent.
  - Reaching it needed two hand chowns (pairing.json, then identity.json). P5b
    repairs one file of four; sdk_token and error_report.json are still root:root
    600 and unasked-for so far.

## Measurement 3, 2026-12-10: two TUIs on the real transport

Two TUIs launched concurrently, one per state root, on `--real`:

  A: 17,543 bytes, 'already running' x 0, 'Setup is waiting' x 0
  B: 17,575 bytes, 'already running' x 0, 'Setup is waiting' x 0

The state roots were cloned from the provisioned root (4.7 MB, 4.4 MB of it the
relay) with every tui.lock removed, which is why the wizard line is absent here
and was present in the previous run against FRESH roots. That was the obstacle,
and cloning cleared it - a fresh state root is unprovisioned, so each TUI entered
the SDK-token wizard and no turn could run.

WHAT IS MEASURED:
  - two TUIs coexist on distinct provisioned state roots;
  - neither refuses the other (the lock half, on the real transport this time);
  - neither stalls on provisioning;
  - the two cores started in the same second (113334Z, pids 2399369 and 2399370),
    so they ran concurrently rather than in sequence.

WHAT IS NOT: a completed turn. Each core log is 223 bytes and holds only the
trust-store warning about the retired emSign roots - no prompt, no stopReason, no
reply. The 'session a say ok' string in the capture is the typed composer text,
not a reply; a reply would have left a line in the core log and did not.

So the acceptance line is met up to and including "neither refuses or corrupts
shared state", and NOT met at "both send and receive". Whether a reply would
arrive inside a longer window is unmeasured, and a longer drive is running to find
out rather than assumed either way.

A method limit worth naming beside it: this drive types through script(1), which is
coarser than the repo's own pty harness (muse-tui/pty_linux_test.go). The mock
reply was verified there, by TestTerminalMockReplyAndComposer, not here - so a
negative result from script(1) is weaker evidence than the same negative from the
harness.

## Measurement 4, 2026-12-10: the failing cell is TUI plus real, and nothing else

One TUI on the real transport against the DEFAULT, already-provisioned root, with
staged keys:

  rc 124 (its own timeout), 17,018 bytes, spine x 4, 'Setup is waiting' x 0,
  newest core log 223 bytes

The cloned root is therefore NOT the cause. The same run on the root the headless
path uses and completes on behaves identically to the cloned ones.

The four cells, each measured rather than inferred:

  headless + real ... WORKS. rc 0, stopReason end_turn, reply "Hey Tom — what's
                      up?", device.health hostname: vici, 2.9 KiB core log.
  headless + mock ... works (the earlier headless report, 414 B, 6 lines).
  TUI + mock ........ WORKS. SPINE=9, ASKING=0, RECORDED=0, REPLY=4 through the
                      same script(1) drive, on the installed binary.
  TUI + real ........ NO TURN. spine x 4 in every run, and those rows are the
                      chat-picker header ("New chat"), not transcript bubbles.

So the failing cell is exactly one: TUI plus real. The drive is exonerated by the
mock cell, the root by the default-root cell, and the transport by the headless
cell. What is left is the TUI's interactive path over a real link, which is also
the only cell the concurrency acceptance depends on.

Window is not the explanation either: 150 s, 260 s and staged keys all produced the
same 223-byte core log and the same four spine rows.

Filed as its own bead rather than folded into swarm-ht7n, because the concurrency
question is answered and this is a different fault.

## Measurement 5, 2026-12-10: kill one, the other unaffected

Two mock TUIs on distinct state roots. After 10 s the first instance was signalled
by explicit pid, resolved from ps rather than by a pattern that could match the
capture wrapper:

  VICTIM=2461008, kill -TERM rc 0

  A (the victim):     34 bytes, spine x 0 — truncated where it was killed, one
                      'say ok' which is its own composer text
  B (the survivor):   5018 bytes, spine x 0, 'already running' x 0, one
                      'mock link' reply line

The survivor kept running and answered. It did not report a refusal, and its state
root is intact and further along than the victim's:

  A: logs, mock, provision.json, tui.lock
  B: chats.json, logs, mock, provision.json, tui.lock

B is the only one that reached chats.json, which is what an instance writes once a
chat exists; A was killed before that point. Both state roots still carry
tui.lock, which is the release contract working as designed rather than a leftover:
lock.go does not unlink on purpose, because another process may already hold the
file.

ACCEPTANCE STATUS AFTER THIS MEASUREMENT

  two instances, two panes, neither refusing ..... MEASURED (measurements 1 and 3)
  different chats, both send and receive ......... MEASURED headless+real; TUI+real
                                                  is swarm-wd8e
  neither refuses or corrupts shared state ....... MEASURED (refused x 0 both runs)
  kill one, the other unaffected ................. MEASURED (this one)
  tests for lock/state isolation ................. lock_test.go exists
  live-verified .................................. PARTIAL: the TUI-on-real cell
