---
title: ADR 0511 — A phone is woken by encrypted Web Push through a stateless gateway on the relay
description: When something waits for the person, the device where it happened sends an end-to-end encrypted Web Push message to an endpoint the phone handed over the pair; the default endpoint is a gateway on the relay that opens a sealed Firebase token and forwards the ciphertext, storing nothing, and UnifiedPush and polling remain as alternatives.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md) (the satellite), [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (answering agents from another device), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) (several relay instances), [threat model](../threat-model.md#a-satellite-device)

## Context

The phone's main use is answering what waits for the person: an agent that asks a question or permission, a Task in Review or a Question in Needs you, a comment addressed to them.
Android does not let an app sync once a minute in the background.
WorkManager runs a job at most every 15 minutes, and a phone lying still in Doze can wait hours.
The relay keeps no mailbox, so both devices must be online at once for a message to pass.
Without push, the case the phone exists for arrives late.

The person accepted push on 2026-12-19 on two conditions: that it works properly and that it costs nothing.

What was weighed:

- **Firebase Cloud Messaging (FCM) sent directly by each laptop** needs Firebase credentials on every laptop. The repository is public, so they would be a secret inside a public binary, and anyone holding them could send to the app.
- **UnifiedPush through ntfy** needs the person to install a distributor app that keeps a connection open.
- **FCM gives a high-priority message** to a sleeping app only for notifications the person sees; a message that shows nothing is lowered in priority.
- **Web Push encryption (RFC 8291)** seals a message for a key the receiving app holds. UnifiedPush distributors carry the same format.

## Decision

**The phone makes the keys and the endpoint.**
The phone generates a Web Push key pair (P-256) and an authentication secret, and takes an FCM token.
It asks the relay's push gateway for an endpoint of the form `https://push.<relay>/v1/<sealed token>`; the default is `push.quentistaryo.com`.
The gateway seals the FCM token with a key only the relay holds and keeps no list of tokens.
Every relay instance holds the same sealing key, so any instance can open any endpoint.
The phone sends the endpoint and its public keys to each paired device over the pair, which is already encrypted, and sends new ones when the token changes.

**The device where it happens sends.**
The device where the event happens sends the message: the device that runs a waiting agent, or the device on which a Task entered Review, a Question was asked or a comment addressed `user`.
A waiting agent is announced only when its prompt still waits 15 seconds after it was asked, so a prompt answered at the terminal sends nothing, and its message names the client and the kind of answer, not what it asks.
A change that arrived by sync sends nothing, so several laptops do not notify for the same event.
The message is small: its kind, a redacted title and the id to open.
It is encrypted with RFC 8291 for the phone's keys and posted as a Web Push request to the endpoint.

**The gateway only forwards.**
The gateway opens the sealed token and forwards the ciphertext to FCM as a data message. It cannot read the content.
It asks for high priority only for a message the phone will show as a notification.
It limits the rate per token and per sending address, and it logs neither tokens nor payloads.
The Firebase service account exists only in the relay's deployment, never in the repository or on a person's device.

**The phone shows, then catches up.**
The phone decrypts the message and shows the notification at once.
It then runs a short sync or opens the live link to bring the details.

**Alternatives keep working.**
A phone without Google services hands over an endpoint from a UnifiedPush distributor instead, and the laptops send the same encrypted request to it.
Whoever runs their own relay can run the gateway with their own Firebase project, use the public gateway, which sees only ciphertext, or use UnifiedPush.
WorkManager polling stays as the safety net when no push arrives.
Reminders need no push: the phone schedules them itself ([ADR 0513](0513-reminders-sync-between-paired-devices.md)).

## Rejected alternatives

- **No push, only polling.** 15 minutes to hours of delay on the phone's main use.
- **FCM sent directly from each laptop.** The credentials would ship in a public binary and let anyone send to the app; Google would also see unencrypted content unless the laptops encrypted it anyway.
- **UnifiedPush only.** Every person would have to install and keep a distributor app running. It stays the alternative for phones without Google services.
- **A gateway that stores tokens per device.** It would be a list to protect and lose; a sealed token in the URL needs none.
- **Plain FCM notification payloads.** Google would read the titles of Tasks and the questions agents ask.

## Consequences

- A waiting agent or Task reaches the phone in seconds, also from Doze, when the notification is visible.
- Google sees when a message arrives, its size and the app's token. The relay sees the same, plus the sending device's address. Neither sees the content.
- The relay gains a stateless HTTP endpoint, a sealing key and a Firebase credential to keep secret, shared by its instances.
- Checked on 2026-12-19 against [Firebase pricing](https://firebase.google.com/pricing) and the [HTTP v1 service account instructions](https://firebase.google.com/docs/cloud-messaging/send/v1-api).
  FCM sending has no charge on the Spark (no-cost) plan, and sending through the HTTP v1 API with a service account needs no billing account.
- The remote control Feature (Task T-cm4yh) reuses the same sender on the desktop (`imprint/web_push.py`).

## Invalidation conditions

- If FCM starts charging for these messages or requires a billing account, then the gateway is switched off, and UnifiedPush and polling remain.
- If Google stops delivering high-priority data messages that lead to a visible notification, then the gateway sends notification messages that carry no content, and the phone fetches the details by sync.
- If a relay's sealing key leaks, then the key is rotated and every phone asks for a new endpoint; a token opened by a stranger lets them send ciphertext the phone rejects, not read anything.

## Validation

The constraints come from the Android and FCM documentation cited in Artifact A-xsvhq, read on 2026-12-19.
Task T-qb5tt covers the relay and sender with local substitutes for OAuth and FCM and the RFC 8291 example.
Delivery on Istaryo's Firebase project and on a sleeping phone remains unverified.
Task T-sc9dn builds the phone's side.
