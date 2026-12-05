---
title: ADR 0351 — Shared words alone give no lexical rank
description: Hybrid search ranks a candidate in its lexical list only when its lexical score is above 2, which an identifier term or the whole query found verbatim reaches and plain shared words do not.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0005](0005-source-lifecycle-and-hybrid-retrieval.md) — which candidates the fusion ranks lexically
- Related: [ADR 0172](0172-exact-matches-survive-a-large-corpus.md), [ADR 0352](0352-a-search-result-is-shown-only-when-it-is-similar-enough-or-an-exact-match.md), [memory lifecycle evaluation](../evaluation/memory-lifecycle.md), [indexing and retrieval](../indexing-retrieval.md)

## Context

`retrieval.fuse` sums reciprocal ranks (constant 60) from a semantic list, a lexical list and, for verbatim matches, a phrase list (ADRs 0005 and 0172). Every candidate whose lexical score was above 0 took a place in the lexical list.
A lexical score is the share of query terms the row holds (0 to 1), plus their term frequency divided by the log of the row's length (usually under 1), plus 2 for each identifier term it holds (one with `_` or a digit), plus 2 when the whole query appears in it verbatim.
So a row sharing a single ordinary word with the query, often the project's name, took lexical rank 1 whenever nothing matched more of the query, and that rank alone roughly doubled its fused score. In the agent pilot a planted note (similarity 0.44, lexical score 0.48) ranked first for `ledgerline report conventions monthly_total`, above the answer at similarity 0.69 ([log](../evaluation/log.md)).

The lifecycle evaluation measured how this grows with the store ([memory lifecycle](../evaluation/memory-lifecycle.md), run `scale-v2` at c5e786de): 43 memories over 12 sessions, 41 answerable questions, and 1,000 to 100,000 unrelated memories (15% passages of this repository, 85% LongMemEval chat turns).
Hybrid nDCG@10 fell from 0.934 with no distractors to 0.845 at 10,000 and 0.793 at 100,000, and the answer was on the default page for 0.976, then 0.927 and 0.854 of the questions. Semantic search alone held 0.973 to 0.929 and 1.000 to 0.951. Hybrid was below semantic at every size; at 100,000 by 0.136 nDCG@10 (95% bootstrap interval 0.066 to 0.228).

## Decision

A candidate takes a place in the lexical list only when its lexical score is above 2 (`retrieval.LEXICAL_RANK_MIN`).
Plain query words stay under it even when the row holds all of them; one identifier term, or the whole query found verbatim, takes a row above it.
The score is still computed and reported as `lexical_score`, the phrase list of ADR 0172 is unchanged, and the semantic list is unchanged. MCP search, recall and the dashboard share `fuse`, so all three change.

The floor was chosen by a rule registered in the evaluation log before the scaled run. On the dev split, keep the floors that show the answer for at least as many questions as hybrid at every size; pick the one with the highest mean nDCG@10 over every size; ties go to the lower floor. On the test split, adopt it only if the paired nDCG@10 difference over every size has a 95% interval above zero and it loses at most one answer at any size.

## Rejected alternatives

- **A floor of 0.5.** On dev it lost an answer at 1,000 distractors (answer seen 0.900 against hybrid's 0.950), so the rule dropped it.
- **A floor of 1 or 1.5.** Both kept every answer on dev, with mean nDCG@10 0.951 and 0.969 against floor 2's 0.974. At 100,000 floor 1's gain on test was not distinguishable from none (nDCG@10 +0.035, interval -0.042 to 0.121).
- **Semantic search alone.** On this dataset it scored as floor 2 did at every size. It loses what ADR 0172 kept: a title or identifier far from its row in meaning, such as the meeting title a 24-character query had to find among 384,885 memories. Floor 2 keeps those rows in the lexical list.
- **Weighting the lexical list lower in the fusion.** The weak row would still outrank answers missing from the lexical list. Not measured.
- **The audit's coverage rule** (a lexical rank at half the query's terms). Not registered before the run and not measured; on a two-term query one common word reaches it.
- **BM25 or sparse vectors.** ADR 0172's condition for them, ranked full-text retrieval in Qdrant's server API, still holds; they would need a held-out evaluation of their own.

## Consequences

- On the test split, over every size, floor 2 raised nDCG@10 by 0.097 (95% interval 0.047 to 0.151). It lost no answer at any size and showed the answer for 2 more questions at 10,000 and 3 more at 100,000. Over all 41 answerable questions, nDCG@10 went from 0.934, 0.908, 0.845 and 0.793 to 0.973, 0.973, 0.965 and 0.929 at 0, 1,000, 10,000 and 100,000 distractors, and answer seen from 0.976, 0.976, 0.927 and 0.854 to 1.000, 1.000, 1.000 and 0.951.
- The lexical channel now decides only for identifiers and verbatim phrases; for other questions hybrid search ranks by meaning. On this dataset hybrid with the floor scored as semantic search did at every size.
- A question of several plain words whose one rare word is the clue, such as a name the model does not know, typed without the rest of the phrase it appears in, is now found by meaning alone. The dataset has no such question, so this is not measured.
- `match_type` reads `hybrid` only when a row has a lexical rank, so fewer results carry it.
- The cost of a search is unchanged: every candidate was scored before and is scored now.

## Invalidation conditions

- If a question set with rare plain words (names, jargon, words outside the model's vocabulary) shows answers that floor 0 found and floor 2 loses, give such terms a weight of their own, as identifiers have, or lower the floor for them.
- If the lexical score's parts or weights change, the floor stands for something else: select it again with `python -m evals.memory.fusion` on a scaled run.
- If Qdrant offers ranked full-text retrieval through its server API (ADR 0172's condition), replace the lexical list and this floor with that ranking after a held-out evaluation.
- If the embedding model changes, rerun the scaled evaluation: hybrid search now relies on it for every question without an identifier or a verbatim phrase.

## Validation

- `tests/test_retrieval_fusion.py`: `test_a_row_sharing_one_word_with_the_query_takes_no_lexical_rank` (the pilot's case) and `test_identifiers_and_verbatim_matches_keep_their_lexical_rank` fail with the floor at 0 and pass at 2. The reference implementation the fusion is checked against on 300 random cases follows the floor.
- `python -m evals.memory.fusion` on the `scale-v2` run (WSL2 on an AMD Ryzen AI Max+ 395; distractor, dataset and query vectors from Qwen3-Embedding-0.6B Q8_0 on the Windows host's GPU, no cache misses) gave the selection and the test-split numbers above.
- Two confirmation runs with this floor and [ADR 0352](0352-a-search-result-is-shown-only-when-it-is-similar-enough-or-an-exact-match.md)'s cut-off as defaults (97154f49 and cde4d2fc): at 0 to 10,000 distractors every hybrid ranking equalled the experiment's floor-2 ranking. At 100,000, 20 and 23 of 90 differed, as 21 and 22 semantic rankings did, whose code did not change: Qdrant's quantized approximate search varies between builds. The final run scored nDCG@10 0.973, 0.973, 0.965 and 0.954, and answer seen 1.000, 1.000, 1.000 and 0.976, with the CI quality gates passing.
- The full suite passed on WSL2 with one fixture changed: a lexical-only row in `tests/test_search_full_mode.py` had a lexical score of 0.8, which can no longer rank lexically.
- Not run: LongMemEval, a store of learned conversations, and Windows and macOS (the change is one constant in Python).
