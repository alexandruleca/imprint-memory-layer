---
title: Public link channels
description: The wire contract of a Public link's two live channels, Presentations and visitor Comments, between the dashboard, the person's device, the relay and the visitor's viewer.
---

A Public link ([Artifacts](artifacts.md#public-links)) has two live channels besides its bundle.
A **Presentation** streams the person's view of the presented Version to every visitor of the link ([ADR 0418](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)).
A **visitor Comment** carries a visitor's Comment back to the person's device ([ADR 0417](adr/0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md)).
This page is their contract: what each side sends, in which shape, and how it is sealed.
The relay forwards both without being able to read them.

## External transport

The [independent viewer](public-link-viewer.md) uses the paired relay at `/api/public-links/v2/<id>/present` over WSS and `/api/public-links/v2/<id>/comment` over HTTPS.
The Comment body is unchanged and travels as `application/octet-stream`.
The replica and every executable asset come from the pinned viewer release on the paired page origin.
Below, same-origin paths and host examples describe the embedded transport.
Both transports carry the same sealed messages.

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
It shows who presents and the current Chapter, and follows by default: in the visitor's own copy of the page at their own size ([Following in the visitor's own copy](#following-in-the-visitors-own-copy), [ADR 0426](adr/0426-presentation-followers-see-their-own-copy-at-the-persons-place.md)), or in the replica below, the **Exact view**.
The replica plays behind the copy while the visitor follows there, so the Exact view shows the current view at once.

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
  It shows when the visitor chooses the Exact view, kept for the tab, or when their copy cannot show the person's page.
- **Follow off** shows the visitor's own copy, which stays live behind the replica, and a chip saying where the person is (the latest `where`).
  The replica keeps playing behind it, so Follow on shows the current view at once.
- **A broken channel asks for a fresh key batch.**
  When a piece is missing or does not open, the viewer drops the replica and reconnects, and the relay asks the device for a key batch.
  It also reconnects after a 1012 or 1013 close, and with a growing wait after other closes.
- **What cannot be followed leaves the visitor on their own copy.**
  A browser without `DecompressionStream('deflate-raw')` (Chromium before 103) does not open the channel.
  Three broken channels in a row with no batch opened between them close the replica and turn Follow off, so the device is not asked for key batches again and again; Follow on tries again.
  A replica that cannot run does the same in the Exact view; otherwise the visitor goes on following in their own copy without it.
- **The end** (an `end` frame, or an `end` event in a batch) removes the replica and leaves the visitor on their own copy with a notice.
  The viewer takes `state`, `frame` and `end` messages in the order they arrive, so the notice gives the end's reason even while a batch is still being opened when the relay's `end` and `state` false come.
  After an end with `link-ended` the viewer stops listening: the link is over.

### Following in the visitor's own copy

A visitor who follows sees their own live copy of the Version, laid out at their own window's size, as when no one presents ([ADR 0426](adr/0426-presentation-followers-see-their-own-copy-at-the-persons-place.md)).

- **It is kept on the person's page.**
  When `meta` names another page, the viewer opens it in the copy's frame; a view the link carries in place of a Version that is not a page (`.imprint-view.html`, beside the entry) stands for any file of its folder.
- **It is kept at the person's place.**
  The viewer asks the pin tool in the copy to bring the spot of the latest `place` to the top of the view (`top` below): the content at the top of the person's view is at the top of the visitor's, wherever the two layouts wrap it.
  It scrolls every box around the spot that scrolls, and the body when the body scrolls rather than the window (`html, body {height: 100%; overflow-x: hidden}`).
  Each batch's moves show at the pace they were made, a batch (250 ms) behind; a key batch's at once.
  The pin tool keeps the spot there as the page's layout changes, until the visitor's own wheel, touch, key or click, or a scroll of the view it did not make that takes the spot from the top, such as a scrollbar dragged.
  The visitor may look around until the person's next `place`.
  A key batch moves the copy only on a new page, on the first batch since the Presentation began or since the viewer asked for one itself, or when its `place` is not the one the copy was last brought to: the device sends everyone a key batch whenever anyone joins, which is not the person moving.
  Follow off, the Exact view and the end of the Presentation send `top` with `pin` null, so the pin tool lets the view go.
- **What the person shows is drawn over it** in the viewer's layer, never in the page: their pointer at the spot of the latest `pointer`, labelled with their name and the **presenting** badge, or a tag at the edge nearest it when it is out of the visitor's view; the Annotations; and the Comments' pins, which open their Comment in the viewer.
  The viewer finds each spot with the pin tool's `locate`, given the spots alone.
- **Nothing of the page's input is replayed** in the copy: only the place and the pointer, as spots of content.
  What only the replica shows, such as the person's open tabs, typed text or a canvas they drew on, is the Exact view's.
- **The Exact view is a choice.**
  Its button shows the replica and keeps Follow on; the choice is kept for the tab in `sessionStorage` `imprint-presence` as `exact`.
- **A page the copy cannot show is followed in the Exact view, with a note.**
  That is a page of another Version than the copy's, a page the copy lacks, a page where no pin tool answers within 1.5 seconds of its load, and a `meta` that names no page.
  A page whose pin tool answers later, before another page opens, is followed in the copy again.
- **A late visitor lands at the person's place**: the key batch it joins with carries the latest `place` and `pointer`.

For a deck, the relay's page bootstrap adds the deck script before the pin tool.
The viewer checks the origin and source frame of deck messages and addresses the current slide by its stable id.
The latest Chapter carries that id, so visitors can turn Follow back on or join late and see the current slide even when two slides have the same title.
A v0.78.0 relay shows the sections as an ordinary page ([ADR 0473](adr/0473-a-deck-presentation-names-the-slide-in-each-chapter.md)).

### Presence in the viewer

- **Joining asks a name.**
  On a running Presentation the viewer asks the name to show, offering the one kept for the visitor's Comments (`name` in the viewer origin's `localStorage` `imprint-comments`, which it only reads), and says that the name and pointer are visible to the person and everyone watching.
  The visitor may skip the question; the answer, the skip, Hide my pointer and Show others' pointers are kept for the tab in `sessionStorage` `imprint-presence`.
- **The viewer's layer draws everyone.**
  Others' pointers, names and pings are drawn in a layer of the viewer above both frames, which takes no pointer events but on the Comments' pins drawn there.
  The replica's own person label carries the **presenting** badge, and so does the person's pointer the layer draws over the visitor's own copy.
- **The replica tells the viewer where the visitor points while following in the Exact view.**
  The viewer and the replica exchange these messages, each checked by origin and source as the others are:

| Direction | Message | Meaning |
| --- | --- | --- |
| viewer → replica | `{"type":"track","on":true,"kind":"<Kind>","limit":N}` | Report the visitor's pointer on the replayed page (`on` false stops it); `limit` is the longest path an element spot may name, past which the spot is the nearest ancestor's whose path fits |
| viewer → replica | `{"type":"locate","seq":N,"spots":[spot]}` | Where these spots are, at most 500; only the spots go, no name or id |
| replica → viewer | `{"type":"pointer","at":{"spot":spot,"view":{"x":n,"y":n}}}` | The mouse or pen is over `spot` of the replayed page, at `view` in the person's CSS pixels; `at` is `null` once it leaves the person's window. At most every 100 ms, never for a touch |
| replica → viewer | `{"type":"ping","at":{"spot":spot,"view":{"x":n,"y":n}}}` | A click there (not on a Comment's pin), or a 500 ms long press on a touch screen |
| replica → viewer | `{"type":"touch"}` | A touch screen was touched |
| replica → viewer | `{"type":"layout","layout":{"left":n,"top":n,"width":n,"height":n,"scale":n}}` | Where the person's window is drawn in the replica frame and its scale, when it changes; `null` before there is one |
| replica → viewer | `{"type":"located","seq":N,"at":[{"x":n,"y":n}]}` | Where each spot of a `locate` is, in the replica frame's pixels; `null` for one not on the replayed page |

- **Outside the Exact view the viewer uses the pin tool in the visitor's own copy**, following or not.
  The viewer asks it to `track` and, for the Ping button, to `arm`, finds spots with its `locate`, and while following has it keep the person's place at the top of the view with `top`; it answers `pointer`, `ping`, `touch`, `where` and `located`, as the header of `imprint/artifacts/pin.js` documents.
  A `located` spot carries the boxes it covers (an element's own box, a passage's lines), from which the viewer draws a highlight.
  A visitor's pointer there goes as a spot alone, without the person's pixels, and is drawn by its spot.
  An Alt-click there pings instead of reaching the page.
  The bootstrap adds the pin tool to every HTML page of the visitor's copy (a Demo's pages excepted), so presence works on any page they open.
  Comments stay on the entry: the other pages carry it with `data-comments="off"`, it answers `ready` there with `comments: false` and takes no Comment mode or pins, and a Comment written on such a page is on the whole page.
- **What the viewer sends** goes a margin above the device's windows, so that jitter on the way does not bunch messages into a drop: pointers at least 125 ms apart, `where` 350 ms, pings 2.25 seconds (one sooner is dropped), hellos 550 ms, and at most 15 messages a second in all.
  The latest waiting message of each kind still goes once its gap has passed, so the device ends with the visitor's final state.
  While more than 2 KiB wait unsent in the socket (its `bufferedAmount`), the pointer and `where` are held back, their latest kept, and go once it drains, so frames do not bunch up behind a stalled network and arrive at the relay together; hellos, pings and a pointer's end (`null`) still go.
  Each is cut to fit the relay's 1 KiB, and sending starts once the relay's `welcome` has come while the person presents.
- **Hellos keep a hidden tab listed.**
  Besides every 10 seconds, a hello goes when the tab is shown again, and when a message comes on the socket 10 seconds or more after the last hello: a browser runs a long-hidden tab's timers about once a minute, which would miss the device's 30 seconds.
- **A reconnect leaves no former self.**
  Each socket brings a new `welcome` number; the numbers of this tab's earlier sockets are never drawn or listed and their pings never shown, though the device's roster may hold them until its next key batch.

## Presentation events

Each element of a batch's `events` is an object whose `k` names it.

| `k` | Fields | Meaning |
| --- | --- | --- |
| `meta` | `name`, `version`, `base`, `page` | First in every key batch: the person's display name, the presented Version's id, the URL prefix that stands for the Version's files in the events, which the viewer replaces with its own copy's, and the path inside the Version of the page the person shows (`index.html`, `docs/about.html`). The dashboard writes `https://version.imprint.invalid/` in place of its frame's own prefix, which holds the Artifact origin's token, so the token never leaves the device. `base` stays that prefix on every page: rrweb writes the page's addresses out in full, so `https://version.imprint.invalid/logo.svg` names the Version's `logo.svg` from any page |
| `rr` | `e` | One rrweb event, as rrweb 2.4.0's recorder emits it |
| `where` | `heading`, `t` | The heading nearest the top of the person's view, for visitors who do not follow |
| `canvas` | `view` | The board rectangle in pixels (`x`, `y`, `width`, `height`), `page` as its first screen id and `screen` as the open screen id or null. A canvas key batch repeats this view without rrweb events ([ADR 0493](adr/0493-visitors-follow-a-canvas-in-their-own-copy.md)). |
| `place` | `page`, `spot`, `t` | Where the person is: `spot` (an `element` or `point` spot) is the content at the top of their view on `page`, which a visitor following in their own copy keeps at the top of theirs ([ADR 0426](adr/0426-presentation-followers-see-their-own-copy-at-the-persons-place.md)); at most every 100 ms |
| `pointer` | `at` (`{page, spot}` or `null`), `t` | The spot of content under the person's mouse or pen, drawn over a visitor's own copy; `null` once it left the person's window; at most every 100 ms |
| `annotation` | `id`, `op` (`add`, `remove`), `shape` (`callout`, `highlight`, `arrow`), `pin`, `to`, `text`, `t` | An Annotation; `pin` and the arrow's `to` are spots in the pin protocol's shape |
| `chapter` | `title`, `t`, optional `slide` | A Chapter starts. On a deck each turn starts one with the slide title and id. |
| `comment` | `id`, `op` (`add`, `hide`), `pin`, `label`, `author` (`person`, `visitor`), `name`, `text`, `t` | A Comment shown as a pin for everyone |
| `end` | `reason` | The person stopped |

For a canvas, a key batch carries `meta` and the current `canvas` view, plus any Chapter.
Visitors follow in their own copies, and the view is a live event excluded from Demo files.
For a recorded page, a key batch carries `meta`, then rrweb's full snapshot, then every Annotation and Comment still shown on that page, the current Chapter, the latest `where`, and the person's latest `place` and `pointer` on that page, so a visitor who joins needs nothing earlier.
A Demo keeps neither `place` nor `pointer`: its player replays the person's own view, whose rrweb events carry both, and its save leaves them out without counting them as malformed.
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
The Presentation also ends when the presenting device sees the [revocation](artifacts.md#public-links), the link expires or the relay's operator takes it down.
The stream then sends `end`, and the relay tells every visitor.

## The presented page

While the person presents, the dashboard's frame opens the Version under a folder of its own inside the Version's, `<version>/.present-<key>/<path>`, with a random key per Presentation; no file of a Version can be named so.
The Artifact origin serves every file there as at its own path, and adds the pin tool, the pinned rrweb 2.4.0 recorder (`@rrweb/record`, shipped with Istaryo in `imprint/artifacts/vendor/`, never from a CDN) and a small bridge (`imprint/artifacts/present.js`) to every HTML page there that the browser opens as a page or in a frame (its `Sec-Fetch-Dest` is `document`, `iframe` or `frame`, or the browser sends none), and nowhere else: HTML a page fetches gets nothing.
Both scripts stand down in any window but the dashboard's frame: a page opened alone, or a frame inside the Version's page.
The Version's relative links keep the person's moves between its pages under that folder, so each page the person opens is presented; a site outside the Version opened in the frame is not, and the presenter bar says so.
The recorder and the bridge go in one inline script after the pin tool, inside a function that keeps the recorder off the page's globals and out of sight of the page's module loaders; the content security policy stays the same.
The bridge records with password inputs masked and canvases sampled about twice a second, and posts its events to the dashboard as pin-protocol-style messages `{imprint: "present", v: 1, key, type, ...}`, which `present.js` documents: which page of the Version it runs in, rrweb events in their order, each full snapshot as its Meta and FullSnapshot events, and the heading nearest the top of the view.
It takes a full snapshot when the dashboard asks, and draws the person's Annotations in a layer of its own.
It also tells the person's place, the element spot of the content at the top of their view in the middle across, past any fixed or sticky box, and their pointer, the element spot under their mouse or pen or `null` once it left the window, each when it changes and at most every 100 ms, the latest kept ([ADR 0426](adr/0426-presentation-followers-see-their-own-copy-at-the-persons-place.md)).
A spot's path is cut to the pin protocol's 64 steps and 2048 characters, to the nearest ancestor that fits.
The dashboard posts them as `place` and `pointer` events on the page shown, and every key batch carries the latest of each.
The pin tool's layer and the bridge's are rrweb's blocked elements, recorded as empty boxes without attributes or contents.
rrweb still watches the shadow roots inside them, so the bridge drops every change it reports there and gives the page's body as the target of a pointer over them: no pin, marker or Comment text of Istaryo's reaches the recording.
The dashboard takes the bridge's messages only from the Artifact frame's window and only with the Presentation's key, which a site outside the Version opened in the frame does not know, rebuilds them field by field, and replaces its frame's addresses, the presented folder's among them, in every event before it posts them (`meta.base` above).

The frame's window stays the same across its pages, so the dashboard asks which page is there.
The bridge's `ready` names the Version's folder on the origin (`<workspace>/<artifact>/<version>`) and the page's path inside it, when the bridge starts and in answer to the dashboard's `{type: "hello", seq}`, with the same `seq`.
The dashboard asks after each load of the frame, and before it sends the page anything of the person's (Annotations, the Comments' pins, the pin tool's mode), which it sends only in reply to an answer to its latest ask; while the person is not presenting, the pin tool answers the same way.
A page is presented when its answer names the presented Version and one of the files it lists.
A page that names anything else (another Artifact's page under the key, a file the Version does not list), or that no bridge answers for within a second of its load (a site outside the Version, a file that is no page), is not: the presenter bar says so, and the dashboard drops what the frame's bridge sends until a page of the Version answers.
A page of the Version that answers late is presented again from a new full snapshot.

The dashboard draws visitors ([Presence](#presence)) in its own layer above the frame, and asks the bridge only where their spots are, never whose they are:

- `{type: "locate", key, seq, spots: [{id, page, pin}]}` asks where these spots are: `seq` a positive integer, `id` the dashboard's own number for the spot in this ask (0 to 499), `page` the page of the Version the spot is on, `pin` an `element` or `point` spot.
  The bridge answers `{type: "located", seq, at: [{id, x, y, where}]}` with the same `seq`, for the spots on its own page that it finds: `x` and `y` in CSS pixels from the top left corner of the frame's view, and `where` `in` the view, or `above`, `below`, `left` or `right` of it.
  It answers again with the same `seq` whenever the view scrolls or the page's layout changes, until the next `locate`; an empty list stops that.
- `{type: "goto", key, page, pin}` scrolls that spot of the bridge's page into view, with the point in the middle where the page allows: **Go to**, once the dashboard opened the visitor's page under the presented folder, as the person's own moves are.

The bridge takes both only from its parent window and with the Presentation's key, and draws nothing for them.
The dashboard sends them only to a page that answered its latest `hello` for the page shown, and takes `located` only from the frame's window with the key, for its latest `locate`, rebuilt field by field.
Nothing of presence is in what it posts, so neither the recording nor a Demo holds it.
The page's own scripts see the spots and could answer in the bridge's place, which can misplace a visitor's pointer in the person's layer, never name anyone.

## Presence

Decided in [ADR 0425](adr/0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md).

During a Presentation, every visitor's name and pointer, and the pings they make, reach the person and every other visitor.
Visitors send them to the person's device, which merges them and sends them on to everyone inside its sealed Presentation pieces.
The relay reads none of it: it only adds the number it gave each visitor's connection.

| From | To | Over | Carries |
| --- | --- | --- | --- |
| A visitor's viewer | The relay | Its `/.imprint/present` WebSocket | Sealed presence messages |
| The relay | The person's server | `/_share` | Each sealed presence message, with the number of the visitor's connection, and that a visitor left |
| The person's server | Every visitor | Presentation pieces | The `presence`, `pointers`, `ping` and `follow` events below |
| The person's server | The dashboard | The events stream | Visitors, their pointers and pings, and the page and heading of each visitor who does not follow |
| The dashboard | The person's server | `POST …/present/follow` | Ask everyone to follow |

### Sealing presence

- A visitor seals each message as a visitor Comment is sealed, under its own key: HKDF-SHA256(link key, info `imprint-presence-v1`), 12 random bytes of nonce before the ciphertext and tag, the link's id as associated data, base64url without padding.
  A presence message therefore never opens as a Comment, nor a Comment as presence.
- What the device sends back travels as Presentation events, in pieces sealed under the Presentation's key like every other batch.
- `channel-seal-vectors.json` holds `presence`: sealed visitor messages, and a batch of the device's presence events sealed as pieces.

### What a visitor sends

The plaintext of a presence message is a JSON object whose `k` names it:

| `k` | Fields | When |
| --- | --- | --- |
| `hello` | `name`, `following`, `hidden`, `touch` | On joining a running Presentation (a `state` with `presenting` true), whenever one of its fields changes, and every 10 seconds while the Presentation runs |
| `pointer` | `at`, or `null` | When the pointer moves, at most 10 times a second; `null` when it leaves the page or the visitor hides it. Never while `hidden`, and never from a touch screen |
| `ping` | `at` | A click on the replica while following; an Alt-click or the Ping button in the visitor's own copy; a long press on a touch screen. At most one every 2 seconds |
| `where` | `page`, `heading` | A visitor whose Follow is off, when the page or heading they are at changes, at most every 300 ms |

- `name` is the name the visitor chose, at most 60 characters, or `""` for none; the viewer offers the name kept for their Comments.
  `following`, `hidden` (Hide my pointer) and `touch` (a touch screen, no hovering pointer) are booleans.
- `heading` is the heading nearest the top of the visitor's view, found as the bridge finds the person's (at most 200 characters, `""` when there is none); `page` is the path inside the Version of the page they are on (at most 512 characters).
- `at` is `{"page": "<path>", "spot": <spot>, "view": {"x": n, "y": n}}`:
  - `page`: the page of the Version the visitor sees.
  - `spot`: the point under the pointer as a pin protocol spot (`imprint/artifacts/pin.js`), `element` or `point`, never `passage`, taken in the page the visitor sees: the replica's rebuilt page while following, their own copy otherwise.
  - `view`: only while following, the same point in the person's view, in the person's CSS pixels as the replica's scale gives them, each from 0 to 100000.
- A message must fit the relay's 1 KiB: when an element spot's path would make it larger, the viewer takes the spot of the nearest ancestor whose path fits.

### The relay

On a visitor's `/.imprint/present` WebSocket:

| Direction | Frame | Meaning |
| --- | --- | --- |
| relay → visitor | `{"type":"welcome","id":N}` | Sent first on connecting: the number of this connection, by which the device's events name the visitor |
| visitor → relay | `{"type":"presence","data":"<sealed>"}` | One sealed presence message |

- `id` is a random integer from 1 to 2147483647, unique among the link's visitor connections on that instance for as long as the connection lasts.
- The relay closes a visitor's socket with 1009 for a text frame over 1024 bytes, and with 1008 for a binary frame, a frame that is not a JSON object of exactly `type` and `data`, another `type`, a `data` that is not non-empty base64url text, or a frame that finds the visitor's token bucket empty.
  The bucket holds 60 frames and refills 20 a second: a visitor may send up to 60 frames at once, such as after a stall, and 20 a second for as long as it stays.
- While the link is presented, the relay forwards each `presence` to the connection that presents it; while it is not, it drops them.
  Presence is lossy: when 64 KiB of it already wait for the presenting connection, the relay drops a new `presence` rather than wait for a slow device, which would hold up visitors and the Presentation; it keeps a `gone`.
  Both count toward the 16 MiB an instance holds for all presenting connections together, and past that bound a `gone` is dropped too.

On `/_share`:

| Direction | Frame | Meaning |
| --- | --- | --- |
| relay → device | `{"type":"presence","link":"<id>","from":N,"data":"<sealed>"}` | A visitor's sealed presence message, with their connection's `id` |
| relay → device | `{"type":"gone","link":"<id>","from":N}` | A visitor's connection closed while the link was presented, also when a move of the link's home closed it with 1012 and it reconnects under a new `id`; the device drops a `from` it does not know |

- Over several instances, both travel from the link's home to the device's instance as `snapshot` and `visitors` do.
- The device sends the relay nothing new: what it shares goes in its pieces.
- Older sides ignore what they do not know: an older device drops `presence` and `gone`, and an older viewer drops `welcome` and never sends `presence`.

### The device

- It opens each `presence` with the presence key and keeps the message only if it opens, is a JSON object with a known `k` and valid fields, and comes within the limits above; it keeps the first of messages that come faster and drops the rest.
  It names a visitor by the relay's `from`, never by anything inside the message.
  - Each limit counts per visitor within any window of its length: 10 `pointer` within any second, one `ping` within any 2 seconds, one `where` within any 300 ms.
  - A `hello` is kept at most twice within any second: it carries the visitor's whole state and comes again every 10 seconds, so a dropped one is made good by the next.
  - Fields a message does not name are left out, not refused, so a newer viewer's messages still count.
  - A `pointer` with an `at` from a visitor whose latest `hello` says `hidden` or `touch` is dropped, and so is the `where` of a visitor who follows.
- Its roster is per Presentation. A visitor joins with their first valid `hello` and leaves on `gone`, after 30 seconds without a message, or when the Presentation ends. It holds at most the link's visitor cap.
  - The 30 seconds count from the last message the device kept.
  - The link's visitor cap is the relay's `--presentation-visitors`, which the device is not told: it holds 50 visitors, or as many as the relay's latest `visitors` count when that is more, never more than 4096, the most a relay takes.
- It shows a name trimmed, without control characters and cut to 60 characters.
  A visitor without one is `Visitor N`, numbered by the order of their first `hello` in the Presentation, from 1, never reused.
  A name equal to the person's display name, ignoring case, is shown with ` (visitor)` after it.
  - The person's display name is the `name` of the `meta` in the latest key batch the dashboard posted, and before one the `share.presenter_name` setting the dashboard takes it from.
    Invisible format characters, such as a zero-width space, do not keep a name apart from it.
  - A visitor who went quiet and speaks again on the same connection keeps their number.
- It adds the events below to its stream, in batches of their own at most 10 times a second, and appends the current `presence` and `pointers` to every key batch it seals, after the dashboard's events.
  None of them is in what the dashboard posts, so a Demo, which keeps the dashboard's batches, never holds a visitor's presence.
  - A key batch carries both even when nobody is there: `visitors` and `p` are then empty.
  - `pointers` gives `null` for a visitor whose shown pointer left: on `pointer` `null`, a `hello` with `hidden` or `touch`, or their leaving.
  - The `t` of `presence` and `pointers` is when the device sends them, of `ping` when it took the visitor's message, and of `follow` when the person asked.

| `k` | Fields | Meaning |
| --- | --- | --- |
| `presence` | `visitors`: `[{id, name, following, hidden}]`, `t` | Everyone present, on every change and in every key batch |
| `pointers` | `p`: `[{id, at}]`, `t` | The pointers that moved since the last ones sent; `at` is `null` for a pointer that left or was hidden. A key batch carries every pointer shown |
| `ping` | `id`, `at`, `t` | A visitor's ping |
| `follow` | `t` | The person asks everyone who does not follow to follow |

A visitor's `where` and `touch` go to the dashboard alone, never to other visitors.

### Showing presence

- **Nothing of it goes into a page.**
  The dashboard and the viewer draw every visitor's pointer, name and ping in a layer of their own above the frame, never in the Artifact's page, the replica or the visitor's own copy.
  What they send into those frames to find where a spot is carries no name.
- **Where a pointer is drawn.**
  By `view` when the one drawing shows the person's current view (the dashboard, or a visitor who follows) and the sender follows; otherwise by `spot`, when its `page` is the page shown.
  A spot on the page shown but outside the view is a name tag at the edge nearest it; a spot on another page is shown only in the Visitors list.
- **Colours.** A visitor's colour is `id` modulo 8 in this list, the same everywhere: `#e11d48`, `#2563eb`, `#16a34a`, `#d97706`, `#7c3aed`, `#0891b2`, `#db2777`, `#65a30d`.
  The person's pointer keeps the replica's cursor and name label with a **presenting** badge, which no visitor's pointer has.
- **Movement** is smoothed between updates over at most 100 ms. A ping shows as a ripple for 3 seconds.
- **Others' pointers can be switched off** by anyone, the person included; pings still show.
  A visitor never draws their own pointer from the device's events: its `id` is their `welcome`.
- **Follow requests.** `follow` shows every visitor who does not follow a banner with a one-click Follow; it never turns Follow on by itself.

### The dashboard's additions

| Request | Answer |
| --- | --- |
| `GET …/present/events` | Also `{"type":"presence","visitors":[{id, name, following, hidden, touch, where}]}` on each change (`where` is `{page, heading}` or `null`), `{"type":"pointers","p":[{id, at}]}` at most 10 times a second, and `{"type":"ping","id":N,"at":{…}}` |
| `POST /api/artifacts/{artifact}/links/{link}/present/follow` | 204, after which the device adds a `follow` event; 409 when the link is not being presented; 429 within 5 seconds of the last one |

The stream's `presence`, `pointers` and `ping` go out when the device sends its own batch to visitors, at most 10 times a second.
Once any visitor has joined the Presentation, a stream that opens starts with the current `presence` and, when any pointer is shown, `pointers`, after the `visitors` count, so a dashboard that opens its stream again knows who is there.
The 5 seconds of `follow` count from the last request answered 204.

**Go to** is the dashboard's own: for a visitor whose `where.page` is another page of the Version, the dashboard opens that page in its frame, and the visitors who follow come along; then it scrolls the visitor's spot into view.
The messages the dashboard and the viewer exchange with their frames for presence (finding a spot's place, the visitor's pointer in their own copy and the replica) are documented with the bridge in *The presented page* and with the replica in *The visitor's replica* by the parts that add them.
