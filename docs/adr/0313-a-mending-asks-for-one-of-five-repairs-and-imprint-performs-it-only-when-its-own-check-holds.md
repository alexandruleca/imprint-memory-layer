---
title: ADR 0313 — A mending asks for one of five repairs, and Imprint performs it only when its own check holds
description: A running mending requests one of five repairs through mend_repair; Imprint re-runs its own check, performs or refuses, and logs every request.
---

- Status: Amended
- Date: 2026-12-02
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — the five checked repairs from that design are now a tool
  - [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — mending sessions may ask for those repairs; diagnosis and comment-only claim rules stay
- Amended by: [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — `mend_decide`, a second tool for decisions, logged with the repairs
- Related: [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md), [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md), [the Board](../tasks.md)

## Context

[ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) committed Mend to five repairs that a mending asks for and Imprint's own code re-checks before performing, so repairs never rest on the agent's confidence and still work when the client's sandbox cannot reach the network ([ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md)). [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) shipped diagnosing sessions and left repairs to a later Task. On 2026-11-30/12-01 those five repairs were done by hand; Mend 4 (T-eanp8) makes them available through a tool.

## Decision

A running mending (the process carries `IMPRINT_DISPATCH_RUN` for an unfinished `mend` run) may call the MCP tool `mend_repair` with one of five repairs and its evidence. Imprint re-runs its own check and performs the repair only when the check holds. Anything else becomes a Question ([ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)) or a Backlog Task. The five repairs and their checks:

1. **remove_blocker** — the named Task's Blocker is Done and its work is proven on the Task's base by the landed check ([ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md)); Imprint unlinks that Blocker.
2. **repoint_handoff** — the Task's recorded handoff commit is on no reachable remote, and the branch has a tip on a remote; Imprint records a system checkpoint at that tip (no claim required).
3. **release_claim** — the Task's claim is Stale and the holder's process on this device is gone (a live process refuses even when the lease timed out); Imprint releases the claim as system.
4. **rerun_ci** — the named GitHub Actions run finished as failed or cancelled, and Mend has not already re-run that run; Imprint runs `gh run rerun` once and remembers it on this device.
5. **comment_instructions** — the text includes numbered steps; Imprint comments them on the Task for the next worker or reviewer.

Imprint checks for a live interactive holder in the Board transaction that writes a repair or submits a Task-associated CI rerun.
Handoff repair checks advertised refs on all configured remotes and refuses when reachability is unknown or the checkpoint changed during the check.
Stale claim repair clears only the claim and preserves the Task's status.
CI rerun reservations are written before submission and kept when submission fails or its result is uncertain, to prevent duplicate reruns.
Every request, performed or refused, is a separate Mend log entry with its reason and the shared run ID.
The final diagnosis uses the run ID as its entry ID so repeated finalization records it once.
When the mending finishes, Imprint includes refusals in the diagnosis log and in a diagnosis comment on the mending's Task.
A refusal alone does not count as a diagnosis.
No repair touches a Task held by a live interactive session.
No repair merges, pushes, deletes, moves a status, changes settings, edits skills or touches the person's checkout.
The built-in Mending section of `imprint-dispatch` tells the session to ask through `mend_repair` and to put refusals in its diagnosis.

## Rejected alternatives

- **Letting the session change Board links and claims itself.** Already rejected in ADR 0299: repairs must rest on Imprint's checks, and Codex's sandbox has loopback-only network.
- **Trusting the agent's evidence for the check.** Evidence is logged for the person and the diagnosis; the check is Imprint's own (landed, remote reachability, process liveness, prior re-run, numbered text).
- **A claim required to repoint a handoff.** Claiming would take over Stale claims and empty Handoffs (ADR 0311); a system checkpoint writes the tip without a claim.

## Consequences

Mendings can free stuck flow where a repair is proven safe, including from sandboxed clients. The Mend log gains repair rows beside diagnoses. Switch-off exemption, on-demand mend, the Agents log page and the daily digest remain later Tasks.

## Invalidation conditions

If a sixth repair is needed, amend this record with its check rather than letting the session act unchecked. If `gh run rerun` is unavailable on a device that must clear CI symptoms, record that limit and keep the refusal path. If Alex chooses that mendings may change links directly, supersede this record and ADR 0299's repair rule together.

## Validation

Python tests cover each repair performed when its check holds and refused when it does not (Blocker not landed, commit present on a remote, live holder process, second re-run of one CI run, live interactive holder), that only a running mending may call the tool, and that refusals are logged and appear in the finished diagnosis.
Focused regressions cover a holder or checkpoint arriving during lookup, reachability through a second remote, missing Git objects, status preservation, overlapping CI requests and uncertain submissions, and a mending that ends with refusals but no diagnosis. `docs/tasks.md` and the built-in Mending skill describe the tool.
