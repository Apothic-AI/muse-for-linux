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
