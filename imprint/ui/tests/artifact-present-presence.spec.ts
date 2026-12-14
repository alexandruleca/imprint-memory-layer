import { test, expect, type Frame, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import {
  bar, detail, events, frameOf, H1, keyBatches, mockPresent, ORIGIN, rrJson, SECRET, startPresenting, type Present,
} from './present-fixtures';
import {
  MAX_PRESENCE, PRESENCE_COLOURS, presenceColour, presentedOrigin, presentedPage, readBridgeMessage, readStreamEvent, toBridge,
  type PresenceVisitor, type StreamEvent,
} from '../src/lib/present-protocol';
import { withPinTool } from '../src/lib/pin-protocol';
import { drawnOn, PresenceStore, targetOf, wantedSpots } from '../src/lib/presence-store';

// Presence (ADR 0425), the person's side: the visitors the person's server
// names on the events stream (mocked here as docs/public-link-channels.md
// describes it), drawn in the dashboard's own layer over the presented frame,
// listed beside how many follow, Go to, and Ask everyone to follow. The
// frame runs the real pin tool, recorder and bridge (present-fixtures.ts).

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

type Spot = { type: 'element'; path: string; x: number; y: number };
const H2: Spot = { type: 'element', path: 'h2:nth-of-type(1)', x: 0.25, y: 0.5 };
const ABOUT_P: Spot = { type: 'element', path: 'p:nth-of-type(1)', x: 0.5, y: 0.5 };
const visitor = (id: number, name: string, extra: Partial<PresenceVisitor> = {}): PresenceVisitor => ({
  id, name, following: false, hidden: false, touch: false, where: null, ...extra,
});
// A follower, one who looks around on the page the person shows, one on another page, and one without a pointer.
const ANA = visitor(9, 'Ana', { following: true });
const BEN = visitor(12, 'Ben', { where: { page: 'index.html', heading: 'Pricing' } });
const CY = visitor(21, 'Cy', { where: { page: 'docs/about.html', heading: 'About us' } });
const DEE = visitor(30, 'Dee', { hidden: true, touch: true, where: { page: 'index.html', heading: 'Plans' } });
const NAMES = ['Ana', 'Ben', 'Cy', 'Dee'];
const at = (page: string, spot: Spot, view?: { x: number; y: number }) => ({ page, spot, ...(view ? { view } : {}) });

const layer = (page: Page) => page.locator('[data-presence-layer]');
const pointer = (page: Page, id: number) => page.locator(`[data-presence-pointer="${id}"]`);
const tag = (page: Page, id: number) => page.locator(`[data-presence-tag="${id}"]`);
const ripple = (page: Page, id: number) => page.locator(`[data-presence-ping="${id}"]`);
const visitorsList = (page: Page) => bar(page).getByRole('list', { name: 'Visitors' });
const openVisitors = (page: Page) => bar(page).getByRole('button', { name: /^Visitors/ }).click();

/** Where something the layer draws is, from the top left corner of the frame's view; null when it is not drawn. */
async function drawnAt(page: Page, selector: string) {
  return page.evaluate((sel) => {
    const drawn = document.querySelector(sel);
    if (!drawn) return null;
    const frame = document.querySelector('iframe')!.getBoundingClientRect();
    const box = drawn.getBoundingClientRect();
    return { x: box.left - frame.left, y: box.top - frame.top, right: box.right - frame.left, bottom: box.bottom - frame.top,
      width: frame.width, height: frame.height };
  }, selector);
}

/** A spot's point in the frame's view, as the page lays it out now. */
async function spotIn(frame: Frame, spot: Spot) {
  return frame.evaluate(({ path, x, y }) => {
    const box = document.body.querySelector(`:scope > ${path}`)!.getBoundingClientRect();
    return { x: box.left + x * box.width, y: box.top + y * box.height };
  }, spot);
}

const distance = async (page: Page, selector: string, want: { x: number; y: number }) => {
  const drawn = await drawnAt(page, selector);
  return drawn ? Math.hypot(drawn.x - want.x, drawn.y - want.y) : Infinity;
};

/** The colour a pointer's name is drawn in. */
const labelColour = (page: Page, id: number) => pointer(page, id).locator('span').first()
  .evaluate((label) => getComputedStyle(label).backgroundColor);
const rgb = (hex: string) => `rgb(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(', ')})`;

/** Presence must never be posted: not as an event, nor a visitor's name or spot in any batch or in the recording. */
function expectNothingOfPresencePosted(state: Present, ...spots: string[]) {
  const kinds = new Set(events(state).map((event) => (event as { k: string }).k));
  for (const kind of ['presence', 'pointers', 'ping', 'follow']) expect(kinds.has(kind), kind).toBe(false);
  const all = JSON.stringify(state.batches);
  for (const theirs of [...NAMES, ...spots]) expect(all, theirs).not.toContain(theirs);
}

test('visitors\' pointers are drawn above the frame: followers by their view, the rest by their spot or as a tag at the edge', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  state.push({ type: 'presence', visitors: [ANA, BEN, CY, DEE] });
  state.push({ type: 'pointers', p: [
    { id: ANA.id, at: at('index.html', H1, { x: 200, y: 120 }) },
    { id: BEN.id, at: at('index.html', H2) },
    { id: CY.id, at: at('docs/about.html', ABOUT_P) },
  ] });

  // The follower's pointer is where they see it in the person's view, which is the frame's: CSS pixel for CSS pixel.
  await expect(pointer(page, ANA.id)).toHaveCount(1);
  await expect.poll(() => distance(page, `[data-presence-pointer="${ANA.id}"]`, { x: 200, y: 120 })).toBeLessThan(1);
  await expect(pointer(page, ANA.id)).toContainText('Ana');
  expect(await labelColour(page, ANA.id)).toBe(rgb(PRESENCE_COLOURS[ANA.id % 8]));
  // Ben looks around: his spot (the Pricing heading) is below the person's view, so his name is a tag at the bottom edge, toward it.
  await expect(tag(page, BEN.id)).toBeVisible();
  await expect(tag(page, BEN.id)).toHaveAttribute('data-edge', 'below');
  await expect(tag(page, BEN.id)).toContainText('Ben');
  const below = (await drawnAt(page, `[data-presence-tag="${BEN.id}"]`))!;
  expect(below.height - below.bottom).toBeLessThan(8);
  const h2 = await spotIn(frame, H2);
  expect(Math.abs((below.x + below.right) / 2 - h2.x)).toBeLessThan(2);
  await expect(pointer(page, BEN.id)).toHaveCount(0);
  // Cy's spot is on another page of the Version: only the Visitors list shows him. Dee hid her pointer.
  await expect(pointer(page, CY.id)).toHaveCount(0);
  await expect(tag(page, CY.id)).toHaveCount(0);
  await expect(layer(page).locator(`[data-presence-pointer="${DEE.id}"], [data-presence-tag="${DEE.id}"]`)).toHaveCount(0);
  // The layer is the dashboard's, over the frame, and takes no clicks.
  expect(await layer(page).evaluate((drawn) => drawn.parentElement!.contains(document.querySelector('iframe')))).toBe(true);
  expect(await layer(page).evaluate((drawn) => getComputedStyle(drawn).pointerEvents)).toBe('none');

  // The person scrolls to Pricing: Ben's pointer is on his spot, where the page now lays it out.
  await frame.evaluate(() => document.querySelector('h2')!.scrollIntoView({ block: 'center' }));
  await expect(pointer(page, BEN.id)).toHaveCount(1);
  await expect(tag(page, BEN.id)).toHaveCount(0);
  await expect.poll(async () => distance(page, `[data-presence-pointer="${BEN.id}"]`, await spotIn(frame, H2))).toBeLessThan(1);
  // Above the view now, the follower's spot does not matter: Ana is drawn by her view all the same.
  await expect.poll(() => distance(page, `[data-presence-pointer="${ANA.id}"]`, { x: 200, y: 120 })).toBeLessThan(1);
  // Ben moves along the heading; then Ana's pointer leaves the page.
  const along = { ...H2, x: 0.75 };
  state.push({ type: 'pointers', p: [{ id: BEN.id, at: at('index.html', along) }, { id: ANA.id, at: null }] });
  await expect.poll(async () => distance(page, `[data-presence-pointer="${BEN.id}"]`, await spotIn(frame, along))).toBeLessThan(1);
  await expect(pointer(page, ANA.id)).toHaveCount(0);

  // Nothing of it is in the page, its recording or what the dashboard posts.
  expect(await frame.evaluate(() => document.documentElement.outerHTML)).not.toMatch(/Ana|Ben|data-presence/);
  expect(rrJson(state)).not.toMatch(/Ana|Ben|Cy|Dee/);
  expectNothingOfPresencePosted(state);
});

test('in full screen the visitors\' pointers stay over the frame, beside the presenter\'s bar', async ({ page }) => {
  // The window-filling view, as where the browser refuses full screen, and the browser's own.
  for (const refuse of [false, true]) {
    const state = await mockPresent(page, { name: 'Alex' });
    if (refuse) await page.addInitScript(() => { Element.prototype.requestFullscreen = () => Promise.reject(new TypeError('Refused')); });
    await startPresenting(page, state);
    state.push({ type: 'presence', visitors: [ANA] });
    state.push({ type: 'pointers', p: [{ id: ANA.id, at: at('index.html', H1, { x: 200, y: 120 }) }] });
    await expect(pointer(page, ANA.id)).toHaveCount(1);

    await page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: 'Full screen' }).click();
    const box = page.locator('[data-fullscreen]');
    await expect(box).toHaveAttribute('data-fullscreen', refuse ? 'overlay' : 'native');
    // The layer and the presenter's bar are in the box that fills the screen, over the frame as before.
    expect(await layer(page).evaluate((drawn) => !!drawn.closest('[data-fullscreen]'))).toBe(true);
    expect(await bar(page).evaluate((drawn) => !!drawn.closest('[data-fullscreen]'))).toBe(true);
    await expect(bar(page)).toBeVisible();
    await expect(layer(page)).toBeVisible();
    // The bar to leave full screen covers none of the presenter's tools: each is what is under its own middle.
    await expect(page.locator('[data-fullscreen-bar]')).toBeVisible();
    for (const tool of await bar(page).getByRole('button').all()) {
      if (!(await tool.isVisible())) continue;
      const reached = await tool.evaluate((button) => {
        const { x, y, width, height } = button.getBoundingClientRect();
        const under = document.elementFromPoint(x + width / 2, y + height / 2);
        return !!under && button.contains(under);
      });
      expect(reached, `${refuse ? 'overlay' : 'native'}: ${await tool.getAttribute('aria-label') ?? await tool.textContent()}`).toBe(true);
    }
    await expect(pointer(page, ANA.id)).toHaveCount(1);
    await expect.poll(() => distance(page, `[data-presence-pointer="${ANA.id}"]`, { x: 200, y: 120 })).toBeLessThan(1);
    const drawn = (await drawnAt(page, '[data-presence-layer]'))!;
    expect([Math.round(drawn.x), Math.round(drawn.y), Math.round(drawn.right), Math.round(drawn.bottom)])
      .toEqual([0, 0, Math.round(drawn.width), Math.round(drawn.height)]);
    const window = await page.evaluate(() => innerWidth);
    expect(Math.round(drawn.width)).toBe(window);

    await page.getByRole('button', { name: 'Exit full screen' }).click();
    await expect(box).toHaveCount(0);
    await expect(pointer(page, ANA.id)).toHaveCount(1);
  }
});

test('the Visitors list shows who is there, and the switch hides visitors\' pointers while pings still show', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  state.push({ type: 'presence', visitors: [ANA, BEN, CY, DEE] });
  state.push({ type: 'pointers', p: [{ id: ANA.id, at: at('index.html', H1, { x: 200, y: 120 }) }, { id: BEN.id, at: at('index.html', H1) }] });
  await expect(pointer(page, BEN.id)).toHaveCount(1);

  // Near how many follow: closed until the person opens it.
  await expect(bar(page).getByLabel('0 following')).toBeVisible();
  const toggle = bar(page).getByRole('button', { name: /^Visitors/ });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toContainText('4');
  await openVisitors(page);
  const list = visitorsList(page);
  await expect(list.getByRole('listitem')).toHaveCount(4);
  const ana = list.getByRole('listitem', { name: 'Ana' });
  await expect(ana).toContainText('Following');
  await expect(ana.getByLabel('Where')).toHaveCount(0);
  await expect(ana.getByRole('button', { name: /Go to/ })).toHaveCount(0);
  const ben = list.getByRole('listitem', { name: 'Ben' });
  await expect(ben).toContainText('Not following');
  await expect(ben.getByLabel('Where')).toHaveText('This page · Pricing');
  const cy = list.getByRole('listitem', { name: 'Cy' });
  await expect(cy.getByLabel('Where')).toHaveText('docs/about.html · About us');
  await expect(cy.getByRole('button', { name: 'Go to Cy' })).toBeVisible();
  const dee = list.getByRole('listitem', { name: 'Dee' });
  await expect(dee).toContainText('Pointer hidden');
  await expect(dee).toContainText('Touch screen');
  await expect(dee.getByLabel('Where')).toHaveText('This page · Plans');
  // On the page shown without a pointer, Go to has nowhere to take the person.
  await expect(dee.getByRole('button', { name: /Go to/ })).toHaveCount(0);
  await expect(bar(page)).toContainText('4 visitors, 3 not following');
  // Each in their colour.
  expect(await ben.locator('span').first().evaluate((dot) => getComputedStyle(dot).backgroundColor)).toBe(rgb(presenceColour(BEN.id)));

  // The switch hides every visitor's pointer, and the tags with them.
  const pointers = bar(page).getByRole('switch', { name: 'Show visitors\' pointers' });
  await expect(pointers).toBeChecked();
  await pointers.click();
  await expect(pointers).not.toBeChecked();
  await expect(layer(page).locator('[data-presence-pointer], [data-presence-tag]')).toHaveCount(0);
  // A ping still shows.
  state.push({ type: 'ping', id: BEN.id, at: at('index.html', H1) });
  await expect(ripple(page, BEN.id)).toHaveCount(1);
  await pointers.click();
  await expect(pointer(page, BEN.id)).toHaveCount(1);
  await expect(pointer(page, ANA.id)).toHaveCount(1);

  // Someone leaves: the list and the layer lose them.
  state.push({ type: 'presence', visitors: [ANA, CY, DEE] });
  await expect(list.getByRole('listitem')).toHaveCount(3);
  await expect(pointer(page, BEN.id)).toHaveCount(0);
  expectNothingOfPresencePosted(state);
});

test('a ping ripples for 3 seconds where it is and offers Go to', async ({ page }) => {
  await page.clock.install();
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  // Freeze time before delivery: the store starts the timer when it receives the ping.
  await page.clock.pauseAt(Date.now() + 5_000);
  state.push({ type: 'presence', visitors: [ANA, BEN] });
  // Ana pings a point of the person's view. Ben pings the heading last so his notice is on top.
  state.push({ type: 'ping', id: ANA.id, at: at('index.html', H1, { x: 320, y: 40 }) });
  state.push({ type: 'ping', id: BEN.id, at: at('index.html', H1) });
  await expect(ripple(page, BEN.id)).toHaveCount(1);
  await expect.poll(async () => distance(page, `[data-presence-ping="${BEN.id}"]`, await spotIn(frame, H1))).toBeLessThan(1);
  await expect.poll(() => distance(page, `[data-presence-ping="${ANA.id}"]`, { x: 320, y: 40 })).toBeLessThan(1);

  await page.clock.fastForward(2_999);
  await expect(ripple(page, BEN.id)).toHaveCount(1);
  await page.clock.fastForward(1);
  await expect(ripple(page, BEN.id)).toHaveCount(0);

  const notice = page.locator('[data-sonner-toast]').filter({ hasText: 'Ben pinged' });
  await expect(notice).toBeVisible();
  await expect(notice).toContainText('On the page you show.');
  await expect(notice.getByRole('button', { name: 'Go to' })).toBeVisible();
  await page.clock.resume();

  // A ping below the view is a tag at the bottom edge, and Go to from its notice scrolls there.
  state.push({ type: 'ping', id: BEN.id, at: at('index.html', H2) });
  await expect(tag(page, BEN.id)).toHaveAttribute('data-edge', 'below');
  await notice.getByRole('button', { name: 'Go to' }).click();
  await expect.poll(async () => {
    const spot = await spotIn(frame, H2);
    return spot.y > 0 && spot.y < (await frame.evaluate(() => innerHeight));
  }).toBe(true);
  expectNothingOfPresencePosted(state);
});

test('Go to opens the visitor\'s page of the Version under the presented folder and scrolls their spot into view', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const folder = new RegExp(`^${ORIGIN}/default/A-plans/p3/\\.present-[A-Za-z0-9_-]{22}/`);
  state.push({ type: 'presence', visitors: [BEN, CY] });
  state.push({ type: 'pointers', p: [{ id: BEN.id, at: at('index.html', H2) }, { id: CY.id, at: at('docs/about.html', ABOUT_P) }] });
  await openVisitors(page);
  await expect(tag(page, BEN.id)).toBeVisible();

  // Ben is on this page, below the view: Go to scrolls his spot into view, and his tag becomes his pointer there.
  await visitorsList(page).getByRole('button', { name: 'Go to Ben' }).click();
  await expect(pointer(page, BEN.id)).toHaveCount(1);
  await expect(tag(page, BEN.id)).toHaveCount(0);
  const middle = await frame.evaluate(() => innerHeight / 2);
  expect(Math.abs((await spotIn(frame, H2)).y - middle)).toBeLessThan(40);
  expect(keyBatches(state)).toHaveLength(1);

  // Cy is on another page: the frame opens it under the presented folder, which presents it as the person's own moves do.
  await visitorsList(page).getByRole('button', { name: 'Go to Cy' }).click();
  await expect.poll(() => keyBatches(state).length).toBe(2);
  expect(keyBatches(state)[1].events[0]).toMatchObject({ k: 'meta', page: 'docs/about.html' });
  await expect(page.locator('iframe')).toHaveAttribute('src', new RegExp(`${folder.source}docs/about\\.html$`));
  // (The fixture's init script adds the secret's fragment in every frame.)
  expect(frame.url().replace(/#.*$/, '')).toMatch(new RegExp(`${folder.source}docs/about\\.html$`));
  await expect(bar(page).getByLabel('Page')).toHaveText('docs/about.html');
  // Cy's pointer is on the page shown now, and Ben's is not.
  await expect(pointer(page, CY.id)).toHaveCount(1);
  await expect.poll(async () => distance(page, `[data-presence-pointer="${CY.id}"]`, await spotIn(frame, ABOUT_P))).toBeLessThan(1);
  await expect(layer(page).locator(`[data-presence-pointer="${BEN.id}"], [data-presence-tag="${BEN.id}"]`)).toHaveCount(0);
  await expect(visitorsList(page).getByRole('listitem', { name: 'Ben' }).getByLabel('Where')).toHaveText('index.html · Pricing');

  // Back to Ben, on the entry page: it opens, and once its bridge answers, his spot is scrolled into view.
  await visitorsList(page).getByRole('button', { name: 'Go to Ben' }).click();
  await expect.poll(() => keyBatches(state).length).toBe(3);
  expect(keyBatches(state)[2].events[0]).toMatchObject({ k: 'meta', page: 'index.html' });
  await expect.poll(async () => Math.abs((await spotIn(frame, H2)).y - middle)).toBeLessThan(40);
  expect(await frame.evaluate(() => scrollY)).toBeGreaterThan(1000);
  await expect(pointer(page, BEN.id)).toHaveCount(1);
  // The scroll is the person's, recorded for visitors who follow; nothing of presence is.
  await expect.poll(() => events(state).some((event) => event.k === 'rr' && event.e.type === 3 && event.e.data.source === 3)).toBe(true);
  expect(rrJson(state)).not.toMatch(/Ben|Cy/);
  expectNothingOfPresencePosted(state);
});

test('Ask everyone to follow asks the server, and says plainly when it is too soon or the link is not presented', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  state.push({ type: 'presence', visitors: [ANA] });
  await openVisitors(page);
  const ask = bar(page).getByRole('button', { name: 'Ask everyone to follow' });
  // Everyone follows: nobody to ask.
  await expect(ask).toBeDisabled();
  state.push({ type: 'presence', visitors: [ANA, BEN] });
  await expect(ask).toBeEnabled();

  await ask.click();
  await expect(page.getByText('Asked everyone to follow')).toBeVisible();
  expect(state.follows).toBe(1);
  state.followAnswers.push(429);
  await ask.click();
  await expect(page.getByText('You asked a moment ago')).toBeVisible();
  state.followAnswers.push(409);
  await ask.click();
  await expect(page.getByText('Could not ask everyone to follow')).toBeVisible();
  await expect(page.getByText('Your server no longer presents this link.')).toBeVisible();
  expect(state.follows).toBe(3);
  // Behind the dashboard's secret, as every Presentation request is.
  expect(new Set(state.secrets)).toEqual(new Set([SECRET]));
  // It is a request to the server, not an event the dashboard posts.
  expectNothingOfPresencePosted(state);
  await expect(bar(page)).toContainText('Presenting v3');
});

test('the bridge finds and scrolls to spots only for the dashboard, with the key, and the dashboard takes its answers only from the frame', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const key = await frame.evaluate(() => /\/\.present-([A-Za-z0-9_-]+)\//.exec(location.pathname)![1]);
  // What the dashboard's window gets from the frame, and what the page gets from its parent.
  await page.evaluate(() => {
    const got: unknown[] = [];
    (window as unknown as { got: unknown[] }).got = got;
    addEventListener('message', (event) => {
      if (event.data?.type === 'located' && event.source === document.querySelector('iframe')!.contentWindow) got.push(event.data);
    });
  });
  await frame.evaluate(() => {
    const asks: unknown[] = [];
    (window as unknown as { asks: unknown[] }).asks = asks;
    addEventListener('message', (event) => { if (event.source === parent && event.data?.type === 'locate') asks.push(event.data); });
  });
  const answers = (seq: number) => page.evaluate((n) => (window as unknown as { got: { seq: number }[] }).got.filter((m) => m.seq === n), seq);
  const fromDashboard = (message: Record<string, unknown>) => page.evaluate(
    (sent) => document.querySelector('iframe')!.contentWindow!.postMessage(sent, '*'), message);
  const spots = [{ id: 0, page: 'index.html', pin: H2 }, { id: 1, page: 'index.html', pin: H1 }, { id: 2, page: 'docs/about.html', pin: ABOUT_P }];

  // Without the key, with another, or from the page itself: no answer.
  await fromDashboard(toBridge({ type: 'locate', key: '', seq: 901, spots }));
  await fromDashboard({ ...toBridge({ type: 'locate', key, seq: 902, spots }), key: 'A'.repeat(22) });
  await frame.evaluate((sent) => window.postMessage(sent, '*'), toBridge({ type: 'locate', key, seq: 903, spots }));
  // With it: the spots of this page, where they are in the view; another page's is left out.
  await fromDashboard(toBridge({ type: 'locate', key, seq: 904, spots }));
  await expect.poll(() => answers(904)).toHaveLength(1);
  const [answer] = await answers(904) as unknown as { at: { id: number; x: number; y: number; where: string }[] }[];
  const h1 = await spotIn(frame, H1);
  expect(answer.at.map((spot) => [spot.id, spot.where])).toEqual([[0, 'below'], [1, 'in']]);
  expect(Math.hypot(answer.at[1].x - h1.x, answer.at[1].y - h1.y)).toBeLessThan(0.2);
  expect(Object.keys(answer.at[1]).sort()).toEqual(['id', 'where', 'x', 'y']);
  for (const seq of [901, 902, 903]) expect(await answers(seq), `locate ${seq}`).toEqual([]);
  // It answers again as the view scrolls, until another locate (an empty one here) stops it.
  await frame.evaluate(() => scrollTo(0, 400));
  await expect.poll(async () => (await answers(904)).length).toBeGreaterThan(1);
  await fromDashboard(toBridge({ type: 'locate', key, seq: 905, spots: [] }));
  await expect.poll(() => answers(905)).toEqual([expect.objectContaining({ seq: 905, at: [] })]);
  const before = (await answers(904)).length;
  await frame.evaluate(() => scrollTo(0, 0));
  await page.waitForTimeout(300);
  expect(await answers(904)).toHaveLength(before);

  // goto: only from the parent, with the key, for this page.
  const scrolled = () => frame.evaluate(() => scrollY);
  await fromDashboard(toBridge({ type: 'goto', key: '', page: 'index.html', pin: H2 }));
  await fromDashboard(toBridge({ type: 'goto', key, page: 'docs/about.html', pin: H2 }));
  await frame.evaluate((sent) => window.postMessage(sent, '*'), toBridge({ type: 'goto', key, page: 'index.html', pin: H2 }));
  await page.waitForTimeout(300);
  expect(await scrolled()).toBe(0);
  await fromDashboard(toBridge({ type: 'goto', key, page: 'index.html', pin: H2 }));
  await expect.poll(scrolled).toBeGreaterThan(1000);
  await frame.evaluate(() => scrollTo(0, 0));

  // The dashboard's own asks carry spots and numbers only, never a name.
  state.push({ type: 'presence', visitors: [BEN] });
  state.push({ type: 'pointers', p: [{ id: BEN.id, at: at('index.html', H1) }] });
  await expect(pointer(page, BEN.id)).toHaveCount(1);
  const asks = await frame.evaluate(() => (window as unknown as { asks: Record<string, unknown>[] }).asks);
  const last = asks.at(-1)!;
  expect(last).toEqual({ imprint: 'present', v: 1, type: 'locate', key, seq: expect.any(Number), spots: [{ id: 0, page: 'index.html', pin: H1 }] });
  expect(JSON.stringify(asks)).not.toContain('Ben');
  const where = await spotIn(frame, H1);
  await expect.poll(() => distance(page, `[data-presence-pointer="${BEN.id}"]`, where)).toBeLessThan(1);

  // A forged answer to that ask from the dashboard's own window, another frame of it, or the frame without the key or in
  // another shape, moves nothing.
  const forged = (extra: Record<string, unknown> = {}) => ({ imprint: 'present', v: 1, key, type: 'located', seq: last.seq,
    at: [{ id: 0, x: 5, y: 300, where: 'in' }], ...extra });
  await page.evaluate((message) => window.postMessage(message, '*'), forged());
  await page.evaluate((message) => {
    const other = document.createElement('iframe');
    // Out of the layout: a dashboard laid out anew would move the frame's spots, and the bridge would answer anew.
    other.setAttribute('style', 'position:fixed;left:0;top:0;width:1px;height:1px;border:0');
    other.srcdoc = `<script>parent.postMessage(${JSON.stringify(message)}, '*')</script>`;
    document.body.appendChild(other);
  }, forged());
  for (const message of [forged({ key: 'B'.repeat(22) }), forged({ at: [{ id: 0, x: 5, y: 300, where: 'nowhere' }] }),
    forged({ at: [{ id: 0, x: '5', y: 300, where: 'in' }] }), forged({ seq: (last.seq as number) - 1 })]) {
    await frame.evaluate((sent) => parent.postMessage(sent, '*'), message);
  }
  await page.waitForTimeout(500);
  expect(await distance(page, `[data-presence-pointer="${BEN.id}"]`, where)).toBeLessThan(1);
  // The page's own scripts share the frame's window and can answer as the bridge: that only misplaces a pointer.
  await frame.evaluate((sent) => parent.postMessage(sent, '*'), forged());
  await expect.poll(() => distance(page, `[data-presence-pointer="${BEN.id}"]`, { x: 5, y: 300 })).toBeLessThan(1);
  expectNothingOfPresencePosted(state);
});

// Compare whole values so a timestamp containing the same digits as a coordinate is harmless.
function demoValues(value: unknown): string[] {
  if (value && typeof value === 'object') return Object.values(value).flatMap(demoValues);
  return [String(value)];
}

test('a Demo saved from the Presentation holds nothing of the visitors', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const saves: Record<string, unknown>[] = [];
  await page.route(/\/api\/artifacts\/A-plans\/demos(\?.*)?$/, async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { demos: [] } });
    saves.push(route.request().postDataJSON() as Record<string, unknown>);
    return route.fulfill({ json: { ...detail(), id: 'A-demo1', kind: 'demo', title: 'Demo of Pricing page', number: 1, links: [], versions: [],
      saved: { kept: 9, cut: 0, dropped: 0, redacted: {}, length: 1200, usage: {}, carried: 1, left_out: [] } } });
  });
  const frame = await startPresenting(page, state);
  // A visitor's spot no recording of the page names.
  const theirs: Spot = { type: 'element', path: 'form:nth-of-type(1) > input:nth-of-type(2)', x: 0.123, y: 0.456 };
  const view = { x: 222, y: 111 };
  state.push({ type: 'presence', visitors: [ANA, BEN, CY] });
  state.push({ type: 'pointers', p: [{ id: ANA.id, at: at('index.html', H1, view) }, { id: BEN.id, at: at('index.html', theirs) }] });
  state.push({ type: 'ping', id: BEN.id, at: at('index.html', theirs) });
  await expect(pointer(page, ANA.id)).toHaveCount(1);
  await expect(pointer(page, BEN.id)).toHaveCount(1);
  await expect(ripple(page, BEN.id)).toHaveCount(1);
  await frameOf(page).locator('#who').fill('Typed while visitors watched');
  await expect.poll(() => rrJson(state)).toContain('Typed while visitors watched');
  await bar(page).getByRole('button', { name: 'Stop' }).click();
  await expect(bar(page)).toHaveCount(0);
  // Stopped: nobody is drawn any more.
  await expect(layer(page)).toHaveCount(0);
  await page.getByRole('form', { name: 'Save as a Demo' }).getByRole('button', { name: 'Save Demo' }).click();
  await expect.poll(() => saves.length).toBe(1);
  const saved = JSON.stringify(saves[0]);
  expect(saved).toContain('Typed while visitors watched');
  for (const visitorThing of [...NAMES, theirs.path, '"presence"', '"visitors"', '"pointers"', '"ping"', '"follow"']) {
    expect(saved, visitorThing).not.toContain(visitorThing);
  }
  const values = demoValues(saves[0]);
  for (const coordinate of [view.x, view.y, theirs.x, theirs.y]) expect(values).not.toContain(String(coordinate));
  expectNothingOfPresencePosted(state, '0.123', '0.456');
  expect(frame.url()).toContain(`${ORIGIN}/default/A-plans/p3/index.html`);
});

test('the presence protocol reads only its documented shapes', () => {
  const spot = { type: 'element', path: 'h2:nth-of-type(1)', x: 0.5, y: 0.5 };
  const where = { page: 'docs/about.html', heading: 'About us' };
  expect(readStreamEvent({ type: 'presence', visitors: [
    { id: 7, name: '  Dana\u202e\u0007 ', following: false, hidden: true, touch: true, where, extra: 1 },
    { id: 8, name: 'Alex (visitor)', following: 'yes', where: { page: '../secret', heading: 'x' } },
    { id: 0, name: 'No id' }, { id: 2 ** 31, name: 'Too high' }, { id: 9, name: 5 }, { id: 7, name: 'Twice' },
  ] })).toEqual({ type: 'presence', visitors: [
    { id: 7, name: 'Dana', following: false, hidden: true, touch: true, where },
    { id: 8, name: 'Alex (visitor)', following: false, hidden: false, touch: false, where: null },
  ] });
  expect((readStreamEvent({ type: 'presence', visitors: [{ id: 3, name: 'x'.repeat(200) }] }) as { visitors: PresenceVisitor[] }).visitors[0].name)
    .toHaveLength(70);
  expect(readStreamEvent({ type: 'presence', visitors: 'everyone' })).toBeNull();
  expect(readStreamEvent({ type: 'pointers', p: [
    { id: 7, at: { page: 'index.html', spot, view: { x: 10, y: 20 }, extra: 1 } },
    { id: 8, at: null },
    { id: 9, at: { page: 'index.html', spot: { type: 'passage', quote: 'q', prefix: '', suffix: '' } } },
    { id: 10, at: { page: 'index.html', spot, view: { x: -1, y: 20 } } },
    { id: 11, at: { page: 'index.html', spot: { ...spot, path: 'h2 > script' } } },
    { id: 12, at: { page: 'index.html', spot: { type: 'point', x: 0.5, y: 2 } } },
    { id: 13, at: { spot } },
  ] })).toEqual({ type: 'pointers', p: [
    { id: 7, at: { page: 'index.html', spot, view: { x: 10, y: 20 } } },
    { id: 8, at: null },
  ] });
  expect(readStreamEvent({ type: 'ping', id: 7, at: { page: 'index.html', spot: { type: 'point', x: 0.1, y: 0.2 } } }))
    .toEqual({ type: 'ping', id: 7, at: { page: 'index.html', spot: { type: 'point', x: 0.1, y: 0.2 }, view: null } });
  expect(readStreamEvent({ type: 'ping', id: 7, at: null })).toBeNull();
  expect(readStreamEvent({ type: 'ping', id: -7, at: { page: 'index.html', spot } })).toBeNull();

  const key = 'k'.repeat(22);
  const read = (message: Record<string, unknown>) => readBridgeMessage({ imprint: 'present', v: 1, key, type: 'located', ...message }, key);
  expect(read({ seq: 4, at: [{ id: 0, x: 1.5, y: -20, where: 'above', name: 'Dana' }] }))
    .toStrictEqual({ type: 'located', seq: 4, at: [{ id: 0, x: 1.5, y: -20, where: 'above' }] });
  expect(read({ seq: 4, at: [] })).toEqual({ type: 'located', seq: 4, at: [] });
  for (const bad of [{ seq: 0, at: [] }, { seq: 4 }, { seq: 4, at: [{ id: 500, x: 0, y: 0, where: 'in' }] },
    { seq: 4, at: [{ id: 0, x: Number.NaN, y: 0, where: 'in' }] }, { seq: 4, at: [{ id: 0, x: 0, y: 1e9, where: 'in' }] },
    { seq: 4, at: [{ id: 0, x: 0, y: 0, where: 'inside' }] }, { seq: 4, at: Array(501).fill({ id: 0, x: 0, y: 0, where: 'in' }) }]) {
    expect(read(bad), JSON.stringify(bad).slice(0, 80)).toBeNull();
  }
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'located', seq: 4, at: [] }, key)).toBeNull();
  expect(toBridge({ type: 'goto', key, page: 'index.html', pin: { type: 'point', x: 0.5, y: 0.5 } }))
    .toEqual({ imprint: 'present', v: 1, type: 'goto', key, page: 'index.html', pin: { type: 'point', x: 0.5, y: 0.5 } });
  expect(PRESENCE_COLOURS).toEqual(['#e11d48', '#2563eb', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d']);
  expect([8, 9, 15, 2_147_483_647].map(presenceColour)).toEqual(['#e11d48', '#2563eb', '#65a30d', '#65a30d']);
});

test('the presence store draws followers by view and the rest by located spots, takes only its latest answer, and lets pings go', () => {
  const later: (() => void)[] = [];
  const pings: string[] = [];
  const store = new PresenceStore({ later: (run) => { later.push(run); return later.length; }, cancel: () => {} });
  store.onPing((ping, visitor) => pings.push(`${visitor?.name ?? '?'}:${ping.at.page}`));
  const take = (event: Record<string, unknown>) => store.take(readStreamEvent(event) as StreamEvent);
  expect(store.take({ type: 'visitors', count: 3 })).toBe(false);
  take({ type: 'presence', visitors: [ANA, BEN, CY, DEE] });
  take({ type: 'pointers', p: [{ id: ANA.id, at: at('index.html', H1, { x: 10, y: 20 }) }, { id: BEN.id, at: at('index.html', H2) },
    { id: CY.id, at: at('docs/about.html', ABOUT_P) }, { id: DEE.id, at: at('index.html', H1) }, { id: 99, at: at('index.html', H1) }] });
  // Only Ben's spot is to be found on the entry page: Ana is drawn by her view, Cy is elsewhere, Dee hid hers, 99 is nobody.
  const wanted = wantedSpots(store.snapshot(), 'index.html');
  expect(wanted).toEqual([{ key: `v${BEN.id}`, pin: H2 }]);
  expect(drawnOn(store.snapshot(), 'index.html')).toEqual({
    pointers: [{ id: ANA.id, name: 'Ana', colour: presenceColour(ANA.id), x: 10, y: 20 }], tags: [], pings: [] });
  const first = store.locate('index.html', wanted)!;
  expect(first.spots).toEqual([{ id: 0, page: 'index.html', pin: H2 }]);
  const second = store.locate('index.html', wanted)!;
  // An answer to an older ask, or for an id never asked, is not taken.
  store.located({ seq: first.seq, at: [{ id: 0, x: 1, y: 1, where: 'in' }] });
  expect(store.snapshot().places).toBeNull();
  expect(drawnOn(store.snapshot(), 'index.html').pointers.map((drawn) => drawn.id)).toEqual([ANA.id]);
  store.located({ seq: second.seq, at: [{ id: 0, x: 40, y: 900, where: 'below' }, { id: 1, x: 2, y: 2, where: 'in' }] });
  expect([...store.snapshot().places!.at.keys()]).toEqual([`v${BEN.id}`]);
  expect(drawnOn(store.snapshot(), 'index.html').tags).toEqual([
    { id: BEN.id, name: 'Ben', colour: presenceColour(BEN.id), edge: 'below', x: 40, y: 900, ping: false }]);
  // Another page shown: what was found on this one is not drawn there.
  expect(drawnOn(store.snapshot(), 'docs/about.html')).toEqual({ pointers: [], tags: [], pings: [] });
  // Nothing more to find: one empty ask stops the bridge, then none.
  expect(store.locate('index.html', [])).toEqual({ seq: second.seq + 1, spots: [] });
  expect(store.locate('index.html', [])).toBeNull();

  const files = new Set(['index.html', 'docs/about.html']);
  expect(targetOf(store.snapshot(), ANA, files)).toBeNull();
  expect(targetOf(store.snapshot(), CY, files)).toEqual({ page: 'docs/about.html', pin: ABOUT_P });
  expect(targetOf(store.snapshot(), DEE, files)).toEqual({ page: 'index.html', pin: H1 });
  expect(targetOf(store.snapshot(), { ...CY, where: { page: 'unlisted.html', heading: '' } }, files)).toBeNull();

  // The switch: no pointer is drawn or sought; pings still are.
  store.setShowPointers(false);
  take({ type: 'ping', id: BEN.id, at: at('index.html', H1) });
  expect(pings).toEqual(['Ben:index.html']);
  expect(wantedSpots(store.snapshot(), 'index.html')).toEqual([{ key: 'p1', pin: H1 }]);
  expect(drawnOn(store.snapshot(), 'index.html').pointers).toEqual([]);
  // A ping goes after PING_MS; a visitor who leaves takes their pointer along.
  later.shift()!();
  expect(store.snapshot().pings).toEqual([]);
  store.setShowPointers(true);
  take({ type: 'presence', visitors: [ANA] });
  expect([...store.snapshot().pointers.keys()]).toEqual([ANA.id]);
  store.reset();
  expect(store.snapshot()).toMatchObject({ visitors: [], pings: [], places: null });
  expect(store.snapshot().pointers.size).toBe(0);
});

test('an ask never names more spots than the bridge answers: pointers first, then the oldest pings', () => {
  const store = new PresenceStore({ later: () => 0, cancel: () => {} });
  const wanted = Array.from({ length: MAX_PRESENCE + 40 }, (_, n) => ({ key: n < 450 ? `v${n + 1}` : `p${n}`, pin: H2 }));
  const asked = store.locate('index.html', wanted)!;
  expect(asked.spots).toHaveLength(MAX_PRESENCE);
  expect(asked.spots.at(-1)).toEqual({ id: MAX_PRESENCE - 1, page: 'index.html', pin: H2 });
  // Its answer is taken for the spots it named.
  store.located({ seq: asked.seq, at: [{ id: 0, x: 1, y: 2, where: 'in' }, { id: MAX_PRESENCE - 1, x: 3, y: 4, where: 'in' }] });
  expect([...store.snapshot().places!.at.keys()]).toEqual(['v1', `p${MAX_PRESENCE - 1}`]);
});

test('Go to opens the entry as the frame first did, ?view and all, and any other page by its path', () => {
  const view = 'http://127.0.0.1:8421/T0k/default/A-notes/v2/notes.md?view';
  const origin = presentedOrigin(view, 'k'.repeat(22))!;
  const presented = { ...origin, presented: origin.presented! };
  // A document's entry is shown by the origin's ?view: without it the frame would get the raw Markdown and no bridge.
  expect(presentedPage(presented, 'notes.md', 'notes.md', withPinTool(view)))
    .toBe(`${presented.presented}notes.md?view&pin`);
  expect(presentedPage(presented, 'docs/a b.html', 'notes.md', withPinTool(view)))
    .toBe(`${presented.presented}docs/a%20b.html`);
  // A page's entry the same way, with the pin tool asked as the frame first asked it.
  const page = 'http://127.0.0.1:8421/T0k/default/A-plans/p3/index.html';
  const site = presentedOrigin(page, 'k'.repeat(22))!;
  expect(presentedPage({ ...site, presented: site.presented! }, 'index.html', 'index.html', withPinTool(page)))
    .toBe(`${site.presented}index.html?pin`);
});

test('a name tag at the edge stays whole inside the frame, however near the side its visitor is', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  const left = visitor(12, 'Visitor 12', { where: { page: 'index.html', heading: '' } });
  const right = visitor(13, 'Bartholomew Longname', { where: { page: 'index.html', heading: '' } });
  state.push({ type: 'presence', visitors: [left, right] });
  state.push({ type: 'pointers', p: [
    { id: left.id, at: at('index.html', { ...H2, x: 0 }) }, { id: right.id, at: at('index.html', { ...H2, x: 1 }) }] });
  await expect(tag(page, left.id)).toBeVisible();
  await expect(tag(page, right.id)).toBeVisible();
  for (const id of [left.id, right.id]) {
    await expect.poll(async () => {
      const drawn = await drawnAt(page, `[data-presence-tag="${id}"]`);
      return drawn !== null && drawn.x >= 0 && drawn.right <= drawn.width;
    }, `tag ${id} inside the frame`).toBe(true);
  }
});
