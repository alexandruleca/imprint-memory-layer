---
title: ADR 0297 — Each Dispatcher role may pin its own client
description: Each session-starting Dispatcher role on a device and workspace may pin one client (or Any for Rotation); selection is assignee, then the role pin, then dispatch.default_client, then Rotation, with Review independence and an unavailable-pin fallback.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0261](0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md) — client selection: an optional pin per session-starting role sits between a Task's assignee and `dispatch.default_client` / the Rotation
  - [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) — its invalidation for "a client of its own per role": the pin is stored beside the role in `data/dispatch.sqlite3`
  - [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) — its reviewer: a Review pin is used when it did not do the work; otherwise the next allowed client
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (allowed clients)

## Context

Alex (2026-12-01, during the Mend grill): "add to the selector some default sandboxes to each role if the user wants it, for example the user could set cursor always for review".

Today the only choices are `dispatch.default_client` for unassigned work and Rotation through the allowed clients ([ADR 0261](0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md)). Reviews already go to the next client that did not do the work ([ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md)). [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) already foresaw a per-role client as a reason to amend.

## Decision

**Pins per session-starting role.** On each device and workspace, every role that starts agent sessions may pin one client, or stay on **Any (Rotation)**. The list of such roles is `CLIENT_ROLES` in [`store.py`](../../imprint/dispatch/store.py): `work`, `review`, `refine`, `land` for Land's landing sessions, and `mend` for when Mend starts sessions. Pins live in `data/dispatch.sqlite3` (`role_clients`), like the role switches, and are not synced.

**Who sets them.** Only the person: a select next to each session-starting role on the Board's Dispatcher strip, or `imprint tasks dispatch client <role> <client|any>`. The CLI refuses Dispatched sessions ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)). The Board's `PUT /api/tasks/dispatch` accepts `role_clients`.

**Precedence** for choosing a client for a role:

1. The Task's own client assignee (unchanged).
2. The role's pinned client, when set and allowed where the project lives.
3. `dispatch.default_client`, when set and allowed.
4. The Rotation ([ADR 0261](0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md)).

**Review independence.** When Review is pinned to the client that did the Task's work, the next allowed client reviews that Task. The Board's strip says so once for the next such review. A model reviewing its own work tends to share its blind spots.

Review also uses its pin for read-only hand-back judgments ([ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md)).

**Unavailable pin.** When a role's pinned client cannot run on this device (not installed, not signed in, sandbox unavailable, or unticked), that role falls back to the Rotation alone (not through `dispatch.default_client`), and the strip says so once while the pin stays unavailable.

## Rejected alternatives

- **Only `dispatch.default_client`.** It cannot send reviews to Cursor while work stays on Claude Code.
- **Pins as keys in `config.json`.** Settings are per device but not per workspace; role switches are already per workspace in `dispatch.sqlite3`, and only `imprint tasks dispatch` refuses Dispatched sessions.
- **Letting a Review pin review its own work.** Defeats the second pair of eyes that ADR 0221 chose.

## Consequences

- A device can pin Cursor for every review and leave Work on Rotation, or pin different clients per role.
- Land and Mend inherit the same table and CLI without a further schema change.
- The strip grows a select per session-starting role and short notes for independence and unavailable pins.
- `dispatch.default_client` remains the global opt-out under Any; a role pin sits above it.

## Invalidation conditions

- If pins should sync across paired devices, they move to a Board setting and this record is amended.
- If another Dispatcher role starts an agent session, it joins `CLIENT_ROLES`.

## Validation

- `tests/test_dispatch_clients.py` `RoleClientTests`: precedence (assignee → role → default → Rotation), unavailable pin → Rotation with a strip note, Review independence with a strip note, a Review hand-back using the Review pin, Land/Mend pin storage, a landing start using the Land pin, and status reporting pins.
- `tests/test_dispatch_clients.py` `RoleClientCliTests`: `imprint tasks dispatch client`, its refusal inside a Dispatched session, and `PUT /api/tasks/dispatch` with `role_clients`.
- `imprint/ui/tests/board.spec.ts`: Chromium verifies that the Land switch and the landing client selector work independently.
- Dashboard TypeScript, lint and the static production build passed on Linux.
- **Not run:** a day of real runs with Review pinned to Cursor CLI.
