# Contributing to Imprint

Thank you for your interest in the **Imprint Memory Layer**. This document explains how we work in this repository and what to expect when you open a pull request.

## Disclaimer

This guide is **informational** and **not** legal advice. It does **not** promise that any contribution will be reviewed, accepted, merged, released, or credited on a schedule. Processes described here **may change without notice**. Your use of the project and any contribution you make remain subject to the [LICENSE](LICENSE) and applicable law.

Please read the [Code of Conduct](CODE_OF_CONDUCT.md) first. We expect participants to follow it in this project’s community spaces.

## Ways to contribute

- **Bug reports** — reproducible steps and environment details save everyone time. Use the [Bug report](https://github.com/alexandruleca/imprint-memory-layer/issues/new/choose) issue form. **Security-sensitive bugs** — follow [SECURITY.md](SECURITY.md); do not use the public bug form.
- **Feature ideas** — describe the problem and proposed behavior. Use the [Feature request](https://github.com/alexandruleca/imprint-memory-layer/issues/new/choose) form, or start a [Discussion](https://github.com/alexandruleca/imprint-memory-layer/discussions) for open-ended design chat.
- **Documentation** — fixes and clarifications in `README.md` and `docs/` are always welcome.
- **Code** — follow the workflow below.

## Repository layout (high level)

- **Go** — CLI entrypoint, packaging, and wiring under the module root (`go.mod`). Most contributors touch `cmd/`, `internal/`, and the root `main` package.
- **Python** — MCP server, embeddings, chunking, Qdrant helpers under `imprint/`. The Go binary shells into this tree for heavy lifting.
- **Docs** — deep dives under [`docs/`](docs/); release and CI behavior in [`docs/building.md`](docs/building.md).

## Development setup

From a clone of the repo:

```bash
make build          # current OS/arch → build/imprint
go vet ./...
go test ./...
```

To exercise the full stack (Python venv, models, local Qdrant, MCP), use the installer or dev docs:

- [`docs/installation.md`](docs/installation.md) — channels, Docker, updater.
- [`docs/building.md`](docs/building.md) — cross-compiles, packaging, release workflows.

## Branches & pull requests

- **Default integration branch** is [`dev`](https://github.com/alexandruleca/imprint-memory-layer/tree/dev). Open PRs against `dev` unless a maintainer asks otherwise (for example an urgent hotfix agreed for `main`).
- **`main`** carries stable releases. The release workflow uses **Conventional Commits** on the commits that land on `main`. See [Release channels (CI)](docs/building.md#release-channels-ci) in `docs/building.md`.
- **Merge strategy note:** merging `dev` → `main` should preserve per-commit prefixes (`feat:`, `fix:`, …). A squash merge to `main` only works if the **squashed commit message / PR title** is itself conventional.

Fill in the [pull request template](.github/pull_request_template.md) when you open a PR — it mirrors what CI checks.

## What CI runs

On pull requests to `main` or `dev`, [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs:

```bash
go vet ./...
go test ./...
go build -ldflags "-s -w" -o /tmp/imprint .
python scripts/run-tests.py   # the Python suite, in parallel workers (ADR 0333)
```

Run the same commands locally before pushing. Workflows use a **self-hosted** runner; if CI fails only on the runner, paste the log snippet in the PR.

### Time limits in tests

CI runs on busy self-hosted machines, Windows and macOS VMs and an arm64 runner under qemu emulation ([`docs/ci-runners.md`](docs/ci-runners.md)), all slower than a workstation. Pass every deadline a test waits under through the shared allowance instead of a fixed number: `slack(seconds)` and `until(done, seconds)` from `tests/emulation.py`, `testtime.Slack(d)` from `internal/testtime` in Go tests, `slack(ms)` from `imprint/ui/tests/slack.ts` in Playwright specs, and `$slack` in the `scripts/test-windows-*.ps1` regressions. It multiplies by `IMPRINT_TEST_TIME_SCALE` if set, else 5 under emulation, else 3 when `CI` is set, else 1. Give waits a base of at least 10 s, wait for the condition rather than sleeping, and scale a short timeout the test expects to fire only together with what it races. Set `IMPRINT_TEST_TIME_SCALE` to reproduce a CI run locally or to give a slow machine more room.

### Tests without the models

`scripts/run-tests.py` runs its workers with the Hugging Face hub offline (`HF_HUB_OFFLINE=1`). A test that would load or download the embedding model fails on CI and on a machine without the model. A test that exercises indexing or learning stubs the embedding calls it reaches. `StorageTests`, `SourceFixture` and `LearnStoresTests` stub them all, `default_batch_size` included, because choosing a batch size loads the model to see whether it runs on a GPU. A test that needs a real model skips unless the model is there, as `test_diarize` does.

### Tests inside a Dispatched session

A session the Dispatcher starts ([ADR 0220](docs/adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)) runs the Python suite with its own `IMPRINT_DISPATCH_RUN` and `IMPRINT_WORKSPACE` in the environment. A test that acts as the person, or switches the active workspace, removes them inside its patched environment (`patch.dict(os.environ, …)`, then `os.environ.pop(…, None)`), as `DispatchCase` and `TasksToolTests` do. Otherwise the tasks tool takes it for a Dispatched session, the CLI refuses `imprint tasks dispatch` ([ADR 0229](docs/adr/0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)), and the pin overrides the workspace switch. `python -m unittest discover -s tests` with both variables set must fail nothing that passes without them.

## Commits & releases

- Prefer **Conventional Commits** (`feat:`, `fix:`, `perf:`, `docs:`, `chore:`, …) so automated versioning on `main` can infer semver bumps. See [`docs/building.md`](docs/building.md#release-channels-ci) for which types trigger a release.
- Keep commits focused and reviewable. When in doubt, split refactors from behavior changes.

## Licensing

The project is licensed under the [Apache License 2.0](LICENSE). This section is a summary only; the **LICENSE** file controls. Contributions submitted as pull requests are normally understood to be offered under the same license in line with GitHub’s terms for user-supplied content—if you need an exception, coordinate with maintainers **before** opening the PR.

The default embedding model has **separate** upstream terms (Gemma); see the [License](README.md#license) section in the README. Do not commit model weights.

## Getting help

- [GitHub Issues](https://github.com/alexandruleca/imprint-memory-layer/issues)
- [GitHub Discussions](https://github.com/alexandruleca/imprint-memory-layer/discussions)
- Maintainer on X: [@AlexandruLeca](https://x.com/AlexandruLeca) (from the README [Contact](README.md#contact) section)

Thanks again for helping improve Imprint.

## Documentation and architecture decisions

Start at [docs/README.md](docs/README.md). Keep subsystem and operational documentation aligned with behavior in the same pull request. Significant changes to architecture, storage/schema, runtime dependencies, supported platforms, security boundaries, integrations or releases need an [ADR](docs/adr/README.md), or a reference to an existing applicable decision. Use the template, follow [How to write and maintain ADRs](docs/adr/README.md#how-to-write-and-maintain-adrs) and preserve superseded rationale. Record the checks actually executed and distinguish native execution from cross-compilation.
