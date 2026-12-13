import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, type Frame, type Page, type Route } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import {
  frameOrigin, readBridgeMessage, readStreamEvent, STAND_IN_BASE, withoutOrigin, withPresentTool, type Batch, type RrEvent,
} from '../src/lib/present-protocol';
import { KEEPALIVE_MS, PresentSession, RETRY_MS } from '../src/lib/present-session';

// Presentations (ADR 0418), the person's side: Present on a live Public link,
// the bridge the Artifact origin adds to the frame when the dashboard asks
// (`?present`), and the stream the dashboard posts to its server. The origin
// here serves the real pin tool, recorder and bridge, composed as
// imprint/artifacts/origin.py composes them; the local API is mocked exactly
// as docs/public-link-channels.md describes it.

const TOKEN = 'Q2FuZGxlLXRva2VuLWZvci10ZXN0cw';
const ORIGIN = `http://127.0.0.1:8421/${TOKEN}`;
const ARTIFACTS = join(__dirname, '..', '..', 'artifacts');
const PIN_JS = readFileSync(join(ARTIFACTS, 'pin.js'), 'utf8');
const RECORDER = readFileSync(join(ARTIFACTS, 'vendor', 'rrweb-record-2.4.0.umd.min.cjs'), 'utf8');
const PRESENT_JS = readFileSync(join(ARTIFACTS, 'present.js'), 'utf8');
// As origin.present_script() builds it.
const PRESENT_TOOL = `(function(){var vendor={};(function(define,module,exports){\n${RECORDER}\n}).call(vendor);\n${PRESENT_JS}\n})();`;
const SECRET = 'test-dashboard-secret';
const LINK = 'abcdefghijklmnopqrstuvwx';
const now = Date.now() / 1000;
const agent = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: 'Workbench' };
const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };

const PLANS = `<!DOCTYPE html><html><head><title>Plans</title>
<style>body{font:16px sans-serif} .tall{height:1400px}</style></head><body>
<h1>Plans</h1>
<section><p>Basic</p><p>Pro</p></section>
<form><input type="password" id="secret" aria-label="Password"><input type="text" id="who" aria-label="Who"></form>
<canvas id="chart" width="120" height="60"></canvas>
<script>var c = document.getElementById('chart').getContext('2d'); c.fillStyle = '#c00'; c.fillRect(0, 0, 60, 30);</script>
<div class="tall"></div>
<h2>Pricing</h2>
<p>Ten a month.</p>
<div class="tall"></div>
</body></html>`;

type Pin = { type: 'element'; path: string; x: number; y: number };
const H1: Pin = { type: 'element', path: 'h1:nth-of-type(1)', x: 0.5, y: 0.5 };
const comment = (id: string, text: string, extra: Record<string, unknown> = {}) => ({
  id, version: 'p3', number: 3, text, author: { kind: 'person' }, pin: H1, here: H1, where: 'own', state: 'open',
  at: now - 3600, by: person, resolved: null, addressed: [], ...extra,
});

function detail() {
  return {
    id: 'A-plans', title: 'Pricing page', description: 'Pricing page: what it is.', kind: 'page', project: 'site', tags: [], pinned: false,
    created_at: now - 86400, updated_at: now - 60, number: 3, latest: 'p3', by: agent, created_by: agent, thumbnail: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-plans', workspace: 'default',
    links: [{ link: LINK, version: 'p3', number: 3, host: 'share.example.com', expires_at: now + 3600, created_at: now - 60,
      created_by: person, views: 2, ended: null, live: true }],
    origin: { port: 8421, url: `${ORIGIN}/`, error: null },
    versions: [{
      id: 'p3', number: 3, note: 'Change 3', at: now - 3600, by: agent, task: null, kind: 'page', entry: 'index.html', parent: null,
      restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 1, files: [{ path: 'index.html', size: 200, type: 'text/html' }],
      size: 200, concurrent: false, link: 'http://127.0.0.1:8420/artifacts/?id=A-plans&v=p3', view: `${ORIGIN}/default/A-plans/p3/index.html`,
    }],
  };
}

type Present = {
  name: string; comments: ReturnType<typeof comment>[]; log: string[]; batches: Batch[]; secrets: string[];
  starts: number; stops: number; refuse: boolean; push: (event: Record<string, unknown>) => void;
};

/** The Artifact with a live link, its Comments, the origin serving the
 * Version with the tools asked for, and the local Presentation API. */
async function mockPresent(page: Page, options: { name?: string; comments?: ReturnType<typeof comment>[]; refuse?: boolean } = {}) {
  const queue: Record<string, unknown>[] = [];
  let wake: (() => void) | null = null;
  const state: Present = {
    name: options.name ?? '', comments: options.comments ?? [], log: [], batches: [], secrets: [], starts: 0, stops: 0,
    refuse: !!options.refuse, push: (event) => { queue.push(event); wake?.(); },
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
  await page.route(`${ORIGIN}/**`, route => {
    const url = new URL(route.request().url());
    let html = PLANS;
    const at = () => html.toLowerCase().lastIndexOf('</body');
    // As imprint/artifacts/origin.py adds them: inline, before the last </body>, only when asked.
    if (url.searchParams.has('pin')) html = `${html.slice(0, at())}<script data-kind="page">${PIN_JS}</script>${html.slice(at())}`;
    if (url.searchParams.has('present')) html = `${html.slice(0, at())}<script data-imprint-present>${PRESENT_TOOL}</script>${html.slice(at())}`;
    // Under the policy imprint/artifacts/origin.py serves every Version with.
    const own = `${ORIGIN}/default/A-plans/p3/`;
    const policy = [`default-src 'none'`, `script-src ${own} 'unsafe-inline' 'unsafe-eval'`, `style-src ${own} 'unsafe-inline'`,
      `img-src ${own} data: blob:`, `worker-src ${own} blob:`, `connect-src ${own}`, `form-action 'none'`, `base-uri 'none'`,
      'sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox'].join('; ');
    return route.fulfill({ contentType: 'text/html', body: html, headers: { 'Content-Security-Policy': policy } });
  });
  return state;
}

test.beforeEach(async ({ page }, info) => {
  await base(page);
  await mockUi(page, { mode: info.title.includes('simple') ? 'simple' : 'advanced', tutorials: false });
});

const bar = (page: Page) => page.getByRole('toolbar', { name: 'Presentation' });
const frameOf = (page: Page) => page.frameLocator('iframe');
const keyBatches = (state: Present) => state.batches.filter(batch => batch.key);
const events = (state: Present) => state.batches.flatMap(batch => batch.events);
const rrJson = (state: Present) => JSON.stringify(events(state).filter(e => e.k === 'rr'));

/** The presented frame as a Playwright Frame, once its bridge runs. */
async function presented(page: Page): Promise<Frame> {
  const find = () => page.frames().find(f => f.url().startsWith(ORIGIN) && f.url().includes('present'));
  await expect.poll(() => !!find()).toBe(true);
  const frame = find()!;
  await expect.poll(() => frame.evaluate(() => (window as unknown as { __imprintPresent?: boolean }).__imprintPresent === true)).toBe(true);
  return frame;
}

/** Presses Present with the name already kept, and waits for the first key batch. */
async function startPresenting(page: Page, state: Present) {
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect(bar(page)).toBeVisible();
  const frame = await presented(page);
  await expect.poll(() => keyBatches(state).length).toBeGreaterThan(0);
  return frame;
}

test('presenting asks for the name once, posts a key batch with meta and a full snapshot, then the page as the person uses it', async ({ page }) => {
  const state = await mockPresent(page);
  await page.goto('/artifacts/?id=A-plans');
  const iframe = page.locator('iframe');
  await expect(iframe).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  const naming = page.getByRole('dialog', { name: 'Your name for visitors' });
  await naming.getByLabel('Your name').fill('Alex');
  await naming.getByRole('button', { name: 'Present' }).click();
  await expect.poll(() => state.log.slice(0, 2)).toEqual(['name Alex', 'present']);
  await expect(bar(page)).toContainText('Presenting v3');
  await expect(bar(page).getByLabel('0 following')).toBeVisible();
  // The frame reloads with the recorder and the bridge asked for; the sandbox stays.
  await expect(iframe).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin&present`);
  await expect(iframe).toHaveAttribute('sandbox', 'allow-scripts allow-popups allow-popups-to-escape-sandbox');
  const frame = await presented(page);

  await expect.poll(() => keyBatches(state).length).toBe(1);
  const [first] = state.batches;
  expect(first.key).toBe(true);
  expect(first.events[0]).toEqual({ k: 'meta', name: 'Alex', version: 'p3', base: STAND_IN_BASE });
  expect(first.events.slice(1, 3).map(e => (e.k === 'rr' ? e.e.type : e.k))).toEqual([4, 2]);
  // The frame's own address, behind the stand-in (the fixture's init script adds the secret's fragment in every frame).
  const meta = first.events[1] as { k: 'rr'; e: RrEvent };
  expect(String(meta.e.data.href).startsWith(`${STAND_IN_BASE}index.html?pin&present`)).toBe(true);
  // Every request carried the dashboard's secret, the events stream included.
  await expect.poll(() => state.log.includes('events')).toBe(true);
  expect(new Set(state.secrets)).toEqual(new Set([SECRET]));

  // What the person does in the page streams in batches; a password never leaves masked.
  await frameOf(page).locator('#secret').fill('hunter2-secret');
  await frameOf(page).locator('#who').fill('Dana Visitor');
  await frame.evaluate(() => document.querySelector('h2')!.scrollIntoView());
  await expect.poll(() => rrJson(state)).toContain('Dana Visitor');
  await expect.poll(() => events(state).some(e => e.k === 'where' && e.heading === 'Pricing')).toBe(true);
  expect(state.batches.slice(1).every(batch => !batch.key)).toBe(true);
  // The canvas is sampled: its first picture arrives as a canvas mutation.
  await expect.poll(() => events(state).some(e => e.k === 'rr' && e.e.type === 3 && e.e.data.source === 9)).toBe(true);
  const all = JSON.stringify(state.batches);
  expect(all).not.toContain('hunter2-secret');
  // The Artifact origin's address, which holds its token, never leaves the dashboard.
  expect(all).not.toContain(TOKEN);
  expect(all).not.toContain('127.0.0.1:8421');
});

test('a visitor joining asks for a key batch that carries every Annotation, Comment and the Chapter, and nothing of Imprint\'s is recorded', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [
    comment('C-abc12', 'Make the header darker'),
    comment('C-res34', 'Already done', { state: 'resolved', resolved: { at: now - 60, by: person } }),
  ] });
  const frame = await startPresenting(page, state);
  // The open Comment with a spot shows to visitors from the first key batch; the resolved one does not.
  expect(keyBatches(state)[0].events).toContainEqual(expect.objectContaining({
    k: 'comment', id: 'C-abc12', op: 'add', pin: H1, label: '1', author: 'person', name: 'Alex', text: 'Make the header darker',
  }));
  expect(JSON.stringify(state.batches)).not.toContain('C-res34');

  state.push({ type: 'visitors', count: 3 });
  await expect(bar(page).getByLabel('3 following')).toBeVisible();

  // A highlight: the tool takes a spot through the pin tool, as Comment mode does.
  await bar(page).getByRole('button', { name: 'Highlight' }).click();
  await expect(bar(page).getByRole('status')).toContainText('Click an element');
  await frameOf(page).locator('h1').click({ force: true });
  await expect.poll(() => events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'highlight'))
    .toMatchObject({ pin: { type: 'element', path: 'h1:nth-of-type(1)' }, to: null, text: '' });
  // A callout, with its text.
  await bar(page).getByRole('button', { name: 'Callout' }).click();
  await frameOf(page).locator('section p').first().click({ force: true });
  await bar(page).getByRole('form', { name: 'New callout' }).getByLabel('Callout text').fill('Our cheapest plan');
  await bar(page).getByRole('button', { name: 'Add' }).click();
  await expect.poll(() => events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'callout'))
    .toMatchObject({ pin: { type: 'element', path: 'section:nth-of-type(1) > p:nth-of-type(1)' }, text: 'Our cheapest plan' });
  // An arrow, from one spot to another.
  await bar(page).getByRole('button', { name: 'Arrow' }).click();
  await frameOf(page).locator('h1').click({ force: true });
  await expect(bar(page).getByRole('status')).toContainText('Now click where it points');
  await frameOf(page).locator('section p').nth(1).click({ force: true });
  await expect.poll(() => events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'arrow'))
    .toMatchObject({ pin: { path: 'h1:nth-of-type(1)' }, to: { path: 'section:nth-of-type(1) > p:nth-of-type(2)' } });
  await expect(bar(page).getByRole('list', { name: 'Annotations' }).getByRole('listitem')).toHaveCount(4);
  // The person's frame draws them, in the bridge's own layer.
  await expect.poll(() => frame.evaluate(() => document.querySelector('[data-imprint-present]')?.shadowRoot?.querySelectorAll('[data-annotation]').length ?? 0))
    .toBeGreaterThanOrEqual(3);
  await expect(frameOf(page).getByText('Our cheapest plan')).toBeVisible();

  // A Chapter.
  await bar(page).getByRole('button', { name: 'Chapter' }).click();
  await bar(page).getByLabel('Chapter title').fill('Pricing');
  await bar(page).getByRole('button', { name: 'Start chapter' }).click();
  await expect(bar(page)).toContainText('Chapter: Pricing');
  await expect.poll(() => events(state).some(e => e.k === 'chapter' && e.title === 'Pricing')).toBe(true);
  // Removing one takes it away for visitors too.
  await bar(page).getByRole('button', { name: 'Remove highlight' }).click();
  const highlight = events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'highlight')!;
  await expect.poll(() => events(state).some(e => e.k === 'annotation' && e.op === 'remove' && e.id === (highlight as { id: string }).id))
    .toBe(true);

  // A visitor joins: the server asks, the bridge takes a full snapshot, and the key batch carries everything still shown.
  state.push({ type: 'snapshot' });
  await expect.poll(() => keyBatches(state).length).toBe(2);
  const key = keyBatches(state)[1].events;
  expect(key.map(e => (e.k === 'rr' ? `rr${e.e.type}` : e.k === 'annotation' && e.op === 'add' ? e.shape : e.k))).toEqual(
    ['meta', 'rr4', 'rr2', 'callout', 'arrow', 'comment', 'chapter', 'where']);
  expect(key[0]).toEqual({ k: 'meta', name: 'Alex', version: 'p3', base: STAND_IN_BASE });
  // Events before the snapshot went first, in their own batch.
  const keyAt = state.batches.indexOf(keyBatches(state)[1]);
  expect(state.batches.slice(0, keyAt).some(batch => !batch.key && batch.events.length > 0)).toBe(true);

  // Nothing Imprint drew in the page is in the recording: no pin, marker, callout text or layer.
  const recorded = rrJson(state);
  for (const ours of ['Our cheapest plan', 'data-annotation', 'data-imprint-pins', 'data-imprint-present', 'callout', 'imprintPin', 'rrwebRecord']) {
    expect(recorded, ours).not.toContain(ours);
  }
  // The page's own content is.
  expect(recorded).toContain('Basic');
});

test('the person hides a Comment from visitors and shows it again, and a visitor\'s Comment arriving live shows as a pin', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-abc12', 'Make the header darker')] });
  await startPresenting(page, state);
  const item = page.getByRole('region', { name: /Comments/ }).getByRole('listitem', { name: 'Comment 1' });
  await item.getByRole('button', { name: 'Hide from visitors' }).click();
  await expect.poll(() => events(state).some(e => e.k === 'comment' && e.op === 'hide' && e.id === 'C-abc12')).toBe(true);
  expect(events(state).find(e => e.k === 'comment' && e.op === 'hide')).toEqual({ k: 'comment', id: 'C-abc12', op: 'hide', t: expect.any(Number) });
  await item.getByRole('button', { name: 'Show to visitors' }).click();
  await expect.poll(() => events(state).filter(e => e.k === 'comment' && e.op === 'add' && e.id === 'C-abc12').length).toBe(2);

  // The device stored a visitor's Comment and names it on the stream; the dashboard reads it with the Comments.
  const spot = { type: 'element', path: 'section:nth-of-type(1) > p:nth-of-type(2)', x: 0.2, y: 0.5 };
  state.comments = [...state.comments, comment('C-vis44', 'Is Pro yearly?', {
    author: { kind: 'visitor', name: 'Dana', link: LINK }, pin: spot, here: spot }) as ReturnType<typeof comment>];
  state.push({ type: 'comment', id: 'C-vis44' });
  await expect.poll(() => events(state).find(e => e.k === 'comment' && e.op === 'add' && e.id === 'C-vis44')).toMatchObject({
    pin: spot, label: '2', author: 'visitor', name: 'Dana', text: 'Is Pro yearly?',
  });
  await expect(page.getByRole('region', { name: /Comments/ }).getByRole('listitem', { name: 'Comment 2' })).toContainText('“Dana” (unverified)');
});

test('Stop posts the end, then stops, and the frame shows the Version alone again', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  await bar(page).getByRole('button', { name: 'Stop' }).click();
  await expect.poll(() => state.stops).toBe(1);
  expect(state.log.slice(-2)).toEqual(['end', 'stop']);
  expect(state.batches.at(-1)!.events.at(-1)).toEqual({ k: 'end', reason: 'stopped' });
  await expect(bar(page)).toHaveCount(0);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
  const posted = state.batches.length;
  await page.waitForTimeout(600);
  expect(state.batches.length).toBe(posted);
  await expect(page.getByRole('button', { name: 'Present', exact: true })).toBeVisible();
});

test('the end of the Presentation on the server leaves presenting mode with a notice', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  state.push({ type: 'end', reason: 'link-ended' });
  await expect(page.getByRole('status').filter({ hasText: 'ended with its link' })).toBeVisible();
  await expect(bar(page)).toHaveCount(0);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
  expect(state.stops).toBe(0);
});

test('a link the server cannot present says why and starts nothing', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', refuse: true });
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect(page.getByText('No relay connection announced the link')).toBeVisible();
  await expect(bar(page)).toHaveCount(0);
  expect(state.starts).toBe(1);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
});

test('the dashboard takes the bridge\'s messages only from the presented frame, only in their shapes, rebuilt', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const forged = (marker: string) => ({ imprint: 'present', v: 1, type: 'events',
    events: [{ type: 3, timestamp: Date.now(), data: { source: 2, type: 1, id: 1, x: 1, y: 1, marker } }] });
  // From the dashboard's own window, and from another frame of it.
  await page.evaluate((message) => window.postMessage(message, '*'), forged('from-the-dashboard'));
  await page.evaluate((message) => {
    const other = document.createElement('iframe');
    other.srcdoc = `<script>parent.postMessage(${JSON.stringify(message)}, '*')</script>`;
    document.body.appendChild(other);
  }, forged('from-another-frame'));
  // From the frame, nothing outside the documented shapes.
  for (const message of [
    { ...forged('wrong-version'), v: 2 },
    { ...forged('wrong-type'), events: [{ type: 9, timestamp: 1, data: { marker: 'wrong-type' } }] },
    { imprint: 'present', v: 1, type: 'snapshot', events: [{ type: 2, timestamp: 1, data: { marker: 'half-snapshot' } }] },
    { imprint: 'present', v: 1, type: 'where', heading: 'long-heading'.repeat(40) },
    { imprint: 'pin', v: 1, type: 'events', events: forged('other-protocol').events },
  ]) await frame.evaluate((sent) => parent.postMessage(sent, '*'), message);
  // A well-formed message from the frame is the page's, passed on rebuilt: only an event's type, data and time.
  await frame.evaluate((sent) => parent.postMessage(sent, '*'), {
    ...forged('from-the-frame'), events: [{ ...forged('from-the-frame').events[0], extra: 'dropped-field' }] });
  await expect.poll(() => rrJson(state)).toContain('from-the-frame');
  await page.waitForTimeout(500);
  const all = JSON.stringify(state.batches);
  for (const marker of ['from-the-dashboard', 'from-another-frame', 'wrong-version', 'wrong-type', 'half-snapshot', 'long-heading',
    'other-protocol', 'dropped-field']) expect(all, marker).not.toContain(marker);
  expect(keyBatches(state)).toHaveLength(1);
});

test('the simple dashboard shows the same Present button and presenter bar', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  for (const name of ['Callout', 'Highlight', 'Arrow', 'Chapter', 'Stop']) {
    await expect(bar(page).getByRole('button', { name })).toBeVisible();
  }
  await expect(bar(page).getByLabel('0 following')).toBeVisible();
});

test('Present in the Public links list presents that link', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: /Public links/ }).click();
  await page.getByRole('dialog').getByRole('listitem', { name: 'Link to v3, live' }).getByRole('button', { name: 'Present' }).click();
  await expect(bar(page)).toContainText('Presenting v3');
  await expect.poll(() => state.starts).toBe(1);
});

test('the Presentation protocol reads only its documented shapes', () => {
  const meta = { type: 4, timestamp: 1, data: { href: 'x', width: 1, height: 1 } };
  const full = { type: 2, timestamp: 2, data: { node: {}, initialOffset: { left: 0, top: 0 } } };
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'ready', extra: 1 })).toEqual({ type: 'ready' });
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'snapshot', events: [meta, full] })).toEqual({ type: 'snapshot', events: [meta, full] });
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'snapshot', events: [full, meta] })).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'events', events: [] })).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'events', events: [{ ...meta, data: [] }] })).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'events', events: [{ ...meta, timestamp: Number.NaN }] })).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'where', heading: 'Pricing' })).toEqual({ type: 'where', heading: 'Pricing' });
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'where', heading: 'x'.repeat(201) })).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'eval', code: '1' })).toBeNull();
  expect(readStreamEvent({ type: 'visitors', count: 2 })).toEqual({ type: 'visitors', count: 2 });
  expect(readStreamEvent({ type: 'visitors', count: -1 })).toBeNull();
  expect(readStreamEvent({ type: 'comment', id: 'C-7k2pq', text: 'ignored' })).toEqual({ type: 'comment', id: 'C-7k2pq' });
  expect(readStreamEvent({ type: 'comment', id: '<img>' })).toBeNull();
  expect(readStreamEvent({ type: 'end', reason: 'link-ended' })).toEqual({ type: 'end', reason: 'link-ended' });
  expect(readStreamEvent({ type: 'end', reason: '<b>' })).toEqual({ type: 'end', reason: 'ended' });
  expect(withPresentTool('http://o/t/a/v/index.html?pin')).toBe('http://o/t/a/v/index.html?pin&present');
  expect(withPresentTool('http://o/t/a/v/index.html#top')).toBe('http://o/t/a/v/index.html?present#top');
  const origin = frameOrigin(`${ORIGIN}/default/A-plans/p3/site/index.html`)!;
  expect(origin).toEqual({ base: `${ORIGIN}/default/A-plans/p3/`, root: `${ORIGIN}/`, token: TOKEN });
  expect(withoutOrigin({ src: `${ORIGIN}/default/A-plans/p3/logo.png`, other: `${ORIGIN}/default/A-other/v1/x.png`, text: `my ${TOKEN}` }, origin))
    .toEqual({ src: `${STAND_IN_BASE}logo.png`, other: 'https://origin.imprint.invalid/default/A-other/v1/x.png', text: 'my token' });
  expect(frameOrigin('http://127.0.0.1:8421/short')).toBeNull();
});

test('a session posts nothing before its first key batch, keeps the Presentation alive, and starts over after a failed post', async () => {
  let clock = 1_000_000;
  const sent: Batch[] = [];
  const later: (() => void)[] = [];
  let failing = false;
  let asked = 0;
  let ended = 0;
  const session = new PresentSession({
    name: 'Alex', version: 'p3', origin: frameOrigin(`${ORIGIN}/default/A-plans/p3/index.html`)!,
    send: async (batch) => { if (failing) throw new Error('offline'); sent.push(batch); return sent.length > 20 ? 'ended' : 'ok'; },
    askSnapshot: () => { asked += 1; }, onEnded: () => { ended += 1; },
    now: () => clock, later: (run) => { later.push(run); },
  });
  const settle = () => new Promise(resolve => setTimeout(resolve, 0));
  const meta = { type: 4, timestamp: 1, data: { href: `${ORIGIN}/default/A-plans/p3/index.html`, width: 1, height: 1 } };
  const full = { type: 2, timestamp: 2, data: { node: {} } };
  const move = { type: 3, timestamp: 3, data: { source: 1 } };

  // Before the first key batch, the page's events help nobody; an Annotation waits for that batch.
  session.takeEvents([move]);
  session.addAnnotation({ id: 'a1', shape: 'highlight', pin: H1, to: null, text: '', t: 5 });
  session.tick();
  await settle();
  expect(sent).toEqual([]);
  // Idle, it posts an empty batch at least every few seconds.
  clock += KEEPALIVE_MS;
  session.tick();
  await settle();
  expect(sent).toEqual([{ key: false, events: [] }]);
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[1].key).toBe(true);
  expect(sent[1].events.map(e => e.k)).toEqual(['meta', 'rr', 'rr', 'annotation']);
  expect(JSON.stringify(sent[1])).toContain(`${STAND_IN_BASE}index.html`);
  session.takeEvents([move]);
  session.tick();
  await settle();
  expect(sent[2]).toEqual({ key: false, events: [{ k: 'rr', e: move }] });

  // A post that fails drops what waits and asks for a new snapshot a little later.
  failing = true;
  session.takeEvents([move]);
  session.tick();
  await settle();
  expect(later).toHaveLength(1);
  expect(asked).toBe(0);
  failing = false;
  later[0]();
  expect(asked).toBe(1);
  session.takeEvents([move]);
  session.tick();
  await settle();
  expect(sent).toHaveLength(3);
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[3].key).toBe(true);

  // Stop posts the end after what waits.
  session.startChapter('Pricing');
  await session.stop();
  expect(sent.at(-1)!.events.map(e => e.k)).toEqual(['chapter', 'end']);
  expect(session.live).toBe(false);
  expect(ended).toBe(0);
  expect(RETRY_MS).toBeGreaterThan(0);
});
