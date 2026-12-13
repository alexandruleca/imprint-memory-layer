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

## Rejected alternatives

- **The Demo as a file inside the presented Artifact.** Versions are immutable, and a Demo of v3 would add a Version that changes nothing in the page. A Demo is something to find, share and keep on its own.
- **A video recording.** It is far larger, blurs text at other sizes, and cannot be scrubbed through Chapters or carry pinned Comments. The stream exists already.
- **Recording the person's voice in this release.** The person talks on their call. Narration needs its own alignment work with Recordings ([ADR 0131](0131-meetings-are-recorded-by-channel-and-transcribed-locally.md)), and a silent Demo is useful on its own.

## Consequences

Demos appear in the Artifact library with their own Kind and thumbnail, and sync to paired devices like other Artifacts.
A long Presentation can reach the limit, and then the end of it is not in the Demo.
The presented Version stays on the person's devices as long as a Demo refers to it.

## Invalidation conditions

- If Demos routinely hit 50 MB, compress the stream, which rrweb supports, or raise the limit for Kind `demo`.
- If people ask for sound, add the narration Task.

## Validation

Proposed: not built yet. It will be built under the Demos Feature.
