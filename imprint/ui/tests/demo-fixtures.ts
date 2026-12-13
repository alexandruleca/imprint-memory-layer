import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, type Frame, type Page } from '@playwright/test';

// A Demo (ADR 0419) as the dashboard shows it, for demo-player.spec.ts and
// demo-player-safety.spec.ts: the origin here serves the player's page as
// imprint/artifacts/render.py writes it (the vendored rrweb replayer and
// demo_player.js inline) under the policy imprint/artifacts/origin.py gives
// it, the Demo's files, and the presented Version's files the Demo carries
// under `presented/`. The recording is real: rrweb 2.4.0's events of
// fixtures/demo/presented/index.html (fixtures/demo/rr-events.json), with the
// Presentation's own events around them as docs/public-link-channels.md
// defines them.

export const ORIGIN = 'http://127.0.0.1:8421/tok';
export const FOLDER = `${ORIGIN}/default/A-demo1/d1/`;
export const STAND_IN = 'https://version.imprint.invalid/';
export const SANDBOX = 'allow-scripts allow-popups allow-popups-to-escape-sandbox';
const ARTIFACTS = join(__dirname, '..', '..', 'artifacts');
export const FIXTURE = join(__dirname, 'fixtures', 'demo');
const now = Date.now() / 1000;
const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };

export type RrEvent = { type: number; timestamp: number; data: Record<string, unknown> };
export type Recording = { manifest: Record<string, unknown>; events: string };

/** The player's page, as render.demo() writes it. */
export function playerPage(title: string) {
  const read = (name: string) => readFileSync(join(ARTIFACTS, name), 'utf8');
  const style = `${read('vendor/rrweb-replay-2.4.0.style.min.css')}\n${read('demo_player.css')}`;
  const script = '(function(){var vendor={};(function(define,module,exports){\n'
    + `${read('vendor/rrweb-replay-2.4.0.umd.min.cjs')}\n}).call(vendor);\n${read('demo_player.js')}\n})();`;
  return '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + `<title>${title}</title><style>${style}</style></head><body>`
    + `<script data-imprint-demo data-entry="demo.json" data-presented="presented/">${script}</script></body></html>\n`;
}

/** The recorded page's rrweb events. */
export function recordedPage(): RrEvent[] {
  return JSON.parse(readFileSync(join(FIXTURE, 'rr-events.json'), 'utf8')) as RrEvent[];
}

export const el = (path: string) => ({ type: 'element', path: `main:nth-of-type(1) > ${path}`, x: 0.5, y: 0.5 });

/** A Demo's demo.json and events.jsonl from its events, in order. */
export function demoOf(events: object[], { length, chapters }: { length: number; chapters: { title: string; at: number }[] }): Recording {
  const first = events.find((event) => (event as { k?: string }).k === 'rr') as { e: RrEvent } | undefined;
  const manifest = {
    format: 1, title: 'Launch walkthrough', link: null, presenter: 'Alex', started_at: first?.e.timestamp ?? 0, length,
    presented: { artifact: 'A-plan1', version: 'p2', number: 2, title: 'Launch plan' }, chapters, events: ['events.jsonl'],
  };
  return { manifest, events: events.map((event) => JSON.stringify(event)).join('\n') + '\n' };
}

/** The person's marks over the recorded page, at its own times. */
function pageMarks(t0: number) {
  return [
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
}

function inOrder(rr: RrEvent[], marks: { t: number }[]) {
  const timed: [object, number][] = [...rr.map((e) => [{ k: 'rr', e }, e.timestamp] as [object, number]),
    ...marks.map((m) => [m, m.t] as [object, number])];
  timed.sort((a, b) => a[1] - b[1]);
  return timed.map(([event]) => event);
}

/** One page presented: its key batch, its changes and the person's marks, then the end. */
export function recording(): Recording {
  const rr = recordedPage();
  const t0 = rr[0].timestamp;
  const events = [{ k: 'meta', name: 'Alex', version: 'p2', base: STAND_IN, page: 'index.html' },
    ...inOrder(rr, pageMarks(t0)), { k: 'end', reason: 'stopped' }];
  return demoOf(events, { length: 3516, chapters: [{ title: 'Overview', at: 0 }, { title: 'Status', at: 1100 }, { title: 'Risks', at: 2450 }] });
}

/** A second page of the Version, pricing.html, as rrweb's full snapshot of it. */
export function pricingSnapshot(at: number): RrEvent[] {
  const element = (id: number, tagName: string, attributes: Record<string, string>, childNodes: object[] = []) =>
    ({ type: 2, id, tagName, attributes, childNodes });
  const text = (id: number, textContent: string) => ({ type: 3, id, textContent });
  return [
    { type: 4, timestamp: at, data: { href: `${STAND_IN}pricing.html`, width: 1000, height: 640 } },
    { type: 2, timestamp: at, data: { initialOffset: { left: 0, top: 0 }, node: { type: 0, id: 1, childNodes: [
      { type: 1, id: 2, name: 'html', publicId: '', systemId: '' },
      element(3, 'html', { lang: 'en' }, [
        element(4, 'head', {}, [element(5, 'link', { rel: 'stylesheet', href: `${STAND_IN}style.css` })]),
        element(6, 'body', {}, [element(7, 'main', {}, [
          element(8, 'h1', {}, [text(9, 'Pricing')]),
          element(10, 'p', { id: 'plan' }, [text(11, 'Teams: 12 a seat')]),
          element(12, 'img', { src: `${STAND_IN}img/dot.png`, width: '48', height: '48' }),
        ])]),
      ]),
    ] } } },
  ];
}

/** Two pages presented: the recorded page, then a key batch for pricing.html with its own marks. */
export function twoPages(): Recording {
  const rr = recordedPage();
  const t0 = rr[0].timestamp;
  const moved = t0 + 4000;
  const [meta, snapshot] = pricingSnapshot(moved);
  const change = { type: 3, timestamp: moved + 700,
    data: { source: 0, texts: [{ id: 11, value: 'Teams: 10 a seat' }], attributes: [], removes: [], adds: [] } };
  const events = [
    { k: 'meta', name: 'Alex', version: 'p2', base: STAND_IN, page: 'index.html' }, ...inOrder(rr, pageMarks(t0)),
    // The key batch of the next page: its meta, rrweb's Meta and full snapshot, the current Chapter again.
    { k: 'meta', name: 'Alex', version: 'p2', base: STAND_IN, page: 'pricing.html' }, { k: 'rr', e: meta }, { k: 'rr', e: snapshot },
    { k: 'chapter', title: 'Risks', t: t0 + 2450 },
    { k: 'chapter', title: 'Pricing', t: moved + 200 },
    { k: 'annotation', id: 'b1', op: 'add', shape: 'callout', pin: el('p:nth-of-type(1)'), to: null, text: 'New price', t: moved + 400 },
    { k: 'rr', e: change },
    { k: 'end', reason: 'stopped' },
  ];
  return demoOf(events, { length: 5000, chapters: [{ title: 'Overview', at: 0 }, { title: 'Status', at: 1100 },
    { title: 'Risks', at: 2450 }, { title: 'Pricing', at: 4200 }] });
}

export function demoDetail() {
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

/** The Demo's detail and Comments, and the Artifact origin serving its player and files: the paths asked of it. */
export async function mockDemo(page: Page, demo: Recording = recording()) {
  const served: string[] = [];
  const { manifest, events } = demo;
  await page.route(/\/api\/artifacts\/A-demo1(\?.*)?$/, (route) => route.fulfill({ json: demoDetail() }));
  await page.route(/\/api\/artifacts\/A-demo1\/comments(\?.*)?$/, (route) => route.fulfill({
    json: { artifact: 'A-demo1', version: 'd1', number: 1, open: 0, comments: [] } }));
  await page.route(`${ORIGIN}/**`, (route) => {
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
    const presented = path.startsWith('presented/') ? path.slice('presented/'.length) : '';
    if (presented in PRESENTED) {
      return route.fulfill({ contentType: PRESENTED[presented], headers, body: readFileSync(join(FIXTURE, 'presented', presented)) });
    }
    return route.fulfill({ status: 404, headers, body: 'Not found' });
  });
  return served;
}

export const playerOf = (page: Page) => page.frameLocator('iframe[title^="Launch walkthrough"]');
export const replayOf = (page: Page) => playerOf(page).frameLocator('.replayer-wrapper iframe');

/** The player's frame as a Playwright Frame, once it has drawn the first frame. */
export async function ready(page: Page): Promise<Frame> {
  const find = () => page.frames().find((f) => f.url().startsWith(`${FOLDER}demo.json`));
  await expect.poll(() => !!find()).toBe(true);
  const frame = find()!;
  await expect.poll(() => frame.evaluate(() => document.documentElement.hasAttribute('data-ready'))).toBe(true);
  return frame;
}

export const marksAt = (frame: Frame) => frame.evaluate(() => [...document.querySelectorAll('[data-annotation], [data-comment]')]
  .map((node) => node.getAttribute('data-annotation') ?? node.getAttribute('data-comment')));
