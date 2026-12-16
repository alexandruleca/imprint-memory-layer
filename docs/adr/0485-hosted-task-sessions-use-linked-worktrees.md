---
title: ADR 0485 — Hosted Task sessions use linked worktrees
description: Grok and OpenCode need a separate checkout to commit without making the main Git directory writable.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0297](0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md) — offer the project's hosted clients on a Task
- Related: [ADR 0477](0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)

## Context

A person can start a hosted session on a Task from the Board.
Grok and OpenCode can edit in the main project folder but cannot commit there under the existing sandbox policy.
Using the project folder for a Task could also mix the person's edits with the session's changes.

## Decision

Offer the hosted clients found in the Task's project on its card and in its drawer.
Carry the selected client through its model and mode choices to the start request.
An omitted client still selects Cursor.
For a Grok or OpenCode Task, prepare a session-specific linked Git worktree on the Task branch, preserving the project's subfolder and checking its handoff.
Require both the sandbox and the Board connection.
The session claims the Task through its own server, checkpoints its work and requests Review.
The host manages the checkout independently of the claim.

## Rejected alternatives

- Letting the client write the main Git directory would widen the existing sandbox boundary.
- Sharing a Dispatcher's worktree risks concurrent edits and leaves two owners responsible for cleanup.
- Removing a checkout on the strength of a checkpoint alone would lose uncommitted changes and hide unpublished work.

## Consequences

The session cannot start on an occupied branch or without a Git repository.
Once it ends, Git can remove its clean checkout if it has no work of its own or its commits are verified on the remote branch.
Keep the branch itself and retain a dirty, locked, changed or unverifiable checkout.
A reopened session can return to its retained worktree or recreate its clean checkout.
Ordinary hosted sessions still start in the project folder.

## Invalidation conditions

Revisit this if the sandbox can safely isolate commits without a linked checkout, or if hosted and Dispatched sessions share ownership of a Task's checkout.

## Validation

- The hosted browser tests cover the card and the drawer at desktop and phone widths, the selected client in the request and continued Cursor support.
- The hosted integration tests exercise both client protocols with stand-ins, the actual sandbox, Board calls over MCP, commits in a disposable repository, publication, Review and cleanup.
- No service account or live model is needed for these tests.
