---
title: ADR 0392 — Search pages give every result its own block again
description: Folding (ADR 0362) is removed because it changed 4% of default pages on learned conversations and 6% on documentation; no per-source limit replaces it, since a limit of one block hid the answer's words on 4 of 59 questions.
---

- Status: Accepted
- Date: 2026-12-05
- Supersedes: [ADR 0362](0362-a-search-page-shows-each-stretch-of-text-once.md)
- Related: [ADR 0021](0021-budgeted-mcp-evidence-and-selective-expansion.md) (one block per result, restored), [ADR 0058](0058-recall-batched-reads-with-optional-local-planning.md), [ADR 0364](0364-a-search-result-is-shown-only-when-it-is-similar-enough-or-an-exact-match.md), [docs/mcp.md](../mcp.md), [evaluation log](../evaluation/log.md)

## Context

ADR 0362 folded a search or recall result whose excerpt was mostly on the page already into an `also:` line under the block that showed it.
It measured folding on documentation and named learned conversations as the case folding is for, without measuring them.
Its fourth invalidation condition reopened it if folding changed fewer than 10% of default pages on learned conversations, "to remove folding or to try the per-source limit".

The engineering evaluation measured that case (finding E10, T-ehbz5).
`evals/memory/folding_conversations.py` sampled 200 answerable LongMemEval-S questions (seed 362) and wrote their 382 evidence sessions as Claude Code transcripts. It learned them with `cli_conversations.index_transcript` (1,202 chunks) and rendered every page from one hybrid ranking with and without folding.

- Folding changed 8 of 200 default pages: 4.0%, with a 95% interval of 2.0% to 7.7%.
- Of the 9 folds on those pages, 2 were overlapping chunks of one transcript. The other 7 folded a session under a copy that LongMemEval holds under a related question's id, with 99.8% to 100% of their word 5-shingles in common.
- Without folding, 1.6% of a default page's excerpt text repeated an earlier block. On docs, the share was 9.8% at the current relevance rule.

The condition held, so T-3yxfh measured the per-source limit before deciding.
The decision rule was recorded on the Task before the runs:

- **Adopt a limit** if it raised the share of each question's evidence sessions on the page, with more questions gaining than losing (sign test p < 0.05).
- **Guards for a limit:** the answer's words in a shown excerpt may not be lost on more than one question; docs answers may not drop; tokens may not rise more than 10%.
- **Keep folding** only if it changed at least 10% of default pages on a probe, or saved at least 5% of tokens.

Both probes were replayed at 091df2e1 from their embedding caches with no misses, under six page rules: folding on or off, crossed with no limit, one or two blocks per source.
Under a limit, a source's results past it went on its `also:` line and gave their places to results further down the ranking.

| Default page, conversations (200 questions) | Evidence on page | Gains/losses (p) | Answer text shown (59) | Losses | Tokens | Pages changed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Folding, no limit (shipped) | 0.580 | | 0.525 | | 782 | |
| No folding, no limit | 0.580 | 0/0 | 0.525 | 0 | 790 | 8 |
| Folding, one block per source | 0.590 | 3/0 (0.25) | 0.458 | 4 | 719 | 95 |
| Folding, two blocks per source | 0.580 | 0/0 | 0.525 | 0 | 769 | 23 |

On docs (682 queries, docs/ at 088a054b), the answer was on every default page under every rule, so that probe cannot tell the rules apart by answers.
Folding changed 43 of its default pages (6.3%) and saved 0.3% of tokens.

## Decision

Compact search and recall give every result its own block again, as [ADR 0021](0021-budgeted-mcp-evidence-and-selective-expansion.md) had it.
No `also:` line folds a result under another, and no source is limited to a number of blocks.
The relevance rule of ADR 0364 and the continuation are unchanged.

The lifecycle evaluation drops `answer_on_page` and the folded count, which only folding could make differ from `answer_visible`.
The folding probes are removed. Their runs are kept in `evals/memory/reports/20261205T174610Z-fold-chat/` and `20261205T200817Z-per-source/`, and they run from commit 14a7107a.

## Rejected alternatives

- **Keep folding (ADR 0362).**
  - It changed 4.0% of default pages on learned conversations and 6.3% on docs, under the 10% at which its own record says it does not pay for itself.
  - It saved 1.0% and 0.3% of tokens.
  - Most of its conversation folds were the dataset's duplicate sessions, not the overlapping chunks it was built for.
- **One block per source.**
  - Evidence sessions on the page rose from 0.580 to 0.590, with 3 questions gaining and none losing: p = 0.25, not a measured gain.
  - The answer's words left the shown text on 4 of the 59 questions that have them verbatim. In each, they were in a second chunk of the top session, which the limit turned into an `also:` line.
  - On wide pages it gained 2 questions and lost the answer text on 4.
- **Two blocks per source.** On default pages no question gained or lost evidence or answer text, while 23 pages changed. On wide pages it gained 2 questions (p = 0.5).
- **Folding for identical memories only.** Not measured as a separate rule. On the conversation probe, folds across transcripts touched 7 of 200 default pages (3.5%), all between copies of one session in the dataset, so such a rule would change fewer pages than the folding rejected above.

## Consequences

- Every relevant result on a page has a block, in rank order, as the probes rendered with folding off.
- A default page costs 1.0% more tokens on conversations and 0.3% more on docs, at the measured probes.
- Identical memories each take a block, as two copies of one stored session do in the dataset.
- Recall shows every memory its steps found in its own block. Memories found by several steps are still merged by id.
- The `mcp_output` `Shown` comparison, `also_line` and recall's `_fold` are gone, with their tests.
- The lifecycle report's output-view table loses its "answer on page" and "folded" columns. Earlier reports keep them.
- Not measured: whether an agent answers better or worse with either page. The probes measure what a page shows, not what an agent does with it.

## Invalidation conditions

- If a probe of learned conversations, or of a real store's queries, shows two blocks on one default page whose excerpts share at least 80% of their word 5-shingles on 10% of pages or more, then repeated text costs enough to reopen folding (ADR 0362's rules, at 14a7107a).
- If the chunker's overlap or chunk sizes change so that overlapping chunks of one source fill pages more often, then measure again with the conversation probe at 14a7107a before relying on this record.
- If an agent evaluation shows agents missing answers held by sources that a source's further chunks pushed off the page, then reopen a per-source limit, with a rule that keeps a chunk holding the query's terms.

## Validation

- **Probes.** `python -m evals.memory.folding_conversations` and `python -m evals.memory.folding` at 091df2e1 on WSL2 (AMD Ryzen AI Max+ 395), both replayed from caches with no misses.
  - The conversation vectors came from this host's CPU: Qwen3-Embedding-0.6B Q8_0, 1,379 texts.
  - The docs vectors are ADR 0362's, from the Windows host's GPU.
  - Reports: `evals/memory/reports/20261205T174610Z-fold-chat/` (E10) and `evals/memory/reports/20261205T200817Z-per-source/`.
- **Decision rule.** Recorded on T-3yxfh at 21:44 local time, before the per-source runs at 21:47.
- **Tests.** `tests/test_mcp_output.py` `OneBlockPerResultTests` and `tests/test_recall.py` `test_a_result_whose_text_another_shows_keeps_its_block` fail on the folding code (mcp_output.py and recall.py from dev) and pass after the change. The other search and recall output tests pass unchanged.
- **Suite.** The full suite on WSL2 with dev merged in (243b72e4): 3,347 tests, no failures.
- **Not run:** an agent evaluation with either page; Windows and macOS (the change is Python with no platform code).
