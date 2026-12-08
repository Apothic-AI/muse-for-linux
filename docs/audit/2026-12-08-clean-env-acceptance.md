# Clean-environment acceptance, 2026-12-08 (swarm-l47d.3)

**Verdict: RE-PROVE — LIVE, over the musegadget service socket.**

Measured tree: `5030e786e59159243d5998843ff9d376255c5a5f`, the base given at spawn. The worktree
was clean before the run (`git status --porcelain` empty, `git rev-parse HEAD` = the base) and the
release manifest's `source_commit` is the same sha. The run was the first attempt, exit 0, and no
transport was changed or retried.

Run window: `2026-12-08T17:50:04Z` → `2026-12-08T17:50:19Z` (15 s wall).

| Field | Captured value |
|---|---|
| session id | `aed6f75a-07f9-4db3-a25a-7a2653f887e7` |
| stopReason | `end_turn` |
| reply | `Hey Tom. What are we getting into today?` |
| device.health hostname | `vici` |
| exit code | `0` |
| transport | service socket (flagless; proof in §6) |

---

## 1. What was built

Built with `muse-tui/cmd/release` into a directory **outside the worktree**, so the repository
contains no build output:

```sh
cd /home/bitnom/.herdr/worktrees/muse-for-linux/lane-live-accept/muse-tui
go run ./cmd/release -out /tmp/muse-live-accept/dist/release
```

Verbatim build output (`/tmp/muse-live-accept/build.log`):

```
release tree: /tmp/muse-live-accept/dist/release
binary:       /tmp/muse-live-accept/dist/release/muse-tui (total tree 19.6 MiB)
core:         /tmp/muse-live-accept/dist/release/core/0.1.0-5030e786
artifact:     muse_core-0.1.0-py3-none-any.whl (version 0.1.0, protocol 1)
artifact sha: 90295450c7ddaecc5d01e31f47fed93a7cf07ceab55caea100ed0afde6cb1635
core lib/:    10.9 MiB, python >=3.10
built for:    python 3.13
runtime pins: /usr/bin/python3 - the child looks this up, not the builder's PATH
dependencies: [agent-client-protocol<1,>=0.8.1 pydantic>=2]
verified:     the tree answered --version under the runtime environment
total:        19.6 MiB
BUILD_RC=0
```

Build timestamps: binary mtime `2026-12-08 12:36:54 -0500` (`17:36:54Z`); `core/current` link mtime
`2026-12-08 12:37:14 -0500` (`17:37:14Z`). Binary sha256:
`42a928ead8d73416bc1e25797418976701a7dbd5d8c05e4c9670effca4ef453f`.
Manifest sha256: `b9fcfe69b13c1538c8091db5ec5cfd77cafa10ca26e8136c42d0563dd3850e87`.

The manifest copied into the tree (verbatim):

```json
{
  "artifact": "muse_core-0.1.0-py3-none-any.whl",
  "artifact_sha256": "90295450c7ddaecc5d01e31f47fed93a7cf07ceab55caea100ed0afde6cb1635",
  "builder": "/usr/bin/python3",
  "core_protocol": 1,
  "dependencies": [
    "agent-client-protocol<1,>=0.8.1",
    "pydantic>=2"
  ],
  "name": "muse-core",
  "requires_python": ">=3.10",
  "source_commit": "5030e786e59159243d5998843ff9d376255c5a5f",
  "version": "0.1.0"
}
```

## 2. Preconditions, checked before the run (all read-only)

Measured at `2026-12-08T17:49:38Z`:

- **Socket:** `srw-rw---- 1 root bitnom 0 Dec 3 14:28 /run/musegadget/musegadget.sock`
  (`stat`: socket, mode 660, root:bitnom).
- **Service:** `systemctl is-active musegadget.service` → `active`, active since
  `Thu 2026-12-03 14:28:40 EST` (four days).
- **Pairing:** `sudo -n /opt/musegadget/venv/bin/musegadget doctor` →

  ```
  [OK] Pairing: Device tokens are saved.
    This checks local structure, not whether Muse accepts the tokens.
  [OK] SDK token: SDK token format is valid.
    This does not check expiry or revocation online.
  [OK] Service: musegadget.service is active.
    An active process does not confirm a connected Muse session.
  ```

  No pairing, install, or daemon change was performed; only `doctor` (read-only) was run.
- **Fresh HOME:** `/tmp/muse-live-accept/fresh-home` was created at `2026-12-08T17:36:52Z` with
  `mkdir -p`, and `ls -A` returned zero entries immediately before the run (`17:49:38Z`). The run
  created the entire state tree under it.

## 3. The exact command and environment

```sh
env -i HOME=/tmp/muse-live-accept/fresh-home \
  /tmp/muse-live-accept/dist/release/muse-tui --headless --prompt "hello Muse"
```

The `env -i` list is exactly one entry: `HOME=/tmp/muse-live-accept/fresh-home`. No `PATH`, no
`TERM`, no `XDG_*`, no `MUSE_*` (in particular no `MUSE_LINK_TRANSPORT`). The binary is named by an
absolute path.

**On "NO flags":** `--headless` and `--prompt` are the mode selectors that make a transcript
possible (`main.go:296` prints it only in headless mode). No transport, endpoint, core, or state
flag was passed: there is no `--mock`, `--real`, `--transport`, `--endpoint`, `--core`, or
`--state-dir`. The transport is therefore decided by `transportFor(false, false)`, which returns
`"service"` (`muse-tui/main.go:611-619`). A literal zero-argument launch opens the TUI and cannot
produce this transcript, so "no flags" is read here as "no transport or path flags — flagless means
the service socket".

## 4. The transcript, verbatim

stdout (`/tmp/muse-live-accept/run-1/stdout.txt`):

```
core log: on disk: /tmp/muse-live-accept/fresh-home/.local/state/muse-for-linux/logs/core-20261208T175007Z-962765.log · keeping the last 5 runs · 0 B retained
session: aed6f75a-07f9-4db3-a25a-7a2653f887e7
prompt: hello Muse
stopReason: end_turn
reply: Hey Tom. What are we getting into today?
device.health hostname: vici
```

stderr (`/tmp/muse-live-accept/run-1/stderr.txt`):

```
muse-tui: Setup is waiting for your Muse SDK token. The Muse SDK is not installed yet; paste the token in the wizard to finish this step.
```

Exit code `0` (`/tmp/muse-live-accept/run-1/run-meta.txt`: `started_utc=2026-12-08T17:50:04Z`,
`finished_utc=2026-12-08T17:50:19Z`, `exit_code=0`, `timed_out=0`). The core's diagnostic log was
0 bytes; there was no core process left behind (`ps` showed none after the run).

The stderr line is the provisioning journal's non-fatal P3 notice: `provision.json` in the fresh
HOME records P1/P2 `done`, P3 `blocked` (`waiting for the SDK token`), P4–P7 pending. The turn
still completed because the service transport does not use the SDK token. It is recorded here as
observed, not as a failure of this acceptance.

## 5. Evidence that this was LIVE, not mock

The reply is unlabelled and the mock store is empty:

- The mock transport labels its replies `[mock link]` (asserted by the acceptance-wall tests, e.g.
  `muse-tui/internal/lifecycle/acceptance_wall_test.go:226`); this reply carries no such label.
- `~/.local/state/muse-for-linux/mock` inside the fresh HOME contains **0 entries** after the run
  (`find ... -mindepth 1 | wc -l` → `0`). A mock turn would have written its store there.
- The daemon journal records the forward during the run window. At
  `2026-12-08T12:50:08-05:00` (= `17:50:08Z`) it logged:

  ```
  2026-12-08 12:50:08,058 INFO musegadget.service: forwarding a 10-character message to the Muse
  ```

  The prompt `hello Muse` is exactly 10 characters, and the entry falls inside the run's
  15-second window (`17:50:04Z`–`17:50:19Z`). This is corroboration from the service side; the
  primary evidence is the transcript above.

`device.health hostname: vici` is the hostname this machine reports (`hostname` → `vici`). The
headless transcript prints the hostname, not the full health JSON; no fuller payload is claimed
here.

## 6. Evidence that the transport was the service socket

1. The argv contains no transport flag (see §3).
2. `transportFor(false, false)` returns `"service"`; the repository test that pins this passes on
   the measured tree: `go test ./ -run TestFlaglessTransportIsTheServiceSocket -v` →
   `PASS`, rc=0, measured `2026-12-08T17:55:48Z` (start and end), log at
   `/tmp/muse-live-accept/flagless-test.log`.
3. `env -i` removes `MUSE_LINK_TRANSPORT` and every other environment variable.
4. The musegadget service journal shows the 10-character message forward at `17:50:08Z` (§5).
5. The mock store is empty and the reply is not labelled mock (§5).

No `--real`, no `--endpoint`, and no `--core` was used. The direct-Link fallback was not involved.

## 7. Reproduction steps

Run these on the paired machine (`vici`), from the measured tree, with the service active:

```sh
# 1. The measured commit
cd /home/bitnom/.herdr/worktrees/muse-for-linux/lane-live-accept
git rev-parse HEAD                      # 5030e786e59159243d5998843ff9d376255c5a5f

# 2. Build the release tree outside the worktree
cd muse-tui
go run ./cmd/release -out /tmp/muse-live-accept/dist/release

# 3. A fresh, empty HOME
rm -rf /tmp/muse-live-accept/fresh-home
mkdir -p /tmp/muse-live-accept/fresh-home

# 4. The acceptance run: no environment but HOME, no transport flags
env -i HOME=/tmp/muse-live-accept/fresh-home \
  /tmp/muse-live-accept/dist/release/muse-tui --headless --prompt "hello Muse"
```

Expected: a minted session UUID, `stopReason: end_turn`, an unlabelled real Muse reply,
`device.health hostname: vici`, and exit 0. A mock run instead prints a `[mock link]` label and
writes its store under the fresh HOME.

## 8. What this does not claim

- This is evidence about the paired gadget on `vici`. It is **not** a compatibility claim for any
  other device. Pairing was the operator's; no lane paired anything.
- It proves one live turn in one clean-environment run on the measured commit. It does not prove
  long-run stability, reconnect behaviour, or the direct-Link (`--transport real`) path.
- The provisioning SDK-token notice on stderr was observed and recorded, not fixed. It did not
  prevent the live turn.

## 9. Evidence files

Raw files were kept under `/tmp/muse-live-accept/` (ephemeral):

- `build.log` — the release build output quoted in §1
- `preflight.txt` — socket, service and fresh-home facts quoted in §2
- `run-1/stdout.txt`, `run-1/stderr.txt`, `run-1/run-meta.txt` — the transcript quoted in §4
- `run-1/core-cmdline.txt` — the first child captured during the run, which was the core's
  `--version` handshake probe, not the serving process; the serving transport is established by
  §6 instead
- `flagless-test.log` — the flagless-transport test quoted in §6

Generated by lane `muse-live-accept` for bead `swarm-l47d.3`, `2026-12-08T17:57Z`, measured on
commit `5030e786e59159243d5998843ff9d376255c5a5f`.
