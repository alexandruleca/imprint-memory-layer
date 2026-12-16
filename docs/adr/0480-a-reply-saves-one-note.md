---
title: ADR 0480 — A reply saves one Note
description: After take_note has saved a Note, any other take_note call in the same Chat or voice reply is refused, and the person asks again for the next one.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0443](0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md) — its "Once per reply": a different `take_note` call is refused too, once one has worked
- Related: [ADR 0160](0160-chat-search-filters-are-hints-and-repeated-reads-are-not-run-again.md) (repeated calls), [ADR 0479](0479-a-note-echo-took-says-so-on-the-page-and-beside-its-searchable-text.md) (the mark on such a Note)

## Context

`take_note` stopped the same call made twice, but a call with another title or text was a new Note.
In the review of [ADR 0443](0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md) a scripted model wrote 40 different ones in one reply.
Text that Chat or Echo reads while answering could bring a model to do the same.

How many one reply may save was a Question on the Board (Task T-arrw6): one, two or any number.
The answer recorded there is one, with the next Note asked for in a new message.
An agent that works the Board for Alex gave it.

## Decision

**A reply saves at most one Note.**
`take_note` is marked `single` on the `Tool` registry: after one call has worked, the chat loop refuses any other in that reply, in Chat and in voice ([`chat._repeated`](../../imprint/chat.py)).

- The refusal tells the model that nothing else was saved and that the person can ask again for the next. The tool's description and the instructions say the same beforehand.
- The same call again is still called a repeat, as before.
- A call that failed takes no place: it can be corrected or, after a breakdown, tried again.
- A refusal is no progress, so a model that goes on asking ends the research. The answer written then hears once that the rest was not saved, however many there were.
- The next reply starts fresh. The other tools keep their rules.

## Rejected alternatives

- **No limit.** One message could fill the Notes page, and with it what every agent and paired device finds.
- **Two.** It allows "take two notes", and still makes the person look for a Note they did not hear named. Echo says one title back.
- **A limit for each conversation or hour.** It would refuse a person who takes many notes in a row, each one asked for.

## Consequences

- "Take two notes: …" saves the first, and Echo has to say so. The second takes another message.
- A model may put two things into one Note instead. Nothing stops that, and no words are lost by it.
- The limit does not show that the person asked for the one Note that is saved.

## Invalidation conditions

- If people often ask for several notes in one message and repeat themselves for the rest, allow a small number and have Echo name each one.
- If single Notes nobody asked for turn up, the limit is not enough: ask before saving.

## Validation

- `tests/test_echo_notes.py` runs scripted replies through the chat loop, by voice and in Chat: five different notes in one batch and three across rounds, a repeat after a refusal, a missing title and a locked database before the save that works, ten more notes a round until research ends, and the next reply. It counts the stored Notes each time.
- Not run: the real local model with the new wording, which only tells it beforehand what the loop enforces.
