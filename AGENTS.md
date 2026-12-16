# Repository working agreement

- Read `docs/README.md` and the relevant subsystem documentation before making substantive changes.
  `imprint/ui/AGENTS.md` also applies to dashboard changes.
- Keep documentation accurate in the same change as behavior, integration, packaging, configuration or operational changes.
- Record significant architectural and product decisions in `docs/adr/NNNN-short-title.md`, copied from `docs/adr/template.md` and following "How to write and maintain ADRs" in `docs/adr/README.md`: one decision per record, the fixed header fields and status vocabulary, and the sections Context, Decision, Rejected alternatives, Consequences, Invalidation conditions and Validation.
  Distinguish accepted decisions from proposals.
  Never rewrite old rationale: a changed decision gets a new record, linked as supersedes/amends from both records and the index.
  Label retrospective records and never invent tests, measurements or alternatives for them.
  Other docs summarize a decision and link to its record.
  `tests/test_adr_records.py` enforces the structure.
- Add an ADR when changing storage/schema, runtime/dependency policy, client configuration/hooks, security boundaries, supported platforms, installer/update behavior or release architecture.
  Routine fixes can reference an existing ADR instead of creating another.
- In a report a dashboard page polls, read SQLite with `sqlite_rows.fetch` inside `page_reading()`, and measure it on Windows beside a busy thread ([why](docs/architecture.md#pages-that-answer-while-the-server-is-busy)).
- Validate the behavior changed.
  Use native runners for OS-specific execution and installers; cross-compilation alone does not establish support.
  Record untested platforms and remaining limitations explicitly.
- Do not commit regenerated `bin/` binaries.
  `imprint/ui/out/` is not tracked: CI, releases and the container build the dashboard from source, and a checkout builds it with `make dashboard-build`.
  Do not include local user state or development dependencies in distributions.
- Keep setup idempotent and preserve unrelated client configuration and user memories.
  Never run setup against a contributor's real client profiles as a test; use temporary profiles or disposable CI runners.
- Write documentation prose one sentence per line.
  Break a sentence over 600 characters after a semicolon or comma, and indent list continuation lines under the item.
  Keep lines free of trailing double spaces.
  Give a growing topic its own page and link to it from an overview.
  In `CLAUDE.md`, keep a short summary per area linking to its page and omit running lists of ADR numbers.
