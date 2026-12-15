---
title: Notes
description: The person's own notes, how they become searchable, where they are filed, and what the local model does with them.
---

A **Note** is a document you write in Istaryo.
It keeps your exact words on your device, and Istaryo keeps a copy of it that search, Chat and your agents can find.

A Note is not a memory, and has nothing to do with the *note journal*, the safety copy of stored memories ([ADR 0399](adr/0399-stored-notes-are-journaled-outside-qdrant.md)).
[ADR 0441](adr/0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) records why Notes work as they do.

Open **Notes** under Imprint in the dashboard, or on Home, in the simple dashboard and the advanced one.
Your notes are listed on the left, newest first, with the one that is open beside them.
[The page](dashboard.md#notes) describes its controls, and the [API](api.md#notes) is what it uses.

## Writing

- There is no Save button. What you type is saved less than a second after you stop, every few seconds while you write, and when you leave or close the page. If the save fails, the page says so and tries again by itself. Closing or reloading the dashboard before it succeeds asks you first, whichever page is open. Quitting the desktop app does not ask.
- Saves less than ten minutes apart count as one sitting, for at most an hour. Istaryo keeps the text each sitting started from.
- When more than half of the longest text of a sitting is gone, that text is kept too, whether one save deleted it or many. An accidental paste over everything can be undone later.
- The last ten versions of a Note can be read and restored. Restoring one keeps the text it replaces.
- A Note changed in another window takes those changes while you have typed nothing yourself. When both windows changed the text, the text you are typing stays in the Note, even where the changes were in different paragraphs; the other text becomes a version, and the Note says so. The same goes for the title.
- A deleted Note goes to the Trash and leaves search. It can be restored for 30 days, then it is gone, and its words are overwritten in the file.

## Asking Echo

Say "take a note" to [Echo](live-voice.md), or write it in Chat, followed by what to write down.
Echo saves your words as a new Note and says its title back.
It goes to the workspace of the conversation, and is filed and searchable like any other.

Echo cannot change or delete a Note, its own included ([ADR 0443](adr/0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md)).
What it misheard you correct on the page.

Keep it short:

- Hands-free, Echo takes a short pause for the end, and saves what it heard until then. Hold the button to talk when you need to think in between.
- One turn of speech holds about 30 seconds.
- In Chat, paste a text longer than about 2,000 characters on the Notes page instead: Echo would have to write it out again.

The [small voice model](live-voice.md) cannot take notes.

## What others can see

Only your dashboard can read or change a Note, and it needs the secret that the desktop app or `istaryo ui open` gives it.
There is no tool for agents to do so, and Chat and Echo can only add one.

What agents, search and Chat find is the **searchable copy**, the source `note/<id>`.
It is replaced a few seconds after each save, with [secrets hidden](redaction.md) like every other memory.

## Where a Note is filed

A new Note goes to the project `notes`, unless you pick another.
About 20 seconds after you stop writing, Istaryo looks at which project it is about:

- **A clear match moves the Note by itself.** It names one project's folder, or one project's distinctive name at least twice and no other's. The Note says where it went and why, and you can undo it. `organize.auto_move` turns these moves off.
- **A weaker match is a suggestion**, which you take or decline on the Note.
- **A project you picked stays**, on your paired devices as well once they have synced. So does a Note whose move you undid.

This happens whether or not Organize runs in the background.
When [Organize](dashboard.md#organize) runs, it looks at Notes too, with the local model's help, and what it finds is a suggestion.
A Note also follows `istaryo move`.

## The local model

All of this uses the local model only, whichever provider Chat uses, and the model reads the Note with its secrets hidden.
Nothing here downloads the model: without it, a Note is called by its first line, and the buttons are not offered.

- **Title.** A Note you leave untitled gets one. A title you typed is never replaced. When the model gives no usable title after a few tries, the first line stays the title.
- **Summarize** writes a short summary beside the text. It takes up to 12,000 characters.
- **Tidy up** fixes punctuation, capitals, paragraphs and false starts, up to 40,000 characters. Your words before it are kept as a version, and **Bring back my words** returns to them. **Stop** leaves the Note as it was, after the part the model is at. If the model drops something it should have kept, your Note is left as it was.

## Where it is stored

`person_notes.sqlite3` in the data folder for the default workspace, `person_notes_<workspace>.sqlite3` for another, readable by your account only.
Deleting a workspace deletes its Notes.
Notes do not sync between devices yet.
