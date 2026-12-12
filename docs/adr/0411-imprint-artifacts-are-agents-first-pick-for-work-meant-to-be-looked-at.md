---
title: ADR 0411 — Imprint Artifacts are agents' first pick for work meant to be looked at
description: Imprint's handshake, its rules blocks and a built-in imprint-artifacts skill tell agents to publish anything made to be looked at as an Imprint Artifact and give its link, unless the person asks for another place.
---

- Status: Proposed
- Date: 2026-12-12
- Related: [ADR 0410](0410-agents-publish-artifacts-through-two-core-mcp-tools.md), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md), [ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md), [ADR 0214](0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md)

## Context

The owner asked that agents use Imprint's Artifacts first, in general, unless told otherwise.
Agents reach for whatever their client offers: Claude's built-in artifacts, other artifact servers connected to the same client (the owner's Claude Code also has a claude.ai artifacts connector whose instructions tell Claude to publish there unasked), or a loose HTML file in the working folder.
Imprint speaks to every connected client through its MCP handshake instructions, writes a rules block into the clients' instruction files (short once agents keep searching first, [ADR 0214](0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md)), and ships built-in skills every client loads or lists ([ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)).
How to write a good page (sizes, themes, sandbox limits, the CDNs allowed) is too long for a rules block.

## Decision

The rule is:

> Anything made to be looked at rather than kept in the codebase (a page, report, document, diagram, mockup or deck) is published as an Imprint Artifact, and you give its link. Use another artifact service or a plain file only when the person asks for it.

It goes in three places:

- Imprint's MCP handshake instructions, in both the full and the core profile, so every client gets it;
- one line in the rules block Imprint writes, the short one and the full one;
- a new built-in skill, `imprint-artifacts`, holding the authoring guide: when to make an Artifact, the Kinds, the sandbox and its CDNs, page rules for widths and themes, Versions and change notes, and later the canvas and deck formats.

The rule names other artifact tools explicitly, since another server's instructions may say the opposite.
Work that belongs in the codebase (source, its documentation, tests, configuration) stays a file there.

## Rejected alternatives

- **Only the skill.** Clients load a skill when its description matches the task, and a request like "write up the plan" does not mention artifacts.
- **Only the handshake.** Clients that keep Imprint's rules block in their own instruction files read it every turn, while handshake instructions can be dropped from long sessions.
- **A setting that turns the rule on.** The owner asked for it as the default for every agent.

## Consequences

The rules block grows by one line; ADR 0214's comparison of search-first shares before and after the switch to the short block now spans this change too, so the next comparison notes when it landed.
Agents in a session where the person asked for a claude.ai artifact or a file still make one.
A Dispatched session publishes an Artifact only when its Task calls for something to look at, such as a report.

## Invalidation conditions

- If agents still create artifacts elsewhere unasked in most cases where an Artifact fits (measured over 20 sessions that made one), move the rule higher in the handshake or into the short block's first line.
- If the person asks for a different default per Project or client, add a setting rather than changing the rule.

## Validation

Nothing is implemented yet; this records the design agreed on 2026-12-12.
