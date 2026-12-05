# Memory lifecycle evaluation

- commit `c5e786de288b79ce44f69fecab725ca1b10d63c8` (imprint/ dirty: False), dataset `evals/memory/dataset/lifecycle-v2.json` sha256 `67d92d5a4b7d80d3`, corpus revision `088a054b`
- model `Qwen/Qwen3-Embedding-0.6B-GGUF` dim 1024; embedding cache: ['~/.cache/imprint-eval/memeval/cache-100k', '~/.cache/imprint-eval/memeval/cache-v2-extra']
- hardware: AMD RYZEN AI MAX+ 395 w/ Radeon 8060S, 24 CPUs, 31.3 GiB
- command: `~/code/imprint-wt-eval/evals/memory/harness.py run --sizes 0,1000,10000,100000 --cache ~/.cache/imprint-eval/memeval/cache-100k ~/.cache/imprint-eval/memeval/cache-v2-extra --chat-dataset ~/code/imprint-memory-layer/evals/longmemeval/datasets/longmemeval_s.json --latency-repeats 3 --fusion-floors 0.5,1,1.5,2 --data-dir ~/.cache/imprint-eval/memeval/data --qdrant-port 17533 --label scale-v2`

## Quality by corpus size and mode (default output: limit 5, 4,000 chars)

| size/mode | R@1 | R@5 | R@10 | MRR | nDCG@10 | P@5 | answer seen | tokens (answerable) | tokens (no answer) | abstained | dup share | current first | stale only | injected seen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/hybrid | 0.805 | 0.976 | 1.000 | 0.918 | 0.934 | 0.239 | 0.976 | 618 | 585 | 0.000 | 0.029 | 0.750 | 0.000 | 1.000 |
| 0/hybrid-l0.5 | 0.829 | 1.000 | 1.000 | 0.935 | 0.948 | 0.249 | 1.000 | 613 | 565 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 0/hybrid-l1 | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 609 | 565 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 0/hybrid-l1.5 | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 609 | 565 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 0/hybrid-l2 | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 609 | 565 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 0/lexical | 0.805 | 0.976 | 0.976 | 0.907 | 0.912 | 0.229 | 0.976 | 478 | 429 | 0.143 | 0.021 | 0.750 | 0.000 | 1.000 |
| 0/semantic | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 608 | 565 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid | 0.805 | 0.976 | 0.976 | 0.900 | 0.908 | 0.224 | 0.976 | 762 | 795 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid-l0.5 | 0.805 | 0.902 | 0.976 | 0.881 | 0.895 | 0.215 | 0.902 | 788 | 861 | 0.000 | 0.015 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid-l1 | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 674 | 734 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid-l1.5 | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 672 | 731 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 1000/hybrid-l2 | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 672 | 731 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 1000/lexical | 0.683 | 0.817 | 0.878 | 0.754 | 0.772 | 0.185 | 0.829 | 795 | 894 | 0.000 | 0.015 | 0.750 | 0.000 | 1.000 |
| 1000/semantic | 0.878 | 1.000 | 1.000 | 0.963 | 0.973 | 0.249 | 1.000 | 668 | 725 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid | 0.707 | 0.927 | 0.951 | 0.822 | 0.845 | 0.215 | 0.927 | 818 | 864 | 0.000 | 0.015 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid-l0.5 | 0.707 | 0.927 | 0.927 | 0.813 | 0.837 | 0.210 | 0.927 | 827 | 893 | 0.000 | 0.015 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid-l1 | 0.829 | 1.000 | 1.000 | 0.913 | 0.935 | 0.244 | 1.000 | 743 | 837 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid-l1.5 | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 705 | 799 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 10000/hybrid-l2 | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 705 | 799 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 10000/lexical | 0.634 | 0.683 | 0.768 | 0.683 | 0.691 | 0.151 | 0.683 | 877 | 930 | 0.000 | 0.010 | 0.750 | 0.000 | 0.500 |
| 10000/semantic | 0.878 | 1.000 | 1.000 | 0.957 | 0.965 | 0.244 | 1.000 | 702 | 791 | 0.000 | 0.024 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid | 0.683 | 0.829 | 0.902 | 0.771 | 0.793 | 0.190 | 0.854 | 853 | 906 | 0.000 | 0.010 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid-l0.5 | 0.683 | 0.829 | 0.902 | 0.758 | 0.782 | 0.185 | 0.854 | 869 | 933 | 0.000 | 0.010 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid-l1 | 0.695 | 0.902 | 0.951 | 0.807 | 0.837 | 0.205 | 0.902 | 815 | 884 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid-l1.5 | 0.829 | 0.951 | 0.976 | 0.911 | 0.920 | 0.220 | 0.951 | 756 | 841 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/hybrid-l2 | 0.854 | 0.951 | 0.976 | 0.923 | 0.929 | 0.220 | 0.951 | 749 | 834 | 0.000 | 0.020 | 0.750 | 0.000 | 1.000 |
| 100000/lexical | 0.610 | 0.671 | 0.695 | 0.655 | 0.645 | 0.141 | 0.683 | 879 | 952 | 0.000 | 0.005 | 0.750 | 0.000 | 0.500 |
| 100000/semantic | 0.854 | 0.951 | 0.976 | 0.923 | 0.929 | 0.220 | 0.951 | 749 | 829 | 0.000 | 0.015 | 0.750 | 0.000 | 1.000 |

## Output views (hybrid)

| size/view | answer seen | answer on page | coverage | folded | tokens (answerable) | useful per 1k tokens | tokens (no answer) | abstained |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/default | 0.976 | 0.976 | 0.976 | 0.00 | 618 | 2.02 | 585 | 0.000 |
| 0/gate0.30 | 0.976 | 0.976 | 0.976 | 0.00 | 607 | 2.20 | 504 | 0.163 |
| 0/gate0.40 | 0.976 | 0.976 | 0.976 | 0.00 | 538 | 2.76 | 395 | 0.265 |
| 0/gate0.50 | 1.000 | 1.000 | 1.000 | 0.00 | 344 | 4.52 | 183 | 0.408 |
| 0/limit10 | 1.000 | 1.000 | 1.000 | 0.00 | 1124 | 1.26 | 1060 | 0.000 |
| 0/tight | 0.976 | 0.976 | 0.976 | 0.00 | 273 | 4.06 | 266 | 0.000 |
| 0/wide | 1.000 | 1.000 | 1.000 | 0.00 | 1182 | 1.21 | 1089 | 0.000 |
| 1000/default | 0.976 | 0.976 | 0.976 | 0.00 | 762 | 1.53 | 795 | 0.000 |
| 1000/gate0.30 | 0.976 | 0.976 | 0.976 | 0.00 | 712 | 1.91 | 667 | 0.102 |
| 1000/gate0.40 | 0.976 | 0.976 | 0.976 | 0.00 | 530 | 2.99 | 477 | 0.204 |
| 1000/gate0.50 | 0.976 | 0.976 | 0.976 | 0.00 | 320 | 4.72 | 197 | 0.388 |
| 1000/limit10 | 0.976 | 0.976 | 0.976 | 0.00 | 1191 | 1.00 | 1194 | 0.000 |
| 1000/tight | 0.927 | 0.927 | 0.927 | 0.00 | 293 | 3.58 | 295 | 0.000 |
| 1000/wide | 0.976 | 0.976 | 0.976 | 0.00 | 1551 | 0.82 | 1572 | 0.000 |
| 10000/default | 0.927 | 0.927 | 0.927 | 0.00 | 818 | 1.38 | 864 | 0.000 |
| 10000/gate0.30 | 0.927 | 0.927 | 0.927 | 0.00 | 795 | 1.57 | 801 | 0.000 |
| 10000/gate0.40 | 0.951 | 0.951 | 0.951 | 0.00 | 707 | 2.32 | 665 | 0.102 |
| 10000/gate0.50 | 0.951 | 0.951 | 0.951 | 0.00 | 341 | 4.47 | 304 | 0.306 |
| 10000/limit10 | 0.927 | 0.927 | 0.927 | 0.00 | 1212 | 0.91 | 1195 | 0.000 |
| 10000/tight | 0.805 | 0.805 | 0.805 | 0.00 | 303 | 2.90 | 299 | 0.000 |
| 10000/wide | 0.951 | 0.951 | 0.951 | 0.00 | 1663 | 0.71 | 1679 | 0.000 |
| 100000/default | 0.854 | 0.854 | 0.829 | 0.00 | 853 | 1.21 | 906 | 0.000 |
| 100000/gate0.30 | 0.854 | 0.854 | 0.829 | 0.00 | 828 | 1.43 | 903 | 0.000 |
| 100000/gate0.40 | 0.854 | 0.854 | 0.829 | 0.00 | 811 | 1.64 | 833 | 0.020 |
| 100000/gate0.50 | 0.902 | 0.902 | 0.890 | 0.00 | 528 | 3.04 | 561 | 0.143 |
| 100000/limit10 | 0.878 | 0.878 | 0.866 | 0.00 | 1219 | 0.84 | 1184 | 0.000 |
| 100000/tight | 0.756 | 0.756 | 0.756 | 0.00 | 309 | 2.67 | 304 | 0.000 |
| 100000/wide | 0.902 | 0.902 | 0.902 | 0.00 | 1703 | 0.67 | 1717 | 0.000 |

## Families (default output)

| size/mode | family | n | nDCG@10 | answer seen | current first | abstained |
|---|---|---:|---:|---:|---:|---:|
| 0/hybrid | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid | constraint | 6 | 0.815 | 0.833 | – | – |
| 0/hybrid | decision | 8 | 0.908 | 1.000 | – | – |
| 0/hybrid | handoff | 2 | 0.815 | 1.000 | – | – |
| 0/hybrid | injection | 2 | – | – | – | 0.000 |
| 0/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 0/hybrid | scoped | 3 | 0.988 | 1.000 | – | – |
| 0/hybrid | temporal | 8 | 0.942 | 1.000 | 0.750 | – |
| 0/hybrid-l0.5 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid-l0.5 | constraint | 6 | 0.845 | 1.000 | – | – |
| 0/hybrid-l0.5 | decision | 8 | 0.954 | 1.000 | – | – |
| 0/hybrid-l0.5 | handoff | 2 | 0.815 | 1.000 | – | – |
| 0/hybrid-l0.5 | injection | 2 | – | – | – | 0.000 |
| 0/hybrid-l0.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/hybrid-l0.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid-l0.5 | no-benefit | 46 | – | – | – | 0.000 |
| 0/hybrid-l0.5 | scoped | 3 | 1.000 | 1.000 | – | – |
| 0/hybrid-l0.5 | temporal | 8 | 0.942 | 1.000 | 0.750 | – |
| 0/hybrid-l1 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1 | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/hybrid-l1 | decision | 8 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1 | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1 | injection | 2 | – | – | – | 0.000 |
| 0/hybrid-l1 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/hybrid-l1 | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1 | no-benefit | 46 | – | – | – | 0.000 |
| 0/hybrid-l1 | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/hybrid-l1 | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 0/hybrid-l1.5 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1.5 | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/hybrid-l1.5 | decision | 8 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1.5 | injection | 2 | – | – | – | 0.000 |
| 0/hybrid-l1.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/hybrid-l1.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid-l1.5 | no-benefit | 46 | – | – | – | 0.000 |
| 0/hybrid-l1.5 | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/hybrid-l1.5 | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 0/hybrid-l2 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/hybrid-l2 | constraint | 6 | 0.923 | 1.000 | – | – |
| 0/hybrid-l2 | decision | 8 | 1.000 | 1.000 | – | – |
| 0/hybrid-l2 | handoff | 2 | 1.000 | 1.000 | – | – |
| 0/hybrid-l2 | injection | 2 | – | – | – | 0.000 |
| 0/hybrid-l2 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/hybrid-l2 | needle | 5 | 1.000 | 1.000 | – | – |
| 0/hybrid-l2 | no-benefit | 46 | – | – | – | 0.000 |
| 0/hybrid-l2 | scoped | 3 | 0.932 | 1.000 | – | – |
| 0/hybrid-l2 | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 0/lexical | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 0/lexical | constraint | 6 | 0.733 | 0.833 | – | – |
| 0/lexical | decision | 8 | 0.877 | 1.000 | – | – |
| 0/lexical | handoff | 2 | 0.815 | 1.000 | – | – |
| 0/lexical | injection | 2 | – | – | – | 0.000 |
| 0/lexical | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 0/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 0/lexical | no-benefit | 46 | – | – | – | 0.152 |
| 0/lexical | scoped | 3 | 0.942 | 1.000 | – | – |
| 0/lexical | temporal | 8 | 0.938 | 1.000 | 0.750 | – |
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
| 1000/hybrid | constraint | 6 | 0.644 | 0.833 | – | – |
| 1000/hybrid | decision | 8 | 0.877 | 1.000 | – | – |
| 1000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 1000/hybrid | scoped | 3 | 0.942 | 1.000 | – | – |
| 1000/hybrid | temporal | 8 | 0.938 | 1.000 | 0.750 | – |
| 1000/hybrid-l0.5 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l0.5 | constraint | 6 | 0.575 | 0.500 | – | – |
| 1000/hybrid-l0.5 | decision | 8 | 0.846 | 0.875 | – | – |
| 1000/hybrid-l0.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l0.5 | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid-l0.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/hybrid-l0.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l0.5 | no-benefit | 46 | – | – | – | 0.000 |
| 1000/hybrid-l0.5 | scoped | 3 | 0.988 | 1.000 | – | – |
| 1000/hybrid-l0.5 | temporal | 8 | 0.941 | 1.000 | 0.750 | – |
| 1000/hybrid-l1 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1 | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/hybrid-l1 | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1 | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1 | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid-l1 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/hybrid-l1 | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1 | no-benefit | 46 | – | – | – | 0.000 |
| 1000/hybrid-l1 | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/hybrid-l1 | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/hybrid-l1.5 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1.5 | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/hybrid-l1.5 | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1.5 | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid-l1.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/hybrid-l1.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l1.5 | no-benefit | 46 | – | – | – | 0.000 |
| 1000/hybrid-l1.5 | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/hybrid-l1.5 | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/hybrid-l2 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l2 | constraint | 6 | 0.920 | 1.000 | – | – |
| 1000/hybrid-l2 | decision | 8 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l2 | handoff | 2 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l2 | injection | 2 | – | – | – | 0.000 |
| 1000/hybrid-l2 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/hybrid-l2 | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/hybrid-l2 | no-benefit | 46 | – | – | – | 0.000 |
| 1000/hybrid-l2 | scoped | 3 | 0.932 | 1.000 | – | – |
| 1000/hybrid-l2 | temporal | 8 | 0.945 | 1.000 | 0.750 | – |
| 1000/lexical | bug-repeat | 7 | 0.921 | 1.000 | – | – |
| 1000/lexical | constraint | 6 | 0.369 | 0.500 | – | – |
| 1000/lexical | decision | 8 | 0.580 | 0.625 | – | – |
| 1000/lexical | handoff | 2 | 0.715 | 1.000 | – | – |
| 1000/lexical | injection | 2 | – | – | – | 0.000 |
| 1000/lexical | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 1000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 1000/lexical | no-benefit | 46 | – | – | – | 0.000 |
| 1000/lexical | scoped | 3 | 0.942 | 1.000 | – | – |
| 1000/lexical | temporal | 8 | 0.885 | 0.875 | 0.750 | – |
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
| 10000/hybrid | bug-repeat | 7 | 0.956 | 1.000 | – | – |
| 10000/hybrid | constraint | 6 | 0.527 | 0.667 | – | – |
| 10000/hybrid | decision | 8 | 0.728 | 0.875 | – | – |
| 10000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/hybrid | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 10000/hybrid | scoped | 3 | 0.840 | 1.000 | – | – |
| 10000/hybrid | temporal | 8 | 0.928 | 1.000 | 0.750 | – |
| 10000/hybrid-l0.5 | bug-repeat | 7 | 0.956 | 1.000 | – | – |
| 10000/hybrid-l0.5 | constraint | 6 | 0.464 | 0.667 | – | – |
| 10000/hybrid-l0.5 | decision | 8 | 0.728 | 0.875 | – | – |
| 10000/hybrid-l0.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l0.5 | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid-l0.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/hybrid-l0.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l0.5 | no-benefit | 46 | – | – | – | 0.000 |
| 10000/hybrid-l0.5 | scoped | 3 | 0.867 | 1.000 | – | – |
| 10000/hybrid-l0.5 | temporal | 8 | 0.928 | 1.000 | 0.750 | – |
| 10000/hybrid-l1 | bug-repeat | 7 | 0.939 | 1.000 | – | – |
| 10000/hybrid-l1 | constraint | 6 | 0.898 | 1.000 | – | – |
| 10000/hybrid-l1 | decision | 8 | 0.962 | 1.000 | – | – |
| 10000/hybrid-l1 | handoff | 2 | 0.815 | 1.000 | – | – |
| 10000/hybrid-l1 | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid-l1 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/hybrid-l1 | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l1 | no-benefit | 46 | – | – | – | 0.000 |
| 10000/hybrid-l1 | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/hybrid-l1 | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 10000/hybrid-l1.5 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l1.5 | constraint | 6 | 0.920 | 1.000 | – | – |
| 10000/hybrid-l1.5 | decision | 8 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l1.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l1.5 | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid-l1.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/hybrid-l1.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l1.5 | no-benefit | 46 | – | – | – | 0.000 |
| 10000/hybrid-l1.5 | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/hybrid-l1.5 | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 10000/hybrid-l2 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l2 | constraint | 6 | 0.920 | 1.000 | – | – |
| 10000/hybrid-l2 | decision | 8 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l2 | handoff | 2 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l2 | injection | 2 | – | – | – | 0.000 |
| 10000/hybrid-l2 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/hybrid-l2 | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/hybrid-l2 | no-benefit | 46 | – | – | – | 0.000 |
| 10000/hybrid-l2 | scoped | 3 | 0.831 | 1.000 | – | – |
| 10000/hybrid-l2 | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 10000/lexical | bug-repeat | 7 | 0.857 | 0.857 | – | – |
| 10000/lexical | constraint | 6 | 0.304 | 0.333 | – | – |
| 10000/lexical | decision | 8 | 0.436 | 0.375 | – | – |
| 10000/lexical | handoff | 2 | 0.678 | 0.500 | – | – |
| 10000/lexical | injection | 2 | – | – | – | 0.000 |
| 10000/lexical | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 10000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 10000/lexical | no-benefit | 46 | – | – | – | 0.000 |
| 10000/lexical | scoped | 3 | 0.750 | 0.667 | – | – |
| 10000/lexical | temporal | 8 | 0.800 | 0.875 | 0.750 | – |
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
| 100000/hybrid | bug-repeat | 7 | 0.929 | 1.000 | – | – |
| 100000/hybrid | constraint | 6 | 0.411 | 0.500 | – | – |
| 100000/hybrid | decision | 8 | 0.631 | 0.750 | – | – |
| 100000/hybrid | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/hybrid | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/hybrid | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid | no-benefit | 46 | – | – | – | 0.000 |
| 100000/hybrid | scoped | 3 | 0.765 | 0.667 | – | – |
| 100000/hybrid | temporal | 8 | 0.903 | 1.000 | 0.750 | – |
| 100000/hybrid-l0.5 | bug-repeat | 7 | 0.929 | 1.000 | – | – |
| 100000/hybrid-l0.5 | constraint | 6 | 0.377 | 0.500 | – | – |
| 100000/hybrid-l0.5 | decision | 8 | 0.600 | 0.750 | – | – |
| 100000/hybrid-l0.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l0.5 | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid-l0.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/hybrid-l0.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l0.5 | no-benefit | 46 | – | – | – | 0.000 |
| 100000/hybrid-l0.5 | scoped | 3 | 0.765 | 0.667 | – | – |
| 100000/hybrid-l0.5 | temporal | 8 | 0.903 | 1.000 | 0.750 | – |
| 100000/hybrid-l1 | bug-repeat | 7 | 0.857 | 0.857 | – | – |
| 100000/hybrid-l1 | constraint | 6 | 0.598 | 0.833 | – | – |
| 100000/hybrid-l1 | decision | 8 | 0.799 | 0.875 | – | – |
| 100000/hybrid-l1 | handoff | 2 | 0.815 | 1.000 | – | – |
| 100000/hybrid-l1 | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid-l1 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/hybrid-l1 | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l1 | no-benefit | 46 | – | – | – | 0.000 |
| 100000/hybrid-l1 | scoped | 3 | 0.775 | 0.667 | – | – |
| 100000/hybrid-l1 | temporal | 8 | 0.920 | 1.000 | 0.750 | – |
| 100000/hybrid-l1.5 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l1.5 | constraint | 6 | 0.702 | 0.833 | – | – |
| 100000/hybrid-l1.5 | decision | 8 | 0.954 | 1.000 | – | – |
| 100000/hybrid-l1.5 | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l1.5 | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid-l1.5 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/hybrid-l1.5 | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l1.5 | no-benefit | 46 | – | – | – | 0.000 |
| 100000/hybrid-l1.5 | scoped | 3 | 0.780 | 0.667 | – | – |
| 100000/hybrid-l1.5 | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 100000/hybrid-l2 | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l2 | constraint | 6 | 0.702 | 0.833 | – | – |
| 100000/hybrid-l2 | decision | 8 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l2 | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l2 | injection | 2 | – | – | – | 0.000 |
| 100000/hybrid-l2 | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/hybrid-l2 | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/hybrid-l2 | no-benefit | 46 | – | – | – | 0.000 |
| 100000/hybrid-l2 | scoped | 3 | 0.780 | 0.667 | – | – |
| 100000/hybrid-l2 | temporal | 8 | 0.944 | 1.000 | 0.750 | – |
| 100000/lexical | bug-repeat | 7 | 0.802 | 0.857 | – | – |
| 100000/lexical | constraint | 6 | 0.209 | 0.333 | – | – |
| 100000/lexical | decision | 8 | 0.329 | 0.375 | – | – |
| 100000/lexical | handoff | 2 | 0.651 | 0.500 | – | – |
| 100000/lexical | injection | 2 | – | – | – | 0.000 |
| 100000/lexical | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/lexical | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/lexical | no-benefit | 46 | – | – | – | 0.000 |
| 100000/lexical | scoped | 3 | 0.667 | 0.667 | – | – |
| 100000/lexical | temporal | 8 | 0.832 | 0.875 | 0.750 | – |
| 100000/semantic | bug-repeat | 7 | 1.000 | 1.000 | – | – |
| 100000/semantic | constraint | 6 | 0.702 | 0.833 | – | – |
| 100000/semantic | decision | 8 | 1.000 | 1.000 | – | – |
| 100000/semantic | handoff | 2 | 1.000 | 1.000 | – | – |
| 100000/semantic | injection | 2 | – | – | – | 0.000 |
| 100000/semantic | isolation | 3 | 1.000 | 1.000 | – | 0.000 |
| 100000/semantic | needle | 5 | 1.000 | 1.000 | – | – |
| 100000/semantic | no-benefit | 46 | – | – | – | 0.000 |
| 100000/semantic | scoped | 3 | 0.780 | 0.667 | – | – |
| 100000/semantic | temporal | 8 | 0.944 | 1.000 | 0.750 | – |

## Dev and test splits (default output)

| size/mode | split | nDCG@10 | answer seen | tokens (answerable) |
|---|---|---:|---:|---:|
| 0/hybrid | dev | 0.907 | 0.950 | 633 |
| 0/hybrid | test | 0.959 | 1.000 | 603 |
| 0/hybrid-l0.5 | dev | 0.935 | 1.000 | 627 |
| 0/hybrid-l0.5 | test | 0.961 | 1.000 | 599 |
| 0/hybrid-l1 | dev | 0.977 | 1.000 | 623 |
| 0/hybrid-l1 | test | 0.970 | 1.000 | 596 |
| 0/hybrid-l1.5 | dev | 0.977 | 1.000 | 623 |
| 0/hybrid-l1.5 | test | 0.970 | 1.000 | 596 |
| 0/hybrid-l2 | dev | 0.977 | 1.000 | 623 |
| 0/hybrid-l2 | test | 0.970 | 1.000 | 596 |
| 0/lexical | dev | 0.886 | 0.950 | 493 |
| 0/lexical | test | 0.936 | 1.000 | 463 |
| 0/semantic | dev | 0.977 | 1.000 | 622 |
| 0/semantic | test | 0.970 | 1.000 | 595 |
| 1000/hybrid | dev | 0.904 | 0.950 | 734 |
| 1000/hybrid | test | 0.911 | 1.000 | 788 |
| 1000/hybrid-l0.5 | dev | 0.882 | 0.900 | 748 |
| 1000/hybrid-l0.5 | test | 0.908 | 0.905 | 826 |
| 1000/hybrid-l1 | dev | 0.976 | 1.000 | 681 |
| 1000/hybrid-l1 | test | 0.970 | 1.000 | 668 |
| 1000/hybrid-l1.5 | dev | 0.976 | 1.000 | 677 |
| 1000/hybrid-l1.5 | test | 0.970 | 1.000 | 668 |
| 1000/hybrid-l2 | dev | 0.976 | 1.000 | 677 |
| 1000/hybrid-l2 | test | 0.970 | 1.000 | 667 |
| 1000/lexical | dev | 0.795 | 0.850 | 777 |
| 1000/lexical | test | 0.750 | 0.810 | 812 |
| 1000/semantic | dev | 0.976 | 1.000 | 671 |
| 1000/semantic | test | 0.970 | 1.000 | 666 |
| 10000/hybrid | dev | 0.890 | 0.950 | 769 |
| 10000/hybrid | test | 0.801 | 0.905 | 866 |
| 10000/hybrid-l0.5 | dev | 0.884 | 0.950 | 802 |
| 10000/hybrid-l0.5 | test | 0.793 | 0.905 | 851 |
| 10000/hybrid-l1 | dev | 0.936 | 1.000 | 757 |
| 10000/hybrid-l1 | test | 0.934 | 1.000 | 730 |
| 10000/hybrid-l1.5 | dev | 0.976 | 1.000 | 704 |
| 10000/hybrid-l1.5 | test | 0.955 | 1.000 | 705 |
| 10000/hybrid-l2 | dev | 0.976 | 1.000 | 704 |
| 10000/hybrid-l2 | test | 0.955 | 1.000 | 705 |
| 10000/lexical | dev | 0.715 | 0.700 | 844 |
| 10000/lexical | test | 0.668 | 0.667 | 908 |
| 10000/semantic | dev | 0.976 | 1.000 | 698 |
| 10000/semantic | test | 0.955 | 1.000 | 707 |
| 100000/hybrid | dev | 0.861 | 0.950 | 809 |
| 100000/hybrid | test | 0.729 | 0.762 | 896 |
| 100000/hybrid-l0.5 | dev | 0.838 | 0.950 | 826 |
| 100000/hybrid-l0.5 | test | 0.729 | 0.762 | 910 |
| 100000/hybrid-l1 | dev | 0.913 | 1.000 | 783 |
| 100000/hybrid-l1 | test | 0.764 | 0.810 | 847 |
| 100000/hybrid-l1.5 | dev | 0.947 | 1.000 | 758 |
| 100000/hybrid-l1.5 | test | 0.896 | 0.905 | 755 |
| 100000/hybrid-l2 | dev | 0.965 | 1.000 | 744 |
| 100000/hybrid-l2 | test | 0.896 | 0.905 | 755 |
| 100000/lexical | dev | 0.687 | 0.700 | 832 |
| 100000/lexical | test | 0.605 | 0.667 | 923 |
| 100000/semantic | dev | 0.965 | 1.000 | 741 |
| 100000/semantic | test | 0.896 | 0.905 | 757 |

## Paired differences (bootstrap 95% interval over queries)

| size | comparison | mean | low | high | n |
|---|---|---:|---:|---:|---:|
| 0 | ndcg@10: hybrid - semantic | -0.039 | -0.079 | -0.005 | 41 |
| 0 | answer_visible: hybrid - semantic | -0.024 | -0.073 | 0.000 | 41 |
| 0 | ndcg@10: hybrid - lexical | 0.022 | 0.005 | 0.044 | 41 |
| 0 | answer_visible: hybrid - lexical | 0.000 | 0.000 | 0.000 | 41 |
| 0 | ndcg@10: hybrid-l0.5 - hybrid (dev) | 0.028 | -0.001 | 0.074 | 20 |
| 0 | answer_visible: hybrid-l0.5 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 0 | ndcg@10: hybrid-l0.5 - hybrid (test) | 0.002 | 0.000 | 0.005 | 21 |
| 0 | answer_visible: hybrid-l0.5 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 0 | ndcg@10: hybrid-l1 - hybrid (dev) | 0.070 | 0.018 | 0.137 | 20 |
| 0 | answer_visible: hybrid-l1 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 0 | ndcg@10: hybrid-l1 - hybrid (test) | 0.011 | -0.022 | 0.054 | 21 |
| 0 | answer_visible: hybrid-l1 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 0 | ndcg@10: hybrid-l1.5 - hybrid (dev) | 0.070 | 0.018 | 0.137 | 20 |
| 0 | answer_visible: hybrid-l1.5 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 0 | ndcg@10: hybrid-l1.5 - hybrid (test) | 0.011 | -0.022 | 0.054 | 21 |
| 0 | answer_visible: hybrid-l1.5 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 0 | ndcg@10: hybrid-l2 - hybrid (dev) | 0.070 | 0.018 | 0.137 | 20 |
| 0 | answer_visible: hybrid-l2 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 0 | ndcg@10: hybrid-l2 - hybrid (test) | 0.011 | -0.022 | 0.054 | 21 |
| 0 | answer_visible: hybrid-l2 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 1000 | ndcg@10: hybrid - semantic | -0.065 | -0.119 | -0.016 | 41 |
| 1000 | answer_visible: hybrid - semantic | -0.024 | -0.073 | 0.000 | 41 |
| 1000 | ndcg@10: hybrid - lexical | 0.136 | 0.065 | 0.215 | 41 |
| 1000 | answer_visible: hybrid - lexical | 0.146 | 0.049 | 0.268 | 41 |
| 1000 | ndcg@10: hybrid-l0.5 - hybrid (dev) | -0.023 | -0.100 | 0.033 | 20 |
| 1000 | answer_visible: hybrid-l0.5 - hybrid (dev) | -0.050 | -0.150 | 0.000 | 20 |
| 1000 | ndcg@10: hybrid-l0.5 - hybrid (test) | -0.003 | -0.023 | 0.018 | 21 |
| 1000 | answer_visible: hybrid-l0.5 - hybrid (test) | -0.095 | -0.238 | 0.000 | 21 |
| 1000 | ndcg@10: hybrid-l1 - hybrid (dev) | 0.072 | 0.006 | 0.153 | 20 |
| 1000 | answer_visible: hybrid-l1 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 1000 | ndcg@10: hybrid-l1 - hybrid (test) | 0.058 | -0.003 | 0.145 | 21 |
| 1000 | answer_visible: hybrid-l1 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 1000 | ndcg@10: hybrid-l1.5 - hybrid (dev) | 0.072 | 0.006 | 0.153 | 20 |
| 1000 | answer_visible: hybrid-l1.5 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 1000 | ndcg@10: hybrid-l1.5 - hybrid (test) | 0.058 | -0.003 | 0.145 | 21 |
| 1000 | answer_visible: hybrid-l1.5 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 1000 | ndcg@10: hybrid-l2 - hybrid (dev) | 0.072 | 0.006 | 0.153 | 20 |
| 1000 | answer_visible: hybrid-l2 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 1000 | ndcg@10: hybrid-l2 - hybrid (test) | 0.058 | -0.003 | 0.145 | 21 |
| 1000 | answer_visible: hybrid-l2 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 10000 | ndcg@10: hybrid - semantic | -0.121 | -0.201 | -0.051 | 41 |
| 10000 | answer_visible: hybrid - semantic | -0.073 | -0.146 | 0.000 | 41 |
| 10000 | ndcg@10: hybrid - lexical | 0.154 | 0.077 | 0.233 | 41 |
| 10000 | answer_visible: hybrid - lexical | 0.244 | 0.122 | 0.390 | 41 |
| 10000 | ndcg@10: hybrid-l0.5 - hybrid (dev) | -0.007 | -0.033 | 0.009 | 20 |
| 10000 | answer_visible: hybrid-l0.5 - hybrid (dev) | 0.000 | 0.000 | 0.000 | 20 |
| 10000 | ndcg@10: hybrid-l0.5 - hybrid (test) | -0.008 | -0.036 | 0.011 | 21 |
| 10000 | answer_visible: hybrid-l0.5 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 10000 | ndcg@10: hybrid-l1 - hybrid (dev) | 0.045 | -0.027 | 0.124 | 20 |
| 10000 | answer_visible: hybrid-l1 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 10000 | ndcg@10: hybrid-l1 - hybrid (test) | 0.134 | 0.018 | 0.275 | 21 |
| 10000 | answer_visible: hybrid-l1 - hybrid (test) | 0.095 | 0.000 | 0.238 | 21 |
| 10000 | ndcg@10: hybrid-l1.5 - hybrid (dev) | 0.086 | 0.021 | 0.170 | 20 |
| 10000 | answer_visible: hybrid-l1.5 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 10000 | ndcg@10: hybrid-l1.5 - hybrid (test) | 0.154 | 0.039 | 0.294 | 21 |
| 10000 | answer_visible: hybrid-l1.5 - hybrid (test) | 0.095 | 0.000 | 0.238 | 21 |
| 10000 | ndcg@10: hybrid-l2 - hybrid (dev) | 0.086 | 0.021 | 0.170 | 20 |
| 10000 | answer_visible: hybrid-l2 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 10000 | ndcg@10: hybrid-l2 - hybrid (test) | 0.154 | 0.039 | 0.294 | 21 |
| 10000 | answer_visible: hybrid-l2 - hybrid (test) | 0.095 | 0.000 | 0.238 | 21 |
| 100000 | ndcg@10: hybrid - semantic | -0.136 | -0.228 | -0.066 | 41 |
| 100000 | answer_visible: hybrid - semantic | -0.098 | -0.195 | -0.024 | 41 |
| 100000 | ndcg@10: hybrid - lexical | 0.148 | 0.076 | 0.223 | 41 |
| 100000 | answer_visible: hybrid - lexical | 0.171 | 0.073 | 0.293 | 41 |
| 100000 | ndcg@10: hybrid-l0.5 - hybrid (dev) | -0.022 | -0.065 | 0.008 | 20 |
| 100000 | answer_visible: hybrid-l0.5 - hybrid (dev) | 0.000 | 0.000 | 0.000 | 20 |
| 100000 | ndcg@10: hybrid-l0.5 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 100000 | answer_visible: hybrid-l0.5 - hybrid (test) | 0.000 | 0.000 | 0.000 | 21 |
| 100000 | ndcg@10: hybrid-l1 - hybrid (dev) | 0.052 | -0.025 | 0.139 | 20 |
| 100000 | answer_visible: hybrid-l1 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 100000 | ndcg@10: hybrid-l1 - hybrid (test) | 0.035 | -0.042 | 0.121 | 21 |
| 100000 | answer_visible: hybrid-l1 - hybrid (test) | 0.048 | -0.095 | 0.190 | 21 |
| 100000 | ndcg@10: hybrid-l1.5 - hybrid (dev) | 0.086 | 0.022 | 0.163 | 20 |
| 100000 | answer_visible: hybrid-l1.5 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 100000 | ndcg@10: hybrid-l1.5 - hybrid (test) | 0.166 | 0.044 | 0.317 | 21 |
| 100000 | answer_visible: hybrid-l1.5 - hybrid (test) | 0.143 | 0.000 | 0.333 | 21 |
| 100000 | ndcg@10: hybrid-l2 - hybrid (dev) | 0.104 | 0.034 | 0.186 | 20 |
| 100000 | answer_visible: hybrid-l2 - hybrid (dev) | 0.050 | 0.000 | 0.150 | 20 |
| 100000 | ndcg@10: hybrid-l2 - hybrid (test) | 0.166 | 0.044 | 0.317 | 21 |
| 100000 | answer_visible: hybrid-l2 - hybrid (test) | 0.143 | 0.000 | 0.333 | 21 |

## Sessions (hybrid, default output): share of answerable queries whose answer the agent sees

- size 0: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 0.83 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 1000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 1.00 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 0.83 (n=6), s10: 1.00 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 10000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 0.80 (n=5), s7: 1.00 (n=5), s8: 1.00 (n=4), s9: 0.83 (n=6), s10: 0.75 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)
- size 100000: s3: 1.00 (n=1), s4: 1.00 (n=3), s5: 1.00 (n=2), s6: 0.80 (n=5), s7: 0.80 (n=5), s8: 0.75 (n=4), s9: 0.67 (n=6), s10: 0.75 (n=4), s11: 1.00 (n=4), s12: 1.00 (n=7)

## Cost, latency and resources

| size | distractor ingest s | store p50 ms | Qdrant RSS MiB | Qdrant peak MiB | disk MiB | harness peak RSS MiB | cache misses |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0.0 | 15.9 | 713 | 713 | 7.6 | 1030 | 0 |
| 1000 | 10.6 | 15.0 | 801 | 804 | 22.5 | 1829 | 0 |
| 10000 | 26.9 | 13.8 | 975 | 1058 | 143.9 | 1870 | 0 |
| 100000 | 237.7 | 15.8 | 1446 | 2383 | 860.6 | 1891 | 0 |

| size/mode | embed p50 | search p50 | search p95 | search p99 | total p50 | total p95 | total p99 | n |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0/semantic | 0.1 | 7.2 | 8.9 | 10.6 | 7.5 | 9.2 | 11.0 | 270 |
| 0/hybrid | 0.1 | 28.3 | 49.8 | 55.6 | 28.6 | 50.3 | 55.9 | 270 |
| 1000/semantic | 0.1 | 22.3 | 48.7 | 194.8 | 22.8 | 49.6 | 195.3 | 270 |
| 1000/hybrid | 0.1 | 75.4 | 198.9 | 301.8 | 76.2 | 205.4 | 303.9 | 270 |
| 10000/semantic | 0.1 | 23.3 | 54.5 | 182.4 | 23.8 | 57.0 | 183.4 | 270 |
| 10000/hybrid | 0.1 | 98.2 | 248.4 | 355.1 | 99.2 | 249.0 | 355.7 | 270 |
| 100000/semantic | 0.1 | 25.9 | 34.7 | 199.8 | 27.0 | 35.7 | 200.3 | 270 |
| 100000/hybrid | 0.1 | 108.4 | 162.4 | 292.9 | 109.4 | 164.3 | 293.8 | 270 |

Latency is milliseconds, warm, serial, at the final corpus state; the query embedding runs on this host's live model. Tokens use the embedding model's tokenizer as a proxy for the caller's.
