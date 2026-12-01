---
title: ADR 0251 — Paired devices show each other's agents over a live link
description: Each device's sync worker keeps an encrypted relay room open with each paired device it sends to, keyed by the pair's secret; over it a device pushes its Live report every few seconds while the other side watches, and answers requests for an agent's conversation, so the Agents page shows another device's agents as it shows its own.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) (Live), [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) (the conversation trail), [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (answering another device's agents), [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md) and [ADR 0020](0020-explicit-pairing-and-automatic-workspace-sync.md) (the encrypted relay and pairing)

## Context

On 2026-11-29 the owner asked to "see agents from other devices and be able to answer and access their conversations etc like we do for the local agents".

Live ([ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)) reads only this device: its session records and its agents' transcripts. Another device's agents show only as Board holders under "On other devices", with their Task and last checkpoint, because the Board syncs.

Sync between paired devices ([`sync_pairs.py`](../../imprint/sync_pairs.py), [`sync_ws.py`](../../imprint/sync_ws.py)) is a batch exchange:
- Every 60 seconds, or sooner when asked, the two devices meet in the pair's relay room. The one with the lower fingerprint provides; they run a key exchange on the pair's 32-byte secret and swap what changed in each dataset.
- An exchange reads manifests and digests, so it is too heavy and too slow to carry what an agent is doing second by second.
- Learned conversations arrive as memories only after a turn ends and the learner has run.

## Decision

- **A live link per paired device.** The dashboard server keeps one relay room open with each paired device ([`live_link.py`](../../imprint/live_link.py)), next to its sync worker. This device must send to that device and receive from it through active, enabled pairs, so both devices want the link: a pair set to receive only or send only, a paused pair and a forgotten one open none. Pausing one of several pairs keeps the link and narrows what crosses it (below).
  - The room's id is an HMAC of the pair's own room keyed by its secret, so the relay sees an id unrelated to the sync room. It is the room of the active pair with the lowest id, so a device paired in several workspaces has one link to that device and both devices pick the same room whichever pair either paused.
  - The link uses the same relay, the same key exchange on the pair's secret, and the same roles by fingerprint as a sync. Both sides wait in the room for the other device; the relay closes a room nobody joined after an hour, and the link opens it again.
  - A HELLO whose fingerprint is not the pair's peer closes it, on either side: the opening side checks the joining side's HELLO, and the joining side the identity in the opening side's live hello.
  - It reconnects with backoff, from a second up to a minute. A pause, forget or remove closes it at once in the process that made it, and within 2 seconds in another, which reads the pairs again.
  - One process per data directory keeps the links, under a lock of its own beside the sync worker's.
- **Versioned frames, bounded.** After the key exchange each device sends a live hello: the newest and the oldest live protocol versions it speaks, its name, and its active, enabled pairs with the other device, by id, those that send and those that receive. They speak the newest version both know. A device that speaks none of the other's is refused, both say which device to update, and it is tried again after 10 minutes.
  - A frame carries at most 4 MiB. A larger one is opened, since each direction counts its frames, then refused with a notice, and the link stays. Past 8 MiB the WebSocket closes the link and it reconnects. An answer too large for a frame is a refusal.
  - A frame the device cannot read is refused with a notice too, and the link stays: not a JSON object, a request or an answer whose id is not a string of 1 to 64 characters, an answer whose `ok` is not true or false, a malformed pairs list, an unknown kind. An agent whose workspace is not a string is left out. Only a frame that fails to open (altered, dropped or replayed) ends the link.
  - Requests carry an id and get an answer or a refusal within their timeout, 10 seconds unless the caller sets one, counted from the call: a send held up behind other frames or by a full socket counts too. At most 8 from one device are handled at a time. An unknown operation is refused.
- **A device shares only what the pairs both devices have on cover.** It shares the agents whose workspace a pair covers that sends from this device and that the other device has on to receive, as its own Live report holds them: state, activity, Task, tokens, the person's messages and pending prompts. Their counts are counted again over what it shares.
  - Each device learns the other's pairs from its live hello, and a pause or resume later sends the new list over the link, which stays. Sync's exchange swaps the same before any data ([`sync_pairs.exchange`](../../imprint/sync_pairs.py)).
  - A pause on either device hides that pair's workspace on both. The device that paused drops those agents from the report it kept at once, and keeps of every later report and answer only the agents of workspaces it receives through pairs both have on. The other device, told, stops sending them and drops what it kept of the paused pair.
  - Pushes and `live` answers apply the current workspace scope under the send lock, immediately before serialization, sealing and the socket write. A report waiting behind another frame is filtered against the pairs as they are when it is sent, including a pause made locally or already received from the peer while it waited.
  - It never shares its Board holders from other devices, prompts of sessions its Live does not show, or today's token totals, which count every workspace.
  - A report too large for a frame carries its first agents and how many it left out.
- **Push while watched.** When the other device's Agents page is open, its link asks this device to watch, and this device pushes its report every 3 seconds until asked to stop or the link drops. The dashboard asks for 15 seconds at a time while the page polls, so a closed page stops the pushes within seconds. No dashboard open means nothing is pushed.
  - When a watch request times out or fails, the requester treats the remote watch state as unknown: the other device may have applied it before its answer was lost. After 2 seconds it asks for the current wish again, off included, until acknowledged. A late answer to the expired request is ignored.
- **Conversations on request.** The conversation panel asks for an agent's trail through the link. The agent's own device reads it as for its own panel ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)), redacted there, in pages, every 2.5 seconds while the panel is open.
- **The Agents page shows each online device's agents** with the same cards, list and conversation panel as this device's, under the device's name. A device that is not linked keeps today's Board-derived line under "On other devices".
- **Answering, messaging and stopping another device's agents** go over the same link, under [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md).
- **Nothing is stored.** The reports and trails live in the sync worker's memory, and a device that goes offline drops out of Live within seconds.

## Rejected alternatives

The owner chose between three options on 2026-11-29:

- **A live dataset in the periodic exchange.** It needs less new code. But it means a peer's report every 60 seconds or more, conversations only once learned, and answers that take minutes to arrive, so it does not unblock an agent.
- **The periodic dataset first, the live link later.** Rejected for the same reason: the first stage does not meet the request.

Found in review:

- **Each device scoping the link by its own pairs alone.** The first build did. A review on 2026-11-30 (T-byg45) found that pausing one of two workspace pairs on one device left the other device sending that workspace in fresh pushes and answers: only the device that paused knew, and the link stayed up through the other pair. The single-pair case hid it, since pausing the only pair closes the link.
- **Keeping the last acknowledged watch state after a request fails.** A review on 2026-11-30 (T-byg45) found that the peer can apply watch-on before its answer times out. If the page closes during that wait, treating the peer as still off skips the off request and leaves reports running. An unknown state forces reconciliation with the current wish.
- **Scoping a report before waiting for the send lock.** A later review on 2026-11-30 (T-byg45) found that a serialized push or `live` answer could wait behind another frame, then send an agent from a workspace paused during that wait. The pairs announcement queued behind it could not revoke data already sent. Scope validation must happen at the socket write, under the same lock as sealing.

Not weighed by the owner, but considered here:

- **A direct connection between the devices.** Paired devices are often behind NAT on different networks. The relay is how they already reach each other, and it only ever sees ciphertext.

## Consequences

- Each device holds one more WebSocket per linked device while its dashboard server runs, idle but for a keepalive ping every 20 seconds except while someone watches. The relay holds one more room per pair of linked devices.
- A device can see another's agents only while both dashboard servers run. The desktop app keeps its server up.
- Pairs paused on different devices can leave a link open that shares nothing either way until one is resumed.
- A peer's Live report and trails cross the relay encrypted, as synced memories already do. Devices paired one way only have no link: a device that only receives would share nothing, so neither sees the other's agents.
- An older peer without the live protocol stays on the Board-derived line.
- Live's agent shape is now a protocol between devices: a change to it must keep older peers readable, or bump the live protocol version.

## Invalidation conditions

- If the relay starts limiting how long a room may stay open, or how many rooms a device may hold, open the link only while someone watches. The other device then needs a wake-up through the sync exchange.
- If a device holds more than a handful of pairs and the idle links cost noticeable battery or connections, fold them into one link per device on the relay.
- If Live's report outgrows a frame (hundreds of agents on one device), page it.
- If sync's exchange gains another switch that stops a pair's data (per dataset, per project), the live hello and the pairs frame must carry it too.

## Validation

- 2026-11-30 (T-byg45): [`tests/test_live_link.py`](../../tests/test_live_link.py). Two device processes, each with its own data directory and two pairs, meet over a local relay. The watching one gets the other's report every 3 seconds with only the agents of the paired workspaces and no Board holders, and a request gets an answer and an unknown operation a refusal. Pausing one pair on the watching device only, the other device's next reports and answers, as sent, leave that workspace out while the link stays. Pausing the other device's pairs closes the link.
  - In one process, two links over a local relay show the rest. A HELLO from another device closes the link on either side. An older device is refused, and a newer one speaks the older version. An oversized frame, and every kind of frame the device cannot read (malformed JSON, answers and requests with an id that is not a short string, an answer whose `ok` is not a boolean, malformed pairs, an unknown kind), is refused while the link stays, and the same connection answers next. A dropped link reconnects and the watch resumes. A pause of one of two pairs on either device hides its workspace both ways at once and in what is sent next, and a resume shows it again, over one connection. A request held up behind another frame, or with its own frame waiting for room in the socket, still ends at its timeout and the link reads on.
  - The pairs that get a link are tested directly: receive only, send only, paused, forgotten, several pairs with one device, and what a link shows and keeps when the other device has some of them off or the other way.
  - A watch-on applied remotely but answered after its timeout is reconciled with a page that closed while waiting: an acknowledged off stops reports, the late on answer changes nothing, and reopening the page starts reports again.
  - A deterministic send-lock regression queues a real push or `live` answer behind another frame, then pauses a workspace locally or receives the peer's pause. The emitted frames are decrypted and checked before any receiver filtering: all four cases omit the revoked agent, recalculate counts and exclude Board holders and global totals. All four cases failed before scope validation moved under the lock.
- Run on Linux (WSL), 2026-11-30; CI's Windows and macOS jobs run the same tests. Two real devices over the public relay are not checked yet.
- 2026-11-30 (T-byg45), native Apple Silicon macOS with Python 3.12 and the locked base dependencies: all 19 live-link tests, 120 existing sync tests, and 11 ADR, documentation and dispatcher checks pass. This includes the two-process local relay, restored malformed-frame and watch-timeout fixes, and the queued-frame scope regression. Native Windows and two real devices over the public relay were not exercised in this run.
- 2026-12-01 (T-gcx0k): the Agents page shows what comes over the link. `GET /api/agents/live` asks the linked devices to push for 15 seconds on each request and lists each one under `devices`, its agents in Live's shape, each field checked so another release cannot break the page, and a report over 30 seconds old shows nothing. [`tests/test_live_link.py`](../../tests/test_live_link.py) runs the real endpoint against a device over a local relay: the device's agents of the shared workspace show, its holder leaves the Board-derived line, and the pushes stop once the requests do while the link stays. [`tests/test_agents_live.py`](../../tests/test_agents_live.py) covers offline, unreported and stale devices and malformed agents. [`imprint/ui/tests/live.spec.ts`](../../imprint/ui/tests/live.spec.ts) shows each online device's agents under its name as cards and List rows, counted and filtered with this device's, an offline or unreported device on the Board-derived line, remote Message, Stop and answering disabled with their reason, no History, Open Task working, and a 390-pixel phone layout.
- 2026-12-01 (T-z5222): a remote agent's Conversation opens the same side panel. Link op `trail` (`{agent, after?, before?}`) answers with what that device's own conversation endpoint returns, only for agents the pair shares; unknown and unshared agents are refused. A hosted Cursor card uses that device's hosted record reader (ADR 0278), shaped for the same panel; the dashboard opens Conversation over the link for a remote hosted card, never this device's hosted endpoint. `GET /api/agents/remote/{fingerprint}/{id}/conversation` forwards it; the panel polls every 2.5 s while open, stops when closed, shows "<device> is offline" and keeps what was loaded when the link drops, and leaves the message box disabled until Task 4. The panel keeps the agent as its card last showed it while its device is offline, unreported or reports only part of its agents, and closes, as a local agent's does, only when the device reports in full without it. A refusal or failure the other device answers with (`Refused`) is 404 when the agent is not shared and 502 otherwise, never "offline", whatever its words. A page that would outgrow one frame once JSON escapes its non-ASCII text is cut at a line: a poll keeps its first lines and `next` points at the rest, the tail or an earlier part keeps its last lines and `start` points before them. A trail reply re-checks the agent's workspace under the send lock immediately before writing, as Live reports do, and answers with the not-shared refusal when the scope was revoked while the reply waited. [`tests/test_live_link.py`](../../tests/test_live_link.py) covers the op in one process, a page split by lines, a hosted card's reader, a queued trail reply whose scope is revoked locally or by the peer, the real endpoint over a local relay (shared, refused, a remote failure that says "closed", offline), and the two-process relay (trail answer and refuse). [`imprint/ui/tests/live.spec.ts`](../../imprint/ui/tests/live.spec.ts) opens a remote trail, sees a poll update, keeps the panel and what it loaded when both Live and the trail say the device is offline (failing before that fix), leaves Send disabled, and opens a remote hosted card over the peer trail without touching `/api/agents/hosted`.
- Still to come: answering, messaging and stopping another device's agents (T-tmkdh / ADR 0252), and a real check between two paired devices (T-pqyad).
