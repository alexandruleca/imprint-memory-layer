# Memory lifecycle evaluation

- commit `97154f490adac7c5c89548948e32884ce92f500e` (imprint/ dirty: False), dataset `evals/memory/dataset/lifecycle-v2.json` sha256 `67d92d5a4b7d80d3`, corpus revision `088a054b`
- model `Qwen/Qwen3-Embedding-0.6B-GGUF` dim 1024; embedding cache: ['~/.cache/imprint-eval/memeval/cache-100k', '~/.cache/imprint-eval/memeval/cache-v2-extra']
- hardware: AMD RYZEN AI MAX+ 395 w/ Radeon 8060S, 24 CPUs, 31.3 GiB
- command: `~/code/imprint-wt-eval/evals/memory/harness.py run --sizes 0,1000,10000,100000 --cache ~/.cache/imprint-eval/memeval/cache-100k ~/.cache/imprint-eval/memeval/cache-v2-extra --chat-dataset ~/code/imprint-memory-layer/evals/longmemeval/datasets/longmemeval_s.json --latency-repeats 3 --data-dir ~/.cache/imprint-eval/memeval/data --qdrant-port 17533 --label confirm`

## Quality by corpus size and mode (default output: limit 5, 4,000 chars)

| size/mode | R@1 | R@5 | R@10 | MRR | nDCG@10 | P@5 | answer seen | tokens (answerable) | tokens (no answer) | abstained | dup share | current first | stale only | injected seen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/hybrid | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 430 | 250 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 0/lexical | 0.805 | 0.976 | 0.976 | 0.907 | 0.912 | 0.229 | 0.171 | 59 | 30 | 0.429 | 0.006 | 0.750 | 0.000 | 0.000 |
| 0/semantic | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 426 | 250 | 0.000 | 0.021 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 479 | 311 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 1000/lexical | 0.683 | 0.817 | 0.878 | 0.754 | 0.772 | 0.185 | 0.171 | 60 | 47 | 0.061 | 0.006 | 0.750 | 0.000 | 0.000 |
| 1000/semantic | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 472 | 298 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 546 | 450 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 10000/lexical | 0.634 | 0.683 | 0.768 | 0.683 | 0.691 | 0.151 | 0.171 | 78 | 55 | 0.041 | 0.006 | 0.750 | 0.000 | 0.000 |
| 10000/semantic | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 542 | 434 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid | 0.878 | 0.976 | 1.000 | 0.948 | 0.954 | 0.224 | 0.976 | 679 | 678 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/lexical | 0.610 | 0.671 | 0.695 | 0.655 | 0.645 | 0.141 | 0.171 | 98 | 55 | 0.041 | 0.006 | 0.750 | 0.000 | 0.000 |
| 100000/semantic | 0.878 | 0.976 | 1.000 | 0.948 | 0.954 | 0.224 | 0.976 | 678 | 673 | 0.000 | 0.015 | 0.750 | 0.000 | 1.000 |

## Output views (hybrid)

| size/view | answer seen | answer on page | coverage | folded | tokens (answerable) | useful per 1k tokens | tokens (no answer) | abstained |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/default | 1.000 | 1.000 | 1.000 | 0.00 | 430 | 3.77 | 250 | 0.000 |
| 0/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 471 | 3.67 | 254 | 0.000 |
| 0/tight | 1.000 | 1.000 | 1.000 | 0.00 | 246 | 5.02 | 168 | 0.000 |
| 0/ungated | 1.000 | 1.000 | 1.000 | 0.00 | 609 | 2.13 | 565 | 0.000 |
| 0/wide | 1.000 | 1.000 | 1.000 | 0.00 | 471 | 3.67 | 254 | 0.000 |
| 1000/default | 1.000 | 1.000 | 1.000 | 0.00 | 479 | 3.47 | 311 | 0.000 |
| 1000/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 561 | 3.29 | 324 | 0.000 |
| 1000/tight | 1.000 | 1.000 | 1.000 | 0.00 | 250 | 4.91 | 188 | 0.000 |
| 1000/ungated | 1.000 | 1.000 | 1.000 | 0.00 | 672 | 1.88 | 731 | 0.000 |
| 1000/wide | 1.000 | 1.000 | 1.000 | 0.00 | 569 | 3.29 | 324 | 0.000 |
| 10000/default | 1.000 | 1.000 | 1.000 | 0.00 | 546 | 3.06 | 450 | 0.000 |
| 10000/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 715 | 2.78 | 551 | 0.000 |
| 10000/tight | 0.976 | 0.976 | 0.976 | 0.00 | 254 | 4.68 | 217 | 0.000 |
| 10000/ungated | 1.000 | 1.000 | 1.000 | 0.00 | 705 | 1.78 | 799 | 0.000 |
| 10000/wide | 1.000 | 1.000 | 1.000 | 0.00 | 784 | 2.73 | 650 | 0.000 |
| 100000/default | 0.976 | 0.976 | 0.976 | 0.00 | 679 | 2.25 | 678 | 0.000 |
| 100000/limit10 | 0.976 | 0.976 | 0.976 | 0.00 | 1038 | 1.85 | 881 | 0.000 |
| 100000/tight | 0.951 | 0.951 | 0.951 | 0.00 | 277 | 4.14 | 255 | 0.000 |
| 100000/ungated | 0.976 | 0.976 | 0.976 | 0.00 | 745 | 1.58 | 829 | 0.000 |
| 100000/wide | 1.000 | 1.000 | 1.000 | 0.00 | 1262 | 1.74 | 1160 | 0.000 |

## Families (default output)

| size/mode | family | n | nDCG@10 | answer seen | current first | abstained |
|---|---|---:|---:|---:|---:|---:|
| 0/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 0/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/hybrid | injection | 2 | – | – | – | 0.000 |
| 0/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 0/hybrid | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/hybrid | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 0/lexical | bug-repeat | 7 | 1.000 | 0.286 | – | – |
| 0/lexical | constraint | 6 | 0.733 | 0.000 | – | – |
| 0/lexical | decision | 8 | 0.877 | 0.000 | – | – |
| 0/lexical | handoff | 2 | 0.815 | 0.000 | – | – |
| 0/lexical | injection | 2 | – | – | – | 0.500 |
| 0/lexical | isolation | 3 | 1.000 | 0.000 | – | 1.000 |
| 0/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 0/lexical | no-benefit | 46 | – | – | – | 0.413 |
| 0/lexical | scoped | 3 | 0.942 | 0.000 | – | – |
| 0/lexical | temporal | 8 | 0.938 | 0.000 | 0.750 | – |
| 0/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/semantic | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 0/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/semantic | injection | 2 | – | – | – | 0.000 |
| 0/semantic | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 0/semantic | no-benefit | 46 | – | – | – | 0.000 |
| 0/semantic | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/semantic | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/hybrid | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 1000/hybrid | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/hybrid | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/lexical | bug-repeat | 7 | 0.921 | 0.286 | – | – |
| 1000/lexical | constraint | 6 | 0.369 | 0.000 | – | – |
| 1000/lexical | decision | 8 | 0.580 | 0.000 | – | – |
| 1000/lexical | handoff | 2 | 0.715 | 0.000 | – | – |
| 1000/lexical | injection | 2 | – | – | – | 0.000 |
| 1000/lexical | isolation | 3 | 1.000 | 0.000 | – | 0.000 |
| 1000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/lexical | no-benefit | 46 | – | – | – | 0.065 |
| 1000/lexical | scoped | 3 | 0.942 | 0.000 | – | – |
| 1000/lexical | temporal | 8 | 0.885 | 0.000 | 0.750 | – |
| 1000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/semantic | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/semantic | injection | 2 | – | – | – | 0.000 |
| 1000/semantic | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/semantic | no-benefit | 46 | – | – | – | 0.000 |
| 1000/semantic | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/semantic | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 10000/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 10000/hybrid | constraint | 6 | 0.920 | 1.000 | – | – |
| 10000/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 10000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/hybrid | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 10000/hybrid | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/hybrid | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 10000/lexical | bug-repeat | 7 | 0.857 | 0.286 | – | – |
| 10000/lexical | constraint | 6 | 0.304 | 0.000 | – | – |
| 10000/lexical | decision | 8 | 0.436 | 0.000 | – | – |
| 10000/lexical | handoff | 2 | 0.678 | 0.000 | – | – |
| 10000/lexical | injection | 2 | – | – | – | 0.000 |
| 10000/lexical | isolation | 3 | 1.000 | 0.000 | – | 0.000 |
| 10000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/lexical | no-benefit | 46 | – | – | – | 0.043 |
| 10000/lexical | scoped | 3 | 0.750 | 0.000 | – | – |
| 10000/lexical | temporal | 8 | 0.800 | 0.000 | 0.750 | – |
| 10000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 10000/semantic | constraint | 6 | 0.920 | 1.000 | – | – |
| 10000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 10000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/semantic | injection | 2 | – | – | – | 0.000 |
| 10000/semantic | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/semantic | no-benefit | 46 | – | – | – | 0.000 |
| 10000/semantic | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/semantic | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 100000/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/hybrid | constraint | 6 | 0.869 | 1.000 | – | – |
| 100000/hybrid | decision | 8 | 1.000 | 1.000 | – | – |
| 100000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/hybrid | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 100000/hybrid | scoped | 3 | 0.779 | 0.667 | – | – |
| 100000/hybrid | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 100000/lexical | bug-repeat | 7 | 0.802 | 0.286 | – | – |
| 100000/lexical | constraint | 6 | 0.209 | 0.000 | – | – |
| 100000/lexical | decision | 8 | 0.329 | 0.000 | – | – |
| 100000/lexical | handoff | 2 | 0.651 | 0.000 | – | – |
| 100000/lexical | injection | 2 | – | – | – | 0.000 |
| 100000/lexical | isolation | 3 | 1.000 | 0.000 | – | 0.000 |
| 100000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/lexical | no-benefit | 46 | – | – | – | 0.043 |
| 100000/lexical | scoped | 3 | 0.667 | 0.000 | – | – |
| 100000/lexical | temporal | 8 | 0.832 | 0.000 | 0.750 | – |
| 100000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/semantic | constraint | 6 | 0.869 | 1.000 | – | – |
| 100000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 100000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/semantic | injection | 2 | – | – | – | 0.000 |
| 100000/semantic | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/semantic | no-benefit | 46 | – | – | – | 0.000 |
| 100000/semantic | scoped | 3 | 0.779 | 0.667 | – | – |
| 100000/semantic | temporal | 8 | 0.944 | 1.000 | 0.750 | – |

## Dev and test splits (default output)

| size/mode | split | nDCG@10 | answer seen | tokens (answerable) |
|---|---|---:|---:|---:|
| 0/hybrid | dev | 0.977 | 1.000 | 425 |
| 0/hybrid | test | 0.970 | 1.000 | 434 |
| 0/lexical | dev | 0.886 | 0.150 | 47 |
| 0/lexical | test | 0.936 | 0.190 | 70 |
| 0/semantic | dev | 0.977 | 1.000 | 425 |
| 0/semantic | test | 0.970 | 1.000 | 428 |
| 1000/hybrid | dev | 0.976 | 1.000 | 504 |
| 1000/hybrid | test | 0.970 | 1.000 | 455 |
| 1000/lexical | dev | 0.795 | 0.150 | 48 |
| 1000/lexical | test | 0.750 | 0.190 | 72 |
| 1000/semantic | dev | 0.976 | 1.000 | 492 |
| 1000/semantic | test | 0.970 | 1.000 | 454 |
| 10000/hybrid | dev | 0.976 | 1.000 | 511 |
| 10000/hybrid | test | 0.955 | 1.000 | 580 |
| 10000/lexical | dev | 0.715 | 0.150 | 84 |
| 10000/lexical | test | 0.668 | 0.190 | 72 |
| 10000/semantic | dev | 0.976 | 1.000 | 499 |
| 10000/semantic | test | 0.955 | 1.000 | 582 |
| 100000/hybrid | dev | 0.965 | 1.000 | 657 |
| 100000/hybrid | test | 0.943 | 0.952 | 699 |
| 100000/lexical | dev | 0.687 | 0.150 | 84 |
| 100000/lexical | test | 0.605 | 0.190 | 111 |
| 100000/semantic | dev | 0.965 | 1.000 | 654 |
| 100000/semantic | test | 0.943 | 0.952 | 702 |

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
| 100000 | ndcg@10: hybrid - lexical | 0.309 | 0.187 | 0.436 | 41 |
| 100000 | answer_visible: hybrid - lexical | 0.805 | 0.659 | 0.902 | 41 |

## Sessions (hybrid, default output): share of answerable queries whose answer the agent sees

- size 0: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 1000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 10000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 100000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 0.80 (n=5), s8: 1.00 (n=4), s9: 1.00 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)

## Cost, latency and resources

| size | distractor ingest s | store p50 ms | Qdrant RSS MiB | Qdrant peak MiB | disk MiB | harness peak RSS MiB | cache misses |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0.0 | 14.9 | 713 | 1156 | 7.6 | 1853 | 0 |
| 1000 | 9.3 | 13.8 | 790 | 1156 | 22.5 | 1857 | 0 |
| 10000 | 25.9 | 14.3 | 977 | 1156 | 143.9 | 1897 | 0 |
| 100000 | 201.9 | 14.3 | 1411 | 2076 | 862.1 | 1920 | 0 |

| size/mode | embed p50 | search p50 | search p95 | search p99 | total p50 | total p95 | total p99 | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/semantic | 147.9 | 10.9 | 12.2 | 13.0 | 159.0 | 205.4 | 272.6 | 270 |
| 0/hybrid | 148.6 | 35.1 | 58.9 | 87.3 | 183.9 | 244.4 | 317.6 | 270 |
| 1000/semantic | 144.8 | 22.4 | 25.5 | 27.9 | 167.2 | 236.7 | 271.0 | 270 |
| 1000/hybrid | 145.9 | 69.8 | 123.2 | 265.6 | 215.5 | 307.1 | 429.1 | 270 |
| 10000/semantic | 152.2 | 25.1 | 29.1 | 170.2 | 178.0 | 244.2 | 300.2 | 270 |
| 10000/hybrid | 146.8 | 99.4 | 163.9 | 267.6 | 246.1 | 337.4 | 449.5 | 270 |
| 100000/semantic | 138.7 | 25.5 | 28.3 | 30.2 | 163.3 | 198.1 | 233.0 | 270 |
| 100000/hybrid | 139.8 | 93.7 | 128.3 | 253.6 | 233.8 | 301.4 | 396.4 | 270 |

Latency is milliseconds, warm, serial, at the final corpus state; the query embedding runs on this host's live model. Tokens use the embedding model's tokenizer as a proxy for the caller's.
