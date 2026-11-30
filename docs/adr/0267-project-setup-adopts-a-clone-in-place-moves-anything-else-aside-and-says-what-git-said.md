---
title: ADR 0267 — Project setup adopts a clone in place, moves anything else aside, and says what git said
description: A device setting up a project clones into a temporary folder and moves it into place only when complete, adopts a clone of the same repository already in place, moves anything else there aside without deleting it, runs ssh in batch mode unless the person configured it, and reports git's fatal line with ssh's reason and a hint instead of git's last line.
---

- Status: Accepted
- Date: 2026-11-30
- Amends: [ADR 0253](0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md) — its "When it fails": what a failed clone reports, what a folder already in the clone's place becomes, and that a clone is moved into place only when complete
- Related: [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Task branches travel through the base's remote)

## Context

On 2026-11-30 the owner reported that his Mac (Outland.local, Dispatcher roles work, review, refine and deploy) "failed setting up projects with error repository already exists or something like that". [`setup.py`](../../imprint/dispatch/setup.py) reported only the last line of git's output. Every ssh failure ends the same way:

```
git@github.com: Permission denied (publickey).
fatal: Could not read from remote repository.

Please make sure you have the correct access rights
and the repository exists.
```

So the strip said "and the repository exists." whatever ssh's reason was: no key the remote accepts, a key behind a passphrase the background dashboard cannot type, or a host missing from `known_hosts`. ADR 0253 lists "no access" and "an unknown host" among the expected failures, but the person could not tell them apart.

The folder in the clone's place had cases ADR 0253 left open:

- A clone killed at its 15-minute limit left a `.git` behind, which the next pass took for a good clone, since it checked only that `.git` existed.
- A folder there without `.git`, such as the person's own copy, made `git clone` fail with "destination path … already exists and is not an empty directory" on every pass.

## Decision

**A clone is moved into place only when complete.** It is made in a temporary folder beside its place (`.<name>.cloning-<random>`) and renamed into place once `git clone` succeeds. A clone that fails or times out is removed from that temporary folder. It is not yet a clone, and nothing else sits there.

**A folder already in place is adopted or moved aside.** It is adopted when it has a commit checked out (`git rev-parse --verify HEAD`) and its `origin` is the recorded repository. One repository counts as the same in its several forms: host and path, without user, port, trailing `.git` or slash. An empty folder is cloned into. Anything else is moved aside to `<name>.aside-<time>-<random>`, never deleted, and the project is cloned again. This holds on the device's own system and inside a WSL distribution.

**A failure says what git and ssh said.** The reason is git's `fatal:` or `error:` line with the line before it, which is ssh's own reason. When it is an ssh failure, the reason also says what to do: the user the dashboard runs as needs a key the remote accepts, available without a prompt (ssh-agent or the macOS Keychain), and the host in `known_hosts`. Cloning once in a terminal sets that up.

**ssh never waits for input.** Unless the person configured how git runs ssh (`GIT_SSH_COMMAND`, `GIT_SSH` or `core.sshCommand`), a clone runs ssh with `BatchMode=yes`. With no one to answer, a passphrase or host-key prompt then fails at once, with its reason, instead of hanging until the 15-minute limit.

## Rejected alternatives

- **Accept unknown host keys on first use (`StrictHostKeyChecking=accept-new`).** It would make a first clone succeed without the person. But it trusts whatever answers the first time, on a background process nobody watches. The reason and the hint ask the person to trust the host once, in a terminal.
- **Delete a broken clone instead of moving it aside.** ADR 0253 says Imprint never deletes a clone it made. A folder in that place may also be the person's own work. Moving it aside costs disk space and loses nothing.
- **Keep failures and their backoff across restarts, and stop retrying permanent errors.** The diagnosis proposed storing them in `dispatch.sqlite3`. The hourly backoff already bounds the retries, and with the reason now readable the person can act on it, so this was left for if it proves noisy.

## Consequences

- The Mac's strip now says why ssh refused, and how to fix it.
- A clone cut short, the person's own folder or a clone of another repository no longer block setup forever. They are moved aside, and the moved folders stay until the person removes them.
- A clone of the same repository in place, from any of its URL forms, is used as it is, including whatever branch it has checked out.
- A person who relies on an ssh prompt during a clone (an unlocked key typed in a terminal Imprint was started from) now gets a failure instead. Loading the key into the agent fixes it.

## Invalidation conditions

- If moved-aside folders accumulate (a clone that keeps being set aside), then stop after one move per project and show the conflict as something waiting for the person.
- If failed clones keep retrying hourly for days with the same reason, then keep failures across restarts and park permanent ones until the recorded source changes or the person retries.
- If git changes the shape of its failure output so that no `fatal:` or `error:` line is printed, then fall back to the last line, as before, and revisit how the reason is found.

## Validation

- `tests/test_dispatch_setup.py`:
  - a clone of the same repository already in place is adopted without cloning, and keeps its files;
  - a `.git` without a commit is moved aside, kept, and cloned again;
  - a folder that is not a clone is moved aside, and so is a clone of another repository;
  - an empty folder is cloned into;
  - a failed clone leaves nothing behind;
  - ssh's failure output gives its reason and the hint, not "and the repository exists.";
  - ssh runs in batch mode unless configured;
  - one repository matches in its forms;
  - the WSL clone goes to a temporary folder, with batch-mode ssh, and is cleaned up on failure.
  - Run on Linux (WSL).
- Not run on the owner's Mac or on native Windows. The Mac's actual ssh reason is not known yet: the new message will say it.
