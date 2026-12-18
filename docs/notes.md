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

- There is no Save button.
  What you type is saved less than a second after you stop, every few seconds while you write, and when you leave or close the page.
  If the save fails, the page says why and tries again by itself where that can help.
  If the answer to the first save gets lost, trying again keeps one note, including what you typed while waiting.
  Until it succeeds, the list marks the note "Not saved", and the page opens on it when you come back.
  On a phone, **Back** keeps that row in the list even if another window moved the note to the Trash.
  Open the row and choose **Restore** to save your words.
- Closing or reloading the dashboard with a failed save asks you first, whichever page is open.
  If you stay after an update, the dashboard waits for you to reload it once you have saved your work.
  Quitting the desktop app does not ask.
- Saves less than ten minutes apart count as one sitting, for at most an hour. Istaryo keeps the text each sitting started from.
- When more than half of the longest text of a sitting is gone, that text is kept too, whether one save deleted it or many. An accidental paste over everything can be undone later.
- The last ten versions of a Note can be read and restored. Restoring one keeps the text it replaces.
- A Note changed in another window takes those changes while you have typed nothing yourself.
  When both windows changed the text, the text you are typing stays in the Note, even where the changes were in different paragraphs.
  The other text becomes a version, and the Note says so.
  The same goes for the title.
  If you close the page before it can read the other window's changes, that window's words stay in the Note.
  Find the words from your last save in **Versions**, marked **from another window or device**.
- A deleted Note goes to the Trash and leaves search. It can be restored for 30 days, then it is gone, and its words are overwritten in the file.

## Dictating

Place the cursor in a Note and choose **Start dictation**, the round microphone under the text.
The microphone beside the [Chat](dashboard.md#chat) message box works the same way.
Use the desktop app or open the dashboard with `istaryo ui open`.

1. If the speech model is missing, choose **Download Eek Whisper** to install it.
   The download needs about 787 MiB and [access to Eek Whisper](live-voice.md#dictation-in-notes-and-chat).
   The dashboard reports progress from the bytes received.
   Once it says the model is ready, start dictation again.
2. Allow microphone access when asked.
   If the system refuses it, choose **Open microphone settings**, [allow it there](live-voice.md#microphone-permissions-and-recovery) and start again.
   Dictation uses the input chosen in Voice settings.
   Stop an active recording or Echo conversation first.
3. Speak in Romanian or English.
   Pause for each phrase to appear at the cursor.
   You can type or move the cursor while you speak and continue past 30 seconds.
4. Choose **Stop dictation** and wait for the last words before leaving the editor.
   Leaving while listening discards words still being recognized.

Recognition runs locally and keeps audio only in memory.
The Note saves the text as you type.
In Chat you can edit the words before you press **Send**.
[ADR 0462](adr/0462-dictation-writes-at-the-cursor.md) records how phrases cross the 30-second limit.

## Asking Echo

Say "take a note" to [Echo](live-voice.md), or write it in Chat, followed by what to write down.
Echo saves your words as a new Note and says its title back.
It goes to the workspace of the conversation, and is filed and searchable like any other.

A note Echo took is marked **Taken by Echo** in the list, when it is open and in the Trash, whatever you change in it.
Agents that find it are told the same, so they don't take what Echo heard for something you typed ([ADR 0479](adr/0479-a-note-echo-took-says-so-on-the-page-and-beside-its-searchable-text.md)).
Notes Echo took before this get the mark by themselves.

Echo saves one note per reply.
If you ask for two at once, it saves the first and says so; ask again for the next ([ADR 0480](adr/0480-a-reply-saves-one-note.md)).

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
Each part of it carries who made the Note, you or Echo.
A paired device that gets these copies but not your Notes shows the mark on an older copy only after the Note's text changes.
If the searchable copy disappears, Istaryo makes it again after two checks at least an hour apart, even if you restarted Istaryo in between ([ADR 0458](adr/0458-the-keeper-remembers-when-a-notes-searchable-copy-went-missing.md)).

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

[`person_notes.py`](../imprint/person_notes.py) keeps the Notes, and search and agents find each one's redacted copy as the source `note/<id>`.
While a Note is open, the page keeps its words in [`note-draft.ts`](../imprint/ui/src/lib/note-draft.ts), outside its components, and saves them against a revision.
`person_notes.sqlite3` in the data folder for the default workspace, `person_notes_<workspace>.sqlite3` for another, readable by your account only.
Deleting a workspace deletes its Notes.

## On your other devices

Your Notes travel between [paired devices](sync.md#automatic-sync-between-paired-devices) that share the workspace: the exact words, secrets included, with their versions and the Trash.
They go end-to-end encrypted, so the relay cannot read them, and only to a paired device, never in a one-time `istaryo sync` or a snapshot file.
`sync.notes` turns this off; a device with it off still finds what your Notes say through their searchable copies, which sync like any other memory.
[ADR 0444](adr/0444-notes-sync-by-which-edits-each-device-has-seen.md) records how it works, and [`person_notes_sync.py`](../imprint/person_notes_sync.py) does it.

- **Edited on one device, then on the other.** The newer words replace the older ones. Nothing is kept twice.
- **Edited on both before they synced.** The words edited last stay, and the others become a version marked as written elsewhere, which you can restore.
- **Deleted for good on one device.** It is deleted on the others too, unless you changed or restored it there later. A title the local model gave it there does not keep it. Words the device that deleted it had never seen are not deleted: the Note goes to the Trash instead.
- **The 30 days in the Trash** count from when each device first saw the Note there, and the first device to reach them deletes it everywhere.
