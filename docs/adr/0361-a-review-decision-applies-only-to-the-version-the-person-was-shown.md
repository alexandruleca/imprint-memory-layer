---
title: ADR 0361 — A review decision applies only to the version the person was shown
description: Approving or restoring a core memory and moving a source Organize proposed name the version the dashboard showed; the API applies the decision only to that version and otherwise answers with the version held, which the page shows for a new decision.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0129](0129-core-memories-are-user-approved-and-start-every-session.md) (only the person's approval makes a core memory active), [ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md) (Organize drafts and revises guidelines), [ADR 0134](0134-placement-rules-and-organize-proposals-sync.md) (Organize's proposals sync), [ADR 0136](0136-review-pages-use-paged-tabs-and-decisions-reopen.md) (review pages decide through a queue of writes), [ADR 0182](0182-the-dashboard-has-a-simple-and-an-advanced-form.md) (Home's review inbox), [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (these writes need the dashboard secret), [API](../api.md), [threat model](../threat-model.md)

## Context

What the person approves can change in place while it is on their screen:

- Organize revises a waiting guideline proposal when new records fit it ([`organize.py`](../../imprint/organize.py), `propose_guidelines`: `core_memories.update(base['id'], text=…, covers=…)`).
  Under [ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md) the device that drafts is often the other device of a pair, so the revision arrives by sync ([ADR 0129](0129-core-memories-are-user-approved-and-start-every-session.md)).
- Organize analyses a pending placement proposal again when its source's text or the candidate projects change, and replaces its project and evidence (`propose_placements`); a paired device's newer proposal replaces it too ([ADR 0134](0134-placement-rules-and-organize-proposals-sync.md)).

The dashboard decided by key alone.
Home's review inbox and the Core memories page approved with `{state: "active"}`, and `PATCH /api/core/{id}` applied it to whatever text was stored by then.
The Organize page and the inbox moved a source with `{origin, source}`, and `POST /api/organize/decide` moved it to the project stored by then.
An approved guideline reaches every agent session's handshake as the person's standing instruction, so the approval must be of the text the person read.
The audit of 2026-12-05 (T-32wn6) found this by reading the code at 088a054b.

## Decision

- **A decision names the version it was made on.** That is the `updated_at` the page showed: of the core memory in `PATCH /api/core/{id}`, of each proposal in `POST /api/organize/decide`'s `items`.
- **The API applies it only to that version.**
  For a core memory, `core_memories.update(…, version=…)` compares the version with the stored one and writes only while the row is still the one it read (`UPDATE … WHERE id=? AND updated_at=?`), so a change that lands between the read and the write is not overwritten either.
  Otherwise nothing changes and the answer is 409 `{error, code: "changed", memory}`, with the version held now.
  For a proposal, `organize.decide` leaves it pending and lists it in `failed` with `code: "changed"`.
- **The dashboard sends the version with every approval, restore and move**, and shows what changed for a new decision:
  - Home's review inbox puts the row back with its new text or project, marked as changed while the person was reading it, and says so in a toast.
  - The Core memories and Organize pages put the row back with the reason, read the list again, and **Retry** decides on the version now shown.
- **Organize revises only the version it read.** A guideline pass that drafts a revision of a waiting proposal writes it with that proposal's version, so a proposal the person approves during the pass keeps the text they approved, and the revision is dropped.
- **What is recorded is what was decided.** Once a move is done, `decide` records the version it decided on, with its project and evidence, so a revision a paired device sends while the source is moving does not replace the record of what was done.
- Other writes name no version: rejecting, retiring and editing, and an undo, which takes back the person's own decision.
  A client that sends no version gets the earlier behaviour; the version is optional in the API.

## Rejected alternatives

- **A hash of the text instead of `updated_at`.**
  It would leave changes beside the text unguarded: a revision also changes the records a guideline covers, and a placement's project is not text.
  `updated_at` is already the version sync compares, and every change stamps it after the last ([`core_memories.py`](../../imprint/core_memories.py), `update`; `organize._stamp`).
  The cost is that any change, also one the page made itself and has not read back yet, makes a decision come back once more; the page reads the list again once the writes it queued have been sent.
- **Require the version on every approval.**
  The undo of a retirement makes a guideline active again, and the page's queue of writes sends it without going through a decision ([`write-queue.ts`](../../imprint/ui/src/lib/write-queue.ts)); it would need the version of its own last write.
  That undo restores what the person had approved and was shown, so it is left unversioned.

## Consequences

- An approval or a move applies to what the person read; a revision that arrives meanwhile is shown to them before anything is decided.
- A decision on a row that changed for any other reason, such as a conflict Organize noted, also comes back once.
- Scripts that call these routes without `updated_at` work as before, without the check.
- The check does not cover the guideline a rewrite replaces: approving the rewrite still retires the guideline stored by then.

## Invalidation conditions

- If `updated_at` stops changing with every change, for example if a field comes to change without a new stamp, the version needs another source, such as a revision counter.
- If an agent or a background job comes to approve on the person's behalf, it must name the version it judged in the same way.
- If false refusals from the page's own writes become common, the page should take the version its writes return instead of waiting for the next read.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:

- `tests/test_core_memories.py`:
  - `test_an_approval_applies_only_to_the_version_it_was_decided_on`: approving with the version shown before a revision answers 409 with `code: "changed"` and the revised text, the proposal stays proposed without `approved_at` and reaches no session; the revised version is then approved; a version that is not a number is 400, an unknown id 404.
  - `test_a_versioned_change_is_not_written_over_a_change_made_after_it_was_read`: a revision written between `update`'s read and its write raises `Changed` and leaves the proposal unapproved.
- `tests/test_organize.py`, `test_a_revision_that_arrives_during_the_move_does_not_replace_the_decision`: a revision imported while the source moves leaves the record accepted with the project it moved to and the evidence decided on; and `test_a_proposal_approved_during_a_pass_keeps_the_text_that_was_approved`: an approval made while the local model drafts a revision keeps the approved text, which alone reaches sessions. Each fails with its guard removed.
- `tests/test_organize.py`, `test_a_move_applies_only_to_the_version_it_was_decided_on`: through the API, a move named with the version before a revision fails with `code: "changed"`, moves nothing and stays pending; a version that is not a number is 400; the revised version moves to its new project.
- Playwright (Chromium, `imprint/ui/tests`):
  - `home-simple.spec.ts`: the inbox sends the version shown with an approval and a move; refused, the row comes back with the new text or project marked as changed, and the next decision sends the new version;
  - `core.spec.ts`: approvals and restores send the version shown, undo sends none, and a refused approval comes back with the new text and its reason, then **Retry** approves the new version;
  - `organize.spec.ts`: a move sends the version shown, and a refused one comes back with its new evidence and its reason, then **Retry** moves the new version.
- The three Python tests fail on dev before this change (`ea0dc4ba`: two failures and one error), and so do the four new Playwright tests and the six whose requests now carry the version (dev's dashboard at `ea0dc4ba` with this change's specs: 10 failed, 27 passed).
- Each guard was removed in turn and the tests caught it: without the check before the write the approval test fails; without the version in the write's condition the concurrent-change test fails; with Organize ignoring the version the move test fails; with the API dropping the version the approval test fails.
- With the change: `core.spec.ts`, `organize.spec.ts` and `home-simple.spec.ts` 37 passed; `tsc --noEmit` and the dashboard's ESLint pass.
- The full suite (`scripts/run-tests.py -j 2`): 3,094 tests, no failures or errors, 10 skipped.
- Not verified: a revision arriving from a real paired device while the page is open, and the desktop app's windows.
