---
title: ADR 0456 — A publish reads the file it checked
description: A file an agent publishes by path is opened through no link once its path is checked, and on a Windows runtime a WSL distribution's files are read inside the distribution, because its share cannot say which file was opened.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: files an Artifact publish names by path, and its thumbnail.
- Amends: [ADR 0410](0410-agents-publish-artifacts-through-two-core-mcp-tools.md) — how a file given by path is read
- Related: [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) (what a confined session cannot see), [ADR 0301](0301-skills-and-personas-reach-the-homes-of-registered-wsl-profiles.md) (the same way into a distribution)

## Context

ADR 0410 lets a publish name files by path, inside the session's project folder or a temp folder.
The server resolved the path, checked it, and then opened it by its name again.
A session that kept swapping a folder of its project for a link got the server to read a file elsewhere, and `artifacts` then returned its content.

The server runs outside a client's sandbox.
Under ADR 0448 that is a way to files the session cannot see, such as a shell's history.
The review of the sandbox for OpenCode found it (T-yvshr).

Measured on 2026-12-16 with a folder and a link trading places:

- On Linux the old reader returned the outside file 1,834 times in 12 seconds, the first after 8 ms.
- On a Windows drive, with a junction, 23 times in 24 seconds.
- On a Windows runtime with the project in WSL (`\\wsl.localhost`), once in 45 seconds.

On the WSL share Windows does not follow a Linux link at all.
The share's own server, inside the distribution, opens files by their path and does follow one that appears at that moment.
Windows then still reports the path it asked for: of 1,158 reads that returned the outside file, 23 had the checked path as the open file's final path both before and after the read.

An independent security review then found two more ways out, neither of which needs a race with the reader:

- A session that may write the folder above a root, such as a project in the temp folder, can put a link in the place of the root itself. The server worked the roots out, and resolved them, at each publish.
- Where Istaryo runs on Linux in WSL and the project is on a Windows drive (`/mnt/c`), Windows opens what is named inside an open folder by that folder's path. It follows a junction that took the folder's place.

## Decision

[`local_files.py`](../../imprint/artifacts/local_files.py) resolves and checks each path once, as ADR 0410 says, and opens the resolved path through no link:

- **Linux:** folder by folder from `/`, each opened inside the one before it, refusing links.
- **macOS:** with `O_NOFOLLOW_ANY`, with which the system refuses a link anywhere on the path.
- **Windows:** the file is opened, and its final path must be the checked one. A file on a WSL share never passes.

The bytes come from that open file. Its kind and size are checked there too.
A path that changed in between is refused with a message to publish again.

The roots are resolved once, as the session starts, and never again.
A file named through a root that has become a link resolves to a place outside the root, and is refused.

A file on a Windows drive is refused when Istaryo runs on Linux in WSL, with the advice to copy it to `/tmp` and publish that.

On a Windows runtime, files in a WSL distribution are read inside it: the same `local_files.py` runs there with `python3`, as the distribution's default user, in one start for all files of a publish.

Links that stay inside the project keep working, since the path is resolved before it is checked.

## Rejected alternatives

- **Check the open file's final path on Windows everywhere.** It was the Task's first proposal. On a WSL share that path is not proof, as measured above.
- **Compare the file before and after reading.** A session can put the folder back in between.
- **Refuse files by path from a WSL project.** Agents would have to send screenshots inline, at about a token per three bytes (ADR 0410).
- **Compare the roots at each publish with what they were.** It adds nothing to not resolving them again: a deliberate break of the comparison changed no result.
- **Read from a Windows drive in WSL as before.** Nothing on the Linux side tells which file Windows opened. A session whose reads are confined by Istaryo's sandbox sees no Windows drive, but other sandboxes may show one.
- **A shell script instead of `python3` inside the distribution.** It would need no Python, but also a second version of the rules, which could differ from the first.

## Consequences

- A publish by path from a WSL project to a Windows runtime takes about 0.25 s longer, however many files it names. Two files of 22 MB with twenty small ones took 1.2 s.
- Such a distribution needs `python3`. Without it the publish is refused and says so; text can still be sent inline. Any other failure to start there passes on what `wsl.exe` said.
- An agent in a project on `/mnt/c`, with Istaryo installed in WSL, copies a picture to `/tmp` before it publishes it.
- In a WSL project on a Windows runtime, a link to a file or folder inside the project now works. It failed before.
- The folder a session starts in is its project folder, also when a link leads there. A session that replaces that folder later can no longer publish from it by path.
- On another network share, Windows reports the path by which a file was asked for. Links that the share's own server follows stay unseen.
- A hard link to a file elsewhere is that file, and is read. ADR 0448's sandbox cannot make one, since its folders are separate mounts (tried with bubblewrap on 2026-12-16).

## Invalidation conditions

- If Windows starts to report where a file on a WSL share really is, read such files like any other and drop the start inside the distribution.
- If WSL opens files on a Windows drive inside the folder that is open, and not by its path, drop the refusal there.
- If another tool of the server reads a path a session names, it uses this reader, or this record says why not.

## Validation

- `tests/test_artifacts_local_files.py` passes on Linux (WSL, Python 3.12) and on native Windows 11 (Python 3.13). It swaps a folder for a link between the check and the open, and again without pause while files are read. Seventeen deliberate breaks, one of them of the Windows reader, each made a test fail.
- On Linux, 56,423 reads during the swaps returned the right file 1,533 times, were refused otherwise, and never returned the outside file.
- On a Windows drive, 8,910 reads during the swaps returned the right file 1,572 times, were refused otherwise, and never returned the outside file.
- From Windows into Ubuntu 26.04 on WSL, 221 reads during the swaps returned the right file 57 times and never the outside one. The same check there refused an outside link, a hidden folder and a secret's name, and read a link inside the project and a name with accents.
- A file on `/mnt/c` was refused by Istaryo's code running in WSL, and one named through a link to its project folder was read.
- Not verified: macOS, until CI has run the tests there, and a distribution other than Ubuntu 26.04.
