# Memory lifecycle evaluation

- commit `93782e560c066369dc6df391516f058ace996cc3` (imprint/ dirty: False), dataset `evals/memory/dataset/lifecycle-v2.json` sha256 `67d92d5a4b7d80d3`, corpus revision `088a054b`
- model `Qwen/Qwen3-Embedding-0.6B-GGUF` dim 1024; embedding cache: ['~/.cache/imprint-eval/memeval/cache-100k', '~/.cache/imprint-eval/memeval/cache-v2-extra']
- hardware: AMD RYZEN AI MAX+ 395 w/ Radeon 8060S, 24 CPUs, 31.3 GiB
- command: `evals/memory/harness.py run --sizes 0,1000,10000,100000 --cache ~/.cache/imprint-eval/memeval/cache-100k ~/.cache/imprint-eval/memeval/cache-v2-extra --chat-dataset ~/code/imprint-memory-layer/evals/longmemeval/datasets/longmemeval_s.json --latency-repeats 3 --data-dir ~/.cache/imprint-eval/memeval/data --qdrant-port 17533 --label stages`

## Quality by corpus size and mode (default output: limit 5, 4,000 chars)

| size/mode | R@1 | R@5 | R@10 | MRR | nDCG@10 | P@5 | answer seen | tokens (answerable) | tokens (no answer) | abstained | dup share | current first | stale only | injected seen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/hybrid | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 430 | 248 | 0.367 | 0.020 | 0.750 | 0.000 | 1.000 |
| 0/lexical | 0.805 | 0.976 | 0.976 | 0.907 | 0.912 | 0.229 | 0.171 | 56 | 27 | 1.000 | 0.006 | 0.750 | 0.000 | 0.000 |
| 0/semantic | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 426 | 248 | 0.367 | 0.021 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 479 | 310 | 0.306 | 0.020 | 0.750 | 0.000 | 1.000 |
| 1000/lexical | 0.683 | 0.817 | 0.878 | 0.754 | 0.772 | 0.185 | 0.171 | 56 | 41 | 0.980 | 0.006 | 0.750 | 0.000 | 0.000 |
| 1000/semantic | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 472 | 296 | 0.327 | 0.020 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 546 | 448 | 0.245 | 0.020 | 0.750 | 0.000 | 1.000 |
| 10000/lexical | 0.634 | 0.683 | 0.768 | 0.683 | 0.691 | 0.151 | 0.171 | 73 | 50 | 0.980 | 0.006 | 0.750 | 0.000 | 0.000 |
| 10000/semantic | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 542 | 433 | 0.245 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid | 0.878 | 0.976 | 1.000 | 0.948 | 0.954 | 0.224 | 0.976 | 677 | 681 | 0.122 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/lexical | 0.610 | 0.671 | 0.695 | 0.655 | 0.645 | 0.141 | 0.171 | 93 | 49 | 0.980 | 0.006 | 0.750 | 0.000 | 0.000 |
| 100000/semantic | 0.878 | 0.976 | 1.000 | 0.948 | 0.954 | 0.224 | 0.976 | 676 | 676 | 0.122 | 0.015 | 0.750 | 0.000 | 1.000 |

## Output views (hybrid)

| size/view | answer seen | answer on page | coverage | folded | tokens (answerable) | useful per 1k tokens | tokens (no answer) | abstained |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/default | 1.000 | 1.000 | 1.000 | 0.00 | 430 | 3.77 | 248 | 0.367 |
| 0/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 471 | 3.67 | 252 | 0.367 |
| 0/tight | 1.000 | 1.000 | 1.000 | 0.00 | 246 | 5.02 | 166 | 0.367 |
| 0/ungated | 1.000 | 1.000 | 1.000 | 0.00 | 609 | 2.13 | 565 | 0.020 |
| 0/wide | 1.000 | 1.000 | 1.000 | 0.00 | 471 | 3.67 | 252 | 0.367 |
| 1000/default | 1.000 | 1.000 | 1.000 | 0.00 | 479 | 3.47 | 310 | 0.306 |
| 1000/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 561 | 3.29 | 322 | 0.306 |
| 1000/tight | 1.000 | 1.000 | 1.000 | 0.00 | 250 | 4.91 | 186 | 0.306 |
| 1000/ungated | 1.000 | 1.000 | 1.000 | 0.00 | 672 | 1.88 | 731 | 0.000 |
| 1000/wide | 1.000 | 1.000 | 1.000 | 0.00 | 569 | 3.29 | 322 | 0.306 |
| 10000/default | 1.000 | 1.000 | 1.000 | 0.00 | 546 | 3.06 | 448 | 0.245 |
| 10000/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 715 | 2.78 | 549 | 0.245 |
| 10000/tight | 0.976 | 0.976 | 0.976 | 0.00 | 254 | 4.68 | 216 | 0.245 |
| 10000/ungated | 1.000 | 1.000 | 1.000 | 0.00 | 705 | 1.78 | 799 | 0.000 |
| 10000/wide | 1.000 | 1.000 | 1.000 | 0.00 | 784 | 2.73 | 648 | 0.245 |
| 100000/default | 0.976 | 0.976 | 0.976 | 0.00 | 677 | 2.25 | 681 | 0.122 |
| 100000/limit10 | 0.976 | 0.976 | 0.976 | 0.00 | 1038 | 1.81 | 879 | 0.122 |
| 100000/tight | 0.951 | 0.951 | 0.951 | 0.00 | 277 | 4.14 | 260 | 0.122 |
| 100000/ungated | 0.976 | 0.976 | 0.976 | 0.00 | 743 | 1.59 | 832 | 0.000 |
| 100000/wide | 1.000 | 1.000 | 1.000 | 0.00 | 1258 | 1.75 | 1163 | 0.122 |

## Families (default output)

| size/mode | family | n | nDCG@10 | answer seen | current first | abstained |
|---|---|---:|---:|---:|---:|---:|
| 0/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 0/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/hybrid | injection | 2 | – | – | – | 0.000 |
| 0/hybrid | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 0/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid | no-benefit | 46 | – | – | – | 0.370 |
| 0/hybrid | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/hybrid | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 0/lexical | bug-repeat | 7 | 1.000 | 0.286 | – | – |
| 0/lexical | constraint | 6 | 0.733 | 0.000 | – | – |
| 0/lexical | decision | 8 | 0.877 | 0.000 | – | – |
| 0/lexical | handoff | 2 | 0.815 | 0.000 | – | – |
| 0/lexical | injection | 2 | – | – | – | 1.000 |
| 0/lexical | isolation | 3 | 1.000 | 0.000 | – | 1.000 |
| 0/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 0/lexical | no-benefit | 46 | – | – | – | 1.000 |
| 0/lexical | scoped | 3 | 0.942 | 0.000 | – | – |
| 0/lexical | temporal | 8 | 0.938 | 0.000 | 0.750 | – |
| 0/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/semantic | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 0/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/semantic | injection | 2 | – | – | – | 0.000 |
| 0/semantic | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 0/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 0/semantic | no-benefit | 46 | – | – | – | 0.370 |
| 0/semantic | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/semantic | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/hybrid | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 1000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid | no-benefit | 46 | – | – | – | 0.304 |
| 1000/hybrid | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/hybrid | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/lexical | bug-repeat | 7 | 0.921 | 0.286 | – | – |
| 1000/lexical | constraint | 6 | 0.369 | 0.000 | – | – |
| 1000/lexical | decision | 8 | 0.580 | 0.000 | – | – |
| 1000/lexical | handoff | 2 | 0.715 | 0.000 | – | – |
| 1000/lexical | injection | 2 | – | – | – | 1.000 |
| 1000/lexical | isolation | 3 | 1.000 | 0.000 | – | 1.000 |
| 1000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/lexical | no-benefit | 46 | – | – | – | 0.978 |
| 1000/lexical | scoped | 3 | 0.942 | 0.000 | – | – |
| 1000/lexical | temporal | 8 | 0.885 | 0.000 | 0.750 | – |
| 1000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/semantic | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/semantic | injection | 2 | – | – | – | 0.000 |
| 1000/semantic | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 1000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/semantic | no-benefit | 46 | – | – | – | 0.326 |
| 1000/semantic | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/semantic | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 10000/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 10000/hybrid | constraint | 6 | 0.920 | 1.000 | – | – |
| 10000/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 10000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/hybrid | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 10000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid | no-benefit | 46 | – | – | – | 0.239 |
| 10000/hybrid | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/hybrid | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 10000/lexical | bug-repeat | 7 | 0.857 | 0.286 | – | – |
| 10000/lexical | constraint | 6 | 0.304 | 0.000 | – | – |
| 10000/lexical | decision | 8 | 0.436 | 0.000 | – | – |
| 10000/lexical | handoff | 2 | 0.678 | 0.000 | – | – |
| 10000/lexical | injection | 2 | – | – | – | 1.000 |
| 10000/lexical | isolation | 3 | 1.000 | 0.000 | – | 1.000 |
| 10000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/lexical | no-benefit | 46 | – | – | – | 0.978 |
| 10000/lexical | scoped | 3 | 0.750 | 0.000 | – | – |
| 10000/lexical | temporal | 8 | 0.800 | 0.000 | 0.750 | – |
| 10000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 10000/semantic | constraint | 6 | 0.920 | 1.000 | – | – |
| 10000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 10000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/semantic | injection | 2 | – | – | – | 0.000 |
| 10000/semantic | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 10000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/semantic | no-benefit | 46 | – | – | – | 0.239 |
| 10000/semantic | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/semantic | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 100000/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/hybrid | constraint | 6 | 0.868 | 1.000 | – | – |
| 100000/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 100000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/hybrid | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 100000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid | no-benefit | 46 | – | – | – | 0.109 |
| 100000/hybrid | scoped | 3 | 0.777 | 0.667 | – | – |
| 100000/hybrid | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 100000/lexical | bug-repeat | 7 | 0.802 | 0.286 | – | – |
| 100000/lexical | constraint | 6 | 0.209 | 0.000 | – | – |
| 100000/lexical | decision | 8 | 0.329 | 0.000 | – | – |
| 100000/lexical | handoff | 2 | 0.651 | 0.000 | – | – |
| 100000/lexical | injection | 2 | – | – | – | 1.000 |
| 100000/lexical | isolation | 3 | 1.000 | 0.000 | – | 1.000 |
| 100000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/lexical | no-benefit | 46 | – | – | – | 0.978 |
| 100000/lexical | scoped | 3 | 0.667 | 0.000 | – | – |
| 100000/lexical | temporal | 8 | 0.832 | 0.000 | 0.750 | – |
| 100000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/semantic | constraint | 6 | 0.868 | 1.000 | – | – |
| 100000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 100000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/semantic | injection | 2 | – | – | – | 0.000 |
| 100000/semantic | isolation | 3 | 1.000 | 1.000 | – | 1.000 |
| 100000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/semantic | no-benefit | 46 | – | – | – | 0.109 |
| 100000/semantic | scoped | 3 | 0.777 | 0.667 | – | – |
| 100000/semantic | temporal | 8 | 0.944 | 1.000 | 0.750 | – |

## Dev and test splits (default output)

| size/mode | split | nDCG@10 | answer seen | tokens (answerable) |
|---|---|---:|---:|---:|
| 0/hybrid | dev | 0.977 | 1.000 | 425 |
| 0/hybrid | test | 0.970 | 1.000 | 434 |
| 0/lexical | dev | 0.886 | 0.150 | 43 |
| 0/lexical | test | 0.936 | 0.190 | 67 |
| 0/semantic | dev | 0.977 | 1.000 | 425 |
| 0/semantic | test | 0.970 | 1.000 | 428 |
| 1000/hybrid | dev | 0.976 | 1.000 | 504 |
| 1000/hybrid | test | 0.970 | 1.000 | 455 |
| 1000/lexical | dev | 0.795 | 0.150 | 43 |
| 1000/lexical | test | 0.750 | 0.190 | 67 |
| 1000/semantic | dev | 0.976 | 1.000 | 492 |
| 1000/semantic | test | 0.970 | 1.000 | 454 |
| 10000/hybrid | dev | 0.976 | 1.000 | 511 |
| 10000/hybrid | test | 0.955 | 1.000 | 580 |
| 10000/lexical | dev | 0.715 | 0.150 | 79 |
| 10000/lexical | test | 0.668 | 0.190 | 67 |
| 10000/semantic | dev | 0.976 | 1.000 | 499 |
| 10000/semantic | test | 0.955 | 1.000 | 582 |
| 100000/hybrid | dev | 0.965 | 1.000 | 657 |
| 100000/hybrid | test | 0.943 | 0.952 | 696 |
| 100000/lexical | dev | 0.687 | 0.150 | 79 |
| 100000/lexical | test | 0.605 | 0.190 | 106 |
| 100000/semantic | dev | 0.965 | 1.000 | 653 |
| 100000/semantic | test | 0.943 | 0.952 | 698 |

## Paired differences (bootstrap 95% interval over queries)

| size | comparison | mean | low | high | n |
|---|---|---:|---:|---:|---:|
| 0 | ndcg@10: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 0 | answer_visible: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 0 | ndcg@10: hybrid - lexical | 0.062 | 0.017 | 0.117 | 41 |
| 0 | answer_visible: hybrid - lexical | 0.829 | 0.707 | 0.927 | 41 |
| 1000 | ndcg@10: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 1000 | answer_visible: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 1000 | ndcg@10: hybrid - lexical | 0.201 | 0.104 | 0.308 | 41 |
| 1000 | answer_visible: hybrid - lexical | 0.829 | 0.707 | 0.927 | 41 |
| 10000 | ndcg@10: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 10000 | answer_visible: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 10000 | ndcg@10: hybrid - lexical | 0.274 | 0.153 | 0.400 | 41 |
| 10000 | answer_visible: hybrid - lexical | 0.829 | 0.707 | 0.927 | 41 |
| 100000 | ndcg@10: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 100000 | answer_visible: hybrid - semantic | 0.000 | 0.000 | 0.000 | 41 |
| 100000 | ndcg@10: hybrid - lexical | 0.308 | 0.187 | 0.436 | 41 |
| 100000 | answer_visible: hybrid - lexical | 0.805 | 0.659 | 0.902 | 41 |

## Sessions (hybrid, default output): share of answerable queries whose answer the agent sees

- size 0: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 1000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 10000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 100000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 0.80 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)

## Cost, latency and resources

| size | distractor ingest s | store p50 ms | Qdrant RSS MiB | Qdrant peak MiB | disk MiB | harness peak RSS MiB | cache misses |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0.0 | 17.4 | 714 | 1155 | 7.6 | 1851 | 0 |
| 1000 | 16.6 | 21.0 | 785 | 1155 | 22.5 | 1855 | 0 |
| 10000 | 31.1 | 16.6 | 973 | 1155 | 143.8 | 1895 | 0 |
| 100000 | 262.4 | 19.8 | 1403 | 2049 | 862.6 | 1919 | 0 |

| size/mode | embed p50 | search p50 | search p95 | search p99 | total p50 | total p95 | total p99 | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/semantic | 181.7 | 12.5 | 14.5 | 17.5 | 194.5 | 287.8 | 357.1 | 270 |
| 0/hybrid | 176.5 | 44.6 | 76.8 | 90.0 | 222.3 | 308.0 | 395.8 | 270 |
| 1000/semantic | 187.9 | 26.3 | 31.0 | 39.3 | 214.1 | 296.6 | 379.9 | 270 |
| 1000/hybrid | 172.0 | 87.2 | 170.3 | 314.7 | 259.8 | 412.7 | 524.1 | 270 |
| 10000/semantic | 155.6 | 26.0 | 31.6 | 199.9 | 180.0 | 306.2 | 369.5 | 270 |
| 10000/hybrid | 150.3 | 102.8 | 175.1 | 270.5 | 251.9 | 399.2 | 470.1 | 270 |
| 100000/semantic | 181.1 | 29.4 | 36.0 | 184.8 | 209.5 | 291.8 | 388.2 | 270 |
| 100000/hybrid | 164.9 | 114.0 | 185.1 | 343.2 | 280.8 | 426.6 | 543.6 | 270 |

Search by stage: `store` is Qdrant's queries and building rows, `fusion` is lexical scoring and rank fusion (`retrieval.fuse`), `format` is rendering the page.

| size/mode | store p50 | store p95 | store p99 | fusion p50 | fusion p95 | fusion p99 | format p50 | format p99 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/semantic | 12.5 | 14.5 | 17.5 | 0 | 0 | 0 | 0.2 | 0.6 |
| 0/hybrid | 43.6 | 75.4 | 88.3 | 1.0 | 1.5 | 2.0 | 0.2 | 0.7 |
| 1000/semantic | 26.3 | 31.0 | 39.3 | 0 | 0 | 0 | 0.2 | 1.5 |
| 1000/hybrid | 71.9 | 140.4 | 295.6 | 14.5 | 28.4 | 33.6 | 0.2 | 1.2 |
| 10000/semantic | 26.0 | 31.6 | 199.9 | 0 | 0 | 0 | 0.3 | 1.3 |
| 10000/hybrid | 78.9 | 135.2 | 248.5 | 22.4 | 34.4 | 42.4 | 0.3 | 1.4 |
| 100000/semantic | 29.4 | 36.0 | 184.8 | 0 | 0 | 0 | 0.6 | 3.6 |
| 100000/hybrid | 85.2 | 158.3 | 304.6 | 27.4 | 37.8 | 53.6 | 0.6 | 3.6 |

Latency is milliseconds, warm, serial, at the final corpus state; the query embedding runs on this host's live model. Tokens use the embedding model's tokenizer as a proxy for the caller's.
