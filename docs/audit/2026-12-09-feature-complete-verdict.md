# Feature-complete verdict — v1, 2026-12-09

**Tree verified:** `main` at `9800eda` (clean), the merge of every bead in tranche `swarm-l47d`.
**Question:** is the Muse-for-Linux v1 feature complete and tested?
**Answer:** complete for everything the Link channel can supply; two families are upstream-blocked and
named; one install step remains operator-only. No claim below is repeated from a lane's report
without re-running its command or reading its artifact.

## Verdict by surface

| surface | verdict | evidence (command / artifact / sha) | gaps |
|---|---|---|---|
| **Live conversation over the musegadget service socket** | **YES** | `env -i HOME=<fresh> …/muse-tui --headless --prompt "hello Muse"`, no flags, `HOME` the only variable: session `aed6f75a`, `stopReason end_turn`, reply "Hey Tom. What are we getting into today?", `device.health hostname vici`; service-side corroboration reproduced with `sudo -n journalctl -u musegadget` (`forwarding a 10-character message`, 17:50:08Z). Re-proven after the ACP migration on 1.1.0: session `81ac60b0`, reply "Hey Tom — what's up?", journal forward 21:06:37Z. | none. This is evidence about the paired device on `vici`, not a compatibility claim for other gadgets. |
| **ACP server (muse-core)** | **YES** | 188 `pytest` passed (2026-12-09, after `swarm-l47d.9`); session minting, `session/load` resume, streaming, cancel, extensions `_ai.apothic/muse/link/*` and `device/*`. | none. |
| **ACP SDK pin** | **YES — migrated** | `agent-client-protocol>=1.1.0,<2` in `muse-core/pyproject.toml`; suite green on a real 1.1.0 venv (182 passed at the time of the merge); the four helpers 1.0.0 deleted are local constructors whose wire JSON is **byte-identical** to 0.8.1's. | `1.1.0` reorders the ABC's positional params; harmless because both versions dispatch by keyword — a trap for positional callers only. |
| **TUI shell and UX** | **YES for the v1 scope** | rail + chats column + conversation (`internal/ui/shell.go`); streaming messages; slash commands; waiting-state grammar from one source; no raw JSON on screen; every rendered line within the terminal width. | **The agent's face is absent** from the replica target (a picture, not a capability). |
| **Rendering contract** | **YES** | four tiers recorded (mono, 16, 256, truecolor); colour tiers agree modulo colour with a named byte; mono frames contain no byte above `0x7F`; **debt ratchet EMPTY** (0 entries, 2026-12-08). | none. |
| **Linking wizard** | **YES** | nine screens driven by one step table; a blocked install record surfaces the step it is waiting on (`That step: Installing the Muse SDK.` / `waiting for the SDK token.`); resume demotes at the first failed check; no field a token could be written into. | The elevation dialog itself is OS-owned (see below). |
| **Provisioning (P1–P7)** | **YES, with one operator-only step** | journal is atomic `0600`, blocked/resume proven by test; **P3 now passes `--run-as`** (pkexec sets `PKEXEC_UID`, not `SUDO_USER`, so the old argv died by construction — `swarm-l47d.5`); **the SDK token now reaches the installer through its own terminal** (`/dev/tty` prompt over a controlling pty; token on neither argv nor environ, measured via `/proc` with a positive control — `swarm-l47d.6`). | **A real P3 has never run end-to-end** — it needs the polkit dialog and root; the test variant is a deliberate SKIP (`BLOCKED: needs a paired gadget`). The failed installer now quotes its own refusal (`swarm-l47d.7`). |
| **Build and install** | **YES** | `cmd/release` produces a runnable tree; wheel built in a temp copy (holds by construction); `manifest.json` and `--version` agree; clean-env acceptance above is exactly this tree. | The first install may resolve dependencies from the network — "builds offline" was never true and is no longer claimed. |
| **Test harness** | **YES** | 12 Go packages green; 188 Python tests; lifecycle wall 13/13; provisioning wall (package green, one operator-only SKIP); golden tiers + empty ratchet; mock end-to-end with the explicit flag; red proofs recorded on every behavioural change in this tranche. | A wedged-but-alive core is **not** detected: there is no `core/ping` (`supervisor.go:15`), and §11 now says so instead of claiming a health ping narrows it. |
| **Security of the install path** | **YES** | the real escalation prefix is unreachable from test code (`PkexecPrefix()` refuses inside a test process, naming `/usr/bin/pkexec` and the incident); pairing, the pair window and the launch path are guarded too; token never on argv/environ/transcript. | The polkit dialog is unproven (no agent process runs here), and an one-shot authorization was observed without a human — so the absent agent is **not** a safety property. |
| **Muse-app surfaces: Feed, Ideas, Goals, Library, Spaces** | **NO — upstream-blocked** | the gadget Link exposes no read for any of them; the app renders each panel with the bead that would close it, plus a sentinel test that goes red when the SDK grows a path. | `swarm-72k` (blocked). |
| **Chat history on resume** | **YES, with a transport caveat** | a resumed ACP session replays its side chat's stored history, read over a separate unregistered direct-Link session (`GET /chat/history?session_id=<ACP uuid>`, daemon mount; the gadget mount serves only the main chat). Proven by core/TUI tests plus a live read on a copy of the state root. The read's precondition — a pairing the user can open — is now product behaviour (`swarm-okq9`): provisioning's `P5b` makes `/var/lib/musegadget/pairing.json` `0600`, owned by the account that runs the app (directory `0701`, traverse only), and every launch re-checks it and repairs an SDK-reinstall regression. | The pairing posture is the SSH-key posture, and the repair's proof is an `open()` after the elevated child, never the child's exit code. What is still not proven from a lane: the elevation dialog is OS-owned (see the security row), and the live `vici` application is the leader's, not this document's. `swarm-931` is narrowed to the socket history op. |
| **Voice notes over the socket** | **NO — upstream-blocked** | the SDK's socket protocol has no voice op; direct Link remains an explicit fallback for voice. | `swarm-931`. |
| **Muse Spaces rendering** | **NO — deferred by decision** | gated on v1 being stable **and** Tom having tested the app. | `swarm-jlu` (P4). |
| **Pointer/mouse path** | **NO — decision** | keyboard-first; no surface installs a mouse handler, guarded by a structural test. | none. |
| **Docs** | **YES** | `docs/planning.md` corrected claim by claim against the tree (`swarm-l47d.1`); twelve false or stale claims fixed; the audit table is in `docs/audit/2026-12-08-planning-claims.md`. | none outstanding. |

## What "feature complete" does not mean here

1. **Not a hardware result.** Every live sentence above is about the paired device on `vici`.
   No lane can pair a gadget; pairing is the operator's alone.
2. **Not the OS dialog.** The app's behaviour for every documented elevation outcome is tested;
   the polkit dialog itself has never been seen, and one authorization was granted without a
   human present, so "no agent" must not be read as "cannot happen".
3. **Not a real P3.** The journal's blocked/resume logic is proven and the two defects that made
   the primary path impossible are fixed and red-proved, but the actual privileged install has
   never run on this machine.
4. **Not upstream parity.** The Link channel is what it is: 65 upstream commits were audited,
   and the Linux-relevant ones either do not touch our path or are now accounted for.

## Remaining work, named

| bead | priority | what it is |
|---|---|---|
| `swarm-72k` | blocked | Feed/Ideas/Goals/Library/Spaces reads on the Link — upstream. |
| `swarm-931` | open | **history op on the service socket** (narrowed from "voice + history"; history now reads over a separate direct-Link session) — upstream ask. Voice still needs direct Link on this path. |
| `swarm-jlu` | P4 | Muse Spaces rendering, gated on Tom's test. |
| `swarm-01i2` | P2 | the named, unreproduced `internal/ui` flake (0 occurrences in `internal/ui` across 18,391 contended executions; kept as an open unknown, not as a defect). |
| `swarm-l47d.10` (closed) | — | decision recorded: the health ping does not exist; `core/ping` is post-v1. |

## What would change this verdict

- **A real P3 run** (operator, with polkit and a token) turning the provisioning row from
  "operator-only" into "proven".
- **Tom's interactive test** — it is part of "tested" and the gate for `swarm-jlu`.
- **A new Link read** (any of the five surfaces) moving `swarm-72k` from blocked to buildable.
