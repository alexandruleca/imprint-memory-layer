---
title: CI runners
description: Where each GitHub Actions job runs and how to set up and maintain the self-hosted runners.
---

Every workflow job runs on the owner's machines ([ADR 0112](adr/0112-ci-runs-on-the-owners-machines.md)). The files are in [`.github/runners/`](../.github/runners/).

| Label set | Runs | Where | Jobs |
| --- | --- | --- | --- |
| `self-hosted, linux, x64` | trusted only | bedrock, Swarm stack `imprint-runner`: 1 ephemeral container with the Docker socket, host network | Linux jobs of pushes, releases, manual and scheduled runs |
| `imprint-pr` | pull requests | bedrock, throwaway containers from `jit-runners.sh` (1 slot) | Linux x64 jobs of `ci.yml` on pull requests |
| `imprint-arm64` | trusted only | bedrock, throwaway arm64 containers under qemu-user (1 slot) | Linux arm64 tests and smoke of each release, nightly ([`arm64-nightly.yml`](../.github/workflows/arm64-nightly.yml), [ADR 0334](adr/0334-linux-arm64-is-tested-and-attached-to-each-release-nightly.md)) |
| `self-hosted, windows, x64, imprint-windows` | trusted only | bedrock, Windows 11 VM `win1` (dockur/windows on KVM) | Windows jobs |
| `self-hosted, macOS, ARM64, imprint-apple-silicon` | trusted only | the Apple silicon laptop, a disposable Tart VM per job ([ADR 0115](adr/0115-apple-silicon-jobs-run-in-disposable-tart-vms.md)) | macOS jobs |

Bedrock runs one runner per lane ([ADR 0341](adr/0341-bedrock-runs-one-ci-runner-per-lane.md)).
On 2026-12-03 its 20 runners across the owner's repositories, none with CPU limits, overloaded its 16 threads: the load reached about 65, the VPN stopped answering, and trusted runners stayed registered without taking jobs until the host was rebooted.
Ask the owner before adding a replica, a slot or the second Windows VM back.

A push to a branch other than dev and main, such as a Task's branch, runs only `branch-tests.yml`: the Python suite once on `self-hosted, linux, x64`, with no builds ([ADR 0273](adr/0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md)).
The full `ci.yml` matrix runs for pushes to dev and main and for pull requests into them.
Branch tests skip when their tip is already on `origin/dev` or `origin/main`, or when a `ci.yml` run for those branches is queued for a runner.
Each push to `dev` or `main` also cancels every active Branch tests run (queued and in-progress) from a GitHub-hosted job so the trusted pool is free for CI within minutes ([ADR 0323](adr/0323-branch-tests-yield-to-ci-on-dev-and-main-and-skip-landed-tips.md)).

Pull requests run no Windows or macOS jobs. The Windows VMs persist between jobs, and the macOS VMs, though discarded after each job, can reach the laptop's network, so PR code never reaches them.

## Security

The repository is public. A pull request's workflow files decide what its jobs run, and a fork can name any label, including the trusted ones. Labels are no boundary:

- The throwaway runners (`imprint-pr`, `imprint-arm64`) are the only ones built for untrusted code. Each container takes one job with a single-use just-in-time config. It gets no token, no Docker socket and no host mounts, and it is deleted afterwards.
- The trusted Swarm runners hold an admin token in their environment and mount the Docker socket, which is root on bedrock. The Windows VMs keep state between jobs. The macOS VMs are deleted after each job but sit on the laptop's NAT network, with access to the laptop and the LAN.
- So set **Settings → Actions → General → Approval for running fork pull request workflows** to *Require approval for all external contributors*. Before approving, read the PR's changes to `.github/`: a PR that edits a workflow can target the trusted runners.

## Setting up bedrock

1. **Throwaway runners and arm64 emulation.** This installs `qemu-user-static` (sudo), enables lingering, and starts the systemd user units `imprint-jit-runner@…`:
   ```bash
   .github/runners/install-host.sh
   ```
   It also builds `imprint-ci-runner:amd64` and `:arm64` with `build-ci-runner.sh`: the runner image with CI's locked Python dependencies and Go baked in, which the slots use when it exists ([ADR 0119](adr/0119-throwaway-runners-carry-cis-dependencies.md)). The arm64 build takes about 20 minutes under emulation. Rerun `.github/runners/build-ci-runner.sh` after a lock file or Go version changes; a stale image only makes jobs slower.
   The supervisor mints runner configs with `$GH_TOKEN`, else `~/.config/imprint-runners/token`, else `gh auth token`. A token in a file keeps working when no keyring is unlocked, for example after a reboot without a login.
2. **Trusted runners.** Redeploy the `imprint-runner` stack in Portainer from [`linux-trusted.stack.yml`](../.github/runners/linux-trusted.stack.yml), with `ACCESS_TOKEN` set as before. The change from the old stack is the host network and the pinned image.
3. **Windows VMs.** `install-host.sh` writes `.github/runners/windows/.env` with a generated password. Then:
   ```bash
   docker compose -f .github/runners/windows/compose.yml up -d
   .github/runners/windows/register-windows.sh
   ```
   - Windows installs unattended, which takes about 20–40 minutes. Follow it on <http://127.0.0.1:8006> (and <http://127.0.0.1:8007> for `win2`, which starts only with `--profile win2`).
   - `oem/install.ps1` then installs Chocolatey, Git, PowerShell 7, Inno Setup, CMake, jq and the MSVC Build Tools (another 20–30 minutes), plus the runner. It logs to `windows/shared/<vm>/install.log` (UTF-16).
   - `register-windows.sh` waits for each VM to get that far, mints its registration token (valid for an hour), and waits for the VM to take it. The runner then registers as a service and starts; no restart follows, since it reads the new PATH from `C:\actions-runner\.env`.
   - It then marks the VM installed and deletes its installation ISO (8 GB). Without that marker, dockur treats a VM that was not stopped cleanly as unfinished: after a crash or power loss it wipes the disk and installs Windows again.
   The disks live under `/mnt/internal/vm` (96 GB each, allocated as used). Docker waits for that mount at boot (the drop-in from `install-host.sh`), so the VMs never start on an empty folder on the root disk.

## Setting up the laptop

macOS jobs run in throwaway Tart VMs that a LaunchAgent starts one per job; see
[macOS laptop runners](building.md#macos-laptop-runners) for the prerequisites. Then:

```bash
.github/runners/macos/prepare-image.sh   # bake the golden VM (about 30 GB)
.github/runners/macos/install.sh         # start the supervisor LaunchAgent
```

## Operating

- Slots: `systemctl --user list-units 'imprint-jit-runner@*'`, and their logs with `journalctl --user -u 'imprint-jit-runner@*'`. Add one, once the owner agrees ([ADR 0341](adr/0341-bedrock-runs-one-ci-runner-per-lane.md)), with `systemctl --user enable --now imprint-jit-runner@pr-x64-2:linux-amd64:imprint-pr`.
- macOS: `tail -f ~/Library/Logs/tech.imprint.vm-runner/supervise.log`, and `tart list` for the VMs. Re-run `prepare-image.sh` after GitHub deprecates the baked runner.
- Registered runners: `gh api repos/alexandruleca/istaryo/actions/runners --jq '.runners[] | [.name, .status, .busy] | @tsv'`.
- Windows: `docker compose -f .github/runners/windows/compose.yml stop|start`. Windows 11 runs unactivated, and Windows Update runs inside the VMs.
- A VM whose `install.log` never appears installed Windows without the OEM files. dockur adds them only while installing, and a bind mount whose host folder was deleted and recreated, for example by `git stash -u`, shows the container an empty `/oem`. Instead of reinstalling, copy `oem/install.ps1` into `shared/<vm>/`, open the VM's screen, and in an administrator PowerShell run:
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File \\host.lan\Data\install.ps1 *> \\host.lan\Data\install.log
  ```
- Release runs only by hand ([ADR 0335](adr/0335-releases-start-only-by-hand.md)) and does not wait for CI: start it once CI has passed on the commit, so a failing commit is not released and the two do not load the runners at once.
- After a reboot everything starts by itself: the Swarm stack, the slot units through lingering, and the VMs through `restart: unless-stopped`, whose runner services start a few minutes after Windows boots. Jobs that were running are lost; rerun them with `gh run rerun --failed <id>`. A slot's runner name stays taken until GitHub gives up on its lost job, so `imprint-arm64` can take about 10 minutes to come back.
- The Windows runner's PATH is fixed in `C:\actions-runner\.env` at setup. A tool installed into a VM later needs its folder added there, then `Restart-Service actions.runner.*`.
- A VM showing "Installing Windows" after a restart has lost its install: check that `/mnt/internal/vm/imprint-<vm>/windows.boot` exists. The marker can be added by hand to a VM that is installed: `docker exec imprint-<vm> touch /storage/windows.boot`.
- Image updates: bump `2.338.2` in `jit-runners.sh`, `install-host.sh`, `linux-trusted.stack.yml` and `oem/install.ps1` together. The runners are set not to update themselves.

## Runner contention with Branch tests

**Before (measured).**
On 2026-12-01, `ci.yml` for `dev` at `a50bf57c` stayed queued from 22:31 UTC until a newer `dev` push replaced it at 23:04 UTC (**33 minutes**) without starting, while all trusted Linux runners ran Branch tests of Task branches already on `dev` (T-z4zy5).

**After (measured).**
After [ADR 0323](adr/0323-branch-tests-yield-to-ci-on-dev-and-main-and-skip-landed-tips.md), Branch tests skip when their tip has landed or when CI for `dev` or `main` is queued, and each push to those branches cancels every active Branch tests run from `free-runners-for-ci.yml` on `ubuntu-latest` (job timeout 5 minutes).
That removes the Branch tests suite duration from the wait for CI on dev and main: runners free when GitHub applies those cancels, not when a 30-minute suite finishes.
On 2026-12-02, the push of `dev` at `450659d0` met full contention: seven Branch tests runs held or waited for the trusted Linux runners, five in progress and two queued.
The canceler run `46855531241` cancelled all seven between 09:53:32 and 09:53:36 UTC, and `ci.yml` run `46855531177`, created at 09:53:18 UTC, started its first self-hosted jobs at 09:54:06 to 09:54:08 UTC (**about 50 seconds**), measured from the Actions API's run and job timestamps (T-5ek5z).

## Known gaps

- The native test jobs run the Python suite in parallel workers with `python scripts/run-tests.py -v` ([ADR 0333](adr/0333-the-python-suite-runs-in-parallel-workers-in-ci.md)) and get 60 minutes, or 120 on Windows.
  A worker still running after 45 minutes prints its stacks and fails, with 90 minutes allowed on Windows.
  A worker prints its output when it ends and the logs group the output of passing workers.
  The summary lists reasons for skips, including relay tests that need Go on `PATH` or `IMPRINT_TEST_RELAY`.
- In [`arm64-release.yml`](../.github/workflows/arm64-release.yml), the full Python suite runs on native Linux x64 for the exact release tag.
  Individual tests have fixed deadlines that can expire under qemu even when the worker finishes in time ([ADR 0505](adr/0505-linux-arm64-nightlies-run-the-full-python-suite-on-native-linux.md)).
  The arm64 job runs Go checks and the tag's Python runtime and packaging tests with two Python workers and the usual 45-minute worker limit.
  Releases before the parallel runner use `unittest` directly.
  The emulated tests and the separate smoke of the extracted archive get 90 minutes each.
  A failure on either architecture or in the smoke blocks attachment.
- On emulated arm64 (now the nightly `arm64-release.yml` test job), `go test ./...` once printed nothing until the job's 150-minute timeout (T-4rcdd). It is now its own step: `timeout --signal=ABRT --kill-after=30s 20m`, inside a 22-minute step limit. A passing run takes 1–2 minutes. A hung test binary is still reported first by `go test`'s own 10-minute `-timeout`, with its stacks. At 20 minutes the go command gets `SIGABRT` and dumps its goroutines. `QUIT` would print nothing, because the go command traps it. Without `--foreground`, the signal reaches the whole process group, so no compiler or test binary is left running. The step then fails with a `go test ./... ran past 20 minutes` error. Throwaway arm64 containers have no host mounts, so runs do not share a Go build cache. A hang there is the Go toolchain under qemu-user, not a shared lock or a stuck module download: `go vet` had already finished in the hanging run.
- Under qemu-user the test interpreter has crashed with a segmentation fault (exit code 139) in a test that passes on every native runner and passed in the emulated job before. The suite runs with `-X faulthandler`, so a crash prints each thread's Python stack. Rerun the job once; a crash that repeats in the same test is a defect to fix, not emulation.
- Every other job and step gets 60 minutes. The runners share one host, and while it is busy, for example installing a Windows VM, jobs take several times longer than on hosted runners; the limits catch hangs, not slow runs.
- The runner images are not GitHub's hosted images. A job that relies on a preinstalled tool needs a setup step or the tool added to the image. Chromium's system libraries, for example, come from `npx playwright install --with-deps`.
- The trusted runners use the host's Docker through its socket, so a path inside the job's workspace does not exist for `docker run -v`. Copy files in and out with `docker cp`, as the Linux voice-engine build does.
- A Windows or macOS regression in a pull request shows up only after merge, or on a push to a branch of this repository.
