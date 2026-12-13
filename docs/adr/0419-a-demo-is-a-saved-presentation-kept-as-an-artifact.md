---
title: ADR 0419 — A Demo is a saved Presentation kept as an Artifact
description: Stopping a Presentation can save it as a Demo, an Artifact of the new Kind demo holding the recorded stream with its Annotations, Chapters and Comments; it replays with a timeline on the dashboard and through a Public link, keeps the Version it presented, and fits Imprint's Version limits.
---

- Status: Proposed
- Date: 2026-12-13
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) (Artifacts, Versions and their limits), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (Public links), [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) (Comments), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentations)

## Context

A Presentation ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)) streams the presented page as rrweb events. That stream is a complete recording, so replaying it later needs no extra capture.
On 2026-12-13 Alex asked to save a Presentation as a demo he can show again (grilling Q6-Q8 and Q17).

## Decision

- **Saving makes an Artifact of Kind `demo`.**
  - When the person stops a Presentation, they can save it as a Demo. A Demo is an Artifact of its own, of the new Kind `demo`.
  - Its Version holds `demo.json`: the presented Artifact and Version, the title, the length and the Chapters.
  - It also holds `events.jsonl`: the recorded stream with its Annotations, Chapters, and the Comments made during the Presentation, each at its moment.
  - Saving again from a later Presentation of the same link adds a Version to the same Demo only when the person chooses to; otherwise it is a new Demo.
- **A Demo keeps what it presents.** The presented Version is never pruned while a Demo refers to it: the replica loads its images and fonts from that Version.
- **It replays.**
  - The dashboard shows a Demo with play, pause, a timeline to scrub and its Chapters to jump to.
  - A Demo can be shared through a Public link like any Version: its visitors get the same player and watch on their own, with no Presentation running.
- **It fits the Version limits.**
  - A Demo is at most 50 MB a Version and 25 MB a file, as for every Artifact.
  - While presenting, the dashboard shows how much of that the recording uses and warns at 80%. At the limit the recording stops while the Presentation goes on. As it fills, canvases are sampled less often.
- **It is silent.** A Demo carries no sound in this release. Narration from the microphone, aligned with the timeline, is left to a later Task.
- **Only the person saves one.** Agents never publish or edit a Version of Kind `demo`; the dashboard saves it with the batches it posted, behind the dashboard's secret. The events are redacted like every write; encoded pictures and canvases are kept as recorded.
- **The presented files stay where they are.**
  - A Demo's Version names the Version it presents (`presents` in its `published` event) instead of copying its files.
  - The Artifact origin serves that Version's files at `.presented/` beside the Demo's player, and a Public link's bundle carries them under the same prefix, so the player finds them relative to its own page in both.
  - The presented Artifact records a `demo_ref` event for each Demo that keeps one of its Versions, and another when the Demo is deleted; pruning reads only these events, as it reads links.
- **The player runs at the Artifact origin's own origin.**
  - The recorded page replays in rrweb's frame, which runs no script. The player reaches into that frame to place the marks, so the frame must be of the player's origin.
  - The Artifact origin therefore serves a Demo's player page, and only that page, with `allow-same-origin` added to its sandbox, and the dashboard's frame of a Demo carries the same flag. Its policy still confines every load and fetch to its own Version's folder.
  - Canvases are recorded as sampled pictures. The player draws each picture into the replayed canvas itself and shows it as the canvas's background, since a canvas in a frame that runs no script shows its fallback content.

## Rejected alternatives

- **The Demo as a file inside the presented Artifact.** Versions are immutable, and a Demo of v3 would add a Version that changes nothing in the page. A Demo is something to find, share and keep on its own.
- **A video recording.** It is far larger, blurs text at other sizes, and cannot be scrubbed through Chapters or carry pinned Comments. The stream exists already.
- **Copying the presented Version's files into the Demo.** It counts them twice against the 50 MB a Version may hold, and stores them twice on every device. Keeping the presented Version costs nothing while it is kept anyway.
- **Playing in the usual sandbox, at an opaque origin.** On 2026-12-13, in Chromium, a page served with a `sandbox` policy without `allow-same-origin` gave the frame it made an opaque origin of its own, even with `sandbox="allow-same-origin"` on that frame: the page's `contentDocument` of it was `null`, framed by the dashboard or opened alone. rrweb's replayer builds the page through that document, so it cannot replay there.
- **Letting rrweb replay canvases itself (`UNSAFE_replayCanvas`).** It needs scripts in the replay's frame, where the recorded page would then run its own.
- **Recording the person's voice in this release.** The person talks on their call. Narration needs its own alignment work with Recordings ([ADR 0131](0131-meetings-are-recorded-by-channel-and-transcribed-locally.md)), and a silent Demo is useful on its own.

## Consequences

Demos appear in the Artifact library with their own Kind and thumbnail, and sync to paired devices like other Artifacts.
A long Presentation can reach the limit, and then the end of it is not in the Demo.
The presented Version stays on the person's devices as long as a Demo refers to it.

## Invalidation conditions

- If Demos routinely hit 50 MB, compress the stream, which rrweb supports, or raise the limit for Kind `demo`.
- If people ask for sound, add the narration Task.
- If the Artifact origin ever serves anything at its origin that a page must not reach (cookies, storage, an API), the player's `allow-same-origin` must go: give the player an origin of its own.

## Validation

Proposed: being built under the Demos Feature.
The Kind, saving, pruning, sync, search, the player, the origin and the bundle are built and tested by `tests/test_artifacts_demos.py` and `imprint/ui/tests/demo-player.spec.ts`.
Saving from the presenter bar and a Public link of a Demo played by a visitor are not built yet.
