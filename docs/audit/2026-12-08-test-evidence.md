# Test evidence — base `5030e78`, 2026-12-08

Full test-evidence pass on the merged tree at
`5030e786e59159243d5998843ff9d376255c5a5f` (`testing: merge before you measure; a mutation
that does not compile is not a red proof`), measured in worktree
`/home/bitnom/.herdr/worktrees/muse-for-linux/lane-test-evidence` on host `vici`.
Every rc below is the process's own exit status, captured immediately after the command —
never through a pipeline. Every count names its population in the same line.

- Toolchain: `go1.27.1 linux/amd64`; project venv `~/.venvs/muse-core` (Python 3.13.5,
  pytest 9.2.0). The system `python3` is 3.14.8 and has neither `acp` nor `muse_core`
  importable — see "What I could not run".
- The tree was clean at start and the run never wrote into the repo except this document.

## Summary

| # | Check | Command | rc | Wall | UTC (start → end) | Result |
|---|---|---|---|---|---|---|
| 1 | muse-core pytest | `PYTHONPATH=src ~/.venvs/muse-core/bin/python -m pytest tests/ -q -rs` | 0 | 26.9 s | 17:48:27Z → 17:48:54Z | **182 passed, 0 failed, 0 skipped** (182 collected; pytest's own time 26.28 s) |
| 2 | muse-tui build | `go build ./...` | 0 | 1.1 s | 17:55:24Z → 17:56:35Z (job window) | no output (0 bytes) |
| 3 | muse-tui tests | `go test ./... -count=1` | 0 | 69.5 s | 17:55:24Z → 17:56:35Z (job window) | **12 packages with tests, all `ok`; 2 with no test files** |
| 3b | muse-tui verbose census | `go test ./... -count=1 -v` | 0 | 67.1 s | 18:01:51Z → 18:02:58Z | **654 top-level PASS, 0 FAIL, 1 SKIP** (783 `=== RUN` incl. subtests) |
| 4 | gofmt | `gofmt -l .` | 0 | — | same job as #2 | **empty output (0 bytes): every file formatted** |
| 5 | lifecycle wall | `go test ./internal/lifecycle -run 'TestLifecycle\|TestWall' -v -count=1` | 0 | 14.7 s | 18:01:29Z → 18:01:44Z | **13/13 wall clauses PASS** |
| 6 | provisioning wall | `go test ./internal/provision -v -count=1` | 0 | 7.2 s | 18:01:44Z → 18:01:51Z | **whole package PASS, incl. 4/4 `TestWall*` clauses; 1 BLOCKED skip** |
| 7 | golden tiers + ratchet | `go test ./internal/ui -run 'TestEveryTierInvariantFrameIsRecordedAtAllFourTiers\|TestTheCoverageDetectorStillTripsWithNoDebt\|TestTierParityModuloColour\|TestPendingTierCoverageOnlyShrinks\|TestFrameEscapesBelongToTheirTierFamily\|TestParityRuleReportsTheByteAndHonoursNamedVariants\|TestPendingEntryRulesCatchStaleGhostAndUnattributed' -v -count=1` | 0 | 0.3 s | 18:05:57Z | **8/8 PASS; ratchet EMPTY (0 entries)** |
| 8 | mock end-to-end (TUI) | `go run . --headless --mock --core ../muse-core/run.sh --state-dir /tmp/muse-e2e-state --prompt "hello Muse"` | 0 | 1.2 s | 18:06:43Z → 18:06:44Z | **session UUID minted, `stopReason: end_turn`, `[mock link]` reply, `device.health` hostname `vici`** |
| 9 | muse-core stdio end-to-end | `PYTHONPATH=src ~/.venvs/muse-core/bin/python tests/test_acp_stdio.py` | 0 | 0.6 s | 18:05:57Z → 18:05:58Z | **initialize + session/new + mock reply + extension call over stdio** |

`go list ./...` = **14 packages**; 12 carry tests, 2 carry none (`cmd/corectl`, `cmd/release`).

## 1. muse-core — pytest

Documented command in `muse-core/README.md`: `python3 -m pytest tests/ -q`. The venv is the
project's own interpreter (`muse-core/run.sh` prefers it), and `run.sh` also sets
`PYTHONPATH=src`, so the measured command is:

```
cd muse-core
PYTHONPATH=src ~/.venvs/muse-core/bin/python -m pytest tests/ -q -rs
```

- rc **0**, wall **26.9 s** (pytest self-reported `26.28s`), **2026-12-08T17:48:27Z → 17:48:54Z**.
- Result line: `182 passed in 26.28s` — **182 collected / 182 passed / 0 failed / 0 skipped**.
- Skip report (`-rs`): no `SKIPPED` lines. A skip is not a pass, and there are none here.

Setup fact worth recording: the same command without `PYTHONPATH=src` fails at conftest import
with `ModuleNotFoundError: No module named 'muse_core'` (rc **4**, measured 17:46:38Z). That is
an environment fact, not a suite failure: the venv is deliberately bare (no installed
`muse-core`), exactly as `run.sh` expects.

The suite names the SDK branch that actually ran (conftest terminal summary):

```
muse-core SDK seam: executor=real, fileops=real, description=stand-in
  executor: real musegadget.executor (patched … service transport owns the Link)
  fileops: real musegadget.fileops
  description: stand-in — musegadget.link_client needs cryptography+websockets;
               under --transport service muse-core never builds a Link
```

So the green is real for `executor` and `fileops`, and `description` was measured against the
labelled stand-in. No live gadget was involved.

## 2. muse-tui — build, tests, gofmt

```
cd muse-tui
go build ./...            # rc 0, 1.1 s, 0 bytes of output
gofmt -l .                # rc 0, 0 bytes of output → every file formatted
go test ./... -count=1    # rc 0, 69.5 s
```

`-count=1` is the only addition to the documented `go test ./...`; it defeats the Go test cache
so the wall time is execution, not a cache hit. Per-package results from the summary run:

| Package | Result | Time |
|---|---|---|
| `github.com/Apothic-AI/muse-tui` | ok | 30.746 s |
| `internal/acp` | ok | 5.637 s |
| `internal/chats` | ok | 0.006 s |
| `internal/coreinstall` | ok | 0.375 s |
| `internal/diagnostics` | ok | 0.008 s |
| `internal/lifecycle` | ok | 18.171 s |
| `internal/provision` | ok | 7.489 s |
| `internal/release` | ok | 33.369 s |
| `internal/session` | ok | 0.026 s |
| `internal/supervisor` | ok | 2.046 s |
| `internal/ui` | ok | 66.662 s |
| `internal/wizard` | ok | 0.423 s |
| `cmd/corectl` | no test files | — |
| `cmd/release` | no test files | — |

The verbose census (`go test ./... -count=1 -v`, rc 0, 67.1 s, 18:01:51Z → 18:02:58Z) counted
**654 top-level `--- PASS`, 0 `--- FAIL`, 1 `--- SKIP`** across 783 `=== RUN` lines (the
difference is subtests). **No test was run with `-short`**, so no clause was skipped for speed.

## 3. The walls

Both walls are ordinary `go test` files — the project's rule is that the wall is the default
gate, and `-tags wall` deliberately selects nothing (it means "unmet assertions", and both
packages have none). All clauses below were run in full.

### Lifecycle wall — `muse-tui/internal/lifecycle/acceptance_wall_test.go`

Measured 18:01:29Z → 18:01:44Z, rc **0**, wall **14.7 s**, package time 14.512 s. 13/13 PASS:

```
--- PASS: TestLifecycleCleanEnvMockTurn (3.12s)
--- PASS: TestLifecycleCoreMissing (0.21s)
--- PASS: TestLifecycleNoEnvLeak (0.32s)
--- PASS: TestLifecycleVersionMismatch (0.02s)            [subtests: protocol_too_old, protocol_too_new]
--- PASS: TestLifecycleMidTurnDeathIsOneSentence (0.04s)  [subtests: die_mid_turn, exit_17]
--- PASS: TestLifecyclePermanentFaultFailsOnce (0.27s)
--- PASS: TestLifecycleStalePidRecordNotTrusted (0.33s)
--- PASS: TestWallHandshakeProtocolBeatsVersionLine (0.03s)
--- PASS: TestWallSilentHandshakeIsBounded (5.02s)
--- PASS: TestWallGarbageHandshakeIsBounded (5.07s)
--- PASS: TestLifecycleSecondInstance (0.04s)
--- PASS: TestWallCorePidRecordWritten (0.02s)
--- PASS: TestLifecycleSIGINTLeavesNoCore (0.02s)
```

What it asserts (from the file's own comments and bodies):

- **Clean-env mock turn**: with `env -i` and `HOME` absent, the app resolves its own roots,
  spawns its own core, mints a session, gets a `[mock link]`-labelled reply, `end_turn`, and a
  `device.health hostname:` line.
- **Core missing**: one sentence naming `muse-core isn't installed yet` and `--core`, exit 1,
  and **zero spawns**.
- **No env leak**: the core's own `/proc` environment must not contain
  `MUSE_LINK_TRANSPORT`, `MUSE_SDK_TOKEN`, `MUSEGADGET_STATE_DIR`, `MUSEGADGET_SOCKET` or
  `PYTHONPATH`, and must contain `HOME` and `PATH=/usr/bin:/bin`.
- **Version mismatch**: protocol 0/2 is refused with one sentence naming both protocols, no
  JSON-RPC error leakage, zero spawns after the refusal.
- **Mid-turn death**: the core dying (killed / exit 17) yields nonzero, exactly one sentence
  naming the status and carrying the core's stderr tail, no `-32603`.
- **Permanent fault**: exit 1, at most one spawn, sentence names the exit status.
- **Stale pid record**: a `core.pid` naming the test process must be neither trusted nor
  signalled; the turn still succeeds and the test process survives.
- **Handshake beats version line**: `--version` says protocol 1 but `initialize` says 2 → refused,
  exactly **1** spawn (handshake actually read), `initialize` asked, no `session/new`/`prompt`.
- **Silent / garbage handshake bounded**: finishes inside the 25 s wall clock with a sentence,
  never wedges; both took ~5.0 s.
- **Second instance**: while one instance holds the state root, a second exits **2**, and
  `tui.lock` exists while the first is live.
- **`core.pid` record**: contains pid, kernel start time (field 22) and artifact path, mode 0600,
  and matches the child that was actually spawned.
- **SIGINT**: an interrupt takes the core with it; no orphan.

Printed evidence (t.Logf lines):

```
acceptance_wall_test.go:213: took 1.17800183s, exit 0, 615 bytes
acceptance_wall_test.go:263: took 214.300246ms, exit 1
acceptance_wall_test.go:334: took 7.492719ms, exit 1
acceptance_wall_test.go:334: took 9.46323ms, exit 1
acceptance_wall_test.go:374: took 22.60042ms, exit 1
acceptance_wall_test.go:374: took 18.405922ms, exit 1
acceptance_wall_test.go:404: took 268.909884ms, exit 1
acceptance_wall_test.go:505: took 5.02068809s, exit 1, killed false
acceptance_wall_test.go:524: took 5.065035956s, exit 1, killed false
```

The 5 s clauses are the bound working: a silent or garbage handshake ends with a sentence
instead of hanging to the 25 s wall clock.

### Provisioning wall — `muse-tui/internal/provision/provision_test.go`

Measured 18:01:44Z → 18:01:51Z, rc **0**, wall **7.2 s**, package time 8.125 s. The package run
was entirely green; the four `TestWall*` clauses:

```
--- PASS: TestWallProvisionJournal (0.18s)
--- PASS: TestWallOfflineMock (0.02s)
--- PASS: TestWallCorruptCache (0.01s)
--- PASS: TestWallFailureSentences (0.03s)
```

What they assert:

- **Journal** (§4.1): after a first run, `provision.json` in the state root names all seven step
  ids `P1`–`P7` and the contract's words `preflight`, `core artifact`, `sdk service`,
  `sdk token`, `pairing window`, `verify`, `finalize`.
- **Offline mock** (§5 row 1): an offline first run prints
  `Can't reach the internet to finish setup.` and offers `[retry]`, inside the 25 s clock.
- **Corrupt cache**: a truncated cached artifact is re-fetched, not trusted — no panic or
  goroutine dump; the run either reaches `stopReason: end_turn` or prints
  `The downloaded copy of muse-core is damaged.`
- **Failure sentences** (§4.3, shipped bytes): a positive control first proves the detector can
  find `muse-core isn't installed yet`; then all **8** required sentences must be present in the
  built binary, so no surface can be showing wording the product does not contain.

Printed evidence (t.Logf lines):

```
provision_test.go:367: took 331.322324ms, exit 0
provision_test.go:457: checked 17 paths the app created
provision_test.go:662: took 17.589454ms, exit 1; output:
provision_test.go:773: took 355.944021ms, exit 0; output:
provision_test.go:821: took 171.467993ms, exit 1; output:
provision_test.go:853: took 361.027551ms, exit 0; output:
```

The wall is **mock only by design**: no clause pairs a gadget, sets `MUSE_LINK_TRANSPORT=real`,
or reads a token. Its one non-speed skip is recorded in §6.

## 4. Golden frames — all four tiers

Frame counts on disk at the measured base (population: `*.golden` files under
`muse-tui/internal/ui/testdata/`):

| Tier | Golden files |
|---|---|
| `16` | **127** |
| `256` | **127** |
| `mono` | **127** |
| `truecolor` | **127** |
| **Total** | **508** |

**127 unique family names**, each recorded at all four tiers (508 = 127 × 4). Measured with
`ls -1 <tier> | wc -l` per directory and a sorted union of the names.

The tier machinery was run explicitly (rc **0**, 0.3 s, 18:05:57Z) and all 8 clauses passed:

```
--- PASS: TestEveryTierInvariantFrameIsRecordedAtAllFourTiers (0.00s)
--- PASS: TestTheCoverageDetectorStillTripsWithNoDebt (0.00s)
--- PASS: TestTierParityModuloColour (0.01s)
--- PASS: TestParityRuleReportsTheByteAndHonoursNamedVariants (0.00s)
--- PASS: TestFrameEscapesBelongToTheirTierFamily (0.00s)
--- PASS: TestPendingTierCoverageOnlyShrinks (0.00s)
--- PASS: TestPendingEntryRulesCatchStaleGhostAndUnattributed (0.00s)
--- PASS: TestEveryTierSaysTheSameWords (0.00s)
```

**Debt ratchet state: EMPTY — 0 entries.** The map is
`pendingFourTierCoverage` in `muse-tui/internal/ui/golden_tiers_test.go`; at this base it holds
`{}` and its own comment records the target was reached in `swarm-erj.71`. Entries to print:
**none**. This is not "nothing is checked": `TestTheCoverageDetectorStillTripsWithNoDebt` fails
if any unlisted family loses a tier while the map is empty (anti-vacuity), and
`TestPendingTierCoverageOnlyShrinks` still enforces the two ratchet edges — an entry may not
grow silently and must be removed once satisfiable. The full 654-test verbose run printed
**zero `DEBT` lines**.

## 5. Mock end to end — explicit flag

Measured command and output (rc **0**, wall **1.2 s**, 18:06:43Z → 18:06:44Z):

```
cd muse-tui
go run . --headless --mock --core ../muse-core/run.sh \
  --state-dir /tmp/muse-e2e-state --prompt "hello Muse"
```

```
session: c8e94c4f-8368-447f-a6f0-3651d5f1ac58
prompt: hello Muse
stopReason: end_turn
reply: [mock link] Muse heard: 'hello Muse' (chat c8e94c4f…). This is the mock Link transport —
       pair a gadget (`musegadget pair`) for a live Muse reply.
device.health hostname: vici
```

This proves the TUI→ACP→muse-core wiring without a gadget: a session UUID is minted, the prompt
reaches the mock transport, the reply is explicitly labelled `[mock link]`, the turn ends with
`end_turn`, and a `device.health` extension call answers `vici`. **It is a mock result, not a
hardware result** — mock was asked for with the explicit `--mock` flag.

The plain documented form without `--core` — `go run . --headless --mock --prompt "hello Muse"` —
was measured first and returned rc **1** (341 ms, 18:05:57Z) because this checkout has no
installed core artifact:

```
muse-tui: muse-core isn't installed yet: no core at …/exe/core/current;
no core at /home/bitnom/.local/share/muse-for-linux/core/current.
Pass --core <path> to use a checkout.
```

That is the managed-core resolution working as designed for a developer worktree, not a mock
failure; the working form passes `--core ../muse-core/run.sh`, exactly as both walls do. The TUI
also printed a harmless legacy-state notice (`An old copy of pairing data … nothing reads it`).

As a second, independent mock end-to-end (muse-core half alone), the documented stdio script
was run:

```
cd muse-core
PYTHONPATH=src ~/.venvs/muse-core/bin/python tests/test_acp_stdio.py
```

rc **0**, 0.6 s, 18:05:57Z → 18:05:58Z. It advertised **20 extensions**, minted session
`9796a24c-b48d-4132-b861-397ae1e33ba8`, streamed the `[mock link]` reply, returned
`stopReason: end_turn`, and answered `device.health hostname: vici`. Its own last line:
`E2E PASS: initialize + session/new (UUID) + prompt (mock reply) + extension call all worked over stdio.`

## 6. Skips — every one, with its reason

A skip is not a pass. **One skip in the whole measured population:**

| Suite | Test | Reason |
|---|---|---|
| Go (`internal/provision`) | `TestCleanEnvProvisionReal` | `BLOCKED: needs a paired gadget - the operator runs musegadget pair and completes pairing on the phone; no lane may pair one, so this clause has no live result and must not be reported as passing. The mock half is TestLifecycleCleanEnvMockTurn plus the green clauses of internal/provision.` |

- **pytest: 0 skipped** (182 passed, 0 skipped in 26.28 s).
- **Go: 1 skipped** out of 654 top-level tests / 783 `=== RUN` lines.

Conditional skip paths that exist in the tree but did **not** fire on this host (evidence: the
only `--- SKIP` line in the 783-run census is the one above, and the runtime was not `-short`):
the `/proc`-dependent lifecycle clauses (`/proc` present), `/proc/uptime` parsing, the
`$HOME`-unset session fallback (Linux `UserHomeDir` fails as the clause expects), `/dev/full`
diagnostics, release's foreign-`python3` disagreement (a foreign interpreter was present), the
provisioning namespace clause (user+network namespace available), the real-core spawn clause
(`~/.venvs/muse-core` present), and the helper-timing / unreadable-record cases (the account is
non-root and the helper exited in time). **None skipped**, so none is hidden behind a silent
condition here.

## What I could not run (CANNOT MEASURE)

1. **Live Link / real gadget — CANNOT MEASURE.** No paired gadget exists for this lane, and
   pairing is the operator's alone (`musegadget pair`, phone step); no lane may produce a live
   result. This is exactly why `TestCleanEnvProvisionReal` is `BLOCKED` above. Every green in
   this document is mock or test-double evidence; none is a claim about Muse hardware.
2. **The documented pytest command under the bare system interpreter — CANNOT MEASURE.**
   `python3` is 3.14.8 with neither `agent_client_protocol` nor `muse_core` importable
   (`ModuleNotFoundError`, rc 4 measured). The measured form uses the project venv and
   `PYTHONPATH=src`, which is what `muse-core/run.sh` itself selects.
3. **The plain TUI mock command without `--core` — cannot reach a reply on this checkout.**
   Measured rc 1 with the "muse-core isn't installed yet … Pass --core <path>" sentence; the
   installed-core artifact layout under `~/.local/share/muse-for-linux/core/current` does not
   exist here. The equivalent run with `--core ../muse-core/run.sh` is green (§5). No attempt
   was made to install an artifact: that is outside this evidence pass.
4. **`-tags wall` — nothing to measure.** Both wall files state the tag selects nothing now;
   the walls are the plain-suite gate and were run in full without `-short`.
5. **Real provisioning / SDK install / pairing / elevation paths — CANNOT MEASURE live.** The
   provisioning wall is mock-only by construction (it says so in its header); the real paths
   need a gadget, an installer network fetch, or operator elevation. Their assertions are
   covered by the unit/state clauses that did run, not by a live provisioning event.

Nothing above is rendered as clean: each is named with what would be needed to measure it.

## Reproduce

```sh
# 0. base
cd /home/bitnom/.herdr/worktrees/muse-for-linux/lane-test-evidence
git rev-parse HEAD   # 5030e786e59159243d5998843ff9d376255c5a5f

# 1. muse-core suite
cd muse-core
PYTHONPATH=src ~/.venvs/muse-core/bin/python -m pytest tests/ -q -rs
# expect: 182 passed in ~26s

# 2. muse-tui build / format / tests
cd ../muse-tui
go build ./...
gofmt -l .                 # expect: no output
go test ./... -count=1
go test ./... -count=1 -v  # census: 654 top-level PASS, 0 FAIL, 1 SKIP

# 3. walls
go test ./internal/lifecycle -run 'TestLifecycle|TestWall' -v -count=1
go test ./internal/provision -v -count=1

# 4. golden tiers + ratchet (counts are on disk)
for t in 16 256 mono truecolor; do printf '%s %s\n' "$t" "$(ls -1 internal/ui/testdata/$t | wc -l)"; done
go test ./internal/ui -run 'TestEveryTierInvariantFrameIsRecordedAtAllFourTiers|TestTheCoverageDetectorStillTripsWithNoDebt|TestTierParityModuloColour|TestPendingTierCoverageOnlyShrinks|TestFrameEscapesBelongToTheirTierFamily|TestParityRuleReportsTheByteAndHonoursNamedVariants|TestPendingEntryRulesCatchStaleGhostAndUnattributed' -v -count=1

# 5. mock end-to-end, explicit flag
go run . --headless --mock --core ../muse-core/run.sh \
  --state-dir /tmp/muse-e2e-state --prompt "hello Muse"
# expect: session UUID, stopReason: end_turn, "[mock link]" reply, device.health hostname

# 6. muse-core stdio end-to-end (second, independent mock E2E)
cd ../muse-core
PYTHONPATH=src ~/.venvs/muse-core/bin/python tests/test_acp_stdio.py
```
