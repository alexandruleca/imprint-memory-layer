---
title: Release notes
description: Changes to expect when upgrading Istaryo.
---

## Unreleased

### Relay clusters require mutual TLS 1.3

Before upgrading a relay with `--peers`, [issue one certificate per instance and plan a cluster cutover](relay-peer-tls.md).
The previous HMAC-only peer protocol cannot join a TLS cluster.
Standalone relays and device encryption are unchanged.

## v0.80.0

### Use any model in Chat, Echo and recaps

**Settings → Model connections** adds a model that runs somewhere else: your own server (vLLM, Ollama, LM Studio, llama.cpp), OpenRouter, Anthropic, OpenAI or Google Gemini.
Enter its address and key, press **Test** and pick a model ([how](configuration.md#model-connections)).
No environment variables are needed.

- **Echo** can now use it too, through **Same model as Chat**. Hearing and speech stay on your computer.
- **Session recaps** can use it, chosen separately.
- **When it is away,** asleep or out of reach, the model already on your computer answers instead and the reply says so. It [never goes to another service](configuration.md#when-a-connection-is-away), and you can turn it off.
- **A server that sleeps** when idle, and says so, starts loading its model when you open Echo or ask a question.
- **Keys** are kept in your system's keychain on Windows and macOS, and in a file only you can read on Linux.

If Chat already used a company's model, Echo's **Same model as Chat** now uses it as well, where it used to refuse to start.
**What leaves this computer**, in the simple Settings under Privacy, says what goes where.

### Dictation works in the desktop app

Dictation in Notes and Chat was refused in the desktop app, with a message that blamed the Windows or macOS microphone settings even when they allowed it.
It now [opens the microphone](notes.md#dictating) there.
When the system does refuse it, **Open microphone settings** beside the message takes you to the right page, in Notes, Chat and Recordings as in Echo.

### Two designs for the Graph

**Graph settings → Design** offers [Atlas and Iris](dashboard.md#graph) in both Graph view and Star view, and this browser remembers which one you chose.

- **Atlas**, the default, groups the overview around up to seven projects that cover the most topics. **Groups** shows one of them on its own.
- **Iris** centres the graph on the item you opened, or on a well-connected node in the overview. An eye marks it, and in Star view Echo's iris follows the pointer.

**Pause motion** stops Star view's animation until you resume it or leave the page.

## v0.79.0

### Grok and OpenCode

Grok CLI is a new client, and OpenCode is now [a full one](integrations.md): both use the shared memory, their conversations are learned when a turn ends, and their sessions show on **Live** and in **History**.
Connect them with `istaryo enable grok` and `istaryo enable opencode`, in the Windows installer, or for WSL with `istaryo wsl setup --distribution Ubuntu --target grok` (or `opencode`).

- **From the dashboard:** **New session** on Live and **Work on this** on a Task start [a hosted session](agents/hosted-cursor.md) in Cursor, Grok or OpenCode, on Linux and in WSL.
  A Grok or OpenCode session runs inside Istaryo's own sandbox.
- **From the Dispatcher:** once connected, both [take Tasks in turn](dispatcher/clients.md) with your other clients, on Linux and in WSL.
  Untick them in the Board's Dispatcher strip if they should not.

### Needs you says why, and Mend can settle the rest

**Needs you** now says [why each entry needs you](tasks.md#deciding-for-you).
When you let it, Mend looks at what waits for you first and settles what does not need you, such as a Question with a safe recommendation, a notice that only informs or a Task that just needs more work.
Security, data loss, spending, matters of taste, releases and anything you assigned to yourself always stay with you.
**Settled by Mend** lists each decision with its reason, and **Change** offers what you can still do about it.

This is off until you switch it on: tick **Decides for you** under **Mend** in the Board's Dispatcher strip on each device that should do it.

### Decks and canvases in Artifacts

Agents can publish a [deck](artifacts.md#decks), shown one slide at a time with your private notes, and a [canvas](artifacts.md#canvases), a board of live screens you can pan, zoom and open at real size.
Both can be shared with a Public link and presented to people who follow along.

An older relay shows a canvas as a simpler list of its screens, so update a relay you host yourself.

### Dictation

A round microphone under a Note and beside the Chat box [writes what you say at the cursor](notes.md#dictating), in Romanian or English.
Recognition runs on your device, and in Chat nothing is sent until you press **Send**.
It uses Eek Whisper Turbo, which needs access on Hugging Face, a read token and a download of about 787 MiB.
Echo can [use the same model for your questions](live-voice.md#try-romanian-and-english-speech-recognition); that is a trial, with no promise about accuracy yet.

### New Features land together

Each new Feature now gets [one shared branch per repository](dispatcher/worktrees.md#feature-branches) by default.
Reviewed Tasks join that branch and the combined change goes through review and CI before landing on the project base.
Features already in progress keep their existing workflow, even if you moved a started Task back to Ready.
Standalone Tasks and explicit settings stay as they were.

To keep landing individual Tasks, turn off **Settings → Agents → Land each Feature as a whole** on the devices that start work, or opt out on a single Feature before its first Task starts.
The Dispatcher still needs your permission to work a Feature.

### Dispatched Grok and OpenCode on Apple Silicon

The Dispatcher can now try [Grok and OpenCode inside Seatbelt](dispatcher/clients.md) on an Apple Silicon Mac.
If the sandbox or client cannot start, the client list explains why.
Its sandbox is tested on a Mac, but full sessions of the two clients there are not yet.
Hosted sessions are unchanged.

### Land reads CI with older GitHub CLIs

With the GitHub CLI that Ubuntu 24.04 ships, Istaryo could not read the CI of a branch, so Land waited and then went ahead without it.
It now reads CI with any version.

### Stop syncing one workspace

**Stop syncing this workspace…** in a paired device's menu, or `istaryo sync end <pair-id>`, [ends the pairing of one workspace](sync.md#automatic-sync-between-paired-devices) on both devices.
Forgetting or removing a device still ends all of them.
Deleting a workspace now ends its pairings too, and on Windows the files that had to wait are emptied at once and deleted when the dashboard next starts.

Update both devices: until then, the older one shows the pairing as paused.

### Agent sessions leave nothing running

On Linux and in WSL, a session that the Dispatcher or the Agents page started now [ends with everything it started](dispatcher/sessions.md).
Recent versions of Cursor CLI left sandbox processes behind, which added up until a restart.
Those left by earlier sessions go when you restart the device.

### A mistyped workspace command changes nothing

`istaryo workspace <name>` switches only to a [workspace that exists](workspaces.md#workspaces).
It used to create one from any word and switch to it.
To create a workspace, use `istaryo workspace switch <name>`.

### Board work can be off on one device

**Settings → Forge → Board work on this device** [switches the Board and the Dispatcher off](tasks.md#board-work-on-this-device) on one device.
Its Tasks keep syncing, and your other devices keep working on them.

### Before you upgrade

- Istaryo now needs Claude Code 2.0.56 or newer: an older one would ignore its whole settings file over a hook it does not know.
- Istaryo no longer loads [code from the folder it starts in](adr/0450-istaryos-python-loads-no-code-from-the-folder-it-starts-in.md).
  A project could otherwise have run its own code as Istaryo, so upgrade if you open projects you did not write.
- A process frees the embedding model after two minutes without use, so the first search after a pause takes one to three seconds longer.
  `istaryo config set model.idle_seconds 0` keeps it loaded.
