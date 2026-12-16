# Write a canvas

Use `kind="canvas"` with a top-level `board.json` and one standalone HTML file per screen. Pass all three files below together in `files` for a working two-screen prototype. Shared CSS, scripts and images can live beside them.

`board.json`

```json
{
  "start": "trips",
  "screens": [
    {"id":"trips","title":"Evening train","page":"Journey","file":"trips.html","x":0,"y":0,"width":390,"height":844,
     "links":[{"selector":"#select","to":"ticket"}]},
    {"id":"ticket","title":"Ticket","page":"Journey","file":"ticket.html","x":430,"y":0,"width":390,"height":844}
  ],
  "notes": [{"id":"n1","page":"Journey","x":0,"y":880,"text":"Check departure times before launch."}]
}
```

`trips.html`

```html
<!doctype html>
<html lang="en"><title>Evening train</title>
<h1>Evening train</h1><button id="select">View ticket</button></html>
```

`ticket.html`

```html
<!doctype html>
<html lang="en"><title>Ticket</title>
<h1>Ticket</h1><p>Platform 4</p></html>
```

- Give each screen all the fields shown except optional `links`. Use distinct HTML files and whole pixel widths and heights from 1 to 32,768. Place screens side by side with a gap. Matching `page` names group screens and notes.
- Use unique ids for screens and notes, 1–64 ASCII letters, digits, underscores or hyphens, starting with a letter or digit. Keep ids when moving, renaming or reordering. Board notes are visible to visitors.
- Optional `start` defaults to the first screen. In **Play**, a click on the CSS selector in the source screen goes to the destination id in `to`. Check the selector in the running screen. `artifacts(action="get", artifact="A-…")` flags selectors missing from saved HTML, including elements scripts add later.

## Change one screen

Find its id and file in `get`. Read the file, then send `artifact_edit(action="edit", artifact="A-…", base="…", path="ticket.html", edits=[{"old":"Platform 4","new":"Platform 6"}], note="Update the ticket platform", resolves=["C-…"])`. A replacement screen needs only that HTML file in `publish`. Check that the other screens remain unchanged.

Try the revised screen at the width and height in the board. Exercise the links and the longest choices in the UI. Leave room for alternate fonts and check that text fits inside its margins.

To move a screen publish only the updated board. When removing one, update its incoming links and `start` as needed and send its old file as `null` in the same publish. The resulting board must still have a screen.

For asset paths, scripts and storage see the [page sandbox](page.md#sandbox).
