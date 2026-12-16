---
title: Release notes
description: Changes to expect when upgrading Istaryo.
---

## Next release

### New Features land together

Each new Feature now gets [one shared branch per repository](dispatcher/worktrees.md#feature-branches) by default.
Reviewed Tasks join that branch and the combined change goes through review and CI before landing on the project base.
Features already in progress keep their existing workflow, even if you moved a started Task back to Ready.
Standalone Tasks and explicit settings stay as they were.

To keep landing individual Tasks, turn off **Settings → Agents → Land each Feature as a whole** on the devices that start work, or opt out on a single Feature before its first Task starts.
The Dispatcher still needs your permission to work a Feature.

### Dispatched Grok and OpenCode on Apple Silicon

The Dispatcher can now try [Grok and OpenCode inside Seatbelt](dispatcher/clients.md) on an Apple Silicon Mac.
If the sandbox or client cannot start, the client list explains why.
This path still needs live verification on a Mac.
Hosted sessions are unchanged.
