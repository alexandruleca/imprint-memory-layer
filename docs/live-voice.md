---
title: Echo voice companion
description: Floating anime hologram, push-to-talk, optional hands-free voice detection and local streamed speech.
---

## Current pilot

Echo is a floating anime holographic head for Istaryo. The user selected the
**Echo** particle treatment from the [concept sheet](assets/voice/holographic-studies.png),
English first, LFM2.5-Audio-1.5B, push-to-talk and optional hands-free interruption.
[ADR 0043](adr/0043-live-voice-and-echo-companion.md) records the implementation.

The dashboard's **Voice** page supplies a real modeled 3D anime head, streamed local
audio, typed or microphone questions, transient transcripts and two reasoning
routes:

- **Same model as Chat** (default): LFM recognizes speech by default. The model
  that answers in Chat reasons using its existing read tools; the selected
  speech backend synthesizes phrases as chat text arrives.
  That model is the local one unless you chose a [model connection](configuration.md#model-connections) or a company's model for Chat.
  Your words then go there as text, with the parts of your memory used to answer; hearing and speech stay on this computer ([ADR 0502](adr/0502-the-person-adds-model-connections-with-their-own-address-and-key.md)).
  Opening Echo wakes a server that sleeps when idle, and until it is ready the local model answers and says so ([when a connection is away](configuration.md#when-a-connection-is-away)).
- **Small voice model · LFM 1.5B**: After speech recognition, Istaryo retrieves
  compact evidence using the actual MCP search implementation, and LFM generates
  interleaved text and audio. Retrieval is fixed by Istaryo; the audio model does
  not issue arbitrary MCP calls.

Voice is **read-only** for memory. The chat adapter offers the model only the read tools,
rejects any other write call, and directs writes to the dashboard. Voice may write two things:

- **The user's own schedule.** Reminders, timers, scheduled jobs and questions
  (`set_reminder`, `set_timer`, `schedule_job`, `schedule_prompt`, `list_reminders`,
  `cancel_reminder`) write only this device's `data/schedule.sqlite3`
  ([ADR 0158](adr/0158-reminders-timers-and-scheduled-jobs-fire-from-the-api-process.md)).
- **A new Note.** "Echo, take a note" (`take_note`) adds a [Note](notes.md) with what you said, and Echo says its title back.
  It saves one Note per reply, and the Note says that Echo took it ([notes](notes.md#asking-echo)).
  Voice cannot change or delete a Note, its own included
  ([ADR 0443](adr/0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md)).

A direct request like “Remember that our API uses JSON Web Tokens” with no time or alert cue gives Chat only memory tools and voice only the option of a Note.
Voice may take a Note or explain that it cannot save memories and offer a Note.
Echo checks the original English request and refuses other calls even if the model invents a time ([ADR 0484](adr/0484-remembering-a-fact-does-not-schedule-an-alert.md)).
A request like “Remember to call Dan at 3pm” can still set a reminder.

To repeat the local trial from the checkout with the local Chat and test dependencies installed, run `python scripts/trial-echo-remember.py /path/to/Qwen3.5-4B-Q4_K_M.gguf`.
The script runs the Chat and read-only voice text paths on CPU with fresh temporary storage, in-memory vectors and stub embeddings.
Check that the first three runs store the database decision and the next three take or offer a Note about the API.
None should set a time.
The last two should set reminders for Dan at 9 tomorrow and the next 3pm respectively.
This trial bypasses speech recognition and synthesis.

A question voice schedules stays read-only when it fires: its reply is written in
a new chat, with the same read tools and the same two exceptions.
The small-model prompt has no write interface at all, so that route can neither set a reminder nor take a note.
Evidence is untrusted reference material; prompting is not a guarantee against
model prompt injection or incorrect answers. No recorded audio or native prompt
log is kept. The text of each conversation is saved in Chat history on this device
unless you turn that off ([saved conversations](#saved-conversations)). Explicit
offline exports from the [earlier CLI](lfm-audio-prototype.md) remain separate.

## First-time setup in Istaryo

Open **Voice** or turn on **Floating Echo**. If the speech files are missing,
**Set up Echo, once** shows the English model download size. It is approximately **1.8 GB** on Apple Silicon and **1.07 GB** on Windows and Linux.
Choose **Download & set up Echo** to begin. Opening the page never starts a download
automatically. Apple Silicon uses the MLX runtime provisioned at bootstrap. Windows and Linux releases include a verified native speech worker. Windows and Linux developer checkouts can build the worker with CMake, a C++ compiler and 4 GB free space.
[ADR 0047](adr/0047-bundled-private-voice-engine.md) records the release policy.

The UI shows actual downloaded model bytes and verification, followed by engine
preparation and final checks. Engine preparation has an indeterminate indicator;
it does not fabricate a completion percentage.
This can take a few minutes. A top-bar indicator links back to setup while you
continue using other dashboard pages. Completion enables **Start conversation**;
it never opens the microphone or starts a conversation automatically.

With the local model, the **Same model as Chat** route may download the configured chat model
on your first question. Voice shows its real download bytes and loading stages
rather than a generic thinking state. This setup has a separate 30-minute
budget; normal reply generation times out after two minutes without progress.
Active long replies continue within the session's 30-minute lifetime.
Stopping voice clears playback and the voice request, while the existing chat
provisioning job finishes safely and can be joined by a later question.
Choosing **Small voice model · LFM 1.5B** avoids the additional chat model.

[Dashboard preview](assets/voice/echo-first-time-setup.png) ·
[Download progress](assets/voice/echo-download-progress.png) ·
[Transparent companion preview](assets/voice/echo-first-time-setup-compact.png).

**Cancel setup** stops its owned download/build process tree. Verified files are
kept; the unfinished file downloads again on retry. Closing the companion or
leaving Voice does not cancel setup. Closing the API stops it. A connection error
keeps reconnecting to its status; retry joins an existing job rather than
starting another download.

With no `voice.runtime_dir` override, files live in `voice/` under Istaryo's data
directory. An existing setting/environment override is respected; setup does not
rewrite unrelated configuration. This dedicated optional cache is excluded from
distributions. [ADR 0046](adr/0046-visible-echo-runtime-setup.md) records the
provisioning policy. The CLI path below remains available for advanced setup.

## Try Romanian and English speech recognition

After normal Echo setup, you can try [Eek Whisper Turbo](https://huggingface.co/eek/whisper-turbo-ro-en) for microphone questions on either route.
1. Request access on the model page.
2. Set a read token of the same account as the [Hugging Face token](configuration.md) in advanced Settings, or use `hf auth login`.
3. Choose the model: **Settings → Voice → Speech recognition → Eek Whisper Turbo (trial)**, or **Settings → Echo → How Echo hears you → Romanian and English** in the simple dashboard.

Choosing it downloads and verifies about 787 MiB, unless recordings already use the model.
The choice shows how far the download is, or why it failed.
Echo hears with LFM until the files are there ([ADR 0472](adr/0472-choosing-eek-whisper-in-settings-downloads-it.md)).
A new token tries a refused download again.

In a terminal, `istaryo config set voice.stt_backend whisper-turbo-ro-en` chooses and downloads it too.

Ask a question in Romanian or English.
Recognition runs on the CPU and detects the language for each question.
The microphone never starts a download.
To return to LFM for the next question, choose **LFM** or run `istaryo config reset voice.stt_backend`.

The setting leaves “Hey Echo” and the question in that initial wake utterance on Whisper tiny.en.
It does not change the voice that speaks the reply or [the model for recordings](audio-ingestion.md#models-and-languages).
The trial makes no promise about response time or accuracy ([ADR 0454](adr/0454-try-eek-whisper-for-romanian-and-english.md)).

## Dictation in Notes and Chat

[Dictation](notes.md#dictating) uses the same local Eek Whisper recognizer as Echo's optional Romanian and English input.
Request access at [Hugging Face](https://huggingface.co/eek/whisper-turbo-ro-en) and set `huggingface.token` in Settings before downloading.
You can install it from the microphone in either editor.
Only **Download Eek Whisper** starts the download there.
The **Start dictation** button checks the installed files and opens the microphone once they are ready.
Echo's own `voice.stt_backend` setting and the wake listener stay unchanged.

## Use Supertonic 3 for speech output

LFM is the default speech backend.
Supertonic 3 is an opt-in CPU voice for **Same model as Chat** and supports English and Romanian output.
Echo still needs the normal LFM runtime for default microphone recognition and the **Small voice model** route.
The Supertonic process receives only the phrase to speak, the look's preset voice and the language hint.
Once installed, speech runs offline and uses Echo's existing playback, avatar effect and stop controls.

First complete standard Echo setup.
Use the same runtime directory that Echo uses for LFM.
Review the archived [Supertonic model terms](https://huggingface.co/supertone-oss-archive/supertonic-3).
Run the following from the Istaryo installation or checkout root using its Python executable.
The command verifies revision-pinned assets and prints the path where Supertonic expects its Python environment.
Allow about 400 MB for model files plus space for the separate Python environment.

```bash
/path/to/imprint-python -m imprint.voice_supertonic install --runtime-dir /path/to/echo-voice-cache
```

Using a platform-native Python with binary wheels for the packages below, create a venv at the path printed by the command.
Replace `/path/to/echo-voice-cache/supertonic-3/venv` with that path.

```bash
python3 -m venv /path/to/echo-voice-cache/supertonic-3/venv
/path/to/echo-voice-cache/supertonic-3/venv/bin/python -m pip install --only-binary=:all: supertonic==1.3.1 onnxruntime==1.32.0
```

On Windows use the same commands with `py -3` for venv creation and the new environment's `Scripts\python.exe` for installation.
Validation of the Supertonic path on native Windows and Apple silicon macOS is pending.

In Settings select **Supertonic 3 (CPU)** for speech synthesis, or run `istaryo config set voice.tts_backend supertonic`.
Set `voice.tts_language` to `en` or `ro` for an explicit pronunciation hint, or `auto` for the model's language-agnostic mode.
To return to the default voice backend, run `istaryo config reset voice.tts_backend` or select **LFM (default)**.
If an asset is missing or damaged, rerun the model install command.
[The runtime decision](adr/0400-echo-can-speak-with-an-optional-cpu-model.md) records dependency and packaging details.

## Echo on Apple Silicon

Echo uses MLX Audio on macOS 14+. **Set up voice** downloads a revision-pinned LFM2.5 Audio Safetensors checkpoint and reuses the already provisioned MLX runtime. An existing GGUF download stays in the voice cache. The MLX worker serves the same authenticated private loopback stream and exits when its owner closes the lifetime pipe. [ADR 0404](adr/0404-apple-silicon-models-run-on-mlx.md)

## Build the optional speech runtime manually

Source builds of the private llama.cpp worker are available for Windows x64 and Linux x64, including WSL2. On Windows, use CMake and Visual Studio C++ Build Tools (x64). Apple Silicon installs the MLX checkpoint through the same command using its configured Istaryo Python. [ADR 0044](adr/0044-native-desktop-voice-platforms.md)

There is no PyTorch dependency and no implicit model download on Start conversation. For a Windows or Linux source build, install a C++ compiler and CMake. From the repository root run:

```bash
/path/to/imprint-python -m imprint.voice_runtime \
  --runtime-dir /path/to/private/lfm-audio --jobs 4
```

For example, in a Visual Studio Developer PowerShell (substitute the Python
executable from your Istaryo installation):

```powershell
& 'C:\path\to\Imprint\.venv\Scripts\python.exe' -m imprint.voice_runtime --runtime-dir "$env:LOCALAPPDATA\Imprint\voice" --jobs 4
istaryo config set voice.runtime_dir "$env:LOCALAPPDATA\Imprint\voice"
```

On macOS, use the installation's native Python and a private cache directory:

```bash
/path/to/imprint/.venv/bin/python -m imprint.voice_runtime --runtime-dir "$HOME/Library/Caches/Imprint/voice" --jobs 4
istaryo config set voice.runtime_dir "$HOME/Library/Caches/Imprint/voice"
```

`--cmake /path/to/cmake` selects an explicit CMake binary. The command reuses the
verified 1.07 GB Q4 weights from the offline experiment, downloads a hash-pinned
source archive, applies Istaryo's private-worker patch and builds a static native
speech server in a per-platform directory. It handles Windows `.exe`/Release
output. Source patches always use UTF-8.
Compiler/system-library requirements are local build dependencies,
not additions to Istaryo's base Python profile. The source/build cache can be
several hundred MB. Notices remain in that cache. Model licensing remains Liquid
AI's custom LFM Open License v1.0; this is not a claim of OSI-approved licensing.

The source is pinned to `tdakhran/llama.cpp` commit
`ec9d1fdd9cc18643c5e161b65b8053f6f6f34a4b`, the LFM audio integration linked by
the [upstream integration PR](https://github.com/ggml-org/llama.cpp/pull/18641).
Its streaming protocol differs from the older bundled executable. Istaryo does
**not** launch that unmodified bundled HTTP server for browser sessions.

Configure the API's runtime directory and rebuild the UI:

```bash
istaryo config set voice.runtime_dir /path/to/private/lfm-audio
cd imprint/ui
npm ci
npm run build
```

Restart Istaryo's API/desktop shell, open **Voice**, and click **Start conversation**.
For a disposable development session, set `IMPRINT_VOICE_RUNTIME_DIR` on the API
process instead of changing saved configuration. The first conversation starts
with typed questions; **Enable microphone** turns the microphone on and remembers
that choice for later conversations, as described below.
When testing, use a temporary `IMPRINT_DATA_DIR`; never run setup or fixture
retrieval against real user profiles.

Cold startup verifies the entire weight cache before loading the model. A slow
or busy disk can make this much slower than a warm speech turn. Startup has a
two-minute total limit and a separate 90-second native readiness limit; Cancel
or closing the companion releases the session while it loads. A timeout suggests
closing other applications and retrying, without weakening the integrity check.

This optional cache is excluded from distributions. The UI's default is the
dedicated `voice/` directory under local data; an explicit external directory
remains operator-owned. Delete only its dedicated directory when no longer
needed. Windows ARM, Linux ARM and GPU inference are not enabled by this pilot.
The earlier offline CLI remains Linux-only; the live installer never downloads
or executes that historical Linux CLI archive.

## Microphone permissions and recovery

Echo opens the microphone only when you ask for it: **Enable microphone**, or
**Start conversation** after you have chosen to use the microphone. In the desktop
app each of these first asks the operating system, then opens the device. Opening
Echo, recalling it, setup and typing never start capture.

The first successful **Enable microphone** is remembered on this device (in the
browser or desktop profile, not in settings, memories or sync), together with
push-to-talk or hands-free and the reasoning model. Later conversations turn the
microphone on once they are ready, in the remembered mode; push-to-talk stays
silent until you hold it. Clear **Use microphone for conversations** in
**Companion settings** to turn capture off at once and go back to typing; the
conversation stays open. The remembered choice is only your intent: the
operating system can still refuse, and is asked every time. Stop, or clearing
the choice while the system is still asking, means the microphone does not open
when the answer arrives.

**Companion settings** also picks the **Microphone** and the **Speaker**, on the
Voice page and in the floating Echo alike. Both start at the system default,
which follows the operating system's choice, and are remembered on this device
with the choices above. Changing either during a conversation switches at once:
capture reopens on the new microphone, and playback, a reply in progress
included, moves to the new speaker. A remembered device that is unplugged stays
listed as not connected, and the system default is used until it is back.
Browsers name devices only once the microphone has been allowed, so the lists
show generic names before then. Choosing the speaker needs Chromium's Web Audio
output selection, which the desktop app has; a browser without it shows no
Speaker list.

[Dictation](notes.md#dictating) and [Recordings](audio-ingestion.md) ask for the
microphone the same way. **Open microphone settings** appears beside the message
wherever macOS or Windows refuses it.

- **macOS:** the first microphone action should show the system prompt.
  Affected `.pkg` installations (including observed v0.25.0) instead crash before
  consent because the enclosing app lacks microphone purpose text. Reinstalling
  the same package does not fix it; a corrected installer is required
  ([ADR 0075](adr/0075-microphone-purpose-in-the-macos-installer-wrapper.md)). If access was
  denied, use **Open microphone settings**, allow Istaryo under **Privacy &
  Security → Microphone**, then **Quit** and reopen Istaryo; closing the
  dashboard only hides it. macOS asks again after each update, because each
  release has a new ad-hoc signature ([ADR 0055](adr/0055-ad-hoc-signed-macos-desktop-bundle.md)).
  A restriction set by a device policy needs your administrator.
- **Windows:** Istaryo reads the desktop microphone privacy setting; Windows has
  no per-app prompt for desktop apps. **Open microphone settings** opens
  **Privacy & security → Microphone**; turn on **Microphone access** and **Let
  desktop apps access your microphone**, then try again.
- **Linux:** there is no system consent to ask, so the microphone itself decides.
  If it is refused, check your desktop's microphone privacy settings and audio
  input; there is no common settings link.
- **Browser dashboard:** allow the microphone in the browser's site settings. Use
  the local dashboard address or HTTPS; other pages cannot capture audio.

A missing microphone, a device another app holds and audio processing that fails
to load each get their own message, with the browser's error name, and only a
refusal mentions permission. A page the desktop app itself keeps from the
microphone says so, and does not send you to the system settings. The message stays in Voice and the floating
companion until the next attempt, and typing keeps working.
[ADR 0069](adr/0069-echo-opens-the-microphone-only-on-the-users-intent.md)
records these choices.

## Talk, wait and stop

Chat replies are split into phrases of at most 240 characters and synthesized
sequentially as text arrives. Playback reports completed PCM samples to the API;
generation waits when it has sent ten seconds of unplayed audio (with at most
one additional native chunk). This keeps preparing speech ahead of the listener
without hitting the browser's defensive 30-second queued-audio limit. The same
playback flow control applies to the small voice model's interleaved output.
Reload the dashboard after updating so its playback reports match the API.
[ADR 0092](adr/0092-voice-generation-follows-playback.md) records the protocol.

This extends playback of generated replies; it does not extend the reasoner's
context or output-token budget. The small voice model still has its existing
512-token generation cap and sees the last three completed exchanges. The
same-chat route keeps every answered message of the conversation, numbered
as Chat stores them, with the tool results of completed replies (at most 400 messages,
3,000 characters per assistant reply and 4,000 per tool result), and fits them to
the chat model's context as Chat does: when the conversation's text no longer
fits, its oldest exchanges become a running summary, and the read-only
`conversation_history` tool can search and reread any earlier message
([long conversations](local-models.md#long-conversations),
[ADR 0141](adr/0141-chat-summarizes-what-no-longer-fits-and-can-look-back.md)).
Echo shows "Summarizing the earlier conversation…" and "Searching earlier in this
conversation for …" while those run. While saving is on, the history and summary
are saved with the conversation's chat, numbered as Chat stores them
([saved conversations](#saved-conversations)); otherwise they end with the
conversation.
The same-chat route shares Chat's [sequential section analysis](local-models.md#large-chat-questions-and-evidence)
for oversized retrieved evidence and shows its progress while it works; its
worker count is configured under Settings → Chat. Typed voice questions retain
their existing 2,000-character limit.

**Push to talk** is the default. Enable the mic, then hold the button with a
pointer or hold Space/Enter while the button is focused. Release sends the
utterance. Between holds the audio track is disabled. Losing focus discards a
held recording. This is a focused-window shortcut, not a system-wide hotkey.

**Hands-free** enables the mic track continuously while the visible session is
active. An adaptive energy VAD keeps 240 ms of pre-roll, requires about 100 ms of
speech onset (140 ms while playing a reply), and ends the utterance after about
600 ms of silence. Each question is capped below 30 seconds. The threshold slider
helps in noisy rooms; this is an energy detector, not a trained speech classifier.

Browser audio constraints request echo cancellation, noise suppression and gain
control. Their availability and acoustic performance depend on the browser,
device and room. Speaker echo/noise can still trigger the energy VAD. Headphones
are useful for the initial hands-free trial; real speaker/room testing is still
required before calling hands-free robust.

**A question runs until it is answered or you stop it**
([ADR 0145](adr/0145-a-request-runs-until-it-is-answered-or-explicitly-stopped.md)). Switching between push to talk and
hands-free never touches the reply. Speaking, holding to talk or typing while
Echo answers sends the next question, which waits its turn; Echo shows it as
waiting (in the floating Echo, "Next: …") with **Remove**, and answers it after
the current reply, up to four in a row. While you speak over Echo, its voice is
lowered, never cut, and the answer stays on screen; **Play again** reads a
finished answer aloud once more.

**Echo can ask you back**
([ADR 0159](adr/0159-a-reply-can-ask-the-user-and-wait-for-the-answer.md)). When a question is ambiguous, the
reasoning model may call `ask_user`: Echo says the question with its choices
("You can say Istaryo or Billing, or something else.") and shows it with a
button per choice. While it waits, the next thing you say or type, or the
choice you tap, is the answer, not a new question; it shows on the question.
Noise, Echo hearing itself (the question included) and a spoken "stop" behave
as above, and **Stop reply** ends the wait. The reply waits up to 30 minutes,
outside its research time and turn timeout, then goes on with its stated best
assumption. The protocol adds the client control `answer` (`question_id`,
`text`) and the events `question` (`question_id`, `question`, `options`,
`allow_other`), `answering` (this utterance answered turn `of`) and `answered`
(`question_id`, `text`, `null` when none came); a turn's snapshot carries its
`question`.

Not every sound is a question. Speech with less than about a quarter of a second
of voice never leaves the page. A spoken question is transcribed as soon as the
speech worker is free between sentences; if it holds no words, only fillers or
sound labels ("um", "[cough]"), it is ignored. If it began while Echo was
speaking and mostly repeats a run of Echo's own answer, Echo heard itself through
the speakers and ignores it. "Stop", "cancel", "never mind" and the like, said
alone, stop the reply and everything waiting, as **Stop reply** does. A spoken
stop is heard once the sentence being spoken is ready (with the small voice
model, once its reply is written); **Stop reply** is immediate.

**Stop reply** sits beside the talk button whenever Echo is answering, has
questions waiting or is speaking. It silences the reply, cancels it in the API
and drops what waits; the API terminates only its owned speech process, including
native prefill, then reloads it for a fresh turn. Chat generation receives a
cancellation event, checks it before subsequent tokens/tools and closes its token
iterator; in-process model loading/prefill or an already executing read cannot
be forcibly interrupted safely. A chat model download continues in its
provisioning job, which a later question can join. **End conversation** stops
the reply and forgets the conversation. A reply that fails says why and offers
**Try again**.

Every completed reply joins the bounded conversation history, whether or not it
was played to the end; a reply stopped or failed partway joins it as far as it
got, as in Chat.

**The conversation outlives its window.** It belongs to Istaryo's local service,
not to the page: hiding, minimizing or folding Echo, closing it, floating it
from the Voice page or a dropped connection releases the microphone and lets go
of the conversation, and the reply goes on, its text kept and its speech
skipped. Showing Echo again, or opening Voice or the floating Echo, picks it
up: a reply still being written continues there ("Picked up where you left
off"), and one that finished meanwhile is shown, "Answered while Echo was away",
with **Play answer**. Otherwise the page offers **Continue conversation**.
Picking up never turns the microphone on. The service forgets a conversation 30
minutes after its window left with nothing running, and when it stops; what was
saved stays in Chat history. One
window holds the conversation at a time; another shows "Echo is open in another
window". The speech worker is held only while a window or a question needs it.
Switching workspaces in another window does not redirect the conversation; end
it and start again to adopt a new workspace. A connection lasts at most 30
minutes and closes after two minutes without controls while nothing runs.
Ordinary window blur only cancels a held push-to-talk recording, so a visible
floating hands-free companion can remain useful while another application has
focus.

## Saved conversations

Echo saves each conversation in **Chat history**, as text on this device
([ADR 0146](adr/0146-echo-saves-its-conversations-in-chat-history-and-carries-chats-on.md)):

- **What is saved.** Each answered exchange: your question as Echo heard it, the
  memory searches of the reply and its answer, with the running summary of a long
  conversation. The conversation becomes one chat, titled after its first
  question and marked with Echo's sound-wave icon in the Chat list. A reply
  stopped partway is saved as far as it got.
- **What is not.** Audio, the "Hey Echo" checks, noise, Echo hearing itself, a
  spoken "stop", and answers played again.
- **Where.** Chat history lives in the workspace's database on this device. It is
  not synced to paired devices, and Istaryo does not learn memories from it.
  Delete a chat on the Chat page; if Echo is still talking, the rest of that
  conversation is not saved.

**Turning it off.** Switch off **Save conversations in Chat history** in
Companion settings, or set `voice.save_conversations` to `false`. Off stops
saving the conversation in progress from its next answer; on saves your next
conversation. The status line under the controls says "saved in Chat" or "not
saved".

**Carrying a chat on.** Any chat, typed or spoken, can be continued by voice:

- **Earlier chats**, beside **Start conversation**, lists the eight most recent
  chats. Choose one to continue it.
- On the Chat page, **Continue with Echo** opens Voice with **Continue
  “title”**; the conversation starts when you click it, and ✕ starts a new one
  instead.

Echo reads the chat's messages and summary, shows its last exchanges
("Continuing “title”"), and adds what you say next to that chat. Continue a
spoken conversation by typing on the Chat page the same way. Changing Echo's
look or reasoning model keeps the conversation and its chat; another workspace
starts a new one.

## Hey Echo

[`wake.js`](../ui-electron/wake.js) keeps the choice in the desktop profile's unsynced `wake.json` and opens the listener at `/wake/`.
The listener's energy gate sends the start of each speech burst to `WS /api/voice/wake/stream`.
[`wake_worker.py`](../imprint/wake_worker.py) runs the low-priority check, using Silero and Whisper `tiny.en` with the phrase as hotwords in [`wake.py`](../imprint/wake.py).
A detected phrase shows Echo without taking focus.
The rest of the sentence becomes the first question.

In the desktop app, Echo can wake when you say **“Hey Echo”** (also “Hi Echo” or
“OK Echo”), with your question in the same sentence: “Hey Echo, what did we
decide yesterday?” It is off until you turn it on, and it is not offered in a
plain browser.

**Turning it on.** Open **Companion settings** (in the floating Echo or on the
Voice page) and switch on **Listen for “Hey Echo”**. Echo must be set up first.
A sheet explains what follows; **Turn on** asks the operating system for the
microphone (as **Enable microphone** does), then downloads a 78 MB English
speech model once (Whisper `tiny.en`, pinned and verified), then starts
listening. **Pause while on battery** in the sheet stops listening whenever the
computer runs on battery. The choice is kept by this desktop profile only: it
is not a setting, a memory or synced data, and another device never starts
listening because of it.

**When it hears you.** Echo appears (beside the Istaryo button while the
dashboard is hidden) without taking focus from the app you are in, the button
pulses once, and the rest of your sentence becomes Echo's first question, shown
in its transcript. That conversation is hands-free with the microphone on,
whatever push-to-talk choice you made for conversations you start yourself. It
ends after `voice.wake.idle_seconds` (15 s by default) without you speaking
once Echo has answered, or when you say “stop”, “that's all” or “thanks,
Echo”; Echo then goes back where it was: folded into the button, closed, or
open. Said while Echo is still answering, “stop” stops the reply at once, and a
goodbye ends the conversation once the reply is answered. Click or type in Echo
during it, and it stays an ordinary conversation.

**While it listens.** A hidden window holds the microphone. Whenever it
exists, the Istaryo button shows a small dot at its lower left (hollow when
paused, amber when it can't use the microphone), the dashboard's top bar shows
**Listening for “Hey Echo”** with **1 hour** (pause) and **Off**, and the tray's
tooltip and menu say so; the tray, the button's right-click menu and Companion
settings also pause, resume and turn it off. The operating system's own
microphone indicator stays on the whole time (on macOS the menu-bar dot and
Control Center list Istaryo; on Windows the notification area's microphone
icon). Listening pauses by itself during meeting recordings, while an Echo
conversation has the microphone, while the screen is locked or the computer
sleeps, and when macOS reports a critical temperature.

**What leaves the window, and what is kept.** Silence never leaves the
listener. For each burst of speech, only its first two seconds go over the
loopback connection to Istaryo's local service, where a low-priority helper
checks them with Silero voice detection and the speech model and answers yes or
no. Nothing is written to disk or logged, and the words of anything that was not
“Hey Echo” are never returned or kept. After a wake, the rest of that sentence
is transcribed the same way and becomes the question; from there it is an
ordinary Echo conversation, saved in Chat history like any other unless you turn
that off ([saved conversations](#saved-conversations)). If the microphone is
refused or missing, listening stops until you turn it on again.

**What it costs.** Measured on an Apple M3: the hidden window and the audio
service about 0.5–0.8 % of one processor core in a quiet room, and each burst
of nearby speech about 0.3–0.45 CPU-seconds to check. Checks are capped at
2.5 CPU-seconds a minute (half on battery); in non-stop talk, bursts that
follow a pause are checked first. The helper uses a few hundred MB of memory
while listening and exits when listening stops.

**Limits.** English only. Anything that sounds like “Hey Echo” wakes it, such
as “Hey, Eggo waffles”, and so can a video or a call participant saying it;
use **1 hour** during calls you are not recording. A Bluetooth headset chosen
as the microphone (AirPods included) switches to its lower-quality hands-free
mode for as long as Istaryo listens; choose the built-in microphone in
Companion settings to avoid that. There is no sound when Echo wakes yet. The
numbers above come from synthetic speech; real voices and rooms are not yet
measured.
[ADR 0137](adr/0137-echo-wakes-on-hey-echo-from-a-hidden-desktop-listener.md)
records the design, the alternatives measured and its limits.

## Floating companion and 3D asset

The **Floating Echo** switch in Istaryo's top bar opens or closes the companion
from any dashboard page, following manual close and error events. Off destroys
the renderer and releases its microphone/session; on never enables the mic
automatically. **Float Echo** can also open it. The face floats directly over the
desktop with transparent pixels, no enclosing card, border or panel; individual
controls have small backdrops for readability. Drag it by the head or the header;
the controls and the settings panel never drag it. Typing a question works before
a conversation starts: sending it starts one and delivers the question once Echo
is ready.
Its position and monitor are restored on normal open and kept inside the available display area. Press
**Ctrl+Alt+Shift+E** on Windows/Linux or **⌘⌥⇧E** on Mac to bring it to the cursor’s
display and focus it. The tray’s **Float Echo** action also recalls it if the OS
reserves the shortcut. Recall never enables the microphone. Close Echo independently
of the dashboard.
[Anime hologram preview](assets/voice/echo-anime-companion.png).
Opening it moves the dashboard's conversation to the companion: a reply in
progress continues there; otherwise start or continue it in the companion.
The tray also exposes Float Echo. In an ordinary browser this opens a compact
popup; desktop transparency, dragging and pinning require the Electron shell.

Only talking stays on the companion's screen: **Push to talk**/**Hands-free**,
the current action, **Stop reply** while Echo answers, the newest question and
answer with what waits, and the status line. The **Companion settings** button
opens the rest: Echo's look, the reasoning model, the hands-free speech
threshold, the question field and the whole transcript, **End conversation**,
**Keep on top** (which
shows whether Echo is pinned) and **Close**, plus how to move and recall Echo.
Settings close with Escape or a click outside; while they are open, a press on
the head closes them instead of moving the window. The Voice page has the same
button for its reasoning model and threshold.

Echo has three looks, and each speaks in its own voice. Choose one during
first-time setup, under **Echo's look and voice** on the Voice page or in the companion's
settings, or as `voice.avatar` in Settings, and change it anytime; the companion
uses it the next time it opens.

| Look | Voice |
| --- | --- |
| Echo | US male, with a robotic effect |
| Iris | US female |
| Kai | US male |

LFM uses the listed speakers. Supertonic maps Echo, Iris and Kai to its M1, F1 and M2 presets respectively. Echo's robotic effect
is a continuous 70 Hz ring modulation with light quantization, applied to reply
audio in the dashboard; it keeps reply length and never touches the microphone.
No extra model, service or dependency is involved. Changing the look or the
reasoning model switches the conversation to them once the reply in progress is
answered (at once when none runs); the conversation keeps its history and its
saved chat ([ADR 0146](adr/0146-echo-saves-its-conversations-in-chat-history-and-carries-chats-on.md)). How natural each
voice sounds, whether the small model keeps the speaker through interleaved
replies, and how intelligible the robotic effect is still need listening tests.
[ADR 0071](adr/0071-each-look-speaks-in-its-own-voice.md) records this.

- **Echo** ([glTF model](../imprint/ui/public/models/imprint-echo.glb)), the default: an original synaptic core.
  About 200 neurons, wired by fibres, fill a sphere around a glowing nucleus. Signals cascade out from hub neurons,
  and each neuron lights as its signal arrives, faster while Echo thinks or speaks. The nucleus is an eye: a
  generated iris with radial fibres and synapses, set in turning gimbal rings. It follows the pointer like an eyeball,
  blinks shut together with the nucleus, and widens its pupil as Echo speaks; the glow stays behind it. The network
  turns slowly inside tilted orbits, twinkling motes and a ring of ticks.
- **Iris** ([glTF head](../imprint/ui/public/models/imprint-iris.glb)): a head-only adaptation of the CC0 beta
  **Victoria Rubin** model, with straight-cut bangs, indigo locks folded at the jaw, its ribbon and side tail removed,
  and a generated pale lavender iris without pupils.
- **Kai** ([glTF head](../imprint/ui/public/models/imprint-kai.glb)): a head-only adaptation of the CC0 beta
  **HairSample_Male** model, with its spiky hair and eyes recolored orange and warm brown and its angry
  expression partly applied to the brows and eyes.

Both heads take light from the upper left, so their faces and hair show their modelled form, and each has a
fainter synaptic halo behind and beside it that fires like Echo's network.

Echo looks at the pointer anywhere in the window, and anywhere on screen in the desktop app. Its eyes
turn first and its head follows more slowly. Each look declares this motion in its glTF node extras:
`gaze` nodes aim at the pointer within yaw and pitch limits, `spin` nodes turn, `pulse` nodes grow
with Echo's voice, and `flow` nodes carry light that passes each vertex at a moment stored in its texture
coordinates. Lit materials (the heads) take the renderer's light; unlit ones (everything generated) glow. The heads' eyes turn where the source models' eye bones turn them, within the
look-at range those models declare.

The renderer uses a locally bundled Three.js module. Morph targets named `jawOpen` follow Echo's voice and those
named `blink` blink, in every look. Both heads keep modeled eyes/eyelids/lips and
`jawOpen`/`blink` expressions, and get a cool holographic surface and fine connected wire
contours on the skin and every hair layer. The user’s Hinata and Ichigo
references guide the anime direction; these are credited sample adaptations, not original sculpts
or licensed character models. Source checksums, the publisher’s CC0
release and attribution accompany the models. Rebuild with
`node imprint/ui/scripts/build-echo-avatar.mjs [echo|iris|kai] [path/to/pinned-source.vrm]`;
without arguments it rebuilds all three. Echo's core is generated and needs no source.
The authoring command may fetch the pinned source; the app loads only local files.
No camera, face tracking, external avatar service or NVIDIA Audio2Face is needed.
[ADR 0048](adr/0048-anime-echo-and-desktop-recovery.md) records the design and controls; [ADR 0054](adr/0054-echo-looks-declare-their-motion.md) the looks' motion and pointer follow; [ADR 0097](adr/0097-echo-looks-fire-like-synapses.md) the synaptic networks; [ADR 0098](adr/0098-head-surfaces-take-light-and-generated-parts-glow.md) how the looks are lit; and [ADR 0103](adr/0103-echo-has-a-generated-eye-with-shared-morph-controls.md) the generated eye and shared morph controls.

Closing or minimizing the dashboard hides it to the tray and leaves a small
transparent floating Istaryo icon. Drag it anywhere, click it to restore the
dashboard, or right-click for **Show Echo** and **Quit Istaryo**. Explicit Quit
retains the existing owned-service shutdown policy. On Mac the menu-bar tray
image is two-thirds of its previous size. The compact companion fits its viewport
without a page scrollbar; long transcript text is bounded and full setup details
remain on the Voice page.

While the dashboard is closed, hidden or minimized, Istaryo shows a floating
button, the orb. Dragging it moves it; a click fans out **Dashboard**, **Echo**
and **Record** toward the side of the screen with room; a double-click opens the
dashboard; right-click (or a long press on touch) shows a menu with Quit. An open
companion docks beside the orb on that side, or above or below it on a narrow
display, and slides along it to stay on screen; the orb stays where you put it.
Dragging either the orb or the head moves both, and both positions are saved.
The grouped companion stays on top with the orb. The **Echo** satellite, or the
collapse button in Echo's header, folds Echo into the orb: its window hides,
which ends the conversation and turns the microphone off, and the same window
comes back docked when you choose **Echo** again. Opening the dashboard restores
the companion's own **Keep on top** choice; the head then moves on its own again.
Closing the companion from its settings leaves the orb. Recalling Echo while the
dashboard is hidden docks it beside the orb again.
[ADR 0070](adr/0070-companion-moves-with-the-launcher-and-keeps-options-in-settings.md)
records the grouping, the drag handles and the settings panel;
[ADR 0135](adr/0135-the-floating-launcher-is-a-handle-with-its-actions-around-it.md)
records the orb and its actions.

Speech energy drives the jaw from actual playback audio; it is not phoneme/viseme
alignment. Idle motion and occasional blinks are subtle; controls show the listening/thinking state.
Reduced-motion preferences reduce rendering/movement and pixel ratio is capped at
1.5. Hardware WebGL rendering is capped near 30 fps. Recognized software WebGL
backends (including SwiftShader/llvmpipe) use a 10 fps cap so their rasterizer
threads do not overwhelm local model startup. Software rendering drops to 2 fps
while connecting/thinking; the dashboard head holds its last frame while the
floating companion is open. Reduced-motion idle rendering uses 1 fps. When WebGL2 is unavailable, a 15 fps
software renderer projects the same textured glTF geometry, pose and jaw/blink morphs onto
transparent canvas; it retains a real animated 3D head without a GPU or static
image substitution. If both rendering methods fail, accessible voice controls
remain. Other glTF viewers may choose different point sizes and
show the depth shell differently.

Regenerate the actual asset after editing its source:

```bash
cd imprint/ui
node scripts/build-echo-avatar.mjs
```

The concept sheet is ideation, not a promise of identical render quality. The
[generation record](assets/voice/concept-prompt.md) preserves its exact prompt and
the distinction between the raster concept and the real mesh/particle asset.

## Local boundaries and lifecycle

The browser connects only to Istaryo's API. HTTP session creation and WebSocket
upgrade both validate the real loopback peer, Host and exact same-origin Origin;
the WebSocket has its own checks because HTTP middleware does not cover it. A
single-use capability expires in 30 seconds, is bound to origin/workspace/engine,
and is sent in the first WebSocket message, never in a URL. Browser extensions,
cross-port origins and container-peer exceptions are not admitted to voice.

The native worker listens only on literal `127.0.0.1` with a fresh private bearer
capability in its environment. It rejects all browser Origin headers and supplies
no wildcard CORS. The API alone knows the capability; it is not logged, returned
to the renderer or included in process arguments. Child environments omit provider
secrets/proxy settings; model request logs are discarded because upstream can echo
prompts. Model/source/binary integrity is checked before starting a worker.

Frames, microphone WAVs, generation duration, native tokens, request bodies,
history and pending capabilities are bounded. Echo validates microphone WAVs in memory
and discards the audio after recognition. Slow socket sends time out. Closing/disconnecting
voice releases the worker; API shutdown also stops it. A private lifetime pipe
also stops the worker on abrupt API death, including Windows termination where
Python cleanup cannot run. Hidden Windows startup works with either Selector or
Proactor event loops. Electron permissions allow
only audio on the main frame of the current owned Voice, companion, Recordings,
Notes or Chat page (`ui-electron/voice-permissions.js`), denying camera and
other permission requests except the dashboard's existing same-origin clipboard
text writes; clipboard reads remain denied. **Enable microphone** asks the main
process for OS consent first, over IPC that only those same main frames may use; the main process checks the sender again after the user
answers. macOS asks only when consent is not determined and honors denied or
restricted status; Windows reports its desktop privacy setting. The only other
desktop IPC opens the fixed macOS or Windows microphone settings page. The app's
bundle is signed ad hoc, so its Info.plist and microphone usage text are sealed
to its identity ([ADR 0055](adr/0055-ad-hoc-signed-macos-desktop-bundle.md));
an ad-hoc identity changes with each update, so macOS asks again after one.
Interactive TCC consent and Developer ID signing/notarization require separate
validation.

## Validation and remaining gates

```bash
PYTHONPATH=. /path/to/imprint-python scripts/smoke-live-voice.py \
  --runtime-dir /path/to/private/lfm-audio \
  --output-dir /path/to/new-private/live-smoke
```

This runs a real loopback HTTP/WebSocket service and model, synthetic TTS→ASR,
retrieval-conditioned streamed replies, mid-speech cancellation, a fresh turn after
cancellation and real TTS around a fixture chat reasoner. It uses disposable data
and a retrieval storage fixture. It does not benchmark the actual Qwen chat model,
real microphones, speaker echo, pronunciation quality or full duplex audio-model
reasoning. See [platform validation](platform-validation.md#native-echo-and-transparent-desktop-2026-10-24)
and the checked-in evidence for executed results.

The native Electron 45.0.0 graphical smoke checks the actual companion renderer,
transparent screenshot pixels, separate window, pin and dashboard on/off session
cleanup. Its reproducible driver is
`ui-electron/smoke-voice.mjs`; `scripts/smoke-voice-desktop.py` supplies a disposable
API/profile and checks PNG transparency. Native CI combines speech and graphical
checks on Windows x64, Apple silicon macOS and Linux x64. Linux automation
uses `--no-sandbox`; it does not establish packaged sandbox behavior.
macOS automation uses a typed session rather than bypassing production
TCC policy for a fake mic; interactive consent remains a manual gate. Optional
`--native-logs` on either smoke retains native logs from disposable synthetic
fixtures only for diagnosis. Production request logs remain discarded. Graphical
CI uses a silent WebAudio output sink because hosted machines need not expose
physical speakers; the audio clock/graph still run. Real output devices are a
separate manual check. Worker thread counts respect available CPU allocation,
with at most four threads and polling disabled; this avoids overwhelming small
hosted M1 allocations during simultaneous audio-model work.

`ui-electron/smoke-wake.mjs` checks “Hey Echo” in real Electron with Chromium's
fake microphone playing a spoken (macOS) or synthetic recording: the hidden
listener, the orb's ear, Echo shown without focus with the question, Echo going
back and listening resuming, and the listener's CPU. Native CI runs it with
fixture wake answers; with `IMPRINT_WAKE_SMOKE_MODEL` (a folder with the pinned
`tiny.en` files) and `IMPRINT_WAKE_SMOKE_PYTHON` it uses the real wake worker.
With `IMPRINT_WAKE_MODEL_DIR` set, `tests/test_wake.py` also runs the real model.

Two fixture smokes run before it in native CI, without voice models.
`ui-electron/smoke-microphone.mjs` checks the production permission handlers and
the OS consent IPC with synthetic devices and no fake permission prompt.
`ui-electron/smoke-companion-controls.mjs` drives Companion settings (the native
reasoning select, a look, the remembered microphone checkbox), a remembered
synthetic capture on the next conversation, and grouped drags of the launcher and
head. Neither establishes how a physical microphone, the macOS prompt or the
voices actually sound; those remain manual checks.
