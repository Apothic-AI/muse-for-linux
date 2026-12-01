# The managed-core seam (.35 ↔ .73)

Two beads touch the same directory from opposite sides:

| Bead | Side | Lane | Owns |
|---|---|---|---|
| `swarm-erj.35` | **reader** | `muse-replica-shell` | resolve a core, validate it, spawn it with argv |
| `swarm-erj.73` | **writer** | `muse-lifecycle-design` | install a version, flip `current`, roll back, collect garbage |

This file exists because both were being designed in parallel, and the last time two lanes
defined one seam in parallel (`swarm-erj.34`'s transport vocabulary vs `swarm-erj.44`'s factory)
both sides were green and the seam was dead: a live run died in 0.3 s behind a passing suite.
So the contract is written once, here, and both lanes implement to it. Either lane may object
with a reason; neither may quietly diverge.

## The directory

```
<app root>/core/                 # the .41 app root: one XDG category, 0700
  <version>-<sha8>/              # one install, never modified after it is written
    manifest.json
    …the artifact's own tree…
  current   -> <version>-<sha8>
  previous  -> <version>-<sha8>
```

- `<version>` is `muse_core.version.__version__` — the single literal (`swarm-erj.37`).
- `<sha8>` is the first 8 hex characters of the manifest's `source_commit` — the code, not
  the build. A rebuilt wheel is not byte-reproducible, so `artifact_sha256` identifies one
  build; naming a directory after it would give one commit several directories. When the
  build ran outside a git tree (no `source_commit`) the fallback is the first 8 of
  `artifact_sha256`. `source_commit` carries a `-dirty` suffix when the tree was modified,
  because that artifact is not that commit.
- The name is exactly `<version>-<sha8>`. No other spelling, no `latest`, no timestamp.
- Versions are written **complete, then flipped**: stage into a temp directory inside
  `core/`, verify it, rename into place, then repoint `current`. An interrupted install
  therefore leaves `current` pointing at a working core, never at a half-written one.

## The manifest

`manifest.json` is written by `muse-core/scripts/build_artifact.py` (`swarm-erj.42`) and is
the only metadata either side trusts. Keys the reader may use:

```
version, artifact, artifact_sha256, source_commit, core_protocol, requires_python,
dependencies, builder
```

(`dependencies` is the builder's key for the wheel's `Requires-Dist` lines; this document
said `requires_dist` until `swarm-erj.73` checked the builder and was right.)

The reader reads `current/manifest.json`; it does not enumerate version directories in order
to guess which one is current, and it does not re-derive metadata it can read.

## The handshake

A candidate is a working core if and only if running its own entry point with `--version`
exits 0 and prints:

```
muse-core <version> protocol <int>
```

That string is defined by `swarm-erj.37`, asserted end-to-end by `swarm-erj.42` from an
installed wheel, and is the *only* acceptance both sides use. A directory whose `--version`
disagrees with its own `manifest.json` is not a candidate; it is a reported fault.

## Who does what

**Writer (.73)** — installs, flips, rolls back, collects garbage. It never decides how a core
is spawned and never writes spawn arguments. Invariants:

- write-then-flip, never in place;
- `rollback` is one motion that repoints `current` at `previous`; afterwards both links
  name the rolled-back-to version, so the replaced version is referenced by neither — which
  is why the retention rule below exists rather than a second rollback direction;
- GC never removes the directory `current` or `previous` points at, even when it is the
  oldest, **and it also retains the newest unreferenced version**. Without that last clause
  a rollback is the exact moment the artifact it rolled back from disappears, and the
  operator loses the ability to compare or return by hand;
- a version that fails the handshake never becomes `current`;
- how many versions are retained is the writer's decision, stated in its own UI.

**Reader (.35)** — resolves in the documented order (bundled, then managed, then explicit
override), validates with the handshake, spawns with explicit argv and an allowlisted child
environment. It never creates, flips, repairs or deletes anything under `core/`, and an
explicit `--core` never silently downgrades to a lower tier.

- `core/current` missing, dangling, or failing the handshake is **one sentence per cause**,
  naming the path it tried, then the next tier is considered — except for an explicit
  override, which fails loudly instead of falling through.
- The reader must work when `core/` does not exist at all: a development checkout is a
  legitimate state, not an error.

## What neither side may do

- Neither may invent a second layout, a second manifest shape, or a second handshake.
- Neither may treat "the directory exists" as "the core works".
- Neither may report success from a status field; both report the path and the `--version`
  line they actually observed.
