---
title: Release notes
description: Changes to expect when upgrading Istaryo.
---

## Next release

### Needs you says why, and Mend can settle the rest

**Needs you** now says [why each entry needs you](tasks.md#deciding-for-you).
When you let it, Mend looks at what waits for you first and settles what does not need you, such as a Question with a safe recommendation, a notice that only informs or a Task that just needs more work.
Security, data loss, spending, matters of taste, releases and anything you assigned to yourself always stay with you.
**Settled by Mend** lists each decision with its reason, and **Change** offers what you can still do about it.

This is off until you switch it on: tick **Decides for you** under **Mend** in the Board's Dispatcher strip on each device that should do it.

### Decks and canvases in Artifacts

Agents can publish a [deck](artifacts.md#decks), shown one slide at a time with your private notes, and a [canvas](artifacts.md#canvases), a board of live screens you can pan, zoom and open at real size.
Both can be shared with a Public link and presented to people who follow along.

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
Its sandbox is tested on a Mac, but full sessions of the two clients there are not yet.
Hosted sessions are unchanged.

### Land reads CI with older GitHub CLIs

With the GitHub CLI that Ubuntu 24.04 ships, Istaryo could not read the CI of a branch, so Land waited and then went ahead without it.
It now reads CI with any version.

### Stop syncing one workspace

**Stop syncing this workspace…** in a paired device's menu, or `istaryo sync end <pair-id>`, [ends the pairing of one workspace](sync.md#automatic-sync-between-paired-devices) on both devices.
Forgetting or removing a device still ends all of them.
Deleting a workspace now ends its pairings too, and on Windows the files that had to wait are emptied at once and deleted when the dashboard next starts.

Update both devices: until then, the older one shows the pairing as paused.

### Agent sessions leave nothing running

On Linux and in WSL, a session that the Dispatcher or the Agents page started now [ends with everything it started](dispatcher/sessions.md).
Recent versions of Cursor CLI left sandbox processes behind, which added up until a restart.
Those left by earlier sessions go when you restart the device.

### A mistyped workspace command changes nothing

`istaryo workspace <name>` switches only to a [workspace that exists](workspaces.md#workspaces).
It used to create one from any word and switch to it.
To create a workspace, use `istaryo workspace switch <name>`.
