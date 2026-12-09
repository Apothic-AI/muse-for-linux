# Tom — how to test the app

Everything here was verified on `main` at `9800eda` (2026-12-09). The verdict table is
`docs/audit/2026-12-09-feature-complete-verdict.md`; this page is only how to drive it.

## One command

```sh
muse
```

That is the installed release binary (`~/.local/bin/muse`, installed by `make install` at
the repository root). It is on `PATH` in both zsh and bash, so there is no checkout to
`cd` into and no `go run`. `muse --version` prints the version and commit it was built from.

That is the live path. No flags, no environment variables: a flagless run uses the
`musegadget` service socket, which is the ordinary path. Mock (for a machine with no gadget)
is the explicit `muse --mock`.

**Before you start:** the `musegadget` service must be running (it is, and it is paired on
`vici`). If it is not, the app says so and offers the link step rather than failing silently.

## What you should see, in order

1. **The linking wizard.** Six steps; provisioning runs first. On a machine whose SDK service is
   not installed, it stops at `step 6 of 6 · connecting` and says:

   > This machine is not registered yet.
   > That step: Installing the Muse SDK.
   > waiting for the SDK token.
   > ! the install is waiting for you, so registration cannot finish yet · press enter to go to that step

   The install record behind that screen is real: `P1 preflight` done, `P2 core artifact` done,
   `P3 sdk service` blocked (waiting for the token), `P4`–`P7` pending.
2. **After the token**: the wizard finishes registration and the main screen opens.
3. **The main screen**: icon rail on the left (Chats, Search, Feed, Ideas, Goals, Library,
   Devices), a chats column (Main chat pinned, side chats below), and the conversation in the
   middle. The agent's **face** is the one piece of the official app's layout that is not
   reproduced — everything around it is.

## What to try

- **Say hello.** Type a message and send it. The reply streams in. This is the thing that was
  proven live end to end, including after the ACP 1.1.0 migration.
- **`/health`** — link and device status. Expect the paired device's hostname (`vici`).
- **`/new`** — a new chat (one ACP session = one Muse side-chat UUID).
- **`/doctor`** — the diagnostics surface, including the SDK installer's own checks.
- **Resize the window while it streams.** No rendered line may exceed the terminal width, and
  the waiting animations are the same at every width.
- **Quit with Ctrl-C.** The core is spawned in its own process group and the group is killed
  with the app; nothing should be left running (`pgrep -f muse-core` after quitting).
- **`--mock`** if you want a no-gadget demo. Mock replies are labelled `[mock link]`; the live
  ones never carry that.

## What is honestly absent, and why

| absent | why |
|---|---|
| Feed, Ideas, Goals, Library, Spaces content | The gadget Link exposes **no read** for any of them (`swarm-72k`, blocked upstream). Each panel says so in place of an empty list, and a sentinel test will go red the day the SDK grows a path. |
| Voice notes, chat history **over the service socket** | Upstream ask on the socket protocol (`swarm-931`). Direct Link remains an explicit fallback for voice. |
| Spaces *rendering* | Deliberately deferred until v1 is stable **and** you have tested it (`swarm-jlu`, P4). |
| The agent's face | A picture, not a capability. The rest of the replica target is there. |
| ~~Mouse/pointer interaction~~ | **No longer absent, 2026-12-09 (`swarm-7x2p`).** It was a deliberate keyboard-only decision until you used the app and said you couldn't click anything. Now clickable: the rail, chat rows, `+ new`, the column's search/archived rows, the chat menu, the composer, send, approval options and the wizard's footer words; the wheel scrolls the conversation and the chat list. Every click still has a key. |
| The elevation dialog and a **real** P3 install | OS-owned and root-only; never run end to end on this machine. The app's behaviour for every documented outcome is tested, and the two defects that made the primary path impossible were fixed this tranche (`.5`, `.6`), but "privileged install works" is still not something I can say. |
| A core that hangs without exiting | Not detected — there is no `core/ping` yet, and the planning doc now says so instead of claiming a health ping narrows it (`.10`: post-v1). |

## If something looks wrong

The useful report is: what you typed, what you saw, and the terminal size — plus the app's own
diagnostics (`/doctor`, and the log directory it prints). A defect that only reproduces on a real
gadget is a finding for the operator, not something to work around by editing the mock.
