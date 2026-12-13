import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, type Frame, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';

// A Demo (ADR 0419) on the dashboard: its frame shows Imprint's player, which
// replays the recorded Presentation with play, pause, a timeline and Chapters,
// and draws the person's Annotations and the Comments at their moments. The
// origin here serves the player's page as imprint/artifacts/render.py writes
// it (the vendored rrweb replayer and demo_player.js inline) under the policy
// imprint/artifacts/origin.py gives it, the Demo's files, and the presented
// Version's files under `.presented/`. The recording is real: rrweb 2.4.0's
// events of fixtures/demo/presented/index.html (fixtures/demo/rr-events.json),
// with the Presentation's own events around them as
// docs/public-link-channels.md defines them.

const ORIGIN = 'http://127.0.0.1:8421/tok';
const ARTIFACTS = join(__dirname, '..', '..', 'artifacts');
const FIXTURE = join(__dirname, 'fixtures', 'demo');
const STAND_IN = 'https://version.imprint.invalid/';
const SANDBOX = 'allow-scripts allow-popups allow-popups-to-escape-sandbox';
const FOLDER = `${ORIGIN}/default/A-demo1/d1/`;
const now = Date.now() / 1000;
const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };

/** The player's page, as render.demo() writes it. */
function playerPage(title: string) {
  const read = (name: string) => readFileSync(join(ARTIFACTS, name), 'utf8');
  const style = `${read('vendor/rrweb-replay-2.4.0.style.min.css')}\n${read('demo_player.css')}`;
  const script = '(function(){var vendor={};(function(define,module,exports){\n'
    + `${read('vendor/rrweb-replay-2.4.0.umd.min.cjs')}\n}).call(vendor);\n${read('demo_player.js')}\n})();`;
  return '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + `<title>${title}</title><style>${style}</style></head><body>`
    + `<script data-imprint-demo data-entry="demo.json" data-presented=".presented/">${script}</script></body></html>\n`;
}

/** The Presentation's events around the recorded page, one per line. */
function recording() {
  const rr = JSON.parse(readFileSync(join(FIXTURE, 'rr-events.json'), 'utf8')) as { timestamp: number }[];
  const t0 = rr[0].timestamp;
  const el = (path: string) => ({ type: 'element', path: `main:nth-of-type(1) > ${path}`, x: 0.5, y: 0.5 });
  const marks = [
    { k: 'chapter', title: 'Overview', t: t0 },
    { k: 'annotation', id: 'a1', op: 'add', shape: 'callout', pin: el('h1:nth-of-type(1)'), to: null, text: 'Our launch', t: t0 + 600 },
    { k: 'chapter', title: 'Status', t: t0 + 1100 },
    { k: 'comment', id: 'C-7k2pq', op: 'add', pin: el('p:nth-of-type(1)'), label: '1', author: 'visitor', name: 'Dana',
      text: 'Is Monday firm?', t: t0 + 1600 },
    { k: 'annotation', id: 'a2', op: 'add', shape: 'highlight', pin: el('section:nth-of-type(1) > h2:nth-of-type(1)'), to: null,
      text: 'Dates', t: t0 + 1900 },
    { k: 'annotation', id: 'a1', op: 'remove', t: t0 + 2000 },
    { k: 'annotation', id: 'a3', op: 'add', shape: 'arrow', pin: el('h1:nth-of-type(1)'), to: el('img:nth-of-type(1)'),
      text: 'Logo', t: t0 + 2000 },
    { k: 'chapter', title: 'Risks', t: t0 + 2450 },
  ];
  const timed: [object, number][] = [...rr.map(e => [{ k: 'rr', e }, e.timestamp] as [object, number]),
    ...marks.map(m => [m, m.t] as [object, number])];
  timed.sort((a, b) => a[1] - b[1]);
  const events = [{ k: 'meta', name: 'Alex', version: 'p2', base: STAND_IN }, ...timed.map(([event]) => event),
    { k: 'end', reason: 'stopped' }];
  const manifest = {
    format: 1, title: 'Launch walkthrough', link: null, presenter: 'Alex', started_at: t0, length: 3516,
    presented: { artifact: 'A-plan1', version: 'p2', number: 2, title: 'Launch plan' },
    chapters: [{ title: 'Overview', at: 0 }, { title: 'Status', at: 1100 }, { title: 'Risks', at: 2450 }], events: ['events.jsonl'],
  };
  return { manifest, events: events.map(event => JSON.stringify(event)).join('\n') + '\n' };
}

function detail() {
  const version = {
    id: 'd1', number: 1, note: 'Saved from a Presentation of v2', at: now - 600, by: person, task: null, kind: 'demo',
    entry: 'demo.json', parent: null, restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 0,
    files: [{ path: 'demo.json', size: 400, type: 'application/json' }, { path: 'events.jsonl', size: 9000, type: 'application/jsonl' }],
    size: 9400, concurrent: false, link: 'http://127.0.0.1:8420/artifacts/?id=A-demo1&v=d1',
    view: `${FOLDER}demo.json?view`,
    presents: { artifact: 'A-plan1', title: 'Launch plan', version: 'p2', number: 2, pruned: false },
  };
  return {
    id: 'A-demo1', title: 'Launch walkthrough', description: 'A saved Presentation of Launch plan v2, 0:03 long.', kind: 'demo',
    project: 'site', tags: [], pinned: false, created_at: now - 600, updated_at: now - 600, number: 1, latest: 'd1', by: person,
    created_by: person, thumbnail: false, link: 'http://127.0.0.1:8420/artifacts/?id=A-demo1', workspace: 'default', links: [],
    origin: { port: 8421, url: `${ORIGIN}/`, error: null }, versions: [version],
  };
}

const PRESENTED: Record<string, string> = { 'index.html': 'text/html', 'style.css': 'text/css', 'img/dot.png': 'image/png' };

/** The Demo's detail and Comments, and the Artifact origin serving its player and files. */
async function mockDemo(page: Page) {
  const served: string[] = [];
  const { manifest, events } = recording();
  await page.route(/\/api\/artifacts\/A-demo1(\?.*)?$/, route => route.fulfill({ json: detail() }));
  await page.route(/\/api\/artifacts\/A-demo1\/comments(\?.*)?$/, route => route.fulfill({
    json: { artifact: 'A-demo1', version: 'd1', number: 1, open: 0, comments: [] } }));
  await page.route(`${ORIGIN}/**`, route => {
    const url = new URL(route.request().url());
    served.push(url.pathname + url.search);
    const own = `http://127.0.0.1:8421${url.pathname.slice(0, url.pathname.indexOf('/d1/') + 4)}`;
    const view = url.searchParams.has('view');
    // As origin.py's policy, the player's page alone with its own origin.
    const policy = [`default-src 'none'`, `script-src ${own} 'unsafe-inline' 'unsafe-eval'`, `style-src ${own} 'unsafe-inline'`,
      `font-src ${own} data:`, `img-src ${own} data: blob:`, `connect-src ${own}`, `form-action 'none'`, `base-uri 'none'`,
      `sandbox ${SANDBOX}${view && url.pathname.endsWith('/demo.json') ? ' allow-same-origin' : ''}`].join('; ');
    const headers = { 'Content-Security-Policy': policy, 'Access-Control-Allow-Origin': '*' };
    const path = url.pathname.replace('/tok/default/A-demo1/d1/', '');
    if (path === 'demo.json' && view) return route.fulfill({ contentType: 'text/html', headers, body: playerPage('Launch walkthrough') });
    if (path === 'demo.json') return route.fulfill({ contentType: 'application/json', headers, body: JSON.stringify(manifest) });
    if (path === 'events.jsonl') return route.fulfill({ contentType: 'application/jsonl', headers, body: events });
    const presented = path.startsWith('.presented/') ? path.slice('.presented/'.length) : '';
    if (presented in PRESENTED) {
      return route.fulfill({ contentType: PRESENTED[presented], headers, body: readFileSync(join(FIXTURE, 'presented', presented)) });
    }
    return route.fulfill({ status: 404, headers, body: 'Not found' });
  });
  return served;
}

const playerOf = (page: Page) => page.frameLocator('iframe[title^="Launch walkthrough"]');
const replayOf = (page: Page) => playerOf(page).frameLocator('.replayer-wrapper iframe');
/** The player's frame as a Playwright Frame, once it has drawn the first frame. */
async function ready(page: Page): Promise<Frame> {
  const find = () => page.frames().find(f => f.url().startsWith(`${FOLDER}demo.json`));
  await expect.poll(() => !!find()).toBe(true);
  const frame = find()!;
  await expect.poll(() => frame.evaluate(() => document.documentElement.hasAttribute('data-ready'))).toBe(true);
  return frame;
}
const marksAt = (frame: Frame) => frame.evaluate(() => [...document.querySelectorAll('[data-annotation], [data-comment]')]
  .map(node => node.getAttribute('data-annotation') ?? node.getAttribute('data-comment')));

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

test('a Demo shows in its own frame with the player, the presented page and its files', async ({ page }) => {
  const served = await mockDemo(page);
  await page.goto('/artifacts/?id=A-demo1');
  await expect(page.getByRole('heading', { name: 'Launch walkthrough' })).toBeVisible();
  await expect(page.getByText('Demo', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Launch plan, v2' })).toHaveAttribute('href', '/artifacts/?id=A-plan1&v=p2');
  // The player's frame keeps the origin's own origin and asks for no pin tool; Comments go on the whole Demo.
  const iframe = page.locator('iframe');
  await expect(iframe).toHaveAttribute('src', `${FOLDER}demo.json?view`);
  await expect(iframe).toHaveAttribute('sandbox', `${SANDBOX} allow-same-origin`);
  await expect(page.getByRole('button', { name: 'Comment', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'On the whole Artifact' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Compare' })).toHaveCount(0);

  const frame = await ready(page);
  expect(await frame.evaluate(() => origin)).toBe('http://127.0.0.1:8421');
  const player = playerOf(page);
  const replay = replayOf(page);
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:03');
  await expect(replay.locator('#status')).toHaveText('Status: draft');
  // The presented Version's style and picture, from beside the player.
  await expect.poll(() => replay.locator('h1').evaluate(h1 => getComputedStyle(h1).color)).toBe('rgb(154, 52, 18)');
  await expect.poll(() => replay.locator('img').evaluate(img => (img as HTMLImageElement).naturalWidth)).toBe(48);
  expect(served).toEqual(expect.arrayContaining(['/tok/default/A-demo1/d1/.presented/style.css',
    '/tok/default/A-demo1/d1/.presented/img/dot.png', '/tok/default/A-demo1/d1/events.jsonl']));
  // A sampled canvas shows its picture though nothing recorded runs in the replay's frame.
  await expect.poll(() => replay.locator('canvas').evaluate(canvas => {
    const box = canvas.getBoundingClientRect();
    return [Math.round(box.width), Math.round(box.height), getComputedStyle(canvas).backgroundImage.startsWith('url("data:image/')];
  })).toEqual([160, 80, true]);
  await expect(player.locator('.demo-cursor-name')).toHaveText('Alex');
  expect(await marksAt(frame)).toEqual([]);
});

test('play runs the recording, pause holds it, and the timeline moves through it', async ({ page }) => {
  await mockDemo(page);
  await page.goto('/artifacts/?id=A-demo1');
  const frame = await ready(page);
  const player = playerOf(page);
  const replay = replayOf(page);

  await player.getByRole('button', { name: 'Play' }).click();
  await expect(player.getByRole('button', { name: 'Pause' })).toBeVisible();
  await expect(replay.locator('#status')).toHaveText('Status: ready to launch', { timeout: 5000 });
  await player.getByRole('button', { name: 'Pause' }).click();
  await expect(player.getByRole('button', { name: 'Play' })).toBeVisible();
  const held = await frame.evaluate(() => (window as unknown as { __imprintDemo: { now(): number } }).__imprintDemo.now());
  await page.waitForTimeout(600);
  expect(await frame.evaluate(() => (window as unknown as { __imprintDemo: { now(): number } }).__imprintDemo.now())).toBe(held);

  // Scrubbing back before the change shows the page as it was, and forward again as it became.
  const timeline = player.getByRole('slider', { name: 'Timeline' });
  const picture = () => replay.locator('canvas').evaluate(canvas => getComputedStyle(canvas).backgroundImage);
  await timeline.fill('500');
  await expect(replay.locator('#status')).toHaveText('Status: draft');
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:03');
  await expect.poll(() => marksAt(frame)).toEqual([]);
  await expect.poll(picture).toMatch(/^url\("data:image\//);
  const before = await picture();
  await timeline.fill('1700');
  await expect(replay.locator('#status')).toHaveText('Status: ready to launch');
  await expect(player.locator('.demo-time')).toHaveText('0:01 / 0:03');
  // The person's callout since 0.6 s and the visitor's Comment since 1.6 s, where they pinned them.
  await expect.poll(() => marksAt(frame)).toEqual(['a1', 'C-7k2pq']);
  const callout = player.locator('[data-annotation="a1"]');
  await expect(callout).toHaveAttribute('data-shape', 'callout');
  await expect(callout).toContainText('Our launch');
  const comment = player.locator('[data-comment="C-7k2pq"]');
  await expect(comment).toHaveAttribute('data-author', 'visitor');
  await expect(comment).toContainText('Dana (visitor)');
  await expect(comment).toContainText('Is Monday firm?');
  // Each at its spot: the Comment on the status line, below the heading the callout points at.
  const [pinned, heading] = [await comment.boundingBox(), await callout.boundingBox()];
  expect(pinned!.y).toBeGreaterThan(heading!.y);
  // The canvas's picture is the one sampled at 1.5 s.
  await expect.poll(picture).not.toBe(before);
  await timeline.fill('1200');
  await expect.poll(() => marksAt(frame)).toEqual(['a1']);
});

test('Chapters jump to their moments with the marks shown then', async ({ page }) => {
  await mockDemo(page);
  await page.goto('/artifacts/?id=A-demo1');
  const frame = await ready(page);
  const player = playerOf(page);
  const chapters = player.getByRole('navigation', { name: 'Chapters' });
  await expect(chapters.getByRole('button')).toHaveText(['0:00Overview', '0:01Status', '0:02Risks']);
  await expect(chapters.getByRole('button', { name: /Overview/ })).toHaveAttribute('aria-current', 'true');

  await chapters.getByRole('button', { name: /Risks/ }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:02 / 0:03');
  await expect(chapters.getByRole('button', { name: /Risks/ })).toHaveAttribute('aria-current', 'true');
  await expect(chapters.getByRole('button', { name: /Overview/ })).not.toHaveAttribute('aria-current', 'true');
  // The page was scrolled down to its risks at 2.4 s: the marks whose spots left the view are not drawn.
  await expect.poll(() => replayOf(page).locator('html').evaluate(html => html.ownerDocument.scrollingElement!.scrollTop))
    .toBeGreaterThan(300);
  await expect.poll(() => marksAt(frame)).toEqual([]);
  // Just before, the callout was taken away (2 s), the highlight and the arrow had come, the Comment stayed.
  await player.getByRole('slider', { name: 'Timeline' }).fill('2100');
  await expect(chapters.getByRole('button', { name: /Status/ })).toHaveAttribute('aria-current', 'true');
  await expect.poll(() => marksAt(frame)).toEqual(['a2', 'a3', 'C-7k2pq']);
  await expect(player.locator('[data-annotation="a2"]')).toHaveAttribute('data-shape', 'highlight');
  await expect(player.locator('[data-annotation="a2"]')).toContainText('Dates');
  await expect(player.locator('[data-annotation="a3"]')).toHaveAttribute('data-shape', 'arrow');

  await chapters.getByRole('button', { name: /Status/ }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:01 / 0:03');
  await expect.poll(() => marksAt(frame)).toEqual(['a1']);
  await chapters.getByRole('button', { name: /Overview/ }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:03');
  await expect.poll(() => marksAt(frame)).toEqual([]);
  await expect(replayOf(page).locator('#status')).toHaveText('Status: draft');
});

test('a thumbnail sees the first frame without the controls', async ({ page }) => {
  await mockDemo(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`${FOLDER}demo.json?view&still`);
  await expect(page.locator('html')).toHaveAttribute('data-ready', '');
  await expect(page.locator('.demo-controls')).toBeHidden();
  await expect(page.locator('.replayer-mouse')).toBeHidden();
  await expect(page.frameLocator('.replayer-wrapper iframe').locator('h1')).toHaveText('Launch plan');
});
