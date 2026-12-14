import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, type Frame, type Page, type Route } from '@playwright/test';
import type { Batch } from '../src/lib/present-protocol';

// Presentations (ADR 0418) as the person's dashboard runs them, for
// artifact-present.spec.ts and artifact-present-presence.spec.ts: the origin
// here serves the real pin tool, recorder and bridge, composed as
// imprint/artifacts/origin.py composes them; the local API is mocked exactly
// as docs/public-link-channels.md describes it.

export const TOKEN = 'Q2FuZGxlLXRva2VuLWZvci10ZXN0cw';
export const ORIGIN = `http://127.0.0.1:8421/${TOKEN}`;
const ARTIFACTS = join(__dirname, '..', '..', 'artifacts');
const PIN_JS = readFileSync(join(ARTIFACTS, 'pin.js'), 'utf8');
const RECORDER = readFileSync(join(ARTIFACTS, 'vendor', 'rrweb-record-2.4.0.umd.min.cjs'), 'utf8');
const PRESENT_JS = readFileSync(join(ARTIFACTS, 'present.js'), 'utf8');
// As origin.present_script() builds it.
const PRESENT_TOOL = `(function(){var vendor={};(function(define,module,exports){\n${RECORDER}\n}).call(vendor);\n${PRESENT_JS}\n})();`;
export const SECRET = 'test-dashboard-secret';
export const LINK = 'abcdefghijklmnopqrstuvwx';
export const now = Date.now() / 1000;
const agent = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: 'Workbench' };
export const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };

const PLANS = `<!DOCTYPE html><html><head><title>Plans</title>
<style>body{font:16px sans-serif} .tall{height:1400px}</style></head><body>
<h1>Plans</h1>
<nav><a href="docs/about.html">About us</a> <a href="https://elsewhere.example/">Elsewhere</a></nav>
<section><p>Basic</p><p>Pro</p></section>
<form><input type="password" id="secret" aria-label="Password"><input type="text" id="who" aria-label="Who"></form>
<canvas id="chart" width="120" height="60"></canvas>
<script>var c = document.getElementById('chart').getContext('2d'); c.fillStyle = '#c00'; c.fillRect(0, 0, 60, 30);</script>
<div class="tall"></div>
<h2>Pricing</h2>
<p>Ten a month.</p>
<div class="tall"></div>
</body></html>`;

// A second page of the Version, in a folder, with a picture beside the entry page.
const ABOUT = `<!DOCTYPE html><html><head><title>About</title></head><body>
<h1>About us</h1>
<img src="../logo.svg" alt="Logo" width="40" height="40">
<p>We sell plans.</p>
<a href="../index.html">Back to plans</a>
</body></html>`;
const LOGO = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="#06c"/></svg>';
// A page that frames another page of the Version, and keeps every message it gets from anything but the dashboard.
const DECK = `<!DOCTYPE html><html><head><title>Deck</title></head><body>
<h1>Deck</h1>
<iframe src="slide.html" title="Slide" width="300" height="150"></iframe>
<script>window.got = []; addEventListener('message', (event) => { if (event.source !== parent) window.got.push(event.data); });</script>
</body></html>`;
const SLIDE = '<!DOCTYPE html><html><body><h2>Slide one</h2></body></html>';
type Served = { type: string; body: string; unlisted?: true };
const FILES: Record<string, Served> = {
  'index.html': { type: 'text/html', body: PLANS },
  'docs/about.html': { type: 'text/html', body: ABOUT },
  'logo.svg': { type: 'image/svg+xml', body: LOGO },
  'deck.html': { type: 'text/html', body: DECK },
  'slide.html': { type: 'text/html', body: SLIDE },
  // A page whose own script holds the dashboard's asks from its bridge until answer(), as a busy page would.
  'slow.html': { type: 'text/html', body: `<!DOCTYPE html><html><body><h1>Slow</h1><script>
var held = [];
addEventListener('message', (event) => {
  if (!event.isTrusted || !event.data || event.data.imprint !== 'present' || event.data.type !== 'hello' || !held) return;
  event.stopImmediatePropagation();
  held.push(event);
}, true);
window.answer = () => {
  const late = held;
  held = null;
  late.forEach((event) => dispatchEvent(new MessageEvent('message', { data: event.data, source: event.source })));
};
</script></body></html>` },
  // Served, but not among the Version's files the dashboard lists.
  'extra.html': { type: 'text/html', body: '<!DOCTYPE html><html><body><h1>Extra secret</h1></body></html>', unlisted: true },
};
// Every Version the origin serves: this one, and another Artifact's, whose entry page has the same path.
const VERSIONS: Record<string, Record<string, Served>> = {
  'default/A-plans/p3': FILES,
  'default/A-other/v1': { 'index.html': { type: 'text/html', body: '<!DOCTYPE html><html><body><h1>Other secret</h1></body></html>' } },
};
// A site outside the Version that keeps every message it gets.
export const OUTSIDE = 'https://elsewhere.example/';
const OUTSIDE_PAGE = `<!DOCTYPE html><html><body><h1>Elsewhere</h1>
<script>window.got = []; addEventListener('message', (event) => window.got.push(event.data));</script></body></html>`;
// The frame's address while presenting: the Version's folder, then the presented folder with its key.
export const PRESENTED_SRC = new RegExp(`^${ORIGIN}/default/A-plans/p3/\\.present-[A-Za-z0-9_-]{22}/index\\.html\\?pin$`);

type Pin = { type: 'element'; path: string; x: number; y: number };
export const H1: Pin = { type: 'element', path: 'h1:nth-of-type(1)', x: 0.5, y: 0.5 };
export const comment = (id: string, text: string, extra: Record<string, unknown> = {}) => ({
  id, version: 'p3', number: 3, text, author: { kind: 'person' }, pin: H1, here: H1, where: 'own', state: 'open',
  at: now - 3600, by: person, resolved: null, addressed: [], ...extra,
});

export function detail() {
  return {
    id: 'A-plans', title: 'Pricing page', description: 'Pricing page: what it is.', kind: 'page', project: 'site', tags: [], pinned: false,
    created_at: now - 86400, updated_at: now - 60, number: 3, latest: 'p3', by: agent, created_by: agent, thumbnail: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-plans', workspace: 'default',
    links: [{ link: LINK, version: 'p3', number: 3, host: 'share.example.com', expires_at: now + 3600, created_at: now - 60,
      created_by: person, views: 2, ended: null, live: true }],
    origin: { port: 8421, url: `${ORIGIN}/`, error: null },
    versions: [{
      id: 'p3', number: 3, note: 'Change 3', at: now - 3600, by: agent, task: null, kind: 'page', entry: 'index.html', parent: null,
      restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 1,
      files: Object.entries(FILES).filter(([, file]) => !file.unlisted).map(([path, file]) => ({ path, size: file.body.length, type: file.type })),
      size: 200, concurrent: false, link: 'http://127.0.0.1:8420/artifacts/?id=A-plans&v=p3', view: `${ORIGIN}/default/A-plans/p3/index.html`,
    }],
  };
}

export type Present = {
  name: string; comments: ReturnType<typeof comment>[]; log: string[]; batches: Batch[]; secrets: string[];
  starts: number; stops: number; refuse: boolean; push: (event: Record<string, unknown>) => void;
  /** How many times the person asked everyone to follow, and the statuses the next asks get (204 once none wait). */
  follows: number; followAnswers: number[];
  /** Holds the origin's answer for this file of the Version until it settles. */
  hold: { path: string; until: Promise<void> } | null;
};

/** The Artifact with a live link, its Comments, the origin serving the
 * Version with the tools asked for, and the local Presentation API. */
export async function mockPresent(page: Page, options: {
  name?: string; comments?: ReturnType<typeof comment>[]; refuse?: boolean;
  /** Holds the server's answer to the start until it settles. */
  hold?: Promise<void>;
  /** Serves this page as A-plans' entry page instead of the test page (the website's screenshots). */
  entry?: string;
} = {}) {
  const queue: Record<string, unknown>[] = [];
  let wake: (() => void) | null = null;
  const state: Present = {
    name: options.name ?? '', comments: options.comments ?? [], log: [], batches: [], secrets: [], starts: 0, stops: 0,
    refuse: !!options.refuse, push: (event) => { queue.push(event); wake?.(); }, hold: null, follows: 0, followAnswers: [],
  };
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, route => route.fulfill({ json: detail() }));
  // The Public links list reads the addresses with a POST.
  await page.route(/\/api\/artifacts\/A-plans\/links(\?.*)?$/, route => route.fulfill({
    json: { ...detail(), links: detail().links.map(link => ({ ...link, url: `https://${LINK}.share.example.com/#key` })) },
  }));
  await page.route(/\/api\/artifacts\/A-plans\/comments(\?.*)?$/, route => route.fulfill({
    json: { artifact: 'A-plans', version: 'p3', number: 3, open: state.comments.filter(c => c.state === 'open').length, comments: state.comments },
  }));
  await page.route('**/api/config/share.presenter_name', async route => {
    if (route.request().method() === 'PUT') {
      state.name = route.request().postDataJSON().value;
      state.log.push(`name ${state.name}`);
      return route.fulfill({ json: { ok: true, value: state.name } });
    }
    return route.fulfill({ json: { key: 'share.presenter_name', value: state.name, source: state.name ? 'config' : 'default' } });
  });
  await page.route(new RegExp(`/api/artifacts/A-plans/links/${LINK}/present(/[a-z]+)?(\\?.*)?$`), async (route: Route) => {
    const request = route.request();
    const rest = new URL(request.url()).pathname.split('/present')[1];
    state.secrets.push(request.headers()['x-imprint-dashboard'] ?? '');
    // Every request needs the dashboard's secret, the events stream's GET included.
    if (request.headers()['x-imprint-dashboard'] !== SECRET) return route.fulfill({ status: 403, json: { error: "Only the person's dashboard may do this" } });
    if (rest === '' && request.method() === 'POST') {
      state.starts += 1;
      state.log.push('present');
      if (options.hold) await options.hold;
      if (state.refuse) return route.fulfill({ status: 409, json: { error: 'No relay connection announced the link' } });
      return route.fulfill({ json: { presentation: '0011223344556677' } });
    }
    if (rest === '/frames' && request.method() === 'POST') {
      const batch = request.postDataJSON() as Batch;
      state.batches.push(batch);
      state.log.push(batch.events.some(e => e.k === 'end') ? 'end' : batch.key ? 'key' : 'batch');
      return route.fulfill({ status: 204 });
    }
    if (rest === '/stop' && request.method() === 'POST') {
      state.stops += 1;
      state.log.push('stop');
      return route.fulfill({ status: 204 });
    }
    // Ask everyone to follow (ADR 0425): 409 when the link is not presented, 429 within 5 seconds of the last ask.
    if (rest === '/follow' && request.method() === 'POST') {
      state.follows += 1;
      state.log.push('follow');
      const status = state.followAnswers.shift() ?? 204;
      return route.fulfill(status === 204 ? { status } : { status, json: { error: status === 429 ? 'Asked a moment ago' : 'The link is not being presented' } });
    }
    if (rest === '/events' && request.method() === 'GET') {
      if (!state.log.includes('events')) state.log.push('events');
      if (!queue.length) await new Promise<void>(resolve => { wake = resolve; setTimeout(resolve, 10_000); });
      wake = null;
      const body = queue.splice(0).map(event => `data: ${JSON.stringify(event)}\n\n`).join('');
      try {
        await route.fulfill({ status: 200, headers: { 'content-type': 'text/event-stream' }, body });
      } catch { /* the page closed meanwhile */ }
      return;
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.route(`${ORIGIN}/**`, async route => {
    const url = new URL(route.request().url());
    const parts = url.pathname.slice(new URL(ORIGIN).pathname.length + 1).split('/');
    const files = VERSIONS[parts.slice(0, 3).join('/')];
    const own = `${ORIGIN}/${parts.slice(0, 3).join('/')}/`;
    let path = files ? parts.slice(3).join('/') : '';
    // As imprint/artifacts/origin.py serves a presented Version: every file under the presented folder as at its own path.
    const folder = /^\.present-[A-Za-z0-9_-]{16,64}\//.exec(path);
    if (folder) path = path.slice(folder[0].length);
    if (state.hold?.path === path) await state.hold.until;
    const file = files?.[path];
    if (!file) return route.fulfill({ status: 404, contentType: 'text/plain', body: 'Not found' }).catch(() => {});
    let html = options.entry && files === FILES && path === 'index.html' ? options.entry : file.body;
    const at = () => html.toLowerCase().lastIndexOf('</body');
    // As origin.py adds them: inline, before the last </body>; the pin tool on the entry page when asked, and
    // both tools on every page under the presented folder.
    if (file.type === 'text/html' && (folder || (path === 'index.html' && url.searchParams.has('pin')))) {
      html = `${html.slice(0, at())}<script data-kind="page">${PIN_JS}</script>${html.slice(at())}`;
    }
    if (file.type === 'text/html' && folder) html = `${html.slice(0, at())}<script data-imprint-present>${PRESENT_TOOL}</script>${html.slice(at())}`;
    // Under the policy imprint/artifacts/origin.py serves every Version with.
    const policy = [`default-src 'none'`, `script-src ${own} 'unsafe-inline' 'unsafe-eval'`, `style-src ${own} 'unsafe-inline'`,
      `img-src ${own} data: blob:`, `worker-src ${own} blob:`, `connect-src ${own}`, `form-action 'none'`, `base-uri 'none'`,
      'sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox',
      // origin.py's policy lets no page frame another (default-src 'none'); the deck may, to check the tools would stand down.
      ...(path === 'deck.html' ? [`frame-src ${own}`] : [])].join('; ');
    // A held file's page may have gone meanwhile.
    return route.fulfill({ contentType: file.type, body: html, headers: { 'Content-Security-Policy': policy } }).catch(() => {});
  });
  await page.route(`${OUTSIDE}**`, route => route.fulfill({ contentType: 'text/html', body: OUTSIDE_PAGE }));
  return state;
}


export const bar = (page: Page) => page.getByRole('toolbar', { name: 'Presentation' });
export const frameOf = (page: Page) => page.frameLocator('iframe');
export const keyBatches = (state: Present) => state.batches.filter(batch => batch.key);
export const events = (state: Present) => state.batches.flatMap(batch => batch.events);
export const rrJson = (state: Present) => JSON.stringify(events(state).filter(e => e.k === 'rr'));

/** Holds the origin's answer for a file of the Version until the returned function is called. */
export function holdFile(state: Present, path: string) {
  let release = () => {};
  state.hold = { path, until: new Promise<void>(resolve => { release = resolve; }) };
  return () => release();
}

export const notPresented = (page: Page) => bar(page).getByRole('status').filter({ hasText: 'not presented' });

/** The site outside the Version in the frame, once it has loaded. */
export async function outside(page: Page): Promise<Frame> {
  const find = () => page.frames().find(f => f.url().startsWith(OUTSIDE));
  await expect.poll(() => !!find()).toBe(true);
  const frame = find()!;
  await frame.waitForLoadState('load');
  return frame;
}

/** What the site outside got from the dashboard that carries anything: not the asks whether it is the Version's
 * page, for a snapshot, or to stop recording. */
export async function gotOutside(frame: Frame) {
  const got = await frame.evaluate(() => (window as unknown as { got: Record<string, unknown>[] }).got);
  return got.filter(message => !['hello', 'snapshot', 'stop'].includes(String(message?.type)));
}

/** The presented frame as a Playwright Frame, once its bridge runs. */
export async function presented(page: Page): Promise<Frame> {
  const find = () => page.frames().find(f => f.url().startsWith(ORIGIN) && f.url().includes('/.present-'));
  await expect.poll(() => !!find()).toBe(true);
  const frame = find()!;
  await expect.poll(() => frame.evaluate(() => (window as unknown as { __imprintPresent?: boolean }).__imprintPresent === true)).toBe(true);
  return frame;
}

/** Presses Present with the name already kept, and waits for the first key batch. */
export async function startPresenting(page: Page, state: Present) {
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect(bar(page)).toBeVisible();
  const frame = await presented(page);
  await expect.poll(() => keyBatches(state).length).toBeGreaterThan(0);
  return frame;
}
