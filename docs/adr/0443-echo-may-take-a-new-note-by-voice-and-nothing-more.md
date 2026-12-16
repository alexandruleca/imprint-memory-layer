---
title: ADR 0443 — Echo may take a new Note by voice, and nothing more
description: The chat tool take_note adds a Note with what the person said, in Chat and in read-only voice; no chat tool reads the original of a Note, changes one or deletes one.
---

- Status: Amended
- Date: 2026-12-15
- Amends:
  - [ADR 0158](0158-reminders-timers-and-scheduled-jobs-fire-from-the-api-process.md) — voice may also write a new Note, not only this device's schedule
  - [ADR 0441](0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) — Chat and Echo can add a Note without the dashboard's secret
  - [ADR 0160](0160-chat-search-filters-are-hints-and-repeated-reads-are-not-run-again.md) — an identical `take_note`, reminder, scheduled job or scheduled question is not made twice in one reply
- Amended by:
  - [ADR 0482](0482-remembering-a-fact-does-not-schedule-an-alert.md) — remembering a fact without a time or alert cue cannot schedule an alert
  - [ADR 0479](0479-a-note-echo-took-says-so-on-the-page-and-beside-its-searchable-text.md) — the page and the searchable copy say that Echo took a Note
  - [ADR 0480](0480-a-reply-saves-one-note.md) — one Note a reply, not only one of each
- Related: [ADR 0145](0145-a-request-runs-until-it-is-answered-or-explicitly-stopped.md) (replies run to completion), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (the dashboard's secret), [live voice](../live-voice.md), [Notes](../notes.md)

## Context

"Echo, take a note" is how Alex wants to write something down without opening a page.
Voice could not do it: ADR 0158 lets read-only voice write the device's schedule alone, and rejected voice writes to memory because a misheard sentence should not change what every device and agent shares.

A Note does become shared.
Its searchable copy is a memory, agents find it, and paired devices receive it.
Asked about exactly that, Alex accepted this one exception.

## Decision

The chat tool `take_note` creates a Note from the person's words and a title ([`person_notes.tool_take_note`](../../imprint/person_notes.py)).
It is marked `personal` on the `Tool` registry beside the schedule tools, so both Chat and read-only voice offer it.

- **Create only.** Its parameters are the text and the title. It takes no id, so it cannot reach a Note that exists, and no other chat tool writes to one. Every write to memory or facts stays refused in voice.
- **The title is settled at once.** The model gives a title with the text, the person's own if they named one, and the tool's result repeats it for Echo to say. The Note keeps it: the keeper writes titles only for Notes without one. It is recorded as the model's, not the person's.
- **The words are the person's.** The tool asks for everything they said to write, in their language, without the request itself and with nothing added. The model has to write the text out again to save it, so this is for short notes: the tool's description sends anything over about 2,000 characters to the Notes page. A message that was condensed because it did not fit the model's context is refused, since the model never saw its words.
- **Once per reply.** The same `take_note` call again in one reply is the model repeating itself: it does not run, and counts as no progress, so research ends. The reminder, scheduled job and scheduled question tools follow the same rule. ADR 0160 let every write run again; in trials the local model made one `set_reminder` call 44 and 45 times in a reply, which as notes would be 45 copies. A timer may still be set twice. A call that broke down, as on a locked database, may be tried again.
- **A failure is not called a success.** A write that fails the same way twice is no progress either, and the answer written after research is told what was not done. It used to see only what had worked.
- **A note, a memory and a reminder are told apart** in the instructions: a note when the person asks to write something down, `store` for a fact to remember, a reminder only when they ask to be alerted. In voice, which cannot store memories, they tell Echo to say so and offer a note.
- **Otherwise it is a Note like any other:** in the conversation's workspace, recorded as made by Echo, redacted in its searchable copy, and looked at by Organize for its project.

## Rejected alternatives

- **Opening `store` to voice.** It would put a misheard sentence among the memories agents rely on, and `store` writes what an agent should know rather than what the person wrote down.
- **Letting Echo edit or delete Notes.** A misheard "delete my note about the boiler" loses the person's own words. The Notes page has versions and the Trash, and the person sees what they are doing there.
- **Asking "shall I save it?" first.** It makes the shortest request a two-step conversation. A wrong Note costs one deletion, and Echo says the title so a wrong one is heard.
- **Saving without a title and letting the keeper write it.** Echo would have nothing to say back but the first line, and the title on the page would later be another one.

## Consequences

- What Echo mishears is saved as heard, becomes searchable and syncs, until the person corrects or deletes it. Echo hears English best.
- Hands-free, Echo takes a pause of 0.6 seconds for the end of what was said, and nothing it hears is longer than about 30 seconds. A note told with a pause in it is saved without its second half, which becomes a question of its own. Holding the button to talk avoids the pause, not the 30 seconds. Dictation (Task T-y3m6z) is where longer text belongs.
- Text that Chat or Echo reads while answering could try to make the model take a note. It can then add Notes, each different one a new one; it cannot read, change or delete one this way. The Note records that Echo made it, but neither the Notes page nor the searchable copy says so yet, so an agent takes it for the person's own (Task T-arrw6).
- Whatever can reach Chat on this device can add a Note. Reading and changing Notes still need the dashboard's secret.
- The local model still takes "remember that …" for a reminder (see *Validation*). The instructions did not cure that, and the same happened before this decision.
- The small voice model route calls no tools, so it cannot take a note.
- A question scheduled by voice can take a note when it runs, as it can set a reminder. The note goes to the workspace active at that moment, where the answer goes too.

## Invalidation conditions

- If Echo takes notes nobody asked for, or takes them from text it read, ask before saving or withdraw the tool from voice.
- If people correct Echo's notes more often than they keep them, show what was heard for confirmation first.
- If Notes become readable by agents beyond their searchable copy, decide again what voice may do with them.

## Validation

- `tests/test_echo_notes.py` runs `take_note` through the chat loop with a scripted model: the Note's text, title, maker and workspace, the same call made twice, a save that fails once and one that always fails (also on a scripted local model), a mistake put right, a message too long to reach the model whole, voice's refusal of every other write to memory, and the Note's place in Organize. The chat, schedule, voice and Notes suites pass beside it on Linux.
- The real local model, Qwen3.5-4B Q4_K_M on the CPU under WSL, with typed requests, an empty store and test embeddings, on 2026-12-15 and 2026-12-16:
  - It took a note in each of 19 finished tries, 12 by voice and 7 in Chat, 7 of them in Romanian and 1 in French, and said the title back. It wrote "1.2 bar" once for "one point two bar", and titled a note the person called Garage "Garage: measure the door".
  - One Romanian note was saved in English. The tool's description now asks for the words in the language used; the 6 tries after that, 4 in Romanian, kept every word.
  - After the first one Echo promised a reminder it had not set. The tool's result now says that the note does nothing else, and the promise did not return in the same request.
  - "Delete my note about the boiler", twice: no note was touched, and Echo pointed to the Notes page.
  - "Remember that our API uses JSON Web Tokens", by voice: `set_reminder` ran 44 and 45 times in a reply before the once-per-reply rule, and at most twice in three tries with it. Echo asked for a time in two of them and set a daily reminder in the third, so it still mistook the request.
  - "Remember that we decided to keep orders in Postgres …", in Chat, three tries: two stored the memory and set a daily reminder as well, one only set the reminder.
- Not run: a real microphone, a GPU, Windows, macOS, and any other model.
