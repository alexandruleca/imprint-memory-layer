LongMemEval-S, 200 questions (seed 362), the evidence sessions of all of them learned as Claude Code transcripts: 382 transcripts, 1202 chunks; hybrid ranking, top 10; embeddings: cache, 0 misses

| view | folding | blocks | folded | sources shown | sources on page | repeated blocks | repeated text | results covered | answer shown | answer on page | tokens | pages changed |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| default | off | 3.12 | 0.00 | 2.44 | 2.44 | 0.69 | 0.016 | 5.00 | 0.710 | 0.710 | 790 |  |
| default | on | 3.08 | 0.04 | 2.40 | 2.44 | 0.67 | 0.010 | 5.00 | 0.705 | 0.710 | 782 | 8 |
| limit10 | off | 3.12 | 0.00 | 2.44 | 2.44 | 0.69 | 0.016 | 8.40 | 0.710 | 0.710 | 791 |  |
| limit10 | on | 3.10 | 0.06 | 2.43 | 2.46 | 0.68 | 0.010 | 8.46 | 0.705 | 0.710 | 789 | 8 |
| wide | off | 4.33 | 0.00 | 3.20 | 3.20 | 1.14 | 0.022 | 10.00 | 0.730 | 0.730 | 1039 |  |
| wide | on | 4.23 | 0.10 | 3.14 | 3.20 | 1.09 | 0.013 | 10.00 | 0.725 | 0.730 | 1021 | 14 |

Folding changed 8 of 200 default pages (4.0%, 95% interval 2.0% to 7.7%).

Default pages held 9 folds: 2 put a chunk under another chunk of its own transcript, on 2 pages; 7 put one transcript under another:

| session | session | folds | word 5-shingles in common |
|---|---|---:|---:|
| answer_4bfcc250_1 | answer_4bfcc251_1 | 4 | 100.0% |
| answer_d8a1af6b_3 | answer_d8a1af6c_3 | 1 | 99.8% |
| answer_d8a1af6b_5 | answer_d8a1af6c_5 | 2 | 100.0% |

Page rules (folding, per-source limit), against the shipped rule `fold`; answer text over the 59 questions whose answer an evidence session holds verbatim:

| view | rule | blocks | also | sources shown | answer on page | evidence on page | evidence shown | answer text shown | tokens | pages changed | evidence gains/losses (p) | answer text gains/losses |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| default | off | 3.12 | 0.00 | 2.44 | 0.710 | 0.580 | 0.580 | 0.525 | 790 | 8 | 0/0 (1.0) | 0/0 |
| default | fold | 3.08 | 0.04 | 2.40 | 0.710 | 0.580 | 0.579 | 0.525 | 782 | 0 | 0/0 (1.0) | 0/0 |
| default | cap1 | 2.65 | 0.85 | 2.65 | 0.715 | 0.590 | 0.589 | 0.458 | 719 | 95 | 3/0 (0.25) | 0/4 |
| default | cap2 | 3.00 | 0.17 | 2.44 | 0.710 | 0.580 | 0.579 | 0.525 | 769 | 23 | 0/0 (1.0) | 0/0 |
| default | cap1-nofold | 2.69 | 0.83 | 2.69 | 0.715 | 0.590 | 0.590 | 0.458 | 727 | 100 | 3/0 (0.25) | 0/4 |
| default | cap2-nofold | 3.04 | 0.13 | 2.46 | 0.710 | 0.580 | 0.580 | 0.525 | 776 | 30 | 0/0 (1.0) | 0/0 |
| limit10 | off | 3.12 | 0.00 | 2.44 | 0.710 | 0.580 | 0.580 | 0.525 | 791 | 8 | 0/0 (1.0) | 0/0 |
| limit10 | fold | 3.10 | 0.06 | 2.43 | 0.710 | 0.580 | 0.579 | 0.525 | 789 | 0 | 0/0 (1.0) | 0/0 |
| limit10 | cap1 | 2.68 | 1.01 | 2.68 | 0.715 | 0.590 | 0.589 | 0.458 | 730 | 97 | 3/0 (0.25) | 0/4 |
| limit10 | cap2 | 3.02 | 0.22 | 2.46 | 0.710 | 0.580 | 0.579 | 0.525 | 777 | 28 | 0/0 (1.0) | 0/0 |
| limit10 | cap1-nofold | 2.69 | 0.96 | 2.69 | 0.715 | 0.590 | 0.590 | 0.458 | 732 | 101 | 3/0 (0.25) | 0/4 |
| limit10 | cap2-nofold | 3.04 | 0.17 | 2.47 | 0.710 | 0.580 | 0.580 | 0.525 | 779 | 35 | 0/0 (1.0) | 0/0 |
| wide | off | 4.33 | 0.00 | 3.20 | 0.730 | 0.611 | 0.611 | 0.525 | 1039 | 14 | 0/0 (1.0) | 0/0 |
| wide | fold | 4.23 | 0.10 | 3.14 | 0.730 | 0.611 | 0.609 | 0.525 | 1021 | 0 | 0/0 (1.0) | 0/0 |
| wide | cap1 | 3.42 | 1.40 | 3.42 | 0.730 | 0.614 | 0.612 | 0.458 | 895 | 109 | 2/0 (0.5) | 0/4 |
| wide | cap2 | 4.08 | 0.36 | 3.22 | 0.730 | 0.614 | 0.612 | 0.525 | 999 | 36 | 2/0 (0.5) | 0/0 |
| wide | cap1-nofold | 3.50 | 1.32 | 3.50 | 0.730 | 0.614 | 0.614 | 0.458 | 908 | 112 | 2/0 (0.5) | 0/4 |
| wide | cap2-nofold | 4.18 | 0.28 | 3.30 | 0.730 | 0.614 | 0.614 | 0.525 | 1017 | 46 | 2/0 (0.5) | 0/0 |

Multi-session questions only (58):

| view | rule | blocks | also | sources shown | answer on page | evidence on page | evidence shown | answer text shown | tokens | pages changed | evidence gains/losses (p) | answer text gains/losses |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| default | off | 3.33 | 0.00 | 2.67 | 0.741 | 0.549 | 0.549 | 0.333 | 838 | 0 | 0/0 (1.0) | 0/0 |
| default | fold | 3.33 | 0.00 | 2.67 | 0.741 | 0.549 | 0.549 | 0.333 | 838 | 0 | 0/0 (1.0) | 0/0 |
| default | cap1 | 2.93 | 0.76 | 2.93 | 0.741 | 0.558 | 0.558 | 0.000 | 779 | 28 | 1/0 (1.0) | 0/1 |
| default | cap2 | 3.26 | 0.10 | 2.71 | 0.741 | 0.549 | 0.549 | 0.333 | 827 | 6 | 0/0 (1.0) | 0/0 |
| default | cap1-nofold | 2.95 | 0.74 | 2.95 | 0.741 | 0.558 | 0.558 | 0.000 | 782 | 28 | 1/0 (1.0) | 0/1 |
| default | cap2-nofold | 3.26 | 0.10 | 2.71 | 0.741 | 0.549 | 0.549 | 0.333 | 827 | 6 | 0/0 (1.0) | 0/0 |
