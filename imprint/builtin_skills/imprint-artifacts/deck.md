# Write a deck

Publish `kind="deck"` with these files in `files`. Istaryo supplies the previews, slide controls, arrow keys and swipes. Use a single HTML entry. Each slide is a closed `<section>` directly under `<body>`. Keep the sections in the HTML source so Istaryo can find them before scripts run.

`index.html`

```html
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><title>The evening train</title>
<style>
  body { margin: 0; color: #fffaf0; background: #112e40; font: 40px system-ui }
  section { box-sizing: border-box; padding: 88px }
  h1, h2 { font-size: 80px; line-height: 1.1; max-width: 20ch }
  strong { color: #f5ce70 }
</style></head>
<body>
  <section id="route"><h1>The evening train</h1><p>One last departure for the coast.</p></section>
  <section id="time" data-title="Departure"><h2>Meet at <strong>18:30</strong></h2><p>Platform 4</p></section>
</body></html>
```

`notes.json`

```json
{"time":"Check whether the platform changed."}
```

Design for 1280 × 720 pixels. The frame scales that rectangle and clips overflow. Use px, rem or percentages for sizes. Viewport units and media queries follow the outer frame. Check each slide at full size and in a small frame. The first slide becomes the thumbnail.

Give each slide a unique id starting with a letter, then letters, digits, underscores or hyphens, at most 64 characters total. Keep it when reordering or renaming. Istaryo takes the name from `data-title`, then `aria-label`, then the first heading, then the id.

Keep optional speaker notes only in top-level `notes.json`. Each key is a slide id and each value is plain text up to 20,000 characters. Paired devices and agents can read the file. Visitors and Demo viewers cannot. Anything in slide HTML, including hidden text, travels with it.

## Change one slide

Find the id in `index.html`. For a Comment on the time, for example, use `artifact_edit(action="edit", artifact="A-…", base="…", path="index.html", edits=[{"old":"<strong>18:30</strong>","new":"<strong>18:45</strong>"}], note="Move the meeting to 18:45", resolves=["C-…"])`. Keep the section id. Check the rendered slide for other representations of the same fact, including illustrations, labels and charts. If a time changes, check the hands of any clock too. Verify that unrelated slides and notes stayed intact.

When removing a slide with notes, publish the revised HTML and notes together. Use `null` to remove an unused notes file.

For shared assets and script restrictions see the [page sandbox](page.md#sandbox).
