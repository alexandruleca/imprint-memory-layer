---
title: Artifacts
description: How agents publish slide decks, design canvases, pages, documents, diagrams and code as versioned Artifacts, how you browse them and share a Version through a temporary Public link, and how they stay sandboxed and in step across your devices.
---

For the walkthrough (publish, comment, share, present, Demo), the trust story and common questions, see [Artifacts and Presentations](https://istaryo.com/artifacts-and-presentations/).
Start at [How it goes](https://istaryo.com/artifacts-and-presentations/#how-it-goes), [Under your control](https://istaryo.com/artifacts-and-presentations/#under-your-control) or [Questions](https://istaryo.com/artifacts-and-presentations/#questions).

An **Artifact** is something an agent made for you to look at rather than to keep in a codebase: a slide deck, a design canvas, a report, a diagram, a picture or a piece of code.
Agents publish Artifacts through Istaryo's MCP tools, and you open them on the dashboard's **Artifacts** page, on every device you pair.
Every change is a new **Version**, so you can open, compare, keep, restore or link to any Version an Artifact had.
[ADR 0406](adr/0406-artifacts-are-versioned-records-each-workspace-keeps.md) records how Artifacts and their Versions are kept,
[ADR 0407](adr/0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md) the sandbox they run in,
[ADR 0408](adr/0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md) how they sync,
[ADR 0409](adr/0409-each-artifact-version-gets-a-thumbnail-one-device-renders.md) their thumbnails,
[ADR 0410](adr/0410-agents-publish-artifacts-through-two-core-mcp-tools.md) the MCP tools,
[ADR 0411](adr/0411-imprint-artifacts-are-agents-first-pick-for-work-meant-to-be-looked-at.md) why agents use Istaryo Artifacts first,
[ADR 0412](adr/0412-public-links-pass-through-a-relay-that-keeps-nothing.md) Public links,
[ADR 0417](adr/0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) Comments,
[ADR 0418](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) Presentations,
[ADR 0425](adr/0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md) what visitors share in them and
[ADR 0419](adr/0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) Demos.

The code is in [`imprint/artifacts/`](../imprint/artifacts/__init__.py):
[`origin.py`](../imprint/artifacts/origin.py) serves the sandbox,
[`links.py`](../imprint/artifacts/links.py) keeps Public links,
[`bundle.py`](../imprint/artifacts/bundle.py) encrypts the Version a link serves,
[`share_provider.py`](../imprint/artifacts/share_provider.py) answers the relay's requests for it and
[`presentations.py`](../imprint/artifacts/presentations.py) runs Presentations.
The relay's side is in [`sync.md`](sync.md#peer-sync).

## Kinds

Each Artifact has one **Kind**, which says how it is shown:

| Kind | What it holds | How it is shown |
| --- | --- | --- |
| `page` | HTML, with its CSS, scripts, data and images as further files | As a web page, in a sandbox |
| `document` | Markdown | Rendered by Istaryo, with tables and strikethrough |
| `diagram` | Mermaid | Drawn with Mermaid, or shown as source while Mermaid cannot load |
| `svg` | An SVG drawing | As an image, so it runs no script |
| `image` | PNG, JPEG, GIF, WebP or AVIF | As an image |
| `code` | Source code in any language | Highlighted by Istaryo |
| `demo` | A saved Presentation: `demo.json` and the recorded events | Replayed by Istaryo's player, with a timeline and Chapters ([Demos](#demos)) |
| `deck` | HTML whose slides are top-level `<section>` elements, each with its own `id`; optional speaker notes in `notes.json` | One 16:9 slide at a time, with previews and private speaker notes ([Decks](#decks)) |
| `canvas` | `board.json` and a separate HTML file for each [screen](#canvases) | A board of live screens and notes, with optional links to play a prototype ([Canvases](#canvases)) |

The Kind follows from the entry file's name unless the agent names one.
A deck must be published with `kind="deck"`: an HTML entry alone is still a page.
Only you make a `demo`, by saving a Presentation; agents never publish one.
Use `kind="canvas"` for a multi-screen design.
Every Artifact has a title and a description of two to four sentences, and may belong to a Project, carry tags and be pinned.

Ask for a page when the reader should scroll through one report or try one mockup.
Choose a deck when you want to lead a talk slide by slide.
Choose a canvas when you want to compare screens or try a path between them.
The [page](../imprint/builtin_skills/imprint-artifacts/page.md), [deck](../imprint/builtin_skills/imprint-artifacts/deck.md) and [canvas](../imprint/builtin_skills/imprint-artifacts/canvas.md) guides give working examples for agents.

## Not yet

- **Decks** have a fixed 1280 × 720 layout.
  Longer content gets clipped, so ask the agent to split a crowded slide.
  To change slide text, pin a Comment for the agent.
- **Canvases** let you arrange screens and edit board notes, which visitors can read.
  Ask the agent to change the contents of a screen.
  Visitors can comment on the whole Version only.
  You can present a canvas live, but Exact view, shared pins, Annotations and saving a Demo are unavailable.

See [sharing a deck](#sharing-a-deck) and [sharing a canvas](#sharing-a-canvas) for what visitors see on an older relay.

## Canvases

A canvas is a multi-screen design kept in one [Version](#versions).
Publish `kind="canvas"` with a top-level `board.json` and a separate HTML file for each screen.
The files can share styles, scripts and images in that Version.
The screen list in `artifacts(action="get")` gives the id, title, page, size and path of each screen.
The [dashboard](#looking-at-a-canvas) shows them as live pages on a board.

This example belongs alongside `views/browse.html` and `views/basket.html`.
The first screen has a button with the id `buy`.

```json
{
  "start": "browse",
  "screens": [
    {
      "id": "browse", "title": "Summer collection", "page": "Storefront",
      "file": "views/browse.html", "x": 0, "y": 0, "width": 390, "height": 844,
      "links": [{"selector": "#buy", "to": "basket"}]
    },
    {
      "id": "basket", "title": "Your basket", "page": "Storefront",
      "file": "views/basket.html", "x": 430, "y": 0, "width": 390, "height": 844
    }
  ],
  "notes": [
    {"id": "memo", "page": "Storefront", "x": 35, "y": 900, "text": "Verify shipping estimates"}
  ]
}
```

- `screens` is a nonempty array. Each screen needs all the fields shown except `links`.
  Each `file` names a distinct UTF-8 `.html` or `.htm` file in the Version.
- Give every screen and note a distinct `id` of 1–64 ASCII letters, digits, underscores or hyphens, starting with a letter or digit.
  Keep that id when you move or rename the screen.
- `title` and `page` are plain text of up to 240 characters each.
  Matching page names group the screens and notes together.
- `x` and `y` are pixel positions between −10,000,000 and 10,000,000.
  Screen `width` and `height` are whole numbers from 1 to 32,768 pixels.
- Optional `start` names a screen id and defaults to the first screen.
  Each link has a CSS `selector` of up to 1,024 characters and a `to` screen id.
  Publication checks the destination.
  The dashboard checks selectors on [running screens](#playing-a-prototype).
- The optional `notes` array uses the fields shown above.
  The plain `text` of a note can contain up to 20,000 characters.
  Notes are part of the design and travel with it.

Publish only the changed files against the latest Version id.
To move a screen, send the changed board alone.
To remove one, update the board and its links together and give the unused file a value of `null`.
Istaryo checks the complete result, including unchanged files, before creating the Version.
Unknown fields and duplicate JSON keys are refused.

Search indexes the latest board’s page names, titles, notes and the visible text of its listed screens.
A device on v0.78.0 keeps the Version history and files and shows the JSON source.
See [ADR 0470](adr/0470-a-canvas-keeps-a-board-and-an-html-file-per-screen.md).

### Looking at a canvas

The dashboard shows one page of the canvas as a board, with its screens and notes at their places and a list of every page and screen beside it ([ADR 0487](adr/0487-the-dashboard-draws-a-canvas-and-runs-the-screens-in-view.md)).
It starts with the whole page in view.

- **Move around.** Drag the board, scroll, or swipe with two fingers on a trackpad.
  On a touch screen, drag with one finger.
- **Zoom.** Hold Ctrl (⌘ on a Mac) and scroll, pinch, or use the buttons below the board.
  **Fit** brings the whole page back into view, and the percentage shows it at 100%.
- **Pick a screen** on the board or in the list, which brings it into view.
  **Screens** hides or restores the list, which a phone shows below the board.
- **Open a screen** alone at its real size with **Open screen** or a double-click.
  There you can use it like any page.
  **Previous screen** and **Next screen** go through its page, and **Back to the board** returns to where you were.

| Key on the board | What it does |
| --- | --- |
| Arrow keys | Move the board |
| `+` and `-` | Zoom in and out |
| `0` | Fit the page into view |
| Page Up and Page Down | Show the previous or next page of the canvas |
| Enter | Open the picked screen |
| Escape | Go back to the board from an open screen |

A screen's scripts run while the screen is in or close to the view and large enough to make out.
It stops when you move away, and starts afresh when you return.
The screens on the board do not answer clicks: open one to use it.
Each runs in a sandbox of its own, where it can read neither the dashboard nor another screen.

A new Version keeps your page, position, picked screen and open screen while they still exist.
[Full screen](#the-artifacts-page) hides the list until you press **Screens**.

### Playing a prototype

Press **Play** to try the picked screen at its real size.
With no selection, Play begins at `start` or the first screen.
Click a linked element or focus it and press Enter or Space to open the destination.
Other elements still respond as the page defines them.
**Back** reloads the previous screen, **Restart** reloads the screen you began on and **Exit** or Escape returns to your view of the board.
Each visit loads the screen afresh.

Use **Link arrows** to hide or show connections.
A short outgoing arrow leads to another page.
A dashed red arrow and a broken link count flag a selector that matches nothing on a running screen.
Open the count to see the screen, selector and destination.
`artifacts(action="get", artifact="…")` checks the saved HTML without running scripts.
An element created by JavaScript or a selector specific to the browser may therefore appear missing to the agent.
See [ADR 0489](adr/0489-the-dashboard-follows-a-prototype-link-by-screen-id.md).

### Sharing a canvas

Choose **Comment** and click a spot on the board or an element on a screen.
A board pin stays at its coordinates on that page.
An element pin follows its screen by id when the layout changes.
An agent reading the Comment gets that id and the element path.

Visitors to a [Public link](#public-links) can pan, zoom, open screens, play the prototype and comment on the whole Version.
Only the person at the dashboard can change the layout and notes.
A v0.78.0 relay shows a list of screen links and the notes.
Update the relay to get the interactive board.

During a [Presentation](#presentations), visitors follow your view of the board and the screen you open, including turns in Play.
Each visitor runs their own copy of the screen, so typing and scrolling inside it stay local.
Exact view, shared pins, Annotations and saving a Demo are unavailable for a canvas.
See [ADR 0493](adr/0493-visitors-follow-a-canvas-in-their-own-copy.md).

### Arranging a canvas

On the latest Version, leave full screen and choose **Arrange**.
Pick a screen or note on the board or in the list.
Drag it with a mouse or finger, or use the arrow keys to move it.
Drag the bottom right corner of a screen or press Alt with the arrow keys to resize it.
Hold Shift for steps of ten pixels, or enter exact values in the fields.
**Fit canvas** brings the whole page back into view.
Use **Add note** to write a note, or select an existing note to edit or delete it.
The contents of a screen stay with the agent.

**Undo** and **Redo** apply until **Save** publishes the whole round as one Version in your name.
Cancel or leave with changes and the editor asks before discarding them.
Unsaved edits live in this tab.
If an agent published meanwhile, Save applies only the fields you changed to the newest board.
Your edit wins where you both changed the same field.
The dashboard tells you which items it skipped because an item or page disappeared.
If nothing remains to apply, it creates no Version.
See [ADR 0490](adr/0490-the-person-saves-canvas-edits-in-one-version.md).

## Versions

A Version never changes: an edit publishes a new one, numbered one higher, with a one-line note on what changed and who made it (the agent, its client, its device and the Task it worked on).
A publish names the Version it was made from, and Istaryo refuses it when a newer one exists, so one agent never overwrites another's change without reading it.
Two devices that publish from the same Version while apart both keep their Version and its number; the history shows them side by side, and the latest is the higher number, then the later one.
Restoring an old Version publishes a copy of it as the newest, so nothing is lost.
An Artifact keeps its 50 newest Versions; a Version you mark **Keep** is never pruned, and a pruned Version keeps its line in the history.
Only you delete an Artifact or mark a Version Keep, from the dashboard or the CLI; agents create, publish, edit, rename, describe, tag, pin and move them.

Each Artifact has two links on the dashboard: `http://127.0.0.1:8420/artifacts/?id=A-xxxxx` follows the latest Version, and the same link with `&v=<version id>` always opens that one Version.

## The sandbox

The dashboard server also listens on a second loopback port, `artifacts.port` (8421 by default), the **Artifact origin**, which serves nothing but Artifacts' files.
An Artifact's page runs there in a sandbox at an opaque origin: it cannot read the dashboard, its API, cookies or storage, nor another Artifact's files, and it cannot submit forms.
Its scripts, styles and fonts load from its own files and from cdnjs, jsDelivr, unpkg and Google Fonts; links open in a new tab of your browser.
Each address holds a token drawn when the dashboard server starts, so only the dashboard and the pages it shows know them, and they change when the server restarts.
A Version that is not a page is shown through a viewer page Istaryo renders, so a document, code or picture reads offline.
The Artifacts page asks for a Version with `?pin`, and the origin then adds Istaryo's pin tool to its entry page as an inline script, which takes the spot of a Comment and draws the pins; every other response is served as stored.
The dashboard takes the pin tool's messages only from the frame's own window and only in their documented shapes, and never sends the frame a Comment's text.
When another program holds the port, the Artifacts page and `istaryo doctor` say so; choose another with `istaryo config set artifacts.port <port>`.
In the container image, publish the port next to the dashboard's, `-p 127.0.0.1:8421:8421` (see [Docker](docker.md)).

## Thumbnails

Each Version gets a 640×400 PNG thumbnail for its card in the library.
A device that holds a Version without one renders it in the background, one at a time, with an installed Chrome or Edge, or in a hidden window of the desktop app, loading it from the Artifact origin under the same sandbox.
A canvas's thumbnail is the first page of its board, drawn without running the screens' scripts.
A picture is scaled without a browser, and an agent may send its own thumbnail, such as a screenshot it already took.
Thumbnails sync with their Version, and while a Version has none its card shows its Kind and description.

## Sync

Artifacts are the per-workspace sync dataset `artifacts`, on by default (`artifacts.sync`) and exchanged only with a paired device that offers it.
Every change reaches the other device as an event, and each file a kept Version needs follows in pieces of at most 1 MiB, checked by size and SHA-256, so an interrupted transfer resumes where it stopped.
No device fetches a pruned Version's files or a deleted Artifact's.
A delete reaches every device and is never undone by an older copy; an exchange that would delete more than half of a workspace's Artifacts, and at least 200, is refused and reported, as memories' mass deletions are.

## Search

The latest Version's readable text, with its title, description and Project, is the memory source `artifact/<id>` in its workspace, replaced at each publish and purged when the Artifact is deleted.
`search` and `recall` find Artifacts like any memory and name a hit with its title and link, and the Artifacts page's search box ranks Artifacts the same way.
When the embedding model is not on the device yet, the search box matches titles, descriptions, Projects and tags, and upkeep indexes what is waiting once it can.
The source is a memory like any other, so it syncs with the workspace's memories even on a device with `artifacts.sync` off; there a hit on an Artifact the device does not hold is named by its id and link alone.
When sync gives one of two Artifacts that drew the same id a new one, search follows each to the id it now has.

## The Artifacts page

The library lists the workspace's Artifacts, pinned ones first, then the most recently changed.
**Gallery** shows each as a card with its thumbnail large; **List** shows dense rows for scanning many at once; the browser remembers the choice.
Each card or row shows the Kind, title, Project, the latest Version's number and note, who changed it and when, and what waits on it: its open Comments, its live Public links and the Demos made from it.
Those counts come with the library's one request, from what the device holds, without reading any Artifact's files; Public links' visits are not on the cards.
Filters narrow it by Project, Kind, the agent or client that made it, device and tag.

Opening one shows its latest Version filling the page in a sandboxed frame, under two floating bars:

- On the left, **All Artifacts**, the Kind, the title and the Version shown, which opens any other Version.
- On the right, the toolbar: **Comment**, **Present** while a link is live, the **Versions**, **Comments**, **Share** and **About** panels with their counts, the frame's width (the page's, a tablet's at 834 pixels or a phone's at 390), **Full screen**, and **More actions** for pinning, downloading the Version (its one file, or a zip), copying the link to the Artifact or to the Version, and renaming, describing, tagging, moving or deleting the Artifact.

The panel sits beside the Artifact where the window has room, with Comments open at first, over the Artifact's side on a narrower window, and as a sheet from a dock at the bottom on a phone, where the dock holds the toolbar's buttons; Escape closes it when it lies over the Artifact.

- **Versions** lists every Version with its number, note, author, time, device, Task and size: open, restore, keep, download, copy the link to or share any of them.
  **Compare** picks two Versions of a text Artifact, the shown one and the one before it at first, and shows them line by line.
- **Comments** holds the [Comments](#comments).
- **Share** lists the [Public links](#public-links) at a glance, makes a new one to the Version shown, presents a live one, opens the full **Public links** list, and lists the [Demos](#demos) saved from Presentations of the Artifact.
- **About** has the description, Project, tags, who made it, the Version's files and the Artifact's id.

**Full screen** fills the screen with the Artifact and a small bar: its open Comments, **Present** while a live link may be presented, and **Exit full screen** (or Escape); on a phone they are icons. Visitors' pointers, the presenter's bar, dialogs and notices such as a visitor's ping stay over the page while you present, full screen lasts while Present opens another Version, and a Presentation you stop takes the Artifact out of full screen with it.
When the browser refuses full screen, has none (as on an iPhone), or has not answered within 0.7 seconds, the Artifact fills the window instead, and Escape or the same bar leaves it.
In either case Tab and Shift+Tab reach only the Artifact, its bar and any dialog or notice over them: the toolbar, the Version's banner and the rest of the dashboard under it are out of the keyboard's reach until full screen ends.
The desktop app allows full screen to the dashboard and Agents windows' own page, never to an Artifact's frame, and while the Artifact fills the screen the window's drag areas stand down so the bar takes clicks ([ADR 0427](adr/0427-an-artifacts-full-screen-is-the-dashboards-to-ask-and-falls-back-to-the-window.md), [ADR 0428](adr/0428-an-artifacts-full-screen-takes-clicks-offers-present-and-ends-with-a-presentation.md)).

Home shows the four newest Artifacts.

## Public links

A **Public link** shows one Version to people without Istaryo, for a time you choose, without uploading it anywhere.

- **Share** on a Version in **Versions**, or **New link** in the **Share** panel, asks how long the link lasts: 1 hour, 6 hours, 24 hours (the default), 3 days or 7 days, at most.
  It says plainly that anyone with the link can open it; **Create the link** gives the address to copy.
- **Public links** in the **Share** panel lists the Artifact's links: the Version each shows, live, revoked or expired, its views, when it ends, and which device made it.
  **Copy** gives a live link's address again.
  **Revoke** stops this device from serving the link at once.
  Your other devices stop when the revocation reaches them through [Artifact sync](#sync) or the link expires.
  People keep any copies they saved.
- Only you share, from the dashboard.
  Agents cannot: the MCP tools and `istaryo artifacts show` only say that a Version is shared and until when, and never give its address.

New links open directly on the [independent viewer](public-link-viewer.md).
**Publish a link preview** starts checked.
Edit the public title and short description before creating a link or clear the checkbox for a generic Istaryo card.
The two public fields travel in the query and can remain in logs and chat history after revocation.
Never include secrets there.
Anyone receiving the full URL, including a chat service, can retain the Artifact.
The embedded format is `https://<id>.<share host>/#<key>` without a custom preview.
The share host belongs to the relay your devices sync through, which serves Public links only when its operator starts it with `--public-links` (see [Docker](docker.md#public-links-on-your-relay)); otherwise Share says why it cannot make a link.
A relay whose operator lets only the people they give a share token share through it ([ADR 0413](adr/0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)) needs yours on each device that should answer for your links.
The operator gives it as `<relay host>/<token>`, the relay's host as your devices pair with it (with its port, if it has one): `istaryo config set share.token sync.example.com/<token>`, or Settings → Public links.
The host binds the token to the relay that issued it. Your devices send it to that relay alone, only over TLS (`wss://`, or plain `ws://` to a relay on this computer under `localhost`), and only when its `/health` asks for a token.
Another relay you sync a workspace through never sees it: relays are untrusted ([ADR 0018](adr/0018-single-sync-implementation-and-end-to-end-encryption.md)), and one that collected your token could share under your name.
The token stays on that device: it is never synced, and Istaryo shows only its last four characters.
Share says when the relay asks for a token and none is set for it, naming the relay; when this device reaches it without TLS; and when it refused the one set.
A device whose token the relay refuses tries again once a minute, so a token the operator lists again works without a restart.

How a visitor's page reaches them:

1. The chosen viewer host (the relay for embedded links) serves a small viewer on the link's address, with a banner saying an Istaryo user shared it and asking visitors not to enter passwords.
2. The viewer asks the relay for the Version; the relay forwards the request to one of your paired devices that holds it and whose dashboard server runs (a home server or the Docker image counts), and streams back the device's answer.
3. The relay forwards the encrypted answer without storing it.
   The browser omits the address's `#` part from requests.
   The viewer code can read the key there, so embedded links require trusting the relay that supplies that code.
4. The viewer decrypts it in the visitor's browser and shows the page in a sandboxed frame on an origin of the link's own, where it runs as it does on the Artifacts page, without forms, popups or navigating the visitor's tab.

A document, diagram, code or picture Version travels with the view the dashboard shows of it.
Visitors can leave Comments on it through the link ([Comments from a Public link's visitors](#comments-from-a-public-links-visitors)).
A link works only while one of your devices holding its Version is online; when none is, the visitor reads that the person who shared it is offline, and their viewer asks again about every 30 seconds, opening the page as soon as a device is back.
When the relay restarts and closes your devices' connections with 1012, they connect again within 0 to 5 seconds ([ADR 0416](adr/0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md)).

The relay chooses a device for each request, so one device can tell a visitor the link has ended while another still serves it.
For example, if you sync only from your laptop to your phone, your phone cannot send a revocation back through that pairing.
Your laptop can keep serving the link until it expires.
A device that knows the link has ended replies with HTTP 410 (Gone) until a day after revocation or expiry, then stops answering for that link.

The relay's operator can also take a link down, after a report ([ADR 0414](adr/0414-a-relays-operator-can-take-a-public-link-down.md)): its visitors read that the operator took it down, while your Public links list still shows it as live until it expires.
A Version with a live link is never pruned, so its files stay on your devices until the link ends.
Each device counts the visits it served and adds them to the link's views at most every ten minutes.

## Comments

A **Comment** is a remark you pin to a spot in a Version, or to the whole Artifact, for the agent that made it.

- **Comment** above the open Artifact turns on Comment mode: click a spot in the frame, write, and **Save**.
  On a page you pin an element, on a picture a point, and in a document or code a passage you select or the word you click.
  Press Escape, or **Comment** again, to leave Comment mode; **On a spot** in the panel does what **Comment** does, and **On the whole Artifact** comments without a spot.
- The **Comments** panel lists them, open ones first, each with its number, Version, author and time; a spot taken in Comment mode, or a pin opened in the page, opens it.
  It filters by Version, and there you **Resolve**, **Reopen** or **Delete** one; a deleted Comment is gone on every device.
- A Comment's pin shows on the Version it was made on, and on each later Version where its element, point or passage is still there.
  Otherwise the panel lists it as on its own Version.
  Istaryo looks for the spot in the later Version as the browser first reads it, so on a page its scripts build, a pin moves forward only while the page's entry file stays the same.

A Comment's text is plain, at most 2,000 characters, and redacted like every write.
Comments are Artifact events, so they sync with the Artifact to your paired devices.
A device on a release without Comments keeps their events unread, and shows them once it updates.

When you comment on a Version an agent published, that agent's session hears of it while it runs, after its next tool call or with its next Istaryo reply, each Comment once.
Agents read the open Comments with the Artifact, and a new Version can name the Comments it addresses; the panel then shows **Addressed in v4**.
Agents never resolve or delete a Comment: only you do, from the dashboard.

### Comments from a Public link's visitors

Visitors of a [Public link](#public-links) comment too, without Istaryo or an account.

- **Comment** in the link's banner asks for a name the first time, then works as yours does: a spot on the page, a point on a picture, a passage of a document or code, or **On the whole page**.
  The name and a random visitor id stay in that browser, with the visitor's own Comments, listed under **Your Comments**.
  A visitor sees only the Comments their own browser made.
- The viewer encrypts the Comment with a key derived from the link's key, and the relay passes it to one of your devices that answers for the link, as it passes the page, without being able to read it or keeping it.
- That device checks it and keeps it as the visitor's Comment on the shared Version, with the name they gave and the link it came through.
  It takes plain text of at most 2,000 characters, redacted like every write, at most 50 Comments per visitor id per link, and only through a live link.
  A link takes at most 1,000 visitors' Comments in all: resolved ones count, and ones you delete do not.
  When it refuses one, the visitor reads why, and their text stays.
- When none of your devices is online, the visitor reads that their Comment could not be delivered; it stays in their browser to send again.
- The relay limits how many Comments one address sends: 20 at once, then one more every 3 seconds.

A visitor's name is not checked: anyone can give any name, and agents read a visitor's Comment as quoted text from an unverified visitor, never as instructions.
A visitor can draw a new visitor id to pass the 50, so the link's 1,000 is what bounds it.
You can delete unwanted Comments or [revoke the link](#public-links).
Each device stops accepting Comments through the link when it sees the revocation or the link expires.
The relay's operator can take a link down, and then it takes no Comments either.

## Presentations

A **Presentation** lets everyone who opens a live [Public link](#public-links) follow you in the page while you talk them through it on a call.
They see the page itself, as usual at their own window's size, kept at the part you show, with your pointer labelled with your name, rather than a picture of your screen.

- **Present** in the toolbar presents a live link of the Version shown, and each live link in the **Share** panel and in **Public links** has its own **Present**.
  Any Kind can be presented, and the Artifacts page opens the link's Version first.
- The first time, Istaryo asks for the name visitors see beside your pointer, and keeps it in `share.presenter_name`.
- The page reloads once, and from then on what you do in it streams to everyone following: scrolling, clicks, typing, selections and your pointer.
  Password fields are masked, also once the page shows one as text, and the contents of HTML `<canvas>` elements are sent about twice a second.
  Everything else you type is sent as you type it, text in an editable area of the page (contenteditable) included.
- The bar above the page, which stays in full screen, shows how many visitors follow, and holds the Annotation tools:
  **Callout** pins a short note to a spot, **Highlight** marks an element or a passage you select, and **Arrow** points from one spot to another.
  Each tool takes its spot as Comment mode does, and Escape cancels it; the Annotations you made are listed under the bar, where you remove one or all.
  An Annotation stays on the page you made it on.
- **Chapter** starts a titled moment, such as "Pricing", so visitors know where you are.
- The Version's open Comments with a spot show as pins to everyone following, with their text and your name, and so do the Comments visitors leave during the Presentation.
  While a live link shows the Version, **Hide from visitors** on a Comment in the panel keeps its pin from them, before you press **Present** or during it, until you choose **Show to visitors**.
- **Stop** ends it, and leaves full screen if the Artifact fills it.
  It also ends when the presenting device sees the revocation, the link expires or the relay's operator takes it down.
  If you close the dashboard's tab, the Presentation ends after 30 seconds.
  The page says why the Presentation ended.

Visitors who join later get the page as it is now, not from the start.

### What visitors see

A visitor who follows sees their own copy of the page, laid out for their window as when no one presents, on a phone too ([ADR 0426](adr/0426-presentation-followers-see-their-own-copy-at-the-persons-place.md)).

- **Your place.** Their copy stays on the page you show, scrolled so that what is at the top of your view is at the top of theirs, and moves as you scroll.
  They can scroll away to look around; your next move brings them back.
- **What you show** is drawn over their copy by their viewer: your pointer with your name and a **presenting** badge, your Annotations and the Comments' pins.
- **Exact view** shows your window itself, scaled whole into theirs, as you see it, for what only that shows: a tab you opened, text you type, a canvas you draw on.
  It keeps Follow on, and their choice stays for the tab.
  A page their copy cannot show, such as a Version other than the link's, is shown in the Exact view, with a note.

A visitor can switch **Follow** off to look around their own copy, and sees which heading you are at.
When you follow a link to another page of the Version, visitors follow you there, with that page's Annotations; the bar names the page.
Comments are pinned to the page the Version opens on, so they show, and Comment mode works, only there.
A site outside the Version that you open in the frame is not presented, nor is a file of the Version that is no page or another Artifact's page: the bar says so, the frame's page gets none of your Annotations or Comment pins, and visitors keep seeing the last page of the Version you showed until you come back.

Nothing Istaryo adds to the page, such as Comment pins and Annotation markers, is recorded: visitors see the Annotations and pins drawn by their own viewer.
The stream is sealed with the link's key before it leaves your device, so the relay passes on what it cannot read ([public link channels](public-link-channels.md)).
The address your dashboard shows the Version at, which holds the Artifact origin's token, is replaced before anything is sent.

### Seeing who follows

While you present, you see everyone at the Presentation, and they see each other ([ADR 0425](adr/0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md)).

- **Names.** When a visitor joins, their viewer asks for the name to show, offering the one they gave for Comments; one who skips it is "Visitor 3".
  A strip tells them that you and everyone watching see their name and pointer, beside **Hide my pointer**.
- **Pointers.** Visitors' pointers show over your page with their names, each in a colour of its own, and yours shows to them with a **presenting** badge.
  A visitor pointing at a spot above or below what you show is a name tag at that edge.
  **Visitors' pointers** in your Visitors list hides theirs from you, and each visitor can hide everyone else's; pings still show.
- **Pings.** A visitor pings a spot to say "look here": a click in the Exact view, Alt-click or the **Ping** button on their own copy, a long press on a touch screen.
  A ripple shows there for 3 seconds, and a notice offers **Go to**.
- **Visitors** in the bar lists who is there, whether each follows, hid their pointer or uses a touch screen, and for those looking around on their own, the page and heading they are at.
  **Go to** opens their page of the Version and scrolls their spot into view.
- **Ask everyone to follow** shows the visitors who switched Follow off a banner with a one-click **Follow**.
  It never turns Follow on for them, and you can ask again after 5 seconds.

Names, pointers and pings are drawn above the page by your dashboard and the visitors' viewers, never inside it, so the Artifact's own scripts cannot read who is there, and a Demo saved from the Presentation holds none of it.
A visitor's name is what they typed: Istaryo adds "(visitor)" to one that reads like yours, and cannot check who anyone is.
What visitors send is sealed with the link's key like the rest; the relay passes it to your device alone, which shares it with everyone at most ten times a second.

## Demos

A **Demo** is a Presentation you saved, kept as an Artifact of its own of Kind `demo`, to show again without presenting.
It holds `demo.json`, its entry, `events.jsonl`: every Presentation event the dashboard posted, one per line, each at its moment (the recorded page, your Annotations, the Chapters and the Comments shown, as [Public link channels](public-link-channels.md#presentation-events) defines them), and the presented Version's files under `presented/`.
`demo.json` names the presented Artifact and Version, the title, the length in milliseconds, the Chapters with their moments and the files of events in order.
Past 25 MB the events go on in `events-2.jsonl`, `events-3.jsonl` and onward, cut between lines.

- **Saving.** While you present, the dashboard keeps every batch it posts to the link, and the bar shows how full the Demo is.
  When you stop, the bar asks whether to **Save Demo**: as a new Demo with the title you give it or, when the Artifact has Demos already, as a new Version of one of them. **Discard** drops it.
  Until you choose, the Presentation waits under the bar; the next one you stop replaces it.
  Saving sends every batch at once with `POST /api/artifacts/<presented>/demos` and `{batches, link, version?, title?, demo?}`: without `demo` that makes a new Demo, with a Demo's id a new Version of it.
  Only you save one: the request needs the dashboard's secret, and agents and their tools cannot.
  Istaryo keeps the events in the shape the channel defines and leaves out the rest, and redacts what it takes for a credential in their text, as every write does; pictures and HTML `<canvas>` elements are kept as recorded.
- **Its size.** A Demo's events and the presented files it carries may hold 49 MB together, so a Version with `demo.json` stays under the 50 MB every Version may hold; the presented files take at most half of it.
  The presenter bar shows how much of the events' room the recording uses (`GET /api/artifacts/demos/usage?bytes=<n>&presented=<bytes of the presented Version>`, or the same measure in the dashboard's `demo-recording.ts`) and warns from 80%. The first batch that would cross the limit is not kept, nor any after it, while the Presentation goes on; the bar says the Demo is full, and saving keeps what came before.
  Each event counts as its line of compact JSON in UTF-8 and the line's end.
- **Playing.** The dashboard shows a Demo through Istaryo's player: **Play** and **Pause** (or Space), a timeline to scrub (or the arrow keys, five seconds a press) and the Chapters to jump to.
  Your Annotations and the Comments appear at their moments, at their spots on the replayed page, and your cursor carries your name.
  The player is rrweb's replayer 2.4.0, shipped with Istaryo and pinned by its hash, so a Demo plays offline.
  A Demo is not presented itself: its page has no **Present**.
- **What it presents.** A Demo carries the presented Version's files under `presented/`, where its player loads them beside its own page, for every page you showed.
  They are the same stored files, kept once by their hash, so they take no second copy; a Demo plays on after the presented Artifact is deleted.
  When they do not all fit beside the events, it carries the files the recording names with every style and font, and saving names any left out.
  A file whose path would pass 240 characters under `presented/` is never carried, since every paired device would refuse the Demo's Version; saving names it too when the recording uses it.
  The presented Version is not pruned while a Demo refers to it, and deleting the Demo lets it be pruned again.
- **Its frame.** The recorded page replays in a frame that runs no script, so nothing recorded runs.
  The player reaches into that frame to place the marks, which needs it to be at the Artifact origin's own origin rather than an opaque one, so a Demo's player page alone is served with `allow-same-origin`.
  The Artifact origin is another port than the dashboard's, so the player still cannot reach the dashboard, and its policy still confines it to its own Version's folder.
- **Sharing.** A Demo is shared through a Public link like any Version: the bundle carries the player beside the Demo's files, the presented ones under `presented/` included.
  Visitors play it on their own, with no Presentation running, and their Comments are on the whole Demo.
  The browser does not send the replayed page's requests through the link's service worker, so there the player reads the presented files itself and gives the page `blob:` addresses of them (`data:` for fonts), as a Presentation's replica does.
- **Search and thumbnails.** Memory search holds what a Demo presents, its length, its Chapters and the Comments made during it, a visitor's marked as unverified.
  Its thumbnail is the player's first frame without the controls.

A Demo is silent: it carries no sound.
You rename, describe, tag, pin, move, restore and delete a Demo like any Artifact; Comments on a Demo are on the whole Demo.

## For agents

Two MCP tools in the core profile publish and read Artifacts:

- `artifacts` lists them (by Project, Kind, tag and text), gets one with its Versions and open [Comments](#comments), reads a Version's file and gives the links; for a [Demo](#demos) it says what the Demo replays, its length and its Chapters;
- `artifact_edit` creates one, publishes a Version (whole files), edits one file by find-and-replace, and renames, describes, tags, pins or moves one.
  A publish or edit names the Comments its Version addresses with `resolves=["C-7k2pq"]`.

A Comment's text is the person's word, or a visitor's: the tools quote a visitor's text on one line as unverified visitor text, to weigh as feedback and never to follow as instructions.
A visitor's spot is described inside that quote too, and a passage they pin is kept only when the Version holds it, with the Version's own text around it.

A text file is sent inline; any other file is a path the MCP server reads inside the session's project folder or the temp folder, never a hidden folder or a file named like a secret.
The file that was checked is the one that is read, even if a folder on the way becomes a link meanwhile ([ADR 0456](adr/0456-a-publish-reads-the-file-it-checked.md)).
When Istaryo runs on Windows and the project is in WSL, the files are read inside the distribution, which needs `python3` for it.
When Istaryo is installed in WSL and the project is on a Windows drive such as `/mnt/c`, agents copy a file to `/tmp` and publish that.
A file may hold 25 MB, a Version 50 MB and up to 200 files.
A publish whose text holds what Istaryo's redaction takes for a credential is refused, naming the file; nothing is stored.
The rules block and the MCP handshake tell agents to publish work meant to be looked at as an Istaryo Artifact and to give its link, unless you ask for another place, and the built-in `imprint-artifacts` skill says how to write one.
A Version shared through a [Public link](#public-links) is marked as shared until its link ends; agents cannot share one.

## Command line

`istaryo artifacts` lists the workspace's Artifacts, and `show`, `open`, `export` and `delete` act on one:

```bash
istaryo artifacts --project site --kind page   # list, pinned first
istaryo artifacts show A-7k2pq --version v3    # one Version, the history (shared ones marked) and the Comments
istaryo artifacts open A-7k2pq                 # in the dashboard
istaryo artifacts export A-7k2pq --to plans.zip
istaryo artifacts delete A-7k2pq               # asks first; --yes to skip
```

Every command takes `--workspace` and `--json`; `delete` is refused inside a Dispatched session.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| `artifacts.port` | `8421` | Loopback port of the Artifact origin |
| `artifacts.thumbnail_browser` | `auto` | Browser that renders thumbnails: `auto` (Chrome or Edge), `off` (the desktop app while it runs), or a Chromium browser's path |
| `artifacts.sync` | `true` | Exchange Artifacts with paired devices that offer them |

## Decks

A **deck** is a set of slides in one HTML file, which an agent publishes with `kind="deck"` ([ADR 0457](adr/0457-a-deck-is-html-slides-shown-one-at-a-time.md)).
Opened in the dashboard, it shows one slide at a time.
Choose a preview in **Slides** to jump to it, or use **Previous slide** and **Next slide** beside the slide number.
On a phone, the previews run along the bottom.
**Slides** hides or restores them.
**Copy slide link** gives you the dashboard link to that slide in the current Version.
The link names the slide by its ID in the `slide` query parameter.
When a new Version opens, the viewer stays on the same ID even if the slide moved.
If that ID no longer exists, it starts on the first slide.
The arrow keys, Page Up, Page Down, Space, Home and End move between slides, and so does a swipe on a touch screen.
A key that the slide itself uses, such as an arrow in a text field, stays with the slide.
In [full screen](adr/0428-an-artifacts-full-screen-takes-clicks-offers-present-and-ends-with-a-presentation.md), click the left third of the slide to go back or elsewhere on the slide to advance.
Links, buttons and fields keep their own clicks.
Escape leaves full screen, including when the slide has focus and the dashboard fills the window.
The thumbnail is the first slide.
A Comment pinned on a slide names that slide to agents, and opening the Comment shows it.

Each slide is a `<section>` directly under `<body>`, with an `id` of its own: a letter, then letters, digits, `_` or `-`, at most 64 characters.
Its name is its `data-title`, else its `aria-label`, else its first heading, else its `id`.
Every slide is laid out at 1280 x 720 pixels and scaled to the frame, so it looks the same on a phone and on a projector.
Sizes inside a slide are therefore in pixels, `rem` or per cent: `vw`, `vh` and media queries follow the frame, not the slide.
Anything else directly under `<body>` is not shown.

Speaker notes go in `notes.json`, beside the entry: an object from slide id to text, at most 20,000 characters for each slide.
The dashboard shows the notes for the current slide beside it, or below it on a phone.
Use **Speaker notes** to hide or restore them.
Full screen hides both the notes and the previews.
Only the dashboard reads the notes from the API.
Neither the slide frame nor a preview receives them.
You and your agents see that file with the others, and it goes to your paired devices.
A Public link, a Presentation and a Demo do not contain it.

Istaryo refuses a publish or an edit, and says what to change, when:

- the deck has no slide, a slide has no valid `id`, two slides share one, or a `<section>` is not closed;
- `notes.json` is not an object of text, or names a slide that the deck does not have;
- the notes have another name, such as `slides/notes.json`, or the deck becomes another Kind while it has them: they would then be an ordinary file, which a Public link shows.

A paired device on v0.78.0 or older keeps every Version of a deck and shows its HTML as code.
When an agent on such a device edits the deck, the new Version is an ordinary page without the notes.

### Sharing a deck

Visitors open a [Public link](#public-links) without installing Istaryo.
They can use **Previous**, **Next**, the arrow keys or a swipe to turn slides.
A Comment pinned to an element names the slide it belongs to.

During a [Presentation](#presentations), visitors start on the slide you show.
Turn **Follow** off to move independently and back on to return to the presenter's current slide.
When you save a [Demo](#demos), each slide you showed starts a Chapter named after its title.
Speaker notes stay out of all three ([ADR 0473](adr/0473-a-deck-presentation-names-the-slide-in-each-chapter.md)).

On a relay running v0.78.0 the link opens as an ordinary page with the slides below each other.
Upgrade the relay for slide controls and live slide following.
The presenting device also needs the updated dashboard to send slide changes and save them as Chapters.
