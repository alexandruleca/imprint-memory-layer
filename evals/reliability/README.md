# Reliability experiments

Fault injection against isolated Imprint data folders. Results and what they showed: [docs/evaluation/reliability.md](../../docs/evaluation/reliability.md).

```bash
python -m evals.reliability.run              # every experiment
python -m evals.reliability.run exp4 exp7    # some of them
```

- Each experiment builds its sandboxes under `~/.cache/imprint-eval/rel` (`REL_ROOT`), on real disk because Qdrant preallocates hundreds of MB per collection, and gives each one a Qdrant port in 17700-17799. It never touches an installation in use.
- Sandboxes link the embedding model and Qdrant binary that `evals/longmemeval` downloaded into the main checkout's `evals/longmemeval/.data` (`REL_SHARED`).
- Most experiments use fake embeddings; the ingest-kill and large-input experiments load the real model on the CPU.
- The disk-exhaustion experiment mounts a size-limited tmpfs in a user and mount namespace (`unshare -rm`), so it needs Linux with unprivileged user namespaces; elsewhere that case fails to set up.
- Output goes to `evals/reliability/results.json` (`--out`), one entry per experiment with its verdict, wall time, machine load and the commit it measured. The file is not committed: it holds local paths and device names.
