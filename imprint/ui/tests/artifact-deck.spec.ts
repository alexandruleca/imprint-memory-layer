import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, type Frame, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';

// A deck (ADR 0454) in the dashboard's frame, with the real deck script and
// pin tool added as imprint/artifacts/origin.py adds them: one slide at a
// time, scaled, moved by keys and by touch, and opened by a Comment's pin.

const ORIGIN = 'http://127.0.0.1:8421/tok';
const ARTIFACTS = join(__dirname, '..', '..', 'artifacts');
const DECK_JS = readFileSync(join(ARTIFACTS, 'deck.js'), 'utf8');
const PIN_JS = readFileSync(join(ARTIFACTS, 'pin.js'), 'utf8');
const now = Date.now() / 1000;
const agent = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: 'Workbench' };
const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };

// Styles as agents write them: sizes of their own for slides, an element beside them, a child that sets its visibility.
const DECK = `<!DOCTYPE html><html><head><title>Plans</title><style>
  body {background: rgb(250, 240, 230); padding: 40px; font: 32px/1.4 sans-serif}
  section {position: relative; width: 50vw; min-height: 2000px; margin: 30px; padding: 60px}
  .always {visibility: visible}
</style></head><body>
<header>Beside the slides</header>
<section id="intro"><h1>Welcome</h1><p class="always">Hello there</p><input aria-label="Name"><button>Press me</button></section>
<section id="pricing" data-title="Plans and prices"><h1>Pricing</h1><p id="pro" style="position: absolute; right: 60px; bottom: 60px">Pro</p></section>
<section id="next"><h1>Next</h1><p>Ship Monday</p></section>
</body></html>`;

const comment = (id: string, text: string, path: string) => ({
  id, version: 'd1', number: 1, text, author: { kind: 'person' }, where: 'own', state: 'open', at: now - 3600, by: person,
  resolved: null, addressed: [], pin: { type: 'element', path, x: 0.5, y: 0.5 }, here: { type: 'element', path, x: 0.5, y: 0.5 },
});
const COMMENTS = [comment('C-welcm', 'Warmer, please', 'section:nth-of-type(1) > h1:nth-of-type(1)'),
  comment('C-pr1ce', 'Is this the price?', 'section:nth-of-type(2) > p:nth-of-type(1)')];

/** The deck opened on the dashboard; gives its frame. */
async function open(page: Page, comments: typeof COMMENTS = []): Promise<Frame> {
  const version = {
    id: 'd1', number: 1, note: '', at: now - 3600, by: agent, task: null, kind: 'deck', entry: 'index.html', parent: null,
    restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 0, size: 200, concurrent: false,
    files: [{ path: 'index.html', size: 200, type: 'text/html' }], link: 'http://127.0.0.1:8420/artifacts/?id=A-decks&v=d1',
    view: `${ORIGIN}/default/A-decks/d1/index.html`,
  };
  const artifact = {
    id: 'A-decks', title: 'Pricing deck', description: 'Three slides.', kind: 'deck', project: 'site', tags: [], pinned: false,
    created_at: now - 86400, updated_at: now - 60, number: 1, latest: 'd1', by: agent, created_by: agent, thumbnail: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-decks', workspace: 'default', links: [],
    origin: { port: 8421, url: `${ORIGIN}/`, error: null }, versions: [version],
  };
  await page.route(/\/api\/artifacts\/A-decks(\?.*)?$/, route => route.fulfill({ json: artifact }));
  await page.route(/\/api\/artifacts\/A-decks\/comments(\?.*)?$/, route => route.fulfill({
    json: { artifact: 'A-decks', version: 'd1', number: 1, open: comments.length, comments } }));
  await page.route(`${ORIGIN}/**`, route => {
    const pin = new URL(route.request().url()).searchParams.has('pin') ? `<script data-kind="deck">${PIN_JS}</script>` : '';
    return route.fulfill({ contentType: 'text/html', body: DECK.replace('</body>', () => `<script data-imprint-deck>${DECK_JS}</script>${pin}</body>`) });
  });
  await page.goto('/artifacts/?id=A-decks');
  await expect(page.frameLocator('iframe').locator('section[data-imprint-slide="on"]')).toHaveCount(1);
  return page.frames().find(frame => frame.url().startsWith(ORIGIN))!;
}

/** The slide a person sees in the middle of the frame, and that no other is visible. */
const seen = (frame: Frame) => frame.evaluate(() => {
  const at = document.elementsFromPoint(innerWidth / 2, innerHeight / 2).map(e => e.closest('body > section')?.id).find(Boolean);
  const visible = [...document.querySelectorAll('body > section')].filter(s => getComputedStyle(s).opacity !== '0' && getComputedStyle(s).visibility === 'visible');
  return visible.length === 1 && visible[0].id === at ? at : `${at} of ${visible.map(s => s.id)}`;
});
/** Where an element is in the frame, in the frame's pixels. */
const boxOf = (frame: Frame, selector: string) => frame.evaluate((found) => {
  const { left, top, width, height } = document.querySelector(found)!.getBoundingClientRect();
  return { left, top, width, height, frame: { width: innerWidth, height: innerHeight } };
}, selector);

/** A finger drawn across the page, as the browser gets it from a touch screen. */
async function swipe(page: Page, from: [number, number], to: [number, number]) {
  const cdp = await page.context().newCDPSession(page);
  const point = ([x, y]: [number, number]) => [{ x, y }];
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: point(from) });
  for (let step = 1; step <= 5; step++) {
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove', touchPoints: point([from[0] + (to[0] - from[0]) * step / 5, from[1] + (to[1] - from[1]) * step / 5]) });
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
}

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

test('a deck shows one 16:9 slide scaled to the frame, and keys move between slides without a click first', async ({ page }) => {
  const frame = await open(page);
  expect(await seen(frame)).toBe('intro');
  const slide = await boxOf(frame, '#intro');
  expect(slide.width / slide.height).toBeCloseTo(16 / 9, 2);
  // It fills the frame one way and is centred the other.
  expect(Math.max(slide.width / slide.frame.width, slide.height / slide.frame.height)).toBeCloseTo(1, 2);
  expect(slide.left * 2 + slide.width).toBeCloseTo(slide.frame.width, 0);
  expect(slide.top * 2 + slide.height).toBeCloseTo(slide.frame.height, 0);
  // Laid out for 1280 pixels and scaled: the author's 60 px of padding shrink with everything else.
  const heading = await boxOf(frame, '#intro h1');
  expect(heading.left - slide.left).toBeCloseTo(60 * slide.width / 1280, 0);
  // The author's background is left alone, and what is beside the slides is not shown.
  expect(await frame.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe('rgb(250, 240, 230)');
  await expect(frame.getByText('Beside the slides')).toBeHidden();

  for (const [key, expected] of [['ArrowRight', 'pricing'], ['Space', 'next'], ['ArrowRight', 'next'], ['ArrowLeft', 'pricing'],
    ['Home', 'intro'], ['ArrowLeft', 'intro'], ['End', 'next'], ['Shift+Space', 'pricing'], ['ArrowDown', 'next'], ['ArrowUp', 'pricing']]) {
    await page.keyboard.press(key);
    await expect.poll(() => seen(frame), key).toBe(expected);
  }
});

test('keys the page itself uses are left to it', async ({ page }) => {
  const frame = await open(page);
  const field = frame.getByRole('textbox', { name: 'Name' });
  await field.click();
  await page.keyboard.type('a b');
  for (const key of ['ArrowLeft', 'Home', 'End', 'ArrowRight']) await page.keyboard.press(key);
  await expect(field).toHaveValue('a b');
  expect(await seen(frame)).toBe('intro');
  // Space presses a button; an arrow still moves on from one.
  await frame.evaluate(() => document.querySelector('button')!.addEventListener('click', () => { document.title = 'pressed'; }));
  await frame.getByRole('button', { name: 'Press me' }).focus();
  await page.keyboard.press('Space');
  await expect.poll(() => frame.evaluate(() => document.title)).toBe('pressed');
  expect(await seen(frame)).toBe('intro');
  await page.keyboard.press('ArrowRight');
  await expect.poll(() => seen(frame)).toBe('pricing');
});

test('opening a Comment shows its slide, and only the shown slide has its pins', async ({ page }) => {
  const frame = await open(page, COMMENTS);
  const pins = () => frame.evaluate(() => [...document.querySelector('[data-imprint-pins]')?.shadowRoot?.querySelectorAll('.pin') ?? []].map(p => p.textContent));
  await expect.poll(pins).toEqual(['1']);
  const panel = page.getByRole('region', { name: /Comments/ });
  // A pin on another slide is on this Version all the same.
  await expect(panel).not.toContainText(/not (on|in|found)/i);
  await panel.getByRole('listitem', { name: 'Comment 2' }).getByRole('button').first().click();
  await expect.poll(() => seen(frame)).toBe('pricing');
  await expect.poll(pins).toEqual(['2']);
  // The pin is on its element, and the slide did not shift to bring it into view.
  const pin = await frame.evaluate(() => {
    const at = document.querySelector('[data-imprint-pins]')!.shadowRoot!.querySelector('.pin')!.getBoundingClientRect();
    return { x: at.left + 2, y: at.bottom };
  });
  const pro = await boxOf(frame, '#pro');
  expect(pin.x).toBeCloseTo(pro.left + pro.width / 2, 0);
  expect(pin.y).toBeCloseTo(pro.top + pro.height / 2, 0);
  const slide = await boxOf(frame, '#pricing');
  expect(slide.top * 2 + slide.height).toBeCloseTo(slide.frame.height, 0);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('a swipe moves between slides, and a slide fits 390 pixels with its text scaled', async ({ page }) => {
    const frame = await open(page);
    const slide = await boxOf(frame, '#intro');
    expect(slide.width).toBeLessThanOrEqual(390);
    expect(slide.width).toBeGreaterThan(340);
    expect(slide.width / slide.height).toBeCloseTo(16 / 9, 2);
    const iframe = (await page.locator('iframe').boundingBox())!;
    const middle = iframe.y + iframe.height / 2;
    await swipe(page, [300, middle], [100, middle + 10]);
    await expect.poll(() => seen(frame)).toBe('pricing');
    // Text in the slide's far corner is inside the screen, not cut off.
    const pro = await boxOf(frame, '#pro');
    expect(pro.left + pro.width).toBeLessThanOrEqual(390);
    await swipe(page, [100, middle], [300, middle]);
    await expect.poll(() => seen(frame)).toBe('intro');
    // Too short, or more down than across: not a swipe.
    await swipe(page, [200, middle], [175, middle]);
    await swipe(page, [200, middle - 80], [140, middle + 60]);
    await page.waitForTimeout(200);
    expect(await seen(frame)).toBe('intro');
  });
});
