---
title: ADR 0310 — Documentation uses topic pages and sentence lines
description: Put growing documentation topics on separate pages and write prose one sentence per line to reduce Deploy conflicts.
---

- Status: Accepted
- Date: 2026-12-01
- Related: [Engineering documentation](../README.md#documentation-layout), [The Board](../tasks.md#dispatched-sessions)

## Context

T-d6jte records Deploy conflicts from 2026-11-30 to 2026-12-01.
T-q5w8v and T-0cdkz conflicted in `docs/tasks.md`, with T-0cdkz also conflicting in `CLAUDE.md`.
T-6krqr conflicted in `docs/dashboard.md` and the ADR index.
The index also conflicted in T-55jzk, T-bwr6n, T-ym98t and T-3bgrp and has its own follow-up, T-k3rex.
The task reports an extra Work session and review at about 20 minutes per conflict, with several Tasks using up their review rounds.

At dev `fa291ff9`, counting commits since 2026-11-28, T-d6jte found 105 commits touching `docs/tasks.md`, where Dispatched sessions occupied one 15,204-character line.
`CLAUDE.md` had 67 commits, with 26 hunks on the 5,684-character Dispatcher bullet, nine on the Agents bullet, eight on the Board bullet and five on Key settings.
Seven Architecture bullets exceeded 1,000 characters.
`docs/dashboard.md` had 58 commits and 60 of its 76 hunks were in the 25,493-character Agents section.

T-d6jte tested four merges in a scratch repository with one sentence per line:

- Edits separated by an unchanged line merged cleanly.
- Edits to adjacent sentences conflicted.
- Additions at the same point conflicted.
- An addition after a last sentence edited on the other branch conflicted.

## Decision

Give a growing topic its own page and link to it from an overview.
Write prose one sentence per line.
Break a sentence exceeding 600 characters after a semicolon or comma so it renders as the same sentence.
Indent list continuation lines under their item and omit trailing double spaces.
Keep a short summary per area in `CLAUDE.md` linking to its page and omit running ADR-number lists.

## Rejected alternatives

- A `.gitattributes` `merge=union` driver keeps both versions of an edited line, so conflicting statements can survive together.
- One sentence per line alone leaves adjacent edits and same-point additions in conflict, as the scratch merges showed.
- Leaving doc conflicts to landing sessions (T-q2w1z) still requires resolving each collision after it happens.

## Consequences

Edits to distinct topics can land in different files, and separated sentence edits in one file can merge cleanly.
The initial move can conflict with in-flight edits to the old page, so the move preserves wording and adjusts links.
T-8rq07 applies the rule to the Board and Dispatcher guide, followed by `CLAUDE.md` in T-mtb64 and the dashboard guide in T-4vkam.

## Invalidation conditions

If Deploy conflicts in these docs over the two weeks after T-4vkam lands do not fall below the count from 2026-11-30 to 2026-12-01, reopen the decision and inspect where edits still collide.
If the count cannot be reconstructed, record why on T-d6jte.

## Validation

T-d6jte records the four scratch Git merge results above.
The docs layout test checks prose line length and trailing double spaces in the first set of migrated files.
The post-landing conflict count remains pending and belongs on T-d6jte.
