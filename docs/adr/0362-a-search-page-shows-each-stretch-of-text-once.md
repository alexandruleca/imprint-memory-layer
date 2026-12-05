---
title: ADR 0362 — A search page shows each stretch of text once
description: A search or recall result whose excerpt is mostly on the page already becomes an "also:" entry under the block that shows it, and still counts toward the continuation.
---

- Status: Superseded
- Date: 2026-12-05
- Superseded by: [ADR 0391](0391-search-pages-give-every-result-its-own-block-again.md)
- Amends: [ADR 0021](0021-budgeted-mcp-evidence-and-selective-expansion.md) — compact search and recall no longer give every result a block of its own
- Related: [ADR 0058](0058-recall-batched-reads-with-optional-local-planning.md), [ADR 0172](0172-exact-matches-survive-a-large-corpus.md), [docs/mcp.md](../mcp.md)

## Context

`retrieval.fuse` removes duplicates by memory id only. `compact_search` and recall's evidence then gave every remaining result a block, so overlapping chunks of one source and identical excerpts from different memories each took one (audit T-32wn6, register A4; Task T-766mg).
The audit built a case in which four overlapping chunks of one file filled four of five places. In a live search about the Dispatcher, results 2 and 4 were two chunks of `conversation/f8cc820b` showing the same 300-character excerpt.
An agent then reads the same text twice out of one character budget, and sees fewer distinct sources.

How often this happens was measured on real files: docs/ at 088a054b (407 files) ingested with Imprint's chunker into a sandbox, each ADR's title and description asked (682 queries), hybrid ranking, pages rendered from one ranking with and without folding (`evals/memory/folding.py`, vectors from the Windows GPU, no cache misses).
Without folding, a default page (5 results, 4,000 characters) showed 3.85 blocks from 2.89 sources, and 10.0% of its excerpt text (word 5-shingles) repeated text an earlier block on the page showed; a wide page (10 results, 12,000 characters), 10 blocks from 7.15 sources and 11.9%.
Most of that repetition is partial quoting between files, not the same text twice. Of the text in blocks after the first, 15.0% repeated another file (the ADR index repeats each record's title and description beside its date and amendments) and 6.8% repeated the same file. Only 43 of 1,943 later blocks repeated at least 80% of their text, and 208 between 50% and 80%.

## Decision

A result whose excerpt is mostly on the page already is folded: it gets no block of its own, and an `also:` line under the block that shows its text names it by number, id and source.
"Mostly on the page" is one of:

- **Same source.** Both chunks record their place in the source (`source_start`, `source_prefix`), and a shown excerpt's window covers at least half of this excerpt's window.
- **Any source.** A shown excerpt holds at least 80% of this excerpt's word 5-shingles.

A folded result counts toward the continuation offset like a shown one, so paging skips nothing, and `get_memory` reads it whole.
Recall folds after merging its steps and before numbering, so the blocks the local model cites are the blocks it was shown.
Ranking is unchanged: folding changes only what a page renders.

## Rejected alternatives

- **Fold any overlap within one source**, as the audit suggested. Adjacent chunks overlap by the chunker's overlap, and their excerpts usually sit at different places in it and show different text. On the docs probe a default page held 0.96 blocks from a source it already showed, with 6.8% of later blocks' text repeated from the same file. Folding on any overlap would hide that text, so the same-source rule needs half of the window covered.
- **Jaccard similarity between excerpts.** The first block's excerpt is 900 characters and later ones 300, so an excerpt fully contained in the first scores about one third. Containment, the share of the new excerpt already shown, is what "the agent reads it again" means.
- **A lower share for the any-source rule, such as 50%.** On the docs probe it would fold 208 more blocks, each of which still showed 20% to 50% of text nothing else on the page showed. Most were index rows quoting a record's title beside its date and amendments.
- **Two results per source at most.** On the docs probe the answer was on every page with or without folding, and the repeated-source blocks showed mostly different text from the shown ones. Nothing measured whether an agent does better with other sources in their place. Not done.
- **Removing duplicates in `fuse()`.** It would change rankings, which the retrieval measurements and gates are pinned to, and lose the ids an agent may want. Folding keeps both.

## Consequences

- On the docs probe folding changed 45 of 682 default pages and 81 wide ones. The default page went from 2.89 to 2.93 sources and covered 3.91 results instead of 3.85; its repeated text went from 10.0% to 9.4% (wide 11.9% to 11.1%, 3,050 to 3,020 tokens). The answer was on every page before and after.
- On the lifecycle dataset at size 0 (43 memories, 90 queries) nothing folded: every one of 1,620 rendered pages showed the same number of blocks with and without folding.
- The effect is small where text repeats only partly, as in documentation. It is meant for overlapping chunks and identical memories, as in learned conversations; that case was not measured.
- A folded result's own text is not on the page. Its number, id and source are, and `get_memory` reads it.
- The rules compare excerpts as rendered, so a page's folds depend on the query, which picks the excerpt, and on the budget, which sets the widths.
- The lifecycle evaluation reports a result as seen when it has a block, and as on the page when it has a block or is folded under one (`answer_on_page`).

## Invalidation conditions

- If an agent evaluation shows agents expanding folded results more often than they would read the duplicated blocks, then folding saves nothing, and this record is reopened.
- If chunks stop recording their place in the source, then the same-source rule stops applying and only the shingle rule folds; reopen it to restore window comparison.
- If the shingle rule folds results whose text differs in what answers the query, measured as answer visibility dropping on a dataset whose gold memories are not duplicates of each other, then the 80% share is too low.
- If a measurement on learned conversations shows folding changing as few pages as on documentation (under 10% of default pages), then the code does not pay for itself; reopen it to remove folding or to try the per-source limit.

## Validation

- `tests/test_mcp_output.py` `FoldedEvidenceTests` and `tests/test_recall.py` `test_a_result_whose_text_another_shows_is_folded_under_it`: four of the five fail on the output code before folding (8b2a512b, whose `compact_search` differs from 088a054b's only in provenance lines). The fifth checks that a small shared share is not folded and passes both ways. The continuation test pages through budgets from 1,200 to 12,000 characters and checks that every result appears in order, shown or folded.
- `python -m evals.memory.folding` (WSL2 on an AMD Ryzen AI Max+ 395; the probe's 1,551 texts embedded with Qwen3-Embedding-0.6B Q8_0 on the Windows host's GPU, replayed with no cache misses) gave the numbers above. `tests/test_memory_eval.py` `FoldingProbeTests` checks its queries and page counts.
- The lifecycle harness at size 0 ran at 8b2a512b and with folding (fddbd06f) on the same dataset and model: ranking and visible counts were identical in all 1,620 rows. Each block was one token shorter in the second run because its data folder's path is shorter; folding played no part.
- The full suite (3,067 tests) ran on WSL2 with dev merged in (f8b7c3a7). The 15 tests that failed there need the embedding model and failed only because that run was offline; with network access their three modules (72 tests) pass.
- Not run: LongMemEval. Its smoke run showed 7.4 blocks from 3.0 sessions per 4,000-character page, but those blocks are distinct turns, stored with `store` and without a place in their session, which neither rule folds. Also not run: Windows and macOS (the change is Python with no platform code), and learned conversations.
