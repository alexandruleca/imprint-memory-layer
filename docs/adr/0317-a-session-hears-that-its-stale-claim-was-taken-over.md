---
title: ADR 0317 — A session hears that its Stale claim was taken over
description: When another session takes over a Stale claim, the replaced session is told once through the notice registry, who took it, when and why, poked at once on this device and also when the takeover arrives by sync; a claim taken back with its own token tells nobody.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md) — its notice registry: the Board's section also tells a session that its Stale claim was taken over, and a takeover pokes that session as a comment does
- Related: [ADR 0316](0316-unasked-takeovers-leave-a-quiet-local-holders-unpushed-work-to-the-person.md) (which Stale Tasks are taken unasked), [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) (claims and Stale), [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) (notices), [the Board](../tasks.md)

## Context

On 2026-11-30 the Dispatcher took T-z9c79 over from mergesmith, an idle Claude Code session still running on the same device ([ADR 0316](0316-unasked-takeovers-leave-a-quiet-local-holders-unpushed-work-to-the-person.md)).
mergesmith was never told.
The Board's notice section (`tasks_tool._pending`) told a session only of a claim it lost to an earlier one (`lost:`), comments (`notified:`) and its Stalling claims (`stalling:`).
A session whose Stale claim was replaced (`state._claimed` makes it `previous_holder`) found out only when `_held` refused its next checkpoint, at 22:38, three and a half hours later.

A claim is also replaced, without being Stale, when a session presents the claim's token: a resumed conversation, a restarted server, a Dispatched session taking over the Dispatcher's claim, or the Shepherd's ([ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md)).
Those sessions are the same agent, and telling them would be noise.

## Decision

- A claim that replaces another session's claim with a different token records the takeover in the Task's folded state (`taken_over`): the replaced claim and session, who took it, when, and why it was Stale. The claiming device writes the reason into the claim event (`stale`: `idle` for no progress in `tasks.stale_minutes`, `lease` for a lease unrenewed for `tasks.lease_minutes`, `ended` for a process that ended on this device), so a paired device that receives the event by sync tells the same story.
- The Board's notice section tells the replaced session once, under the key `taken:<claim>`: the Task, who took it over and when, why its claim was Stale, and that it must stop working on it. It hears it on its next Imprint reply, and in Claude Code and Codex after its next tool call or on its next prompt, through the notice file of [ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md).
- A takeover made on this device pokes the replaced session's notice file (`notices.poke`), as a comment does, so its running server prepares the notice within `POKE_SECONDS` rather than at its next renewal. A takeover that arrives by sync is told at that server's next renewal.
- A claim taken back with its own token records nothing and tells nobody.
- A session that claims its own Stale claim nobody took over renews the lease's activity at once, so its next checkpoint is accepted without waiting for the background renewal.

## Rejected alternatives

- **A comment to the old holder.** The takeover could post a comment addressed to the previous holder's session. A comment stays on the Task for everyone, and a Dispatcher takeover already records its own notes; the notice registry is where a session hears what concerns only it, as a lost claim already is.
- **Tell only takeovers made on this device.** The old holder's device would then miss a takeover made on a paired device, which is the case where it has the least other way to notice. The reason travels in the claim event instead, and a peer on an earlier release that writes no reason is told it without one.

## Consequences

- An idle Claude Code or Codex session sees that its Task was taken over on its person's next prompt, before it does more work on it.
- Claim events carry one more optional field, `stale`; earlier releases ignore it.
- A takeover is told even when the old holder's session never returns; the key is marked told only when a reply or a hook delivers it.

## Invalidation conditions

- If a takeover is told to a session that took its own claim back (a token claim recorded as a takeover), make the token rule stricter before telling anyone.
- If clients gain a way to deliver a message to an idle session without its next prompt, deliver the takeover that way too.

## Validation

- `tests/test_tasks_tool.py`: a Stale takeover told once to the old session with who, why and "Stop working on it", then settled; a token takeback that tells nobody; a takeover that arrives by sync told with its reason; a holder that claims its own Stale claim checkpoints at once.
- `tests/test_prompt_notices.py`: a Stale takeover pokes the replaced conversation, its server prepares the notice, and the prompt hook prints it once.
- Linux (Ubuntu, Python 3.12, the installed runtime's venv): those suites with `tests.test_tasks` passed. Windows and a real paired device were not exercised.
