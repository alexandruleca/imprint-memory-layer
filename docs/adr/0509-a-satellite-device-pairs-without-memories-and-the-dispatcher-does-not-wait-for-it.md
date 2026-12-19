---
title: ADR 0509 — A satellite device pairs without memories, and the Dispatcher does not wait for it
description: A phone pairs like any device but says in its paired handshake that it is a satellite; it is sent no memories, facts or source snapshots, keeps the small datasets it offers, builds its manifest without Qdrant, and a laptop's Dispatcher neither waits for it nor sends it claims.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md) (one sync implementation), [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) (a claim reaches the paired devices first), [ADR 0451](0451-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md) (claims over the live link), [ADR 0486](0486-board-work-is-a-device-choice.md) (Board work is a device choice), [ADR 0510](0510-a-linked-device-searches-chats-and-ingests-for-a-satellite.md) (what a linked device does for a satellite), [sync](../sync.md#automatic-sync-between-paired-devices), [threat model](../threat-model.md#a-satellite-device)

## Context

The person asked on 2026-12-19 for an Android app that pairs through sync like any device and does everything a laptop does in Istaryo except coding, agents and the Dispatcher.
The feasibility analysis is Artifact A-xsvhq. The person chose the satellite design on the same day.

A phone cannot hold the person's workspace as a laptop does.
The live installation on Northrend held 268,292 memories on 2026-12-19: 3.3 GB in Qdrant and 463 MB of source snapshots.
A paired sync sends about 15 MB of JSON per 500 memories with their 1,024-dimension vectors (`sync_ws.py:63`), so the first sync would move about 8 GB.
Qdrant cannot run there as Istaryo starts it: `qdrant_runner` downloads a binary and runs it, and Android 10 and later refuse to run files from an app's data folder.
The datasets the phone needs are small: the Board's database is 31 MB, Notes 13 MB, Artifacts 55 MB, core memories 1.2 MB and skills 0.8 MB.

The sync code sends a phone all of it today:

- `paired_datasets()` always takes memories and facts, and adds only the extras the device's own handshake offers (`sync_delta.py:73-78`).
- `sources` is a dataset but not an extra, so source snapshots always travel.
- The memory stream's header must say `"vectors": true` (`sync_ws.py:1115`).
- The handshake's manifest reads Qdrant (`sync_delta.py:114`, `sync_pairs.py:337`).

The Dispatcher would wait for a phone that sleeps.
Before it starts an agent, `dispatch/claimcheck.py` waits up to 120 s (`WAIT_SECONDS`) for the claim to reach every active pair seen in the last 600 s (`SEEN_WITHIN`).
It holds claims while a pair's last exchange failed (`last_error`) or the pair is receive-only (`_peer_hold`).
A phone that was online a few minutes ago and is now in Doze would delay every Dispatched run by up to two minutes, and a failed exchange with it would stop claims.

## Decision

A **satellite** is a paired device that keeps only the person's small datasets and asks a paired laptop for everything that needs memories or models.
The Android app is the first satellite.

**The handshake says so.**
A satellite's paired handshake carries `satellite: true`, beside the extras it offers, as `core_tiers` and `deletions` do.
A device that serves satellites says `satellites: true` in its own handshake.
A satellite opens an exchange only with a device that says so; with an older one it stops before any transfer, and the pair shows which device needs an update.
The flag is learned again at every handshake and kept in the pair record.

**What a satellite takes and offers.**
A device sends a satellite no memories, facts or source snapshots, and takes none from it.
Nor does it show them: the manifest it lists for a satellite holds only the small datasets, so no fact's or snapshot's key reaches the phone, and the device reads no Qdrant for it.
It exchanges the extras both devices offer, as today: Board (`tasks`), `notes`, `artifacts`, `core`, `registry`, and `recordings` when both turn `sync.recordings` on.
Reminders become such a dataset in [ADR 0513](0513-reminders-sync-between-paired-devices.md).
A Note written on a satellite reaches a laptop as a Note, and the laptop makes its searchable copy as a receiving device already does.
A capture shared to the phone goes to a laptop through the `ingest` op of [ADR 0510](0510-a-linked-device-searches-chats-and-ingests-for-a-satellite.md), not as a memory without a vector.

**No Qdrant on a satellite.**
A satellite runs this repository's Python sync code, so there is still one implementation ([ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)).
Its manifest and exchange never import `qdrant_client`, `numpy` or `llama_cpp` and need no Qdrant.
The memory stream and its vector requirement stay as they are, because a satellite never opens one.

**The Dispatcher leaves satellites out.**
A satellite runs no agents, so it never claims a Task and cannot make a claim that competes with a laptop's.
`claimcheck` leaves satellite pairs out of the devices it waits for and of the holds it applies.
The Dispatcher asks no exchange at once with a satellite and sends it no `claim` over the live link.
A device learns that its peer is a satellite before it could count it as a device seen now:
- the satellite says `satellite: true` in the first authenticated message of a paired handshake, and the same update that records the pair as seen stores it, so a handshake that ends there still leaves the pair out;
- its live hello says `satellite: true` and `claims: false`; the link writes that into every pair with the device, and the Dispatcher of that process leaves it out at once, and still after the link drops, until the next hello;
- a satellite refuses a `claim` that reaches it anyway.
A pair whose other device never said it is a satellite, such as one of an older release, is a laptop, waited for and held on as ADR 0352 says. No state is left in which a device of this release is seen but not yet known.
A satellite shows the Board to the person, who can create, comment, move and approve there.
Its `platform:<device>` setting says it takes no Board work, so a Task is never targeted at it.

**Pairing stays the same, without the whole-workspace sync.**
A satellite pairs with the share code, SPAKE2, the device approval and the relay as any device does.
Its pairs are two-way, because the phone writes Notes and Tasks and the live link needs pairs that send both ways.
A desktop's pairing session goes on to send each device's whole workspace once. A session with a satellite on either side ends once paired instead, and the paired exchange brings the small datasets:
- a satellite's grant says `satellite: true`, so a device that pairs with one stops there too;
- a satellite takes no one-time sync without a pairing, and refuses the whole-workspace requests an older desktop sends.

## Rejected alternatives

- **A full replica, "a laptop in the pocket".** About 8 GB at the first sync and Qdrant shipped inside the APK, plus models, battery and mobile data, and a lost phone would carry the whole memory.
- **A remote control with no local data.** It is useless offline and is not a device: no Board, Notes or Artifacts without a laptop.
- **ADR 0486's Board-work switch as the satellite's base.** Switched off, it hides the Board and its Needs-you entries from the person on that device, which the phone exists to show. It also does nothing on the laptop, whose claim check would still wait for the phone.
- **A native rewrite of the sync protocol in Kotlin or React Native.** It contradicts ADR 0018. The sync files had 142 commits, 110 of them since 2026-11-19, and `live_link.py` had 21 since it appeared on 2026-11-30, so a port would chase it every week.
  The protocol has byte-level traps: python-spake2 0.9 derives its M and N points with its own HKDF ("SPAKE2 arbitrary element"), not RFC 9382's constants.
  The code is about 4,400 lines of protocol, 4,500 of dataset adapters and 19,000 of stores.
  It stays plan B if the spike (Task T-cx0ya) shows embedded Python is too heavy: Expo or React Native with a Kotlin module for the crypto and protocol, checked against test vectors that CI generates from Python.

## Consequences

- A phone's first sync moves about 100 MB instead of about 8 GB, and the phone holds no memories, facts or snapshots to lose.
- Search, chat, transcription and captures need a paired laptop online ([ADR 0510](0510-a-linked-device-searches-chats-and-ingests-for-a-satellite.md), [ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md)). Offline, the phone has its local datasets and an exact search over them.
- Two shapes of pair exist, and every new dataset has to say whether a satellite takes it.
- Dispatched runs no longer wait for, or stop on, a sleeping phone.
- A paired device that falsely says it is a satellite only gives up the memories it would have received and the claims it would have been told about. It is a paired device, trusted as the person's own (T3).
- A desktop's handshake digest covers its memories, so a memory change there starts a handshake with the phone that then transfers nothing. It costs a few frames and no data.
- Older desktops cannot pair with a satellite until they update, and the APK ships with the desktop's version ([ADR 0514](0514-the-android-app-ships-as-a-signed-apk-in-each-github-release.md)).

## Invalidation conditions

- If the spike or the MVP shows that embedded Python cannot run the sync core on a phone within its size, start-up and memory limits, then the Qdrant-free code path stays, but the satellite moves to plan B and this record names the second implementation and its test vectors.
- If an offline semantic search on the phone is built (the optional "pocket memory" phase), then a satellite takes a selected part of the memories, and this record is amended to say which.
- If a satellite starts running agents, then it claims Tasks and the Dispatcher must wait for it again.

## Validation

Proposed: the desktop side and the satellite's sync core are built; no phone has synced yet.
The code paths above were read on `dev` at 31ebc441 on 2026-12-19, and the sizes come from the live installation's `/api/stats` and data folder that day.
Task T-cx0ya's spike measures the Qdrant-free sync core on an emulator.
Task T-wxh90 built the handshake flag, the small manifest and the Dispatcher's exemption. On Linux (WSL2, Python 3.12):
- `tests/test_satellite_sync.py` runs a paired exchange with a satellite in a fresh interpreter that refuses `qdrant_client`, `numpy` and `llama_cpp`. The phone is shown and sent no memory, fact or snapshot, and the Board, Notes and reminders travel both ways;
- `tests/test_sync_pairs.py`, through a real relay: pairing ends the session whichever side the satellite is on and moves no workspace; a satellite takes no one-time sync and refuses an older desktop's whole-workspace request;
- the Dispatcher's exemption, including a hello that was not written and a link that dropped, in `tests/test_satellite_sync.py` and `tests/test_dispatch_claims.py`.
