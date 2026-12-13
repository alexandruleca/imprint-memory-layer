// Writes cmd/share/testdata/presentation.json, the Presentation browser.mjs
// replays: a small page of several files, and what rrweb 2.4.0's recorder
// emits while the person moves over it, clicks, scrolls and its canvas
// redraws, then a second full snapshot of where they ended, which a visitor
// who joins late starts from. The person's frame addresses are replaced
// with the stand-in prefix the dashboard writes (docs/public-link-channels.md).
//
//   node cmd/share/testdata/record-presentation.mjs --record <@rrweb/record 2.4.0 dist/record.umd.min.cjs> \
//     --playwright imprint/ui/node_modules/playwright-core [--chromium PATH]

import {createServer} from 'node:http';
import {readFileSync, writeFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const options = Object.fromEntries(
  process.argv.slice(2).reduce((pairs, arg, i, all) => (arg.startsWith('--') ? [...pairs, [arg.slice(2), all[i + 1]]] : pairs), []));
for (const required of ['record', 'playwright']) {
  if (!options[required]) throw new Error(`--${required} is required`);
}
const {chromium} = createRequire(import.meta.url)(resolve(options.playwright));
const recorder = readFileSync(resolve(options.record), 'utf8');

const STAND_IN = 'https://version.imprint.invalid/';
const VIEWPORT = {width: 1280, height: 800};

const files = {
  'index.html': {type: 'text/html', text: `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Launch plan</title>
<link rel="stylesheet" href="style.css">
<script src="app.js" defer></script>
</head>
<body>
<header class="top"><img id="logo" src="img/logo.svg" alt="Logo" width="48" height="48"><h1>Launch plan</h1></header>
<section id="overview"><h2>Overview</h2><p>The launch moves the product to general availability in three steps.</p></section>
<section id="pricing"><h2>Pricing</h2>
<div class="card" id="card"><p>Total for the first year: <strong id="total">27,500 EUR</strong></p>
<button id="next" type="button">Next step</button></div></section>
<section id="timeline"><h2>Timeline</h2><p id="step">Step 1 of 3</p><p>Script runs: <span id="runs">0</span></p>
<canvas id="chart" width="240" height="80"></canvas></section>
</body>
</html>
`},
  'style.css': {type: 'text/css', text: `body { font-family: sans-serif; margin: 0 2rem 2rem; }
.top { display: flex; align-items: center; gap: 1rem; }
h1 { color: rgb(119, 170, 51); }
section { min-height: 320px; border-top: 1px solid #ddd; }
.card { padding: 1.5rem; background: #fff url("img/stripe.svg") repeat-x left bottom; border: 1px solid #ccc; }
`},
  'app.js': {type: 'text/javascript', text: `// Counts the times this page's script ran: once for the person; a replica
// that ran it would count again.
const runs = document.getElementById('runs');
runs.textContent = String(Number(runs.textContent) + 1);
let step = 1;
const chart = document.getElementById('chart').getContext('2d');
function drawChart() {
  chart.clearRect(0, 0, 240, 80);
  chart.fillStyle = 'rgb(37, 99, 235)';
  for (let i = 0; i < step; i++) chart.fillRect(10 + i * 70, 70 - 20 * (i + 1), 50, 20 * (i + 1));
}
drawChart();
document.getElementById('next').addEventListener('click', () => {
  step = Math.min(3, step + 1);
  document.getElementById('step').textContent = 'Step ' + step + ' of 3';
  drawChart();
});
`},
  'img/logo.svg': {type: 'image/svg+xml', text: `<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48"><circle cx="24" cy="24" r="22" fill="rgb(119,170,51)"/></svg>
`},
  'img/stripe.svg': {type: 'image/svg+xml', text: `<svg xmlns="http://www.w3.org/2000/svg" width="20" height="6"><rect width="10" height="6" fill="rgb(217,119,6)"/></svg>
`},
};

const PREFIX = '/A-demo0/v-demo0/';
const server = createServer((request, response) => {
  const path = decodeURIComponent(new URL(request.url, 'http://x').pathname);
  const file = path.startsWith(PREFIX) ? files[path.slice(PREFIX.length)] : null;
  if (!file) {
    response.writeHead(404);
    response.end();
    return;
  }
  response.writeHead(200, {'Content-Type': file.type});
  response.end(file.text);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const base = `http://127.0.0.1:${server.address().port}${PREFIX}`;

const browser = await chromium.launch({executablePath: options.chromium, headless: true});
try {
  const page = await browser.newPage({viewport: VIEWPORT});
  await page.goto(base + 'index.html');
  await page.waitForFunction(() => document.getElementById('runs').textContent === '1');
  await page.addScriptTag({content: recorder});
  await page.evaluate(() => {
    window.__events = [];
    window.__stop = window.rrwebRecord.record({
      emit: (event) => window.__events.push(event),
      recordCanvas: true,
      sampling: {canvas: 2, mousemove: 50},
      maskInputOptions: {password: true},
    });
  });
  const centre = async (selector) => {
    const box = await page.locator(selector).boundingBox();
    return {x: box.x + box.width / 2, y: box.y + box.height / 2};
  };
  await page.mouse.move(40, 40);
  let at = await centre('#pricing h2');
  await page.mouse.move(at.x, at.y, {steps: 8});
  await page.waitForTimeout(300);
  at = await centre('#next');
  await page.mouse.move(at.x, at.y, {steps: 8});
  await page.mouse.click(at.x, at.y);
  await page.waitForTimeout(800);
  await page.mouse.wheel(0, 260);
  await page.waitForTimeout(400);
  at = await centre('#next');
  await page.mouse.move(at.x, at.y, {steps: 6});
  await page.mouse.click(at.x, at.y);
  await page.waitForTimeout(800);
  // Where the person leaves the pointer: over the year's total.
  at = await centre('#total');
  await page.mouse.move(at.x, at.y, {steps: 8});
  await page.waitForTimeout(1200);
  const last = await page.evaluate(() => window.__events.length);
  // The current state, as the recorder takes it when a visitor joins.
  await page.evaluate(() => window.rrwebRecord.record.takeFullSnapshot(true));
  const recorded = await page.evaluate(() => {
    window.__stop();
    return window.__events;
  });
  const state = await page.evaluate(() => ({scrollY: window.scrollY, step: document.getElementById('step').textContent}));
  const events = JSON.parse(JSON.stringify(recorded).split(base).join(STAND_IN));
  const fixture = {
    about: 'A Presentation for cmd/share/testdata/browser.mjs, written by record-presentation.mjs with @rrweb/record 2.4.0: ' +
      'the files of a Version, and the rrweb events of the person presenting it, the frame\'s address replaced with ' +
      'the stand-in base. Events before "joined" are the session from its first full snapshot; from "joined" on, ' +
      'a second full snapshot of where it ended. "pointer" is the last spot the pointer rests on, by element id.',
    base: STAND_IN,
    viewport: VIEWPORT,
    files,
    events,
    joined: last,
    pointer: 'total',
    ended: state,
  };
  writeFileSync(join(here, 'presentation.json'), JSON.stringify(fixture, null, 1) + '\n');
  const kinds = events.reduce((all, event) => {
    const name = event.type === 3 ? `3.${event.data.source}` : String(event.type);
    all[name] = (all[name] || 0) + 1;
    return all;
  }, {});
  console.log(`${events.length} events (${JSON.stringify(kinds)}), joined at ${last}, ended ${JSON.stringify(state)}, ` +
    `base stand-in ${JSON.stringify(events).includes(base) ? 'MISSING' : 'in place'}`);
} finally {
  await browser.close();
  server.close();
}
