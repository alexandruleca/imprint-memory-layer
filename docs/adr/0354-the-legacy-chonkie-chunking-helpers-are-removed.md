---
title: ADR 0354 — The legacy Chonkie chunking helpers are removed
description: Imprint drops the Chonkie semantic and AST chunking helpers that no code path called, and the chonkie, model2vec and tree-sitter-language-pack packages that only they used; every chunk comes from the span splitter.
---

- Status: Amended
- Date: 2026-12-05
- Amends:
  - [ADR 0081](0081-verifiable-redacted-source-snapshots.md) — no legacy Chonkie helpers are kept for direct callers
  - [ADR 0033](0033-stored-secret-settings.md) — no Chonkie model2vec fallback downloads outside the stored token
- Amended by: [ADR 0384](0384-setup-prunes-explicitly-retired-lock-packages.md) — setup removes unused retired packages on upgrades
- Related: [ADR 0082](0082-retain-readable-conversation-evidence.md) (readable conversation evidence), [ADR 0162](0162-long-tool-events-are-one-chunk-embedded-from-a-reduced-view.md) (long tool output), [chunking](../chunking.md)

## Context

[ADR 0081](0081-verifiable-redacted-source-snapshots.md) moved `chunk_file` and `chunk_conversation` to contiguous character spans and kept Chonkie's semantic and AST helpers (`chunk_prose`, `_chunk_code` and the embedding adapter for them) for direct callers.
The audit of 2026-12-05 (T-32wn6, register ID X4) found none left: on dev at 088a054b, only tests and a measurement script patched them, and every production path cut spans with `source_memory.spans`.

The helpers kept three packages in every install: `chonkie`, `model2vec` and `tree-sitter-language-pack`, with nine more packages that only they needed.
`imprint doctor` and setup still checked that `chonkie` imported, and [ADR 0033](0033-stored-secret-settings.md) records a case its model2vec fallback created: a download that does not see the stored Hugging Face token.

## Decision

- **The helpers go.** `imprint/chunker.py` keeps `chunk_file`, `chunk_conversation` and the code-extension map `_CODE_LANG`, which picks the code size target.
- **Their packages go.** `chonkie`, `model2vec` and `tree-sitter-language-pack` leave `requirements/base.txt`, and `requirements/base.lock.txt` is compiled again with hashes by its own command (12 packages leave it, nothing is added or upgraded).
  Setup and `imprint doctor` no longer check for `chonkie`.
- **The unused size alias goes.** `IMPRINT_CHUNK_SIZE` (`config.CHUNK_SIZE_CHARS`), read only by the helpers, is no longer read.
  The `chunker.*` settings stay: the span splitter reads them.

## Rejected alternatives

- **Keep the packages as an optional extra.** No code path would load them, so an extra would only keep an unused dependency tree installable.

## Consequences

- New installs are smaller and faster, and importing the chunker no longer imports numpy.
- Stored data is unchanged: chunk ids and spans come from the span splitter, as before.
- An existing install keeps the three packages and the ones they brought: setup installs from the lock without removing what it no longer lists, and an update keeps the venv.
  Nothing imports them any longer; a new venv leaves them out.
  A rollback to an earlier release installs them again from that release's lock.
- An `IMPRINT_CHUNK_SIZE` left in an environment is ignored.
- No Imprint path downloads a model through model2vec any longer, so the gap ADR 0033 noted is gone.

## Invalidation conditions

- If chunking ever needs model-driven boundaries again (semantic or AST), then it comes back through a new record, measured against the span splitter, and not by restoring these helpers.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `git grep` finds no `chonkie`, `model2vec`, `tree-sitter-language-pack`, `chunk_prose`, `_chunk_code` or `IMPRINT_CHUNK_SIZE` outside ADR history and published benchmark data.
- `tests/test_learn_ingestion.py`: a long exchange is cut into spans no longer than `chunker.hard_max` with the embedding model patched to fail.
- The full Python suite and `go test ./...` pass.

Not verified: a fresh install on native Windows and macOS.
