import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, type Page, type Route } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import { DEMO_LIMIT, DemoRecording, demoEventBytes, demoLimit, demoUsage } from '../src/lib/demo-recording';
import type { Batch } from '../src/lib/present-protocol';

// Saving a Presentation as a Demo (ADR 0419): what the presenter bar keeps
// while it presents, measured as imprint/artifacts/demos.py measures it, and
// the bar's meter and Save as a Demo when it stops. The presenting side is
// mocked as in artifact-present.spec.ts.

/** A batch of `count` events of about `each` bytes. */
function batch(count: number, each: number, key = false) {
  const filler = 'x'.repeat(Math.max(0, each - demoEventBytes({ k: 'chapter', title: '', t: 1 })));
  return { key, events: Array.from({ length: count }, () => ({ k: 'chapter', title: filler, t: 1 })) };
}

test.describe('what a recording keeps', () => {
  test('the presented files take the events\' room, at most half of it', () => {
    expect(demoLimit()).toBe(DEMO_LIMIT);
    expect(demoLimit(1000)).toBe(DEMO_LIMIT - 1000);
    expect(demoLimit(DEMO_LIMIT * 3)).toBe(DEMO_LIMIT - Math.floor(DEMO_LIMIT / 2));
    expect(demoLimit(-5)).toBe(DEMO_LIMIT);
    expect(demoUsage(10, 1000)).toEqual({ used: 10, limit: DEMO_LIMIT - 1000, share: 0, warn: false, full: false, warn_at: 0.8 });
    // An event counts as its line in UTF-8 and the line's end.
    expect(demoEventBytes({ k: 'chapter', title: 'Été', t: 1 })).toBe(new TextEncoder().encode('{"k":"chapter","title":"Été","t":1}').length + 1);
  });

  test('the batch that would cross the limit is not kept, nor any after it, so the save fits one request', () => {
    // A large presented Version: its files take half the room.
    const presented = DEMO_LIMIT - 10_000;
    const limit = demoLimit(presented);
    const recording = new DemoRecording(presented);
    const big = batch(10, Math.ceil(limit / 25)); // 40% of the room
    expect(recording.add(big).share).toBeCloseTo(0.4, 2);
    expect(recording.add(big)).toMatchObject({ warn: true, full: false });
    expect(recording.usage().warn).toBe(true);
    const kept = recording.used;
    // 40% more would cross the limit: that batch goes, and so does a small one after it, though it would fit.
    expect(recording.add(big)).toMatchObject({ used: kept, full: true });
    const small = batch(1, 100);
    recording.add(small);
    expect(recording.batches).toEqual([big, big]);
    expect(recording.used).toBe(kept);
    expect(recording.used).toBeLessThanOrEqual(limit);
    expect(recording.skipped).toBe(2);
    expect(recording.usage().full).toBe(true);
    // What is kept is what the server counts: every event's line.
    expect(recording.used).toBe(recording.batches.flatMap((b) => b.events).reduce((sum, e) => sum + demoEventBytes(e), 0));
  });

  test('the person\'s place and pointer are not kept: a Demo replays the person\'s own view', () => {
    const recording = new DemoRecording();
    const spot = { type: 'element' as const, path: 'h1:nth-of-type(1)', x: 0.5, y: 0 };
    const chapter = { k: 'chapter' as const, title: 'Pricing', t: 1 };
    recording.add({ key: false, events: [{ k: 'place', page: 'index.html', spot, t: 1 }, { k: 'pointer', at: null, t: 2 }] });
    expect(recording.empty).toBe(true);
    expect(recording.used).toBe(0);
    recording.add({ key: true, events: [{ k: 'place', page: 'index.html', spot, t: 1 }, chapter,
      { k: 'pointer', at: { page: 'index.html', spot }, t: 2 }] });
    expect(recording.batches).toEqual([{ key: true, events: [chapter] }]);
    expect(recording.used).toBe(demoEventBytes(chapter));
  });

  test('empty batches are not kept and a recording starts empty', () => {
    const recording = new DemoRecording();
    expect(recording.empty).toBe(true);
    recording.add({ key: false, events: [] });
    expect(recording.empty).toBe(true);
    recording.add(batch(2, 50, true));
    expect(recording.empty).toBe(false);
    expect(recording.usage()).toMatchObject({ used: 100, limit: DEMO_LIMIT, full: false, warn: false });
  });
});

// ── The presenter bar: the meter while presenting, Save as a Demo when it stops ──

const TOKEN = 'Q2FuZGxlLXRva2VuLWZvci10ZXN0cw';
const ORIGIN = `http://127.0.0.1:8421/${TOKEN}`;
const ARTIFACTS = join(__dirname, '..', '..', 'artifacts');
// The tools origin.py adds under the presented folder: the pin tool, and rrweb's recorder with the bridge.
const DECK_TOOL = "<script>" + readFileSync(join(ARTIFACTS, 'deck.js'), 'utf8') + "</script>";
const PIN_TOOL = `<script data-kind="page">${readFileSync(join(ARTIFACTS, 'pin.js'), 'utf8')}</script>`;
const PRESENT_TOOL = '<script data-imprint-present>(function(){var vendor={};(function(define,module,exports){\n'
  + `${readFileSync(join(ARTIFACTS, 'vendor', 'rrweb-record-2.4.0.umd.min.cjs'), 'utf8')}\n}).call(vendor);\n`
  + `${readFileSync(join(ARTIFACTS, 'present.js'), 'utf8')}\n})();</script>`;
const LINK = 'abcdefghijklmnopqrstuvwx';
const now = Date.now() / 1000;
const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };
const PLANS = '<!DOCTYPE html><html><head><title>Plans</title></head><body><h1>Plans</h1><p id="price">Ten a month.</p></body></html>';

type Saving = { batches: Batch[]; saves: Record<string, unknown>[]; demos: object[]; stream: (event: object) => void };

/** A page with a live link, presented with the name kept, and the Demo routes. `size` is the Version's bytes; `page` its entry. */
async function mockPresenting(page: Page, { size = 200, html = PLANS, demos = [] as object[], kind = 'page' } = {}) {
  const queue: object[] = [];
  let wake: (() => void) | null = null;
  const state: Saving = { batches: [], saves: [], demos, stream: (event) => { queue.push(event); wake?.(); } };
  const version = {
    id: 'p3', number: 3, note: 'Change 3', at: now - 3600, by: person, task: null, kind, entry: 'index.html', parent: null,
    restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 1,
    files: [{ path: 'index.html', size, type: 'text/html' }], size, concurrent: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-plans&v=p3', view: `${ORIGIN}/default/A-plans/p3/index.html`,
  };
  const detail = {
    id: 'A-plans', title: 'Pricing page', description: 'Pricing page: what it is.', kind, project: 'site', tags: [], pinned: false,
    created_at: now - 86400, updated_at: now - 60, number: 3, latest: 'p3', by: person, created_by: person, thumbnail: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-plans', workspace: 'default', origin: { port: 8421, url: `${ORIGIN}/`, error: null },
    links: [{ link: LINK, version: 'p3', number: 3, host: 'share.example.com', expires_at: now + 3600, created_at: now - 60,
      created_by: person, views: 0, ended: null, live: true }],
    versions: [version],
  };
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, (route) => route.fulfill({ json: detail }));
  await page.route(/\/api\/artifacts\/A-plans\/comments(\?.*)?$/, (route) => route.fulfill({
    json: { artifact: 'A-plans', version: 'p3', number: 3, open: 0, comments: [] } }));
  await page.route('**/api/config/share.presenter_name', (route) => route.fulfill({
    json: { key: 'share.presenter_name', value: 'Alex', source: 'config' } }));
  await page.route(/\/api\/artifacts\/A-plans\/demos(\?.*)?$/, async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { demos: state.demos } });
    const body = route.request().postDataJSON() as Record<string, unknown>;
    state.saves.push(body);
    const id = (body.demo as string | undefined) ?? 'A-demo1';
    return route.fulfill({ json: { ...detail, id, kind: 'demo', title: body.demo ? 'Launch walkthrough' : body.title, number: body.demo ? 3 : 1,
      links: [], versions: [], saved: { kept: 9, cut: 0, dropped: 0, redacted: {}, length: 1200, usage: {}, carried: 1, left_out: [] } } });
  });
  await page.route(new RegExp(`/api/artifacts/A-plans/links/${LINK}/present(/[a-z]+)?(\\?.*)?$`), async (route: Route) => {
    const rest = new URL(route.request().url()).pathname.split('/present')[1];
    if (rest === '') return route.fulfill({ json: { presentation: '0011223344556677' } });
    if (rest === '/frames') {
      state.batches.push(route.request().postDataJSON() as Batch);
      return route.fulfill({ status: 204 });
    }
    if (rest === '/stop') return route.fulfill({ status: 204 });
    if (rest === '/events') {
      if (!queue.length) await new Promise<void>((resolve) => { wake = resolve; setTimeout(resolve, 10_000); });
      wake = null;
      const body = queue.splice(0).map((event) => `data: ${JSON.stringify(event)}\n\n`).join('');
      try { await route.fulfill({ status: 200, headers: { 'content-type': 'text/event-stream' }, body }); } catch { /* closed */ }
      return;
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.route(`${ORIGIN}/**`, (route) => {
    const own = `${ORIGIN}/default/A-plans/p3/`;
    const url = new URL(route.request().url());
    let path = url.href.startsWith(own) ? url.pathname.slice(new URL(own).pathname.length) : '';
    const folder = /^\.present-[A-Za-z0-9_-]{16,64}\//.exec(path);
    if (folder) path = path.slice(folder[0].length);
    if (path !== 'index.html') return route.fulfill({ status: 404, body: 'Not found' });
    const at = html.toLowerCase().lastIndexOf('</body');
    const tools = (kind === 'deck' ? DECK_TOOL : '') +
      (folder || url.searchParams.has('pin') ? PIN_TOOL.replace('data-kind="page"', 'data-kind="' + kind + '"') : '') +
      (folder ? PRESENT_TOOL : '');
    const body = html.slice(0, at) + tools + html.slice(at);
    const policy = [`default-src 'none'`, `script-src ${own} 'unsafe-inline' 'unsafe-eval'`, `style-src ${own} 'unsafe-inline'`,
      `img-src ${own} data: blob:`, `worker-src ${own} blob:`, `connect-src ${own}`, `form-action 'none'`, `base-uri 'none'`,
      'sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox'].join('; ');
    return route.fulfill({ contentType: 'text/html', body, headers: { 'Content-Security-Policy': policy } });
  });
  return state;
}

const bar = (page: Page) => page.getByRole('toolbar', { name: 'Presentation' });
const saveForm = (page: Page) => page.getByRole('form', { name: 'Save as a Demo' });
/** The posted batches a Demo keeps: without the person's place and pointer (ADR 0426), and none left empty. */
const withEvents = (state: Saving) => state.batches
  .map((posted) => ({ ...posted, events: posted.events.filter((e) => e.k !== 'place' && e.k !== 'pointer') }))
  .filter((posted) => posted.events.length > 0);

async function present(page: Page, state: Saving) {
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect(bar(page)).toBeVisible();
  // The first key batch snapshots the whole page: the meter's test page is most of a Demo's room, which under a
  // full parallel run takes longer than the default 5 seconds, as its second snapshot below does.
  await expect.poll(() => state.batches.filter((posted) => posted.key).length, { timeout: 30_000 }).toBeGreaterThan(0);
}

test.describe('the presenter bar', () => {
  test.beforeEach(async ({ page }) => {
    await base(page);
    await mockUi(page, { mode: 'advanced', tutorials: false });
  });

  test('a deck saves a Chapter for each slide shown, with its stable id and title', async ({ page }) => {
    const html = '<!doctype html><body><section id="intro"><h1>Overview</h1></section>' +
      '<section id="cost" data-title="Three plans"><h1>Pricing</h1></section><section id="end">End</section></body>';
    const state = await mockPresenting(page, { html, kind: 'deck' });
    await present(page, state);
    const chapters = (batches: Batch[]) => batches.flatMap((b) => b.events)
      .filter((e) => e.k === 'chapter').map((e) => [e.slide, e.title]);
    const shown = [['intro', 'Overview'], ['cost', 'Three plans'], ['end', 'end']];
    await expect.poll(() => chapters(state.batches)).toEqual(shown.slice(0, 1));
    for (let i = 1; i < shown.length; i++) {
      await page.getByRole('button', { name: 'Next slide', exact: true }).click();
      await expect.poll(() => chapters(state.batches)).toEqual(shown.slice(0, i + 1));
    }
    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await saveForm(page).getByRole('button', { name: 'Save Demo' }).click();
    await expect.poll(() => state.saves.length).toBe(1);
    expect(chapters(state.saves[0].batches as Batch[])).toEqual(shown);
  });

  test('stopping offers to save the Presentation as a new Demo with every batch it posted', async ({ page }) => {
    const state = await mockPresenting(page);
    await present(page, state);
    const meter = bar(page).getByRole('meter', { name: 'Demo recording' });
    await expect(meter).toHaveAttribute('aria-valuetext', '0%');
    await bar(page).getByRole('button', { name: 'Chapter' }).click();
    await bar(page).getByLabel('Chapter title').fill('Pricing');
    await bar(page).getByRole('button', { name: 'Start chapter' }).click();
    await expect.poll(() => state.batches.some((posted) => posted.events.some((e) => e.k === 'chapter'))).toBe(true);
    await expect(saveForm(page)).toHaveCount(0);

    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect(bar(page)).toHaveCount(0);
    const form = saveForm(page);
    await expect(form).toContainText('Save this Presentation of v3 as a Demo?');
    await expect(form.getByLabel('Demo title')).toHaveValue('Demo of Pricing page');
    // No Demo replays this Artifact yet: there is nothing to choose.
    await expect(form.getByRole('radio')).toHaveCount(0);
    await form.getByLabel('Demo title').fill('Pricing walkthrough');
    await form.getByRole('button', { name: 'Save Demo' }).click();
    await expect.poll(() => state.saves.length).toBe(1);
    const [save] = state.saves;
    // Exactly what reached the link, the end included, in order, but the person's place and pointer, which reached it too.
    expect(state.batches.some((posted) => posted.events.some((e) => e.k === 'place'))).toBe(true);
    expect(save).toEqual({ batches: withEvents(state), link: LINK, version: 'p3', title: 'Pricing walkthrough' });
    expect(withEvents(state).at(-1)!.events.at(-1)).toEqual({ k: 'end', reason: 'stopped' });
    await expect(saveForm(page)).toHaveCount(0);
    const done = page.getByRole('status', { name: 'Saved Demo' });
    await expect(done.getByRole('link', { name: 'Pricing walkthrough' })).toHaveAttribute('href', '/artifacts/?id=A-demo1');
  });

  test('a Presentation is saved into a Demo that replays the Artifact when chosen, or discarded', async ({ page }) => {
    const state = await mockPresenting(page, { demos: [{ id: 'A-demo1', title: 'Launch walkthrough', number: 2, latest: 'd2',
      updated_at: now - 60, presents: ['p3'], link: LINK }] });
    await present(page, state);
    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await saveForm(page).getByRole('button', { name: 'Discard' }).click();
    await expect(saveForm(page)).toHaveCount(0);
    expect(state.saves).toEqual([]);

    // Presenting again: this time into the Demo there is.
    const before = state.batches.length;
    await page.getByRole('button', { name: 'Present', exact: true }).click();
    await expect.poll(() => state.batches.slice(before).some((posted) => posted.key)).toBe(true);
    await bar(page).getByRole('button', { name: 'Stop' }).click();
    const form = saveForm(page);
    await expect(form.getByRole('radio', { name: 'A new Demo' })).toBeChecked();
    await form.getByRole('radio', { name: /A new Version of Launch walkthrough/ }).check();
    await expect(form.getByLabel('Demo title')).toHaveCount(0);
    await form.getByRole('button', { name: 'Save Demo' }).click();
    await expect.poll(() => state.saves.length).toBe(1);
    // Only the second Presentation's batches, into the chosen Demo, which keeps its title.
    expect(state.saves[0]).toEqual({ batches: withEvents({ ...state, batches: state.batches.slice(before) }), link: LINK, version: 'p3',
      title: '', demo: 'A-demo1' });
    await expect(page.getByRole('status', { name: 'Saved Demo' }).getByRole('link', { name: 'Launch walkthrough' })).toBeVisible();
  });

  test('a Demo is not presented itself', async ({ page }) => {
    const state = await mockPresenting(page, { kind: 'demo' });
    await page.goto('/artifacts/?id=A-plans');
    await page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: /^Share/ }).click();
    await expect(page.getByRole('button', { name: /Public links/ })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Present', exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Present/ })).toHaveCount(0);
    expect(state.batches).toEqual([]);
  });

  test('the meter warns as the Demo fills and says when it is full, and the Demo keeps what fitted', async ({ page }) => {
    // Two snapshots of a page that is most of a Demo's room: about 13 s alone, past 30 under a full parallel run.
    test.slow();
    // A Version as large as a Demo lets its files take: the events have half of it. One snapshot of this page takes
    // about 84% of that, so the second, asked for by a visitor joining, would cross it.
    const room = demoLimit(DEMO_LIMIT);
    const html = '<!DOCTYPE html><html><head><title>Plans</title></head><body><h1>Plans</h1><p id="big"></p>'
      + `<script>document.getElementById('big').textContent = 'x'.repeat(${Math.round(room * 0.84)});</script></body></html>`;
    const state = await mockPresenting(page, { size: DEMO_LIMIT, html });
    await present(page, state);
    const meter = bar(page).getByRole('meter', { name: 'Demo recording' });
    await expect(meter).toHaveAttribute('aria-valuetext', '84%');
    await expect(bar(page).getByRole('status').filter({ hasText: 'The Demo is 84% full' })).toBeVisible();

    state.stream({ type: 'snapshot' });
    await expect.poll(() => state.batches.filter((posted) => posted.key).length, { timeout: 30_000 }).toBe(2);
    await expect(meter).toHaveAttribute('aria-valuetext', 'Full');
    await expect(bar(page).getByRole('status').filter({ hasText: 'The Demo is full' })).toBeVisible();
    // The Presentation goes on for visitors.
    await expect(bar(page)).toContainText('Presenting v3');

    await bar(page).getByRole('button', { name: 'Stop' }).click();
    const form = saveForm(page);
    await expect(form).toContainText('The Demo filled before you stopped');
    await form.getByRole('button', { name: 'Save Demo' }).click();
    await expect.poll(() => state.saves.length, { timeout: 30_000 }).toBe(1);
    // Up to the second key batch: the one that would have crossed the limit is not sent, nor what came after it.
    const kept = state.saves[0].batches as Batch[];
    const second = state.batches.indexOf(state.batches.filter((posted) => posted.key)[1]);
    expect(kept).toEqual(withEvents({ ...state, batches: state.batches.slice(0, second) }));
    expect(kept.filter((posted) => posted.key)).toHaveLength(1);
    const bytes = kept.flatMap((posted) => posted.events).reduce((sum, event) => sum + demoEventBytes(event), 0);
    expect(bytes).toBeLessThanOrEqual(room);
  });
});
