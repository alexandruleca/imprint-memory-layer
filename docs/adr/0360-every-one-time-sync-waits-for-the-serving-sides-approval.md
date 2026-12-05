---
title: ADR 0360 — Every one-time sync waits for the serving side's approval
description: The serving side accepts a one-time sync session only when the person answers yes, whatever device fingerprint the session names; the "trust" answer accepts that session alone and no longer remembers the fingerprint, and paired devices keep syncing without a question.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md) — device trust no longer accepts a one-time session without asking; the PIN and the approval prompt are unchanged
- Related: [ADR 0020](0020-explicit-pairing-and-automatic-workspace-sync.md) (pairing, which repeat syncs between known devices use), [ADR 0073](0073-remove-a-pairing-from-one-device.md) (removal still clears the old trust list), [sync](../sync.md#device-approval), [threat model](../threat-model.md)

## Context

A one-time sync starts from a share code. The code's PIN authenticates the session; after the key exchange the serving side shows the joining device's hostname, user, OS and fingerprint and asks whether to accept it ([ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)).

Until this record, an answer of "trust" also wrote the device's fingerprint to `data/trusted_devices.json`. Every later one-time session whose greeting named a fingerprint on that list was accepted without the question (`serve_session` in `imprint/sync_ws.py`).

A fingerprint is an identifier, not a secret. It is in the provenance of every memory a device stores, and `imprint sync serve` prints it. ADR 0018 already noted that trust "skips the question, never the code". That leaves the question resting on a value that does not prove which device is asking.

Repeat syncs between the person's own devices no longer need the trust list. [ADR 0020](0020-explicit-pairing-and-automatic-workspace-sync.md) pairs them: both devices approve, and the pairing carries a 256-bit secret of its own.

## Decision

The serving side accepts a one-time session only when the person answers yes, on the CLI prompt or the dashboard's **Accept** button. It asks whatever fingerprint the session names.

- **Paired sessions** are accepted without asking, as before: their pairing was approved on both sides when it was made, and they authenticate with the pairing's secret.
- **The trust answer is removed.** The CLI asks `[y]es / [n]o`; the dashboard shows **Accept** and **Reject**.
- **Older clients still work.** `trust`, which dashboards and CLIs of earlier releases send to `/api/sync/approve` or `submit_approval`, accepts that session only and remembers nothing.
- **The trust file is not read.** Nothing reads `data/trusted_devices.json` to accept a session. The file is left in place, and forgetting or removing a pairing still removes that device's entry, as ADRs 0020 and 0073 describe.

## Rejected alternatives

- **Keep trusting by fingerprint, but bind trust to a key the device proves in the handshake.** That is what a pairing already is: a secret both devices hold, approved on both sides (ADR 0020). A second mechanism for the same job would need its own storage, revocation and sync rules.
- **Turn each trusted fingerprint into a pairing on upgrade.** A pairing needs both devices' approval and a secret exchanged inside an authenticated session. The trust list holds only fingerprints, hostnames and dates, so there is nothing to build a pairing from.
- **Delete `data/trusted_devices.json` on upgrade.** It would remove the person's data with no gain, since nothing reads it to accept a session. Keeping it also lets a rollback to an earlier release find the list it wrote.
- **Refuse `trust` with a 400.** A dashboard page loaded before the upgrade would then fail to accept a session the person meant to accept. Treating it as a plain accept keeps that working and grants nothing the person did not choose for this session.

## Consequences

- One-time syncs between devices that are not paired always ask on the serving side. Someone who relied on trust for repeat syncs pairs the two devices instead, and they then sync without a question.
- An unattended `imprint sync serve` with no one to answer no longer completes for a device that was trusted: the prompt gets no answer and the session is rejected.
- Removed: `sync_ws.save_trusted_device` and the `trusted` event. `load_trusted_devices` remains for the cleanup that forgetting and removing a pairing do.
- **Migration:** none. `data/trusted_devices.json` is kept as it is, and the release ignores it for acceptance.
- **Rollback:** an earlier release reads the same file and trusts the devices it lists again.

## Invalidation conditions

- If a device's fingerprint becomes something it must prove, such as a public key it signs the handshake with, then trusting a device for one-time sessions can be reconsidered.
- If pairing is removed or can no longer serve repeat syncs between the person's devices, then this record is reopened with it.

## Validation

- `tests/test_sync_live.py`:
  - `test_a_one_shot_session_waits_for_approval_whatever_fingerprint_it_names` writes the joining device's fingerprint to `data/trusted_devices.json` as an earlier release did. It checks the serving side still emits `approval_required`, a rejection ends the session, and nothing is exported. The test fails on the code before this record.
  - `test_an_earlier_dashboards_trust_answer_accepts_this_session_only` checks `trust` completes the sync, emits no `trusted` event and writes no trust file.
- `tests/test_sync_pairs.py`: the forget and remove tests still see the device's entry leave the trust list an earlier release wrote, and paired sessions still auto-accept.
- The dashboard's TypeScript check, lint and Playwright sync tests pass with the two-button prompt.
