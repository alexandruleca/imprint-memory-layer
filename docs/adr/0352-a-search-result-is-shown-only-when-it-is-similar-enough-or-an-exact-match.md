---
title: ADR 0352 — A search result is shown only when it is similar enough or an exact match
description: Search, full mode and recall show a ranked result when its similarity is at least 0.475 or its lexical score at least 2, a cut-off measured on the shipped embedding model; any other model keeps 0.2 or any shared word.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0021](0021-budgeted-mcp-evidence-and-selective-expansion.md), [ADR 0058](0058-recall-batched-reads-with-optional-local-planning.md), [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md), [ADR 0351](0351-shared-words-alone-give-no-lexical-rank.md), [memory lifecycle evaluation](../evaluation/memory-lifecycle.md), [docs/mcp.md](../mcp.md)

## Context

Search ranks every candidate; a page then shows those that pass a relevance rule. The rule was a similarity of at least 0.2 or any lexical score above 0, in `compact_search`, in full mode and in recall's evidence. No record chose it.
Neither half hid anything in practice. With Qwen3-Embedding-0.6B, a question about the project that no memory answers still found a memory at similarity 0.38 to 0.69 (median 0.56) in the evaluation's store, and any shared word gives a lexical score. The code and security audit (T-32wn6, register A2, Task T-k89kq) printed a memory with similarity 0, sharing only the word "release" with a nine-word question, as result [1].

The lifecycle evaluation counts what an agent sees for 46 questions no memory answers, 33 about the project and 13 general, beside 41 answerable ones ([memory lifecycle](../evaluation/memory-lifecycle.md), run `scale-v2` at c5e786de, 0 to 100,000 unrelated memories). Under the old rule the default page abstained on none of the in-domain questions at any size and showed 4.5 to 5 results for each.
Questions about the project that no memory answers score 0.59 to 0.69 against its memories, above many true answers (0.50 to 0.60): cosine similarity measures "about this project", not "answers this question" ([log](../evaluation/log.md)). A cut-off can therefore trim what an unanswerable question shows; it cannot make a store abstain on its own project.

## Decision

A ranked result reaches the agent when its similarity is at least 0.475 or its lexical score at least 2 (`retrieval.relevant`, with `server.RELEVANCE_THRESHOLD` and `server.RELEVANCE_LEXICAL_MIN`). Compact search, full mode and recall use the one predicate.
The cut-off holds only for the vectors it was measured on: Qwen3-Embedding-0.6B Q8_0, 1,024 dimensions, its own pooling and its default query instruction (`config.shipped_embedding()`). With another model, file, dimension, pooling or instruction, the rule stays 0.2 or any shared word.
Ranking is unchanged. A result the rule hides still counts toward the continuation offset, as before. A page on which the rule hides every result says "No relevant matches" and offers no next page. With the shipped model nothing further down can pass: a lexical rank needs a score the rule keeps (ADR 0351), and the rest rank by falling similarity.

The rule was chosen by a selection registered in the evaluation log before the scaled run. Candidate rules took a similarity from 0.20 to 0.60 in steps of 0.025 and a lexical minimum of above 0, 1, 2, 3, 4 or never. On the dev split over every size, the selection kept the rules that lose no answer the old rule showed, and picked the one abstaining on the most in-domain negatives, ties to the lower values. The rule ships only if, on the test split at every size, it loses at most one answer and abstains on more in-domain negatives than the old rule.

## Rejected alternatives

- **Keeping 0.2 and any shared word.** It hides nothing: it abstained on no in-domain negative at any size.
- **Any shared word with a higher similarity.** With any lexical score kept, no cut-off up to 0.60 abstained on a single dev negative at any size: almost every question shares a word with some memory.
- **0.5 or above.** With lexical score 2, 0.5 performed the same as 0.475 on dev and the tie went to the lower value; 0.525 lost 4 dev answers summed over the sizes, and every higher value lost 4 or more.
- **Similarity alone, no lexical path.** Equal at 0.475 on dev, but 0.525 lost 8 answers instead of 4, and an exact identifier with low similarity would be hidden: `AddtlNtryInf` finds its answer at similarity 0.51 and lexical score 3.15.
- **The audit's coverage rule and a weak-evidence header.** Not registered or measured. A header leaves the same results on the page with a label, and they still take the budget.
- **One cut-off for every model.** Similarities lie on each model's own scale, and only the shipped model was measured.

## Consequences

- On the test split, against the old rule on the same rankings, the rule lost no answer at any size and abstained on 2, 2, 1 and 1 of 17 in-domain negatives at 0, 1,000, 10,000 and 100,000 distractors, where the old rule abstained on none. Results shown for unanswerable questions fell from 4.7 to 2.0 at size 0 and from 5.0 to 3.8 at 100,000. With [ADR 0351](0351-shared-words-alone-give-no-lexical-rank.md)'s floor the same holds. On the rendered pages of the final run, the answer was seen exactly as under the old rule at every size. A page for a question no memory answers cost 248, 310, 448 and 673 tokens, against 565, 731, 799 and 829 under the old rule. A page with the answer cost 430 to 679 tokens against 609 to 743.
- In-domain abstention stays rare, for the reason in Context. What changes most is how much an unanswerable question costs.
- General questions abstain at size 0 (6 of 6 on test) and seldom at 100,000 (1 of 6): the chat distractors hold conversations about such questions.
- Agents and recall's planner see "No relevant matches" for questions whose best result is weakly related, where before they got five such results.
- Changing the embedding model, its dimension or its instruction returns search to the old rule without notice; docs/mcp.md says so.

## Invalidation conditions

- If the shipped embedding model changes (ADR 0086 superseded), run `python -m evals.memory.gate` on a scaled lifecycle run with the new model and ship its rule for that model; until then the new model keeps the old rule.
- If an agent evaluation or a reported case shows an answer hidden that the old rule showed (similarity under 0.475, lexical score under 2), lower the cut-off, or show how many results the rule hid.
- If the lexical score's parts or weights change, the lexical minimum stands for something else: select it again.
- If search gains a reranker or a calibrated relevance score, decide what is shown by that instead.

## Validation

- `tests/test_mcp_output.py` `RelevanceGateTests`: the audit's case (similarity 0, one shared word with a nine-word question) fails with the old rule and passes now; others cover the predicate, compact search, full mode, and the model check failing for each of name, file, dimension, pooling and instruction.
- `python -m evals.memory.gate` on the `scale-v2` run (WSL2 on an AMD Ryzen AI Max+ 395; vectors from Qwen3-Embedding-0.6B Q8_0 on the Windows host's GPU, no cache misses) gave the selection and the test-split numbers above, for hybrid rankings and for floor-2 rankings.
- Two confirmation runs with this rule and ADR 0351's floor as defaults rendered every page under both rules from the same rankings. The first (97154f49) showed no result exactly where `gate.py` predicted, but the page then read "More results may exist: offset=5" instead of "No relevant matches", because `compact_search` offered a next page whenever the page had reached its limit. Fixed in cde4d2fc, with `test_a_full_page_the_rule_empties_says_nothing_matched_and_offers_no_next`. The second run (cde4d2fc) gave the numbers above, and the CI quality gates passed.
- Not run: LongMemEval, a store of learned conversations, and Windows and macOS (the change is Python).
