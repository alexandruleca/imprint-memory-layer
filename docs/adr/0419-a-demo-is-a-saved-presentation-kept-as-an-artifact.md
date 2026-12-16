---
title: ADR 0419 — A Demo is a saved Presentation kept as an Artifact
description: Stopping a Presentation can save it as a Demo, an Artifact of the new Kind demo holding the recorded stream with its Annotations, Chapters and Comments; it replays with a timeline on the dashboard and through a Public link, carries the files of the Version it presented, and fits Imprint's Version limits.
---

- Status: Amended
- Date: 2026-12-13
- Amended by:
  - [ADR 0454](0454-a-deck-is-html-slides-shown-one-at-a-time.md) — a Demo of a deck carries its files, which do not include the speaker notes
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
  - The presenter bar asks when the person stops: a new Demo with a title, a new Version of one of the Artifact's Demos, or discard. The Presentation waits under the bar until they choose, and the next one they stop replaces it.
- **A Demo carries what it presents.**
  - The replica loads the presented page's styles, images and fonts. A Demo's Version therefore lists the presented Version's files itself, under `presented/<path>`: rows naming the same stored files by their SHA-256, so they cost rows, not a second copy of the bytes.
  - The Demo plays whatever becomes of the presented Artifact: deleted, pruned, or kept from pruning by an older release that does not read `demo_ref`.
  - The presented Version is still not pruned while a Demo refers to it, so its history keeps the page the Demo replays.
- **It replays.**
  - The dashboard shows a Demo with play, pause, a timeline to scrub and its Chapters to jump to.
  - A Demo is not presented itself: under the presenter's folder its player would have no `allow-same-origin` to reach the replay with, so the server refuses to present a Demo's link and its page offers no Present.
  - A Demo can be shared through a Public link like any Version: its visitors get the same player and watch on their own, with no Presentation running. The bootstrap gives the player's page no pin tool, so their Comments are on the whole Demo.
  - Chromium does not send the replay frame's requests (an `about:blank` document) through the link's service worker. Under a service worker the player therefore reads the presented files the events name from its own page and gives the replay `blob:` addresses of them, and `data:` ones for fonts, which the Artifact policy's `font-src` allows rather than `blob:`, as the replica of a Presentation does. Styles need none: rrweb keeps a page's own stylesheets in its events.
- **It fits the Version limits.**
  - A Demo is at most 50 MB and 200 files a Version and 25 MB a file, as for every Artifact. 1 MB is kept for `demo.json`; the events and the presented files share the rest.
  - The presented files take at most half of it, so the events always have room. When all of them do not fit beside the events, the Demo carries the files the recording names with every style and font; when even those do not fit, the styles and fonts first, then the smallest, and saving names the ones left out.
  - While presenting, the presenter bar shows how much of the events' room the recording uses and warns at 80%. The first batch that would cross the limit is not kept, nor any after it, so the save is one request within the server's cap; the Presentation goes on, and the bar says the Demo is full. As it fills, canvases are sampled less often.
- **It is silent.** A Demo carries no sound in this release. Narration from the microphone, aligned with the timeline, is left to a later Task.
- **Only the person saves one.** Agents never publish or edit a Version of Kind `demo`; the dashboard saves it with the batches it posted, behind the dashboard's secret. The events are redacted like every write; encoded pictures and canvases are kept as recorded.
- **The presented files are the Demo's own.**
  - A Demo's Version also names the Version it presents (`presents` in its `published` event).
  - The Artifact origin serves the files under `presented/` as the Demo Version's own, beside the player, and a Public link's bundle carries them as any Version's files, so the player finds them relative to its own page in both. Several pages presented in one Presentation replay from the same folder.
  - The presented Artifact records a `demo_ref` event for each Demo that keeps one of its Versions, and another when the Demo is deleted; pruning reads only these events, as it reads links.
  - A paired device takes a `published` event about a Demo only from the person, whatever its Kind, as it takes one of Kind `demo`.
- **The player runs at the Artifact origin's own origin.**
  - The recorded page replays in rrweb's frame, which runs no script. The player reaches into that frame to place the marks, so the frame must be of the player's origin.
  - The Artifact origin therefore serves a Demo's player page, and only that page, with `allow-same-origin` added to its sandbox, and the dashboard's frame of a Demo carries the same flag. Its policy still confines every load and fetch to its own Version's folder.
  - Canvases are recorded as sampled pictures. The player draws each picture into the replayed canvas itself and shows it as the canvas's background, since a canvas in a frame that runs no script shows its fallback content.

## Rejected alternatives

- **The Demo as a file inside the presented Artifact.** Versions are immutable, and a Demo of v3 would add a Version that changes nothing in the page. A Demo is something to find, share and keep on its own.
- **A video recording.** It is far larger, blurs text at other sizes, and cannot be scrubbed through Chapters or carry pinned Comments. The stream exists already.
- **Serving the presented Version's files from that Version (`.presented/` read through `presents`).** This was the first build. The review of 2026-12-13 found that deleting the presented Artifact released its files and emptied every Demo of it (`.presented/style.css` went from 200 to 404), and that a paired device on an older release, which does not read `demo_ref`, could prune the presented Version. Listing the files in the Demo's own Version closes both. Files are stored once by their SHA-256 and released only when no Version lists them (`remove_unneeded`), so the cost is rows; the price is that the presented files count against the Demo's 50 MB, which the shared limit above bounds.
- **Refusing to delete an Artifact while a Demo refers to it.** It keeps the Demo whole on this device but not on a paired device whose delete arrives by sync, where a refusal cannot be asked, and it leaves the older release's pruning open. It would also make the person delete Demos to delete a page.
- **Playing in the usual sandbox, at an opaque origin.** On 2026-12-13, in Chromium, a page served with a `sandbox` policy without `allow-same-origin` gave the frame it made an opaque origin of its own, even with `sandbox="allow-same-origin"` on that frame: the page's `contentDocument` of it was `null`, framed by the dashboard or opened alone. rrweb's replayer builds the page through that document, so it cannot replay there.
- **Adding `blob:` to the Artifact policy's `style-src` and `font-src` for the Public link's player.** It would let the player give fonts `blob:` addresses too, but changes the policy of every Artifact, on the Artifact origin and in the service worker, which must stay alike (`TestShareWorkerKeepsTheArtifactPolicy`), for fonts that `data:` addresses already carry.
- **Letting rrweb replay canvases itself (`UNSAFE_replayCanvas`).** It needs scripts in the replay's frame, where the recorded page would then run its own.
- **Recording the person's voice in this release.** The person talks on their call. Narration needs its own alignment work with Recordings ([ADR 0131](0131-meetings-are-recorded-by-channel-and-transcribed-locally.md)), and a silent Demo is useful on its own.

## Consequences

Demos appear in the Artifact library with their own Kind and thumbnail, and sync to paired devices like other Artifacts.
A long Presentation can reach the limit, and then the end of it is not in the Demo.
The presented Version's files stay on the person's devices as long as a Demo carries them, whether or not the presented Artifact is kept. A Demo of a large Version holds fewer minutes of events, at most half less.
Files under `presented/` are a Demo's own folder name: the player and the origin read the presented files there.

## Invalidation conditions

- If Demos routinely hit 50 MB, compress the stream, which rrweb supports, or raise the limit for Kind `demo`.
- If people ask for sound, add the narration Task.
- If the Artifact origin ever serves anything at its origin that a page must not reach (cookies, storage, an API), the player's `allow-same-origin` must go: give the player an origin of its own.

## Validation

Accepted on 2026-12-13, built under the Demos Feature (T-q61gz).
The Kind, saving, the carried files, pruning, sync, search, the player, the origin and the bundle are tested by `tests/test_artifacts_demos.py`; a Demo of several pages and the player by `imprint/ui/tests/demo-player.spec.ts`; recordings that try to run or load anything by `imprint/ui/tests/demo-player-safety.spec.ts`; the presenter bar's meter, its limit and saving by `imprint/ui/tests/artifact-demo-save.spec.ts`.
`cmd/share/testdata/browser.mjs` (section 15, `--only demos`) plays a Demo through a Public link in Chromium: the page replays with its style and picture from the carried files, nothing recorded runs, the player has no pin tool, and its Chapters and timeline work.
