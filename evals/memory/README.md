# Memory lifecycle evaluation

Measures what Imprint's search shows an agent across a series of work sessions: whether the answer is visible, whether a superseded decision outranks its replacement, whether a workspace leaks into another, how much it costs in tokens, and how all of that holds as unrelated memories pile up.
Results and their interpretation: [docs/evaluation/memory-lifecycle.md](../../docs/evaluation/memory-lifecycle.md).

## Pieces

| File | What it is |
| --- | --- |
| `dataset/lifecycle-v2.json` | 43 memories over 12 sessions in two workspaces, 90 queries with graded labels. v1 (50 queries) is kept for earlier runs. |
| `dataset.py` | Loads a dataset and refuses labels that cannot be scored (an answer stored after its query, a stale memory nothing supersedes). Odd query numbers are the dev split, even ones the test split. |
| `corpus.py` | Distractors: passages of this repository at a pinned commit (15%) and LongMemEval-S chat turns (85%); each size is a subset of the next. |
| `vectors.py` | Embedding cache keyed by the exact text Imprint embeds: collect the texts, embed them once on the fastest host, replay from the cache. |
| `harness.py` | Replays the sessions through Imprint's own `store` and `search_rows`, renders every result with `compact_search` in several views (the defaults, tighter and wider budgets, and `ungated`, the relevance rule before ADR 0364), and writes `results.jsonl`, `sizes.json` and a report. Latency is warm and serial at the final corpus state, with each query embedded by this host's model, never from the cache. |
| `metrics.py`, `report.py` | Recall, precision, MRR, nDCG, answer visibility (a block of its own) and answer on page (also when folded under a block that shows its text, ADR 0362), temporal and exposure measures; paired bootstrap intervals; quality-gate checks. |
| `folding.py` | What folding (ADR 0362) changes on a page: docs/ at the pinned revision ingested with Imprint's chunker, each ADR's title and description asked, every page rendered with and without folding from one ranking. |
| `fusion.py` | Lexical rank floor selection over a run made with `--fusion-floors`, by the rule registered in docs/evaluation/log.md (ADR 0363). |
| `gate.py` | Relevance-gate calibration over a run's recorded rankings, by the rule registered in docs/evaluation/log.md (ADR 0364). |
| `gates.json` | Minimums and maximums the scheduled CI run must meet. |

## Run

Everything runs against the harness's own data directory and Qdrant port (default `~/.cache/imprint-eval/memeval/data`, port 17533), never an installed Imprint's data.

```bash
# Size 0: the dataset alone, the live model on this host (a few minutes on a CPU)
python -m evals.memory.harness run --sizes 0

# Distractors need LongMemEval-S (evals/longmemeval/README.md downloads it)
python -m evals.memory.harness run --sizes 0,1000 --chat-dataset evals/longmemeval/datasets/longmemeval_s.json

# Large corpora: collect the texts with stand-in vectors, embed them where it is fast, replay from the cache
python -m evals.memory.harness run --sizes 100000 --chat-dataset ... --collect texts.json --latency-repeats 0
python -m evals.memory.vectors embed texts.json cache-dir --batch 32
python -m evals.memory.harness run --sizes 0,1000,10000,100000 --chat-dataset ... --cache cache-dir [extra-cache-dir]

python -m evals.memory.harness report RUN_DIR   # rebuild report.json and report.md
python -m evals.memory.harness check RUN_DIR    # exit 1 when a quality gate in gates.json is missed
python -m evals.memory.fusion RUN_DIR           # lexical rank floor selection (a run with --fusion-floors)
python -m evals.memory.gate RUN_DIR             # relevance-gate calibration
python -m evals.memory.folding --run-dir DIR    # folding on overlapping chunks of real files (ADR 0362)
```

Runs are written to `runs/` and not committed. The reports, configurations and rule selections of runs that documents cite are kept in `reports/<run>/`.

`config.json` in each run records the commit, whether `imprint/` was modified, the dataset's sha256, the corpus revision, the model and hardware.
A cached run reports `cache_misses`; anything above the number of texts added since the cache was built means the embedding input changed and the cache is stale.

## Changing the dataset

Labels are written before measuring, and a published version is never edited: add a new file and bump `version`.
Tune on the dev split only; the test split reports.
