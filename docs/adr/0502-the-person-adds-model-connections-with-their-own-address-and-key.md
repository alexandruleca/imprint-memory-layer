---
title: ADR 0502 — The person adds model connections with their own address and key
description: Chat, Echo and session recaps can use named connections to any OpenAI-style server or to Anthropic, OpenAI and Gemini; keys live in the system keychain or an owner-only file and are never shown.
---

- Status: Amended
- Date: 2026-12-17
- Amends:
  - [ADR 0033](0033-stored-secret-settings.md) — model API keys can be stored too, outside `config.json`, and are no longer read only from the environment
  - [ADR 0043](0043-live-voice-and-echo-companion.md) — Echo's same-chat route uses whatever answers in Chat, a remote model included
- Amended by: [ADR 0503](0503-the-model-on-this-computer-stands-in-for-a-connection-that-is-away.md) — the local model stands in for a connection that is away
- Related: [ADR 0058](0058-recall-batched-reads-with-optional-local-planning.md) (recall stays on this computer), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md) (redaction), [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (person-acting routes), [configuration](../configuration.md#model-connections)

## Context

On 2026-12-17 the person asked to have the model on their own home server answer in Chat and Echo, and to enter its address and key in Settings, "so any user could use anything".
Three things were in the way:

- Chat could reach another server only through `chat.provider` `vllm` with `IMPRINT_CHAT_API_KEY` in the environment, which the desktop app gives no place to set.
- Echo refused every provider but the local one when a conversation started, although its answers already came through the same chat code.
- Session recaps sent a fixed placeholder instead of a key to `vllm` and `ollama` servers, so a server that asks for one refused them.

That server was reached by running the installed chat code against it with temporary environment variables.
A written answer took 7.6 s and an Echo-style one 2.8 s, with a memory search in between, so the protocol was no obstacle.

## Decision

A **model connection** is a name, an address, a model, a context and a longest reply, with or without a key.
It is either a server that speaks the OpenAI-style API, or Anthropic, OpenAI or Google Gemini at their own address.
Connections are added, tested, edited and removed in Settings, simple and advanced.

`chat.provider` and `summarizer.provider` gain the value `connection`, and `chat.connection` and `summarizer.connection` name which one.
Chat and Echo share the first pair.
The earlier providers, settings and environment variables keep working as they did.
Tagging is left out and recall stays on this computer.

**Keys** are kept apart from the list, in Windows Credential Manager or the macOS Keychain.
On Linux, and wherever the keychain refuses a new key, they go in `connection-keys.json` in the data directory.
That file is readable by its owner only on Linux and macOS, and has the data directory's permissions on Windows, like `config.json` ([ADR 0033](0033-stored-secret-settings.md)).
A key that is in the keychain is replaced and deleted there or not at all, so none is left behind unseen.
No route, log or setting returns a key or a part of one.
A company's connection without a key uses the environment variable that already served it.

A saved key is sent only to the server it was entered for.
Changing the scheme, host or port of a connection asks for the key again, and testing another address sends none.
A key is kept under its connection and the server it was entered for.
A reply that began before the address and key changed therefore finds no key for the old server and stops, instead of sending it the new one.
A server that redirects is refused rather than followed, because the conversation would go with it.
Adding, changing, removing and testing need the dashboard's per-launch secret, and a Dispatched session can do none of them.

Removing a connection sends the jobs that used it back to this computer's model.
A job whose connection is gone or unreadable says so and answers with nothing else.

## Rejected alternatives

- **An address and a key as two more settings beside `chat.provider`.** One server at a time, the key in `config.json`, and the same fields again for recaps.
- **All keys in `config.json`, masked like the Hugging Face token.** Those masks show the last four characters, and a backup or a pasted config would carry keys that can spend money.
- **The keychain on Linux too.** Its keyrings need an unlocked desktop session, which the server often runs without, and a key that is there only sometimes is worse than a file only its owner reads.
- **Echo limited to connections on the person's own network.** Hearing and speech stay on the computer either way. What leaves is the text Chat would send too, and the person chose where it goes.
- **Tagging through connections.** It runs over every memory, unattended, so it deserves a decision of its own.

## Consequences

- Anyone can use a server of their own, OpenRouter or a company's API without touching the environment.
- Echo can send what was said, as text, to a company when Chat does. The privacy report in Settings names the connection and its host.
- `keyring`, which another dependency already brought in, becomes a direct requirement.
- Programs running as the person can read either store. This is the boundary the [threat model](../threat-model.md#what-istaryo-does-not-protect-against) already states.
- An unencrypted address outside the person's own networks is allowed, with a warning beside it.
- Copying the data directory to another computer brings the connections but not keychain keys, which are then asked for again.

## Invalidation conditions

- If Linux gains a keychain that works without a desktop session, then move its keys there.
- If a provider that people want speaks neither the OpenAI-style API nor one it offers for compatibility, then add a kind with its own client.
- If connections come to sync between paired devices, then decide first how their keys travel.

## Validation

Run on Linux (WSL2):

- `tests/test_connections.py`, against a real HTTP model server: Chat and Echo's read-only route answer with the key and limits of the connection, recaps authenticate and are redacted first, refused keys and unknown models are named, a saved key never reaches another address, no dashboard answer holds a key, and the writes need the per-launch secret.
- `imprint/ui/tests/model-connections.spec.ts`: adding, testing, editing and removing one, in both dashboards and at phone width.
- Against the person's own server, with a new data directory: the test found its model, a wrong key was named, Chat and an Echo-style reply answered, a recap came back as the expected JSON, and only `connection-keys.json` held the key.

On Windows 11, the keychain library found Windows Credential Manager.

Not validated: the macOS Keychain, a spoken conversation with Echo through a connection, and the companies' own APIs with a real key.
