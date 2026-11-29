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

- **A live link per paired device.** The dashboard server's sync worker keeps one relay room open with each paired device. The pair must be active and enabled, and this device's policy must send to it.
  - The room's id is derived from the pair's own room and secret, so the relay sees an id unrelated to the sync room.
  - The link uses the same relay, the same key exchange on the pair's secret, and the same roles by fingerprint as a sync.
  - A HELLO whose fingerprint is not the pair's peer closes it.
  - It reconnects with backoff, and closes when the pair is paused, forgotten or removed.
  - A device paired in several workspaces still has one link to that device.
- **Versioned frames, bounded.** The two devices first agree on a live protocol version. Each frame has a size limit. Requests carry an id and a timeout, and an unknown operation is refused.
- **A device shares only what the pair covers.** It shares the agents whose workspace a pair with that device covers, as its own Live report holds them: state, activity, Task, tokens, the person's messages and pending prompts. It never shares its Board holders from other devices.
- **Push while watched.** When the other device's Agents page is open, its link asks this device to watch, and this device pushes its report every 3 seconds until asked to stop or the link drops. No dashboard open means nothing is pushed.
- **Conversations on request.** The conversation panel asks for an agent's trail through the link. The agent's own device reads it as for its own panel ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)), redacted there, in pages, every 2.5 seconds while the panel is open.
- **The Agents page shows each online device's agents** with the same cards, list and conversation panel as this device's, under the device's name. A device that is not linked keeps today's Board-derived line under "On other devices".
- **Answering, messaging and stopping another device's agents** go over the same link, under [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md).
- **Nothing is stored.** The reports and trails live in the sync worker's memory, and a device that goes offline drops out of Live within seconds.

## Rejected alternatives

The owner chose between three options on 2026-11-29:

- **A live dataset in the periodic exchange.** It needs less new code. But it means a peer's report every 60 seconds or more, conversations only once learned, and answers that take minutes to arrive, so it does not unblock an agent.
- **The periodic dataset first, the live link later.** Rejected for the same reason: the first stage does not meet the request.

Not weighed by the owner, but considered here:

- **A direct connection between the devices.** Paired devices are often behind NAT on different networks. The relay is how they already reach each other, and it only ever sees ciphertext.

## Consequences

- Each device holds one more WebSocket per paired device while its dashboard server runs, idle except while someone watches. The relay holds one more room per pair.
- A device can see another's agents only while both dashboard servers run. The desktop app keeps its server up.
- A peer's Live report and trails cross the relay encrypted, as synced memories already do. A pair set to receive only shares nothing over the link.
- An older peer without the live protocol stays on the Board-derived line.
- Live's agent shape is now a protocol between devices: a change to it must keep older peers readable, or bump the live protocol version.

## Invalidation conditions

- If the relay starts limiting how long a room may stay open, or how many rooms a device may hold, open the link only while someone watches. The other device then needs a wake-up through the sync exchange.
- If a device holds more than a handful of pairs and the idle links cost noticeable battery or connections, fold them into one link per device on the relay.
- If Live's report outgrows a frame (hundreds of agents on one device), page it.

## Validation

None yet: this records the design the owner chose. The Board Tasks tagged `remote-agents` implement and validate it: a two-process test over a local relay, and a real check between two paired devices.
