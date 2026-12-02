---
title: ADR 0333 — The Python suite runs in parallel workers in CI
description: CI and Branch tests run the Python suite through scripts/run-tests.py, which spreads whole test modules over up to eight worker processes packed by their recorded durations.
---

- Status: Accepted
- Date: 2026-12-02
- Related: [ADR 0112](0112-ci-runs-on-the-owners-machines.md) (the runners), [ADR 0273](0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md) (Branch tests run the suite), [ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md) (one CI run at a time on `dev`)

## Context

The suite ran as one `python -m unittest discover -s tests -v` process.
CI's Python step for `b3bf78e5` (run 46894761579) took 34 minutes on Ubuntu, 29 on macOS and 68 on Windows; on 2026-11-23 it took about 6, 4 and 8, with 1,361 tests against 2,817 now.
Most of the growth is the Dispatcher's, the Board's and Land's modules: 39% of the tests but 72% of the Ubuntu time, 80% on macOS and 84% on Windows, because each builds real git repositories and starts git many times (a median of 0.36 s a test on Ubuntu and 0.81 s on Windows, against 0.03 s and 0.04 s for the rest).
One process uses one core: the Windows VMs have four ([`compose.yml`](../../.github/runners/windows/compose.yml)).
Since CI on `dev` keeps one run going and one waiting ([ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md)), a commit could wait more than two hours for a green Windows job.

## Decision

[`scripts/run-tests.py`](../../scripts/run-tests.py) runs the suite in CI's native jobs (with `-v`) and in Branch tests.
It gives each module that discovery would load to one of N worker processes, N the usable CPUs and at most eight, packing the longest first into the least loaded worker by [`scripts/test-durations.json`](../../scripts/test-durations.json) (a module missing from it counts as the median one).
A worker loads its modules as `python -m unittest discover -s tests` does from the repository and runs them in name order, so a module's tests still share one process.
Each worker runs with `faulthandler`; one still running after 45 minutes prints every thread's stack and exits.
Its output is printed whole when it ends, in a collapsed group on GitHub Actions when it passed; the run fails when any worker fails.
`--record` writes the measured durations back to the file.

## Rejected alternatives

- **pytest with pytest-xdist.** It would add dependencies to the hash-locked requirements and a second test runner for a suite written for `unittest`, and its default distribution splits a module's tests across processes, while modules share process state the suite relies on (on 2026-12-02 a module-level SQLite connection left open in one test failed another's cleanup on Windows).
- **More CI jobs, each running a slice of the suite.** Every slice repeats checkout, Go and Python setup, and the trusted Windows jobs have only two VMs ([ADR 0112](0112-ci-runs-on-the-owners-machines.md)); processes inside one job use the cores those jobs already hold.
- **Running only the tests a change touches.** Modules import each other's test bases and share process state, so a selection would miss breakage like the open-file failures on Windows on 2026-12-02, which appeared in modules the change did not touch.

## Consequences

- On this machine (WSL, 24 threads), dev `4c8950cd`'s suite in 8 workers took 5.5 minutes of wall time for 39.8 minutes of process time, and passed.
- Modules no longer share a process with every other module, so state one module leaves behind reaches fewer others; a test that only passed because an earlier module set something up can now fail.
- Several workers share a machine at once: a test that uses a fixed port or file outside its own temporary folder can collide with another worker's.
- The durations file goes stale as tests change; a stale one only unbalances the workers.
- `python -m unittest discover -s tests` still runs the whole suite in one process.

## Invalidation conditions

- If parallel runs fail in ways the same modules do not fail serially more than once a week, then find the shared resource, or pin the affected modules to one worker.
- If the slowest worker regularly ends more than twice as late as the fastest, then rerun with `--record` and commit the durations.

## Validation

- `tests/test_run_tests.py` checks the packing (every module in exactly one worker, even loads, a median guess for unrecorded modules), that a failing module fails the run with its output, that a worker can import the repository's packages (with the old `sys.path` line it fails), and that a hung worker prints its stacks and fails.
- The whole suite through the runner with 8 workers on Linux: see the commit that adds this record.
- CI on Ubuntu, macOS and Windows: the first `dev` run after this record.
