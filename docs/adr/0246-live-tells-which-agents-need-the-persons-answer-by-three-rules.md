---
title: ADR 0246 — Live tells which agents need the person's answer, by three rules
description: A running session needs the person's answer when a choice question is pending, when its turn ended on a question, or when a call its client usually asks to approve has had no result for a minute; Live sorts those first with what they ask, and the orb, the tray and the Needs-you list count them.
---

- Status: Accepted
- Date: 2026-11-28
- Amends: [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) — its states (working, waiting for you, idle): a fourth, needs your answer, sorted first and counted
- Related: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (the Needs-you list, which reads this state), [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) (the trail behind it)

## Context

The owner wants to "see if I need to answer something" (2026-11-28). Live ([ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)) had three states: working, waiting for you (for 15 minutes after a turn ends) and idle. A pending AskUserQuestion counted as waiting.
- A turn that ended by asking the person something looked like any finished turn, and went idle after 15 minutes.
- A permission prompt cannot be told apart in a transcript: Live only said "No result for a while: it may be waiting for your approval".

The Needs-you list ([ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md)) already read a `needs_answer` state from Live, though Live never reported one.

## Decision

A running session needs the person's answer by any of three rules, read from its transcript without a model ([`agents_live.py`](../../imprint/agents_live.py), [`live_transcripts.py`](../../imprint/live_transcripts.py)). The owner accepted them in the grill's second round:

1. **A pending choice question.** Claude Code's AskUserQuestion or ExitPlanMode, or Codex's request_user_input, without an answer yet. Live shows the question and its options, and "Answer it in its terminal": a dashboard message cannot close that dialog.
2. **A turn that ended on a question.** The agent's last message of the turn ends by asking something. Live shows "Asked you something" with the question quoted as its last sentence. It lasts until the person prompts again, not just 15 minutes.
3. **A call that usually needs approval, with no result for a minute.** A shell command, an edit or a web fetch. Live shows "May be waiting for your permission in its terminal", with the call.

Such a session is in the state `needs_answer`, with the question and since when. On the page:
- Live sorts these sessions first and counts them ("need your answer").
- `/api/agents/waiting`, which the orb and the tray count, includes them with their question.
- The Needs-you list on Home shows them.

Questions and options are redacted and cut at 300 characters.

## Rejected alternatives

- **Asking a model whether the agent waits for the person.** Live calls no model (ADR 0233), and the three rules cover the cases the owner named.
- **Treating every finished turn as needing an answer.** Most turns end with a report, not a question. "Waiting for you" stays for those.
- **Detecting permission prompts exactly.** Neither client records a pending permission prompt in its transcript. The minute-long silence of a call that usually needs approval is the closest signal, so the wording says "may".

## Consequences

- Long-running shell commands, a test suite for example, read as "may be waiting for your permission" after a minute. The wording says so, and the trail shows the call ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)).
- A session whose turn ended on a rhetorical question shows as needing an answer until the person prompts it again.
- The orb's and tray's count of agents waiting for the person now includes those that need an answer.

## Invalidation conditions

- If Claude Code or Codex record pending permission prompts in their transcripts, rule 3 should read them instead of the minute's silence.
- If people find rule 2 too eager, it needs a narrower test or a way to dismiss one question.

## Validation

- `tests/test_agents_live.py` NeedsAnswerTests:
  - a choice question with options, and a plan to approve;
  - a turn that ended on a question, until answered;
  - which messages end by asking, with redaction;
  - an edit without a result after a minute, while a read stays working;
  - Codex's request_user_input and last message.
- `tests/test_agents_live.py`, the sorting and the waiting count.
- `imprint/ui/tests/live.spec.ts`: the count, the order, and the question, options and hint on the cards.
- Windows 11 (Python 3.13): 67 tests OK across the Live, Needs-you, message and session suites. Browser: 12 passed on a fresh build.
- Not checked: the desktop app's orb and tray with a real waiting agent.
