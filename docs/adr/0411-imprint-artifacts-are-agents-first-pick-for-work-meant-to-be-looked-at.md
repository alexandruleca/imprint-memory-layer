---
title: ADR 0411 — Imprint Artifacts are agents' first pick for work meant to be looked at
description: Imprint's handshake, its rules blocks and a built-in imprint-artifacts skill tell agents to publish anything made to be looked at as an Imprint Artifact and give its link, unless the person asks for another place.
---

- Status: Accepted
- Date: 2026-12-12
- Amends: [ADR 0214](0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md) — the short block gains one line, the rule below, so a search-first comparison spanning its release compares blocks that differ by it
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

- The rule is one sentence in each language: `ArtifactRule` in `internal/instructions/instructions.go`, which the full block's "Work made to be looked at" section and the short block's last line carry, and `ARTIFACT_RULE` in `imprint/server.py`, which ends both handshake profiles.
- Go `internal/instructions/instructions_test.go`: every client's block, full and short, holds the rule and names `imprint-artifacts`; the `cmd` rules, setup and profile tests pass with the longer blocks.
- `tests/test_artifacts_first_pick.py` (6 tests): both handshake profiles carry the rule and name the skill; the Go constant is the same sentence as the Python one; the release lists `imprint-artifacts` as an active built-in; the skill calls only `artifacts` and `artifact_edit` with actions they have, names every Kind and every CDN the sandbox allows (`artifacts.CDNS`), and states the store's limits. `tests/test_builtin_skills.py` checks every tool call in it against the server.
- Linux (WSL Ubuntu, Python 3.12 venv, Go 1.27.5): the Go suite and the MCP, skills, registry, search-first and Dispatcher suites passed on 2026-12-12.
- Not run: a session in each client that makes an Artifact unasked; the invalidation condition's 20-session count; Windows and macOS.
