# Testing rules

These are not style preferences. Each one exists because a defect got through, or because a
test told us something untrue for a while. The instance count is named so a reader can tell a
principle from a habit.

## 1. A single sample of a second fact measures the scheduler, not the behaviour

**Three instances so far, all in this space.** `swarm-erj.36` closed `Exited()` on stdout EOF
before the reaper had recorded the wait status, so a crash was described as "stopped answering".
`swarm-erj.39` read `/proc/<pid>/cmdline` during the fork/exec window, where it shows the
parent's argv or nothing at all, and turned that into the permanent verdict "not ours".
`swarm-1hw9` read `DiagnosticsErr()` the instant the stderr ring had a line, while
`io.MultiWriter(ring, sink)` records the error only after `w.Write` returns — so a read in
between saw "not yet failed" and called it "did not fail".

The shape is the same every time: one fact is observed, and a second fact that is true *slightly
later* is inferred from it. The window is a few instructions, so the test fails once in
thousands of loaded runs and passes for ever in isolation.

**The acceptance instrument for this class is not repetition.** Repetition cannot distinguish
before from after here: `swarm-1hw9`'s old code passed 10,100 loaded runs. What works:

1. **A state probe.** Spin on the exact transient — both facts, one still false — and prove it
   exists. `swarm-1hw9` caught its window in 1 of 200 spawns. A rare defect is findable by
   observing the *state* and invisible to observing the *outcome*.
2. **Two mutations failing in opposite directions**, so the assertion binds to both facts
   (the capture must continue *and* the error must be recorded).
3. **An assertion of the property the test's name claims.** `...DoesNotBreakTheClient` now
   writes a marker after the failure and requires it to reach the ring.
4. **Repetition anyway**, but its only claim is "the new shape is not itself flaky".

Corollary for product code: an unreadable observation is not a negative verdict. `ReapUnknown`
keeps the record so the next launch looks again, because "I could not look" must not become
"there was nothing to find".

## 2. Verify the merged tree, never the branch tip

A lane's "11 packages ok" describes a tree that is missing whatever landed after it branched. A
green lane tip and a red merge is not a rare accident — it happened here when a coverage
assertion written against one tree met a lane that had recorded its frames at two tiers.

The rule applies to the leader too: verify at the object, then verify again after the merge, and
treat "the count looked low" as a signal to look rather than a rounding artefact.

## 3. A ratio is not proof; a count is not a claim

Promoted clauses must be proven stable **inside the full parallel suite**, not with `-run`, and
the count must be reported. `-count=20` of one test says nothing about the same test under load,
which is the only mode that breaks them.

## 4. A red proof must be a real mutation of the thing under test

Removing a `Truncate` call that the formatter already makes redundant, or reverting a literal on
a code path that never runs, produces a "red proof" that proves nothing. Two mutations that
SURVIVED are a better report than ten that failed: they say which assertions are load-bearing.
When a proof cannot be produced, say so — a latent defect reported as latent is worth more than
a manufactured failure.

## 5. A ratchet, never an exemption

When a rule cannot hold for every file yet, the exception goes in a named list that (a) reports
debt with its owning bead, (b) **fails if it grows**, and (c) **fails when an entry becomes
satisfiable**, so it can only shrink. The golden directory migration used exactly this and the
list went from 20 entries to empty.

## 6. A gate nobody runs is not a gate

Assertions that live behind a tag nobody types are decoration. Either promote them into the
default suite with a deterministic proof, or name them as debt. `-short` is the escape hatch for
iteration; it is not a second tag.
## 7. The fixture is the usual place a test lies

A test's own arrangements are the most likely thing in it to be wrong, because they are written by
the same person who believes the code is right, and nothing checks them. The failure is not random:
the fixture is written in the SAME vocabulary as the bug, so it agrees with the bug.

Three instances in two days, all caught by a guard rather than a reading:

- A token fixture was **89 characters** because it counted a prefix that the sink does not count.
  The token rule was data (`config.py`'s shape); the fixture was hand-written prose about the rule.
- A resumption assertion compared `StartedAt` — a field a deliberately *blocked* record keeps. The
  assertion agreed with the wrong belief that resumption means "started again".
- A case in the new `DeviceName` guard mapped `exactly6` to a bare `MuseGadget`: **a name-shaped
  expectation inside the test written for the bug about name-shaped values.**

Two habits follow. First, **derive the expectation from the property, not from an example**: if the
rule is "six trailing hex digits", assert the property over a deliberately awkward input set
(empty, separators, the old answer, a valid value, a too-long value) so the guard fails for inputs
nobody thought of — that is precisely how both of the last two were caught. Second, when a fixture
and the code disagree, **suspect the fixture first** and say so in the report; a lane that reports
its own fixture being wrong is a lane whose green means something.

The corollary for reviews: reading a green suite tells you the fixture was satisfied. It does not
tell you the fixture was right, and no amount of repetition will.

## 8. A negative assertion must be enumerated from the code, not from memory

The cousin of rule 7, and it fails the same way. A guard that says "this frame must not contain X" is
only as strong as the list of X's its author thought of — so the list measures the author's
imagination, not the system. Three instances:

- `swarm-utk1`: the kept line was mutated to "nothing was verified" and the guard **passed**, because
  it listed only "not verified" and "not linked". The list now holds seven phrasings and the mutation
  fails by name.
- `.60`: "`p`" and "`l`" were named in copy and unbound; the per-screen keys were right and the
  sentence was wrong, and nothing was looking at the sentence.
- `.62`: claim words were a habit until `claims.go` became the single source, at which point the
  guard could be stated over the vocabulary instead of over remembered strings.

Two shapes that work. **Derive the list from the source** — the vocabulary table, the keymap, the
outcome enum — so a new member is covered the day it is added. Or **assert the mechanism, not the
string**: the mock branch must return the rehearsal outcome before it reads the real one, a mock
frame must be unable to reach the verified glyph, a heartbeat event must not reach the bar-drawing
path. A mechanism assertion survives rewording; a string list does not, and it fails silently — the
guard stays green while the sentence it was written to prevent is printed to a person.

## 9. A bad input is proved by what it STOPS, not by what it leaves empty

The natural way to test a corrupt file, a bad token, an unreadable record is to assert that the
result is empty. That assertion cannot fail in the interesting direction: a zero value is also what
a first run looks like, what a panic-then-recover looks like, and what a bug that skips the work
entirely looks like. It measures the author's belief that nothing happened.

Instance (lifecycle, journal damage): the first version asserted that `Load` on a damaged journal
returns an EMPTY journal. It passes for a damaged record, for a missing record, and for a build
that never loads anything. It became: `Runner.Run` over a damaged journal returns the error BEFORE
any step executes, and the file on disk is BYTE-IDENTICAL afterwards. Its red proof is concrete —
with a "fresh start" mutation the run proceeded to 'step "P1 preflight" has no work wired', which
is a machine quietly re-provisioning over a broken record.

So assert the positive artifact of the failure: a stopped run, an untouched file, a named error
value with its fields, a count of zero *spawns* rather than an absence of output. The same rule
killed the "did the dialog appear" temptation — there is no artifact, so there is no proof, so it
stays named as UNPROVEN rather than asserted by silence.

## 10. A remedy's label and its kind are two facts, and only one of them was tested

Any surface that offers recovery has two things per button: the sentence a person reads and the action
the button performs. A test that asserts the sentence proves only that the sentence was typed.

Instance (found by reading, not by a failing test — the suite was green): the provisioning screen
labelled a remedy "start the install over" for an older and for a damaged record, and wired both to
`provision.DeleteCacheEntry`, which removes one download cache entry and leaves `provisioning.json`
untouched. Pressing it rediscovers the same damage. The label was right; the kind was a different
fact, and nothing compared them.

The third instance of one family in a single week, with `swarm-tugt` (a suffix-less device name that
names nothing) and `swarm-otte` (copy naming a key no screen binds): **a value that looks like the
right thing and names something else**. All three were invisible to a green suite because the suite
checked the wording.

Two shapes that fix it. **Single source**: the label comes from the kind's own catalogue entry, as
claim words come from `claims.go` and outcome sentences from `SentenceFor`, so a call site cannot
invent wording that describes an effect it does not have. **Effect test**: every kind has a test
that PRESSES it and asserts what the sentence promised — the journal archived, the cache entry gone,
everything else byte-identical — plus a scan that fails a hand-typed label at a call site.

The corollary for a screen: when the remedy catalogue and the handler live in different packages,
the catalogue owns both the word and the meaning, and the screen may only choose among them.
## The floor

A test can only certify the property it NAMES, and every property has a neighbour it cannot see. Four guards
in this space passed the thing they were built to catch, each blind in a different direction:

- **Containment is blind to grammar.** A check that the sentence contains the action's label passes a sentence
  nobody can read — `…(record version 0, this build reads 1), or start the install over`, where the `or`
  had nothing to be the alternative of. The neighbour: is it a sentence at all?
- **A fixture is blind to the author** (rule 7) — it agrees with the belief it was written from.
- **A negative assertion is blind to absence** (rules 8 and 9) — a phrase list measures what someone remembered,
  and a zero value is satisfied by everything, including by a bug.
- **The tier invariant is blind to a caller** (`swarm-z4qj`) — a frame recorded at all four tiers is coverage of
  the RECORDING, and six families had no test that drew them.

So treat green as a floor. When a guard is written, write down what it cannot see — the shape check above names
its own limit in its comment (a fact containing a full stop would satisfy it early; the journal's facts are
integers). A guard whose blind spot is written down is a guard; one whose blind spot is assumed away is a
hopefully-placed assertion with a good red proof.
**A red proof's own instrument can lie.** Both of these happened inside one bead (`swarm-lln6`), and
both were caught only by insisting the mutation actually fail:

- The planted orphan was `sleep 30 <stateDir>`, which exits instantly because `sleep` rejects a second
  operand — so the scan found nothing and the clause *passed*. The plant is now
  `sh -c 'sleep 30' <stateDir>`, which survives with the needle in argv. A plant that dies before the
  check is a negative assertion satisfied by absence (rule 9) wearing a mutation's clothes.
- A `git checkout` of the double reverted the uncommitted work it was meant to be proving. Commit before
  mutating, and keep a copy; a red proof that can destroy the thing it proves is an instrument risk.
- The obstruction itself can depend on the thing it is testing: a fake core that ignored `SIGTERM` also exited
  on stdin EOF, so it died when the app died and the clause PASSED with the app's escalation removed
  entirely. It now outlives its input (sleeps forever after the scan loop), and the honest picture appears:
  with the shipped teardown the clause passes and SPENDS the grace (7.97 s against 5.7 s for an ordinary
  quit), and without escalation it fails by naming a hang — *the program did not exit within 30 s* —
  because the app waits forever on a core that will not die. A red proof that passes is a broken
  instrument, not a strong result.
- **A red proof of code you did not write is the one worth having.** A claim like "it goes through the same
  path" can be argued satisfied by READING; only the mutation makes it a fact. In `swarm-z1hj` the demotion
  came free from `Resume`'s existing `trustedUpTo`, so the bead's "demote the same way expiry does" could
  have been closed on inspection — removing the demotion proved it instead.
**A boundary test that reads the boundary cannot notice it moving.** The seven-day/future-tolerance clause asserts
against `VerifiedFutureTolerance` itself (`base.Add(-VerifiedFutureTolerance - time.Nanosecond)`), and the
constant lives beside the check it governs — so changing 60 s to a week keeps every case passing, and a
promise that quietly widened would still look proved. The number a cliff is at belongs IN the clause, or the
clause must assert the constant's value explicitly, so a product edit fails loudly instead of being absorbed.
This is the same shape as reading the builder's PATH to decide what to build for (three environments, one fact)
and as a grep standing in for "has a caller": a test that takes its expectation from the thing under test is
measuring the arrival of its own input.
**Sweep the rule across the file before the bead closes.** A rule discovered by reading one clause is a fact about
that clause, not about the file. `swarm-z1hj`'s tolerance fix exposed the sibling clause in the same test reading
`VerifiedFreshFor` for both sides of the seven-day window — measured: widening the product constant to 30 days
left the test GREEN — so the file's headline promise could move exactly as silently as the one just fixed. The
clause that stayed honest was the one rewritten an hour earlier, which is the tell: the shape you just learned
to look for is the shape to look for everywhere it appears.
**Sharpen it: the test is not "does a clause read a constant" but "does it read the SOURCE OF THE PROMISE it is
asserting".** The sweep that fixed `resume_expiry_test.go`'s two boundaries left four other time values alone
deliberately, and the distinction is the deliverable: "a second ahead (clock slew)" is a literal that means
"plenty inside the tolerance" — coupling it to `VerifiedFutureTolerance` would be the same mistake in reverse,
since the example would move with the boundary it exists to stay inside. Example values may read nothing and be
correct; a boundary must be written down. Sweeping a rule means deciding that for each site, not matching text.

## The field nobody fills (the floor's fifth instance, 2026-12-03)

Five defects in one screen, found in one evening by launching the app rather than by reading a test, were
all the same shape: **a fact exists, is read somewhere, and the renderer reads a field that only one path
fills.** `swarm-ch33`: `Paired` was filled only inside `if d.read` on the Devices status, so before that
read settled the bar had the launch's value and the wizard had the zero value — one field, two answers.
`swarm-jrzb`: transport was compared to the literal string `"real"`, so the service socket (the flagless
default since `.45`) could never be live. `swarm-bl5y`: the readiness frame read `m.provJournal`, which
only the provision screen's own path assigns, so on a machine whose record says `P3 blocked` it waited
indefinitely anyway. `swarm-xnpp` is the same field again, wired.

**The guards all passed, and they were not wrong — they were answered.** Each test constructed the journal,
the status or the facts it passed in, so it proved *the frame reads its input correctly* and never asked
whether the app fills that input. That is the floor rule in its most productive form: *a guard inherits the
blindness of what it measures.* A guard that builds the world proves the part it built.

Two habits follow, and they are cheap:

- **A guard must take its input from the same place the app takes it.** Write the record to a temp root and
  construct the model against that root; read the launch's own flag table; let the header and the wizard
  both answer and assert they *agree*. If a test supplies the fact, it has already excused the code that
  was supposed to supply it.
- **Ask of every field a screen reads: which paths assign it?** One writer is a design; two writers are a
  race between them; a writer that runs only inside one branch is a zero value wearing a fact's name. The
  answer is one read of the record per launch, derived from everywhere — the discipline `linkFacts()` and
  `blockedStep()` now share.

## Merge before you measure (2026-12-03)

A defect measured on a stale branch can be a defect that no longer exists. `swarm-anau` filed
`swarm-4o3a` — `openWizard(Register)` drawing a frame from an unloaded journal, 0/7 against a root
holding 1/7 — on a tree based on the merge point before `swarm-xnpp` landed. Merging main brought the
fix; the clause went **green unmodified**; the bead closed as a duplicate, and the clause was promoted
rather than deleted so it now guards the wiring that fixed it.

The order is **merge, then measure, then file.** Merging before committing is not the same discipline
as merging before measuring — the second is the one that decides whether the thing you are looking at
can still happen. The cost of getting it wrong is a duplicate bead plus a retraction, paid by whoever
reads the board later.

Two sibling lessons from the same bead, both about instruments that lie:

- **A negative control must assert the right fact.** The first control asserted an empty state root
  yields an empty document; it yields a *fresh* document claiming `S0`. The clause failed for the
  right reason while naming the wrong fact — which is only survivable because the failure message was
  read carefully instead of being taken as a pass or a flake.
- **A mutation that does not compile is not a red proof.** Two mutation attempts were run from inside
  the package directory, so `go test` reported "setup failed" rather than a failing assertion. That is
  a build error wearing a red proof's clothes: it proves the code does not compile, not that the
  property is measured.
