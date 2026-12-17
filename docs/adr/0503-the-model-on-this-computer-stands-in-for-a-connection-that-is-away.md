---
title: ADR 0503 — The model on this computer stands in for a connection that is away
description: When the model connection of Chat, Echo or recaps is unreachable, asleep, overloaded or silent, the downloaded local model answers and the reply says so; nothing falls back to another service.
---

- Status: Accepted
- Date: 2026-12-17
- Amends: [ADR 0502](0502-the-person-adds-model-connections-with-their-own-address-and-key.md) — a connection that is away no longer always ends in an error
- Related: [ADR 0145](0145-a-request-runs-until-it-is-answered-or-explicitly-stopped.md) (one reply, stopped only by the person), [ADR 0157](0157-chat-research-is-charged-for-the-work-each-request-does.md) (the research budget), [configuration](../configuration.md#when-a-connection-is-away)

## Context

The person asked on 2026-12-17 that Chat and Echo fall back to the local model when the remote one is unavailable.
Their server frees its graphics card when idle and took 160 s to answer the first question after that.
Echo gives up on a reply that is silent for 120 s, so every conversation after a break would have failed.

The other case is a laptop away from home, where the server is out of reach and a request only ends after its timeouts.

## Decision

A connection is **away** when it cannot be reached, says its model is asleep, answers 502, 503 or 504, or is silent too long after a question.
The model on this computer then answers, if it is already downloaded.
The reply says which connection was away, why, and that this computer answered. Chat history keeps that note.

Three rules bound it:

- **Only to this computer.** A connection never falls back to another connection or company, and the local model never falls back to a connection. Text goes only where the person chose to send it.
- **Only for being away.** A wrong key, an unknown model, a reached limit or any other refusal is an error, because the person has to act on it. Requests are not retried unseen, so a server that asks to wait is not mistaken for a silent one.
- **Only before the turn has said anything.** Once text shows, a lost connection is reported and no other model starts over.

A reply can switch between lookups and before its final answer. It keeps what its tools found and did, so nothing is searched or written twice.
A local model without a tool-call format gets the findings as notes and answers from them.
A refusal at the final answer shows what was found, and the error beside it.
The note appears with the local model's first word. A reply it did not give, because it was stopped or the model failed to load, never claims one.

Before a question, Istaryo asks a server on the person's own networks for its list of models, which takes milliseconds there.
One that reports itself asleep gets a one-token request in the background, so it loads while this computer answers.
Opening Echo's window does the same before a conversation starts.
With no local model to stand in, the reply waits for the server and says that it is waking.

Silence counts as away after `chat.fallback_after_sec`, 30 s by default, plus a second for every 1,000 tokens the server must read.
Each silence before the first text counts, so a server that stalls while it thinks is stood in for, and one that keeps thinking is waited for.
Every 10 s without text the reply says that it is waiting, which also keeps Echo from giving up on it.
With nothing to stand in, the wait ends with the reply's own time budget, and an error that names the connection.
This applies to servers, not to companies, whose models may think for longer without sending anything.

`chat.fallback` and `summarizer.fallback` turn it off.
Recaps follow the same rules, except that they wait for a sleeping server, since nobody is watching.
For them, silence counts as away after 300 s, and ends the recap with an error when nothing stands in.
A recap that broke off is written again from the start, because nobody has read it yet.

## Rejected alternatives

- **A second connection as the fallback.** The person chose one destination for their memory's text. Another one must not receive it because the first was down.
- **Download the local model when it is first needed.** Several gigabytes, possibly over a phone's connection, for one answer.
- **Always wait for a sleeping server.** Echo would have to stay silent for minutes.
- **Keep the server awake.** It would hold the graphics card that the sleep exists to free.
- **Ask both and take the first answer.** It loads the local model for every question and runs each tool twice.

## Consequences

- The first answers after a break come from the smaller model, and say so.
- On an address that does not respond, a question waits about 3 s on the person's own networks and about 5 s elsewhere before this computer takes over. On a server that accepts it and says nothing, it waits up to the limit above.
- A server that loads its model on demand without reporting it, and needs longer than the limit, is stood in for on the first question and has loaded by a later one. Raising the limit waits for it instead.
- The local model loads into memory when it stands in, as it does when it is the chosen one.

## Invalidation conditions

- If servers come to report sleep in a common way, then read that instead of the `asleep` field.
- If people ask for a chain of connections, then let them order one themselves and show each destination in the privacy report.

## Validation

Run on Linux (WSL2):

- `tests/test_connection_fallback.py`, against a real HTTP model server: each kind of away, each refusal, a cut after text, a switch after a lookup and before the final answer, a stall while thinking, a limit with a wait, a local model that is missing or fails, the settings, a stop during silence, waking once, and that no other connection is ever asked.
- `tests/test_voice.py`, `imprint/ui/tests/chat.spec.ts` and `voice.spec.ts`: the note shows in Chat and Echo and is kept in Chat history.
- Against the person's own server: asleep, the local model answered and the server was awake about two minutes later and answered the next question in 1.0 s; at a closed port the local model answered; with a wrong key the error was shown.

Run on Windows 11 with the installed Python and a new data directory: at a closed port the first word came after 15.6 s, most of it loading the 4B model, and after 2.4 s once it was loaded.

Not validated: a spoken conversation with Echo while a server wakes, and this on macOS.
