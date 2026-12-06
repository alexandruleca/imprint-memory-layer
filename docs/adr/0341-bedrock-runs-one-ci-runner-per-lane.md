---
title: ADR 0341 — Bedrock runs one CI runner per lane
description: After about twenty runners without CPU limits overloaded bedrock, Imprint keeps one runner in each of its four lanes there (trusted Linux x64, pull-request Linux x64, Linux arm64 and Windows), and adding one back is the owner's decision.
---

- Status: Accepted
- Date: 2026-12-04
- Amends: [ADR 0112](0112-ci-runs-on-the-owners-machines.md) — the size of bedrock's fleet: one Swarm replica, one pull-request slot, one arm64 slot and one Windows VM
- Related: [ADR 0323](0323-branch-tests-yield-to-ci-on-dev-and-main-and-skip-landed-tips.md) (Branch tests yield to CI), [ADR 0334](0334-linux-arm64-is-tested-and-attached-to-each-release-nightly.md) (the arm64 nightly), [docs/ci-runners.md](../ci-runners.md)

## Context

Bedrock has 16 threads and 62 GB.
It ran Imprint's runners alongside other repositories' runners: about 20 GitHub runners in all.
Imprint's share was 5 trusted Swarm replicas, 2 pull-request slots, 2 arm64 slots under qemu-user, and 2 Windows VMs holding 4 cores and 8 GB each.
The Swarm runners had no CPU or memory limits.

On 2026-12-03 the load reached about 65, and the VPN that reaches bedrock stopped answering.
From about 15:55 UTC, four of the five trusted replicas stayed registered and online but took no job, until bedrock was rebooted at about 05:44 UTC on 2026-12-04.
GitHub kept handing them jobs:
- The first Linux arm64 nightly (run 47248145342, 02:00 UTC) failed with "The job was not acquired by Runner of type self-hosted even after multiple attempts", so no arm64 archive was built.
- The nightly security scan created at 02:02 UTC waited until 05:44 UTC for a runner.

At 05:50 UTC the owner cut the runners on bedrock, in a session there.

## Decision

Bedrock runs one runner in each of Imprint's lanes:
- trusted Linux x64: the Swarm stack `imprint-runner` with 1 replica;
- `imprint-pr`: 1 throwaway slot (`pr-x64-1`);
- `imprint-arm64`: 1 throwaway slot under qemu-user (`arm64-1`);
- `imprint-windows`: the VM `win1`.
  `win2` keeps its disk and its definition, behind the compose profile `win2`, and does not start.

The repository's runner files deploy these counts: [`linux-trusted.stack.yml`](../../.github/runners/linux-trusted.stack.yml), [`install-host.sh`](../../.github/runners/install-host.sh)'s slot defaults, and [`windows/compose.yml`](../../.github/runners/windows/compose.yml) with [`register-windows.sh`](../../.github/runners/windows/register-windows.sh).
Adding a runner back is the owner's decision.
The other repositories on bedrock follow the same rule, outside this repository.

## Rejected alternatives

- **Three lanes, without `imprint-pr`.**
  Pull-request jobs on `imprint-pr` would queue forever.
  The alternative was to run pull-request code on the trusted runner, which holds an admin token and the Docker socket ([ADR 0112](0112-ci-runs-on-the-owners-machines.md)).
  The owner kept the lane (2026-12-04).

## Consequences

- Linux jobs of CI on dev and main run one at a time on the trusted runner, and Branch tests compete with them for it.
  [ADR 0323](0323-branch-tests-yield-to-ci-on-dev-and-main-and-skip-landed-tips.md) already cancels Branch tests when dev or main is pushed.
- Windows jobs run one at a time.
  A night that builds arm64 archives for two releases tests them one after the other ([ADR 0334](0334-linux-arm64-is-tested-and-attached-to-each-release-nightly.md)).
- The trusted runner still has no CPU or memory limit, so one heavy job can take the host.
  The throwaway slots are capped at 4 CPUs and 8 GB each.

## Invalidation conditions

- If CI on dev or main regularly waits more than 30 minutes for a runner, then more capacity is added with the owner's agreement: limited replicas, or another host.
- If bedrock gains threads, or the other repositories' runners leave it, then the counts are reopened.

## Validation

On 2026-12-04, after the change:
- GitHub listed `bedrock-arm64-1`, `bedrock-pr-x64-1`, `bedrock-win1` and one trusted `imprint-…` runner online.
- On bedrock, `docker service inspect imprint-runner_runner` showed 1 replica, changed from 5 at 05:50:34 UTC.
- `docker compose -f .github/runners/windows/compose.yml config --services` lists `win1`, and with `--profile win2` it lists `win1` and `win2`.
- `bash -n` accepts both changed scripts, and `tests/test_adr_records.py` passes.

The manual rerun of the arm64 nightly (run 47286168939) was still running when this record was written.
