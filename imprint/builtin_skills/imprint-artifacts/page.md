# Write a page

A single interactive mockup, a dashboard of figures or a scrolling report can use `index.html`. Write a complete HTML document with a title and viewport. Put the main point near the top for the thumbnail. Check light and dark themes and widths down to 360 px. Keep scrolling tables or code inside their own boxes.

## Sandbox

The page runs at an opaque origin. Keep state in memory. Cookies, local storage and IndexedDB are unavailable. Forms cannot submit. Use relative paths for the Version's files, including images sent in `paths`. Put data inline or fetch a file such as `data.json` by relative URL. Network requests through `fetch` can reach only this Version.

Scripts, styles, fonts and images may also load from `https://cdnjs.cloudflare.com`, `https://cdn.jsdelivr.net`, `https://unpkg.com`, `https://fonts.googleapis.com` and `https://fonts.gstatic.com`. Pin library versions. Prefer local assets when the page must work offline.

## React with JSX

This example uses React 18 and Babel Standalone from unpkg. Send the HTML as a text file. For a separate JSX file, include it in the same Version and replace the inline JSX block with `<script type="text/babel" src="app.jsx"></script>`.

`index.html`

```html
<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Train seats</title>
<style>:root { color-scheme: light dark } button { font: 1.25rem system-ui; padding: 1rem }</style>
</head><body>
<div id="app"></div>
<script src="https://unpkg.com/react@18.3.1/umd/react.production.min.js"></script>
<script src="https://unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js"></script>
<script src="https://unpkg.com/@babel/standalone@7.26.10/babel.min.js"></script>
<script type="text/babel">
  function Seats() {
    const [seats, setSeats] = React.useState(1);
    return <button onClick={() => setSeats(seats + 1)}>Seats {seats}</button>;
  }
  ReactDOM.createRoot(document.getElementById("app")).render(<Seats />);
</script>
</body></html>
```

Click the button and check that the count changes. To change only the app logic later, edit the file containing the JSX against the latest Version id.
