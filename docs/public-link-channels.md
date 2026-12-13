---
title: Public link channels
description: The wire contract of a Public link's two live channels, Presentations and visitor Comments, between the dashboard, the person's device, the relay and the visitor's viewer.
---

A Public link ([Artifacts](artifacts.md#public-links)) has two live channels besides its bundle.
A **Presentation** streams the person's view of the presented Version to every visitor of the link ([ADR 0418](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)).
A **visitor Comment** carries a visitor's Comment back to the person's device ([ADR 0417](adr/0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md)).
This page is their contract: what each side sends, in which shape, and how it is sealed.
The relay forwards both without being able to read them.

## Who talks to whom

| From | To | Over | Carries |
| --- | --- | --- | --- |
| The presented page | The dashboard | `postMessage` from the Artifact frame | Which Version and page it is (also in answer to the dashboard's `hello`), rrweb events, the nearest heading |
| The dashboard | The person's server | The local API below | Plain batches of Presentation events |
| The person's server | The relay | The device's `/_share` WebSocket | Sealed Presentation pieces |
| The relay | Each visitor | `wss://<id>.<share host>/.imprint/present` | The same sealed pieces, fanned out |
| A visitor's viewer | Its replica page | `postMessage` to `https://<id>-p.<share host>/.imprint/replica` | Opened events, Comments without their text |
| A visitor | The relay | `POST https://<id>.<share host>/.imprint/comment` | One sealed visitor Comment |
| The relay | The person's server | `/_share` | The sealed visitor Comment, forwarded |

The dashboard never holds a link's key in the browser: its server seals and opens.
The visitor's viewer holds the key from the address's fragment, as it does for the bundle.

## Sealing

Both channels use AES-256-GCM under a key derived from the link's 32-byte key with HKDF-SHA256, an empty salt and a channel's own info string.
The associated data of every sealed message is the link's id in ASCII, so a message sealed for one link does not open on another.
Sealed bytes travel as base64url without padding.
`cmd/share/testdata/channel-seal-vectors.json` holds test vectors that the Python and JavaScript sides both check.

### Presentation pieces

- The key is HKDF-SHA256(link key, info `imprint-present-v1`).
- Each Presentation picks a random 8-byte session when it starts.
- A piece's nonce is the session followed by a 4-byte big-endian counter, which starts at 0 and grows by one for every piece of that Presentation.
  A new Presentation of the same link takes a new session, so no nonce repeats under a key.
- A **batch** is a JSON object `{"events": [...]}`.
  The device encodes it as UTF-8, compresses it with raw deflate (`wbits=-15`, the browser's `deflate-raw`) and cuts the result into pieces of at most 512 KiB.
- A sealed piece is its 12-byte nonce followed by the ciphertext and the 16-byte tag.
- A viewer opens the pieces of a batch in counter order, joins them and inflates the batch once its last piece arrives.
  A piece whose counter is not the next one ends the replica until the next key batch.

### Visitor Comments

- The key is HKDF-SHA256(link key, info `imprint-comment-v1`).
- The nonce is 12 random bytes, and the sealed Comment is the nonce followed by the ciphertext and tag.
- The plaintext is JSON: `text`, `name` (the display name the visitor chose), `visitor` (the random visitor id their browser keeps), `version` and `pin`, a spot in the pin protocol's shape (`imprint/artifacts/pin.js`), or `null` for the whole page.
  `version` is the shown Version's id, which the bundle's header carries as `version`.
- The viewer posts the sealed Comment, as the request's whole body, to `/.imprint/comment` on the link's address.
  The relay takes at most 16 KiB of it.
- The relay answers with the device's word: 200 `{"status":"accepted"}`, or 422 `{"status":"refused","reason":"…"}`, a reason for the visitor.
  Any other answer means the Comment was not delivered: 503 when no device announced the link, 504 when the device did not answer within 20 seconds, 502 when it left first, 410 for a link taken down, 429 past an address's allowance (20 Comments, and one more every 3 seconds) or 16 Comments of a link waiting at once, 413 past the size cap, 400 for a body that is not base64url, and 403 for a request from another site (`Sec-Fetch-Site`).

## The relay's messages

These extend the `/_share` protocol described at the top of `cmd/relay_share.go`, as JSON text frames.

| Direction | Frame | Meaning |
| --- | --- | --- |
| device → relay | `{"type":"present","link":"<id>"}` | The device presents the link; it must have announced it on this connection |
| device → relay | `{"type":"frame","link":"<id>","key":true,"more":false,"data":"<sealed piece>"}` | One piece; `key` marks the first piece of a key batch, `more` all pieces of a batch but its last |
| device → relay | `{"type":"stop","link":"<id>","reason":"stopped"\|"presenter-gone"\|"link-ended"}` | The Presentation ended; `reason`, `stopped` when left out, is what visitors are told |
| relay → device | `{"type":"snapshot","link":"<id>"}` | A visitor joined: send a key batch |
| relay → device | `{"type":"visitors","link":"<id>","count":N}` | How many visitors follow, on each change |
| relay → device | `{"type":"ended","link":"<id>","reason":"link-ended"}` | The relay ended the Presentation itself: its operator took the link down |
| relay → device | `{"type":"comment","req":N,"link":"<id>","data":"<sealed Comment>"}` | A visitor Comment |
| device → relay | `{"type":"commented","req":N,"status":"accepted"\|"refused","reason":"…"}` | The device's answer, passed to the visitor; a reason is at most 500 bytes |

The relay takes `present`, `frame` and `stop` only for a link announced on that connection, and ends the connection otherwise, as it does for other protocol errors.
A sealed piece is at most 1 MiB of text; the relay ends a connection that sends a larger one.
A `comment`'s `req` is numbered with the connection's `get` requests; a `commented` for a number the relay never sent ends the connection, and one for a Comment whose visitor stopped waiting is ignored.
Several `snapshot` requests within a second are sent once.

A visitor's WebSocket at `/.imprint/present` receives JSON text frames:

| Frame | Meaning |
| --- | --- |
| `{"type":"state","presenting":true\|false}` | Sent on connecting and whenever it changes |
| `{"type":"frame","key":bool,"more":bool,"data":"<sealed piece>"}` | A piece, as the device sent it |
| `{"type":"end","reason":"stopped"\|"link-ended"\|"presenter-gone"}` | The Presentation ended |

A visitor who joins during a Presentation gets pieces from the next key batch on.
Each visitor has a bounded queue, and one who falls a queue behind is closed with code 1013 and reconnects to a fresh key batch.
All of an instance's Presentation queues share one bounded pool too, and when it is full, the queue furthest behind is closed the same way.
A link takes at most `--presentation-visitors` (50 by default) visitor connections; one more is refused with HTTP 503.
Over several relay instances, the channel lives at the link's home ([ADR 0415](adr/0415-relay-instances-find-each-other-and-forward-connections.md)).
When the home moves, its visitors are closed with code 1012 and reconnect to the new one, whether a Presentation was running or not.

## The visitor's replica

The viewer at `https://<id>.<share host>/` opens `/.imprint/present` once the visitor's own copy of the page has opened, and keeps the socket for the next Presentation.
It opens the pieces with the key from the address and never hands the key on.
It shows who presents and the current Chapter, and follows by default.

- **The replica runs on the page origin.**
  The viewer frames `https://<id>-p.<share host>/.imprint/replica`, a page the relay serves there with the replayer (rrweb 2.4.0's `@rrweb/replay`, embedded in the relay), and posts it the opened events.
  rrweb rebuilds the page into an `about:blank` frame sandboxed without scripts, so nothing of the page runs in the replica.
- **The replica shows the visitor's own copy of the files.**
  Chromium does not route an `about:blank` frame's requests through its origin's service worker, so the replica reads the files the bootstrap kept from that origin's Cache Storage and replaces `meta.base` and a path in every rrweb event with a `blob:` address of that file.
  A query is dropped and a fragment kept; a path the copy lacks becomes the page origin's address of it, which the relay answers 404.
  The service worker leaves `/.imprint/replica` and its scripts to the relay, so they never come from the cache.
- **Its policy runs the relay's three scripts alone**, by path, and connects nowhere.
  Styles, fonts, pictures and media load as the Artifact's own policy allows, and from `blob:` too.
  The viewer's own policy is unchanged.
- **The Artifact's page shares the page origin** and can reach the replica's document.
  So the replica is given only what the visitor is shown anyway: the replayed page, the person's name and Annotations, and the Comments' pins without their text or authors' names.
  A pin opens its Comment in the viewer, which holds the text.
- **The replica is scaled** from the person's window to the visitor's frame, whole and centred, with the person's pointer labelled with their name.
  It starts about 400 ms behind the newest event of the key batch it starts from, so later batches play at their pace.
- **Follow off** shows the visitor's own copy, which stays live behind the replica, and a chip saying where the person is (the latest `where`).
  The replica keeps playing behind it, so Follow on shows the current view at once.
- **A broken channel asks for a fresh key batch.**
  When a piece is missing or does not open, the viewer drops the replica and reconnects, and the relay asks the device for a key batch.
  It also reconnects after a 1012 or 1013 close, and with a growing wait after other closes.
- **What cannot be followed leaves the visitor on their own copy.**
  A browser without `DecompressionStream('deflate-raw')` (Chromium before 103) does not open the channel.
  A replica that cannot run, or three broken channels in a row with no batch opened between them, closes the replica and turns Follow off, so the device is not asked for key batches again and again; Follow on tries again.
- **The end** (an `end` frame, or an `end` event in a batch) removes the replica and leaves the visitor on their own copy with a notice.
  The viewer takes `state`, `frame` and `end` messages in the order they arrive, so the notice gives the end's reason even while a batch is still being opened when the relay's `end` and `state` false come.
  After an end with `link-ended` the viewer stops listening: the link is over.

## Presentation events

Each element of a batch's `events` is an object whose `k` names it.

| `k` | Fields | Meaning |
| --- | --- | --- |
| `meta` | `name`, `version`, `base`, `page` | First in every key batch: the person's display name, the presented Version's id, the URL prefix that stands for the Version's files in the events, which the viewer replaces with its own copy's, and the path inside the Version of the page the person shows (`index.html`, `docs/about.html`). The dashboard writes `https://version.imprint.invalid/` in place of its frame's own prefix, which holds the Artifact origin's token, so the token never leaves the device. `base` stays that prefix on every page: rrweb writes the page's addresses out in full, so `https://version.imprint.invalid/logo.svg` names the Version's `logo.svg` from any page |
| `rr` | `e` | One rrweb event, as rrweb 2.4.0's recorder emits it |
| `where` | `heading`, `t` | The heading nearest the top of the person's view, for visitors who do not follow |
| `annotation` | `id`, `op` (`add`, `remove`), `shape` (`callout`, `highlight`, `arrow`), `pin`, `to`, `text`, `t` | An Annotation; `pin` and the arrow's `to` are spots in the pin protocol's shape |
| `chapter` | `title`, `t` | A Chapter starts |
| `comment` | `id`, `op` (`add`, `hide`), `pin`, `label`, `author` (`person`, `visitor`), `name`, `text`, `t` | A Comment shown as a pin for everyone |
| `end` | `reason` | The person stopped |

A key batch carries `meta`, then rrweb's full snapshot, then every Annotation and Comment still shown on that page, the current Chapter and the latest `where`, so a visitor who joins needs nothing earlier.
When the person moves to another page of the Version, that page's first full snapshot starts a key batch for it, which visitors replay as the page they now see.
An Annotation belongs to the page it was made on, and Comments to the Version's entry page, whose text their spots are in: a key batch carries only its page's, and the events between key batches only those of the page shown.
Times `t` are Unix milliseconds on the person's clock, as rrweb's own timestamps are.

## The dashboard's local API

The person's server offers these to its own dashboard only, behind the dashboard's secret like every other change ([ADR 0320](adr/0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md), [ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)).

| Request | Answer |
| --- | --- |
| `POST /api/artifacts/{artifact}/links/{link}/present` | `{"presentation": "<session in hex>"}`; 409 when the link is not live or no relay connection announced it |
| `POST /api/artifacts/{artifact}/links/{link}/present/frames` with `{"key": bool, "events": [...]}` | 204; 409 when the link is not being presented; an empty `events` only keeps the Presentation alive |
| `GET /api/artifacts/{artifact}/links/{link}/present/events` | A `text/event-stream` of `{"type":"snapshot"}`, `{"type":"visitors","count":N}`, `{"type":"comment","id":"C-…"}` (a visitor Comment the device stored, which the dashboard reads with the Version's Comments) and `{"type":"end","reason":…}` |
| `POST /api/artifacts/{artifact}/links/{link}/present/stop` | 204 |

The dashboard posts a batch at least every 10 seconds, an empty one when nothing changed.
While at least one events stream of a Presentation is open, the Presentation does not end for want of posts, since a browser slows the timers of a tab hidden for minutes, such as while the person shows their slides.
Once no stream is open, it ends 30 seconds after the last stream closed or the last post, whichever came later, as when the person's tab closes.
The stream starts and changes nothing else, and only the dashboard may open it, with its secret.
It also ends when its link ends (expired, revoked or taken down); the stream then sends `end`, and the relay tells every visitor.

## The presented page

While the person presents, the dashboard's frame opens the Version under a folder of its own inside the Version's, `<version>/.present-<key>/<path>`, with a random key per Presentation; no file of a Version can be named so.
The Artifact origin serves every file there as at its own path, and adds the pin tool, the pinned rrweb 2.4.0 recorder (`@rrweb/record`, shipped with Imprint in `imprint/artifacts/vendor/`, never from a CDN) and a small bridge (`imprint/artifacts/present.js`) to every HTML page there that the browser opens as a page or in a frame (its `Sec-Fetch-Dest` is `document`, `iframe` or `frame`, or the browser sends none), and nowhere else: HTML a page fetches gets nothing.
Both scripts stand down in any window but the dashboard's frame: a page opened alone, or a frame inside the Version's page.
The Version's relative links keep the person's moves between its pages under that folder, so each page the person opens is presented; a site outside the Version opened in the frame is not, and the presenter bar says so.
The recorder and the bridge go in one inline script after the pin tool, inside a function that keeps the recorder off the page's globals and out of sight of the page's module loaders; the content security policy stays the same.
The bridge records with password inputs masked and canvases sampled about twice a second, and posts its events to the dashboard as pin-protocol-style messages `{imprint: "present", v: 1, key, type, ...}`, which `present.js` documents: which page of the Version it runs in, rrweb events in their order, each full snapshot as its Meta and FullSnapshot events, and the heading nearest the top of the view.
It takes a full snapshot when the dashboard asks, and draws the person's Annotations in a layer of its own.
The pin tool's layer and the bridge's are rrweb's blocked elements, recorded as empty boxes without attributes or contents.
rrweb still watches the shadow roots inside them, so the bridge drops every change it reports there and gives the page's body as the target of a pointer over them: no pin, marker or Comment text of Imprint's reaches the recording.
The dashboard takes the bridge's messages only from the Artifact frame's window and only with the Presentation's key, which a site outside the Version opened in the frame does not know, rebuilds them field by field, and replaces its frame's addresses, the presented folder's among them, in every event before it posts them (`meta.base` above).

The frame's window stays the same across its pages, so the dashboard asks which page is there.
The bridge's `ready` names the Version's folder on the origin (`<workspace>/<artifact>/<version>`) and the page's path inside it, when the bridge starts and in answer to the dashboard's `{type: "hello", seq}`, with the same `seq`.
The dashboard asks after each load of the frame, and before it sends the page anything of the person's (Annotations, the Comments' pins, the pin tool's mode), which it sends only in reply to an answer to its latest ask; while the person is not presenting, the pin tool answers the same way.
A page is presented when its answer names the presented Version and one of the files it lists.
A page that names anything else (another Artifact's page under the key, a file the Version does not list), or that no bridge answers for within a second of its load (a site outside the Version, a file that is no page), is not: the presenter bar says so, and the dashboard drops what the frame's bridge sends until a page of the Version answers.
A page of the Version that answers late is presented again from a new full snapshot.
