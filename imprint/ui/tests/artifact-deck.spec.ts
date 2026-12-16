import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, type Frame, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';

// A deck (ADR 0457) in the dashboard's frame, with the real deck script and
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
const main = 'iframe[title^="Pricing deck, v"]';
async function open(page: Page, comments: typeof COMMENTS = [], options: {
  slide?: string; notes?: boolean; update?: boolean;
} = {}): Promise<Frame> {
  const version = {
    id: 'd1', number: 1, note: '', at: now - 3600, by: agent, task: null, kind: 'deck', entry: 'index.html', parent: null,
    restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 0, size: 200, concurrent: false,
    files: [{ path: 'index.html', size: 200, type: 'text/html' }], link: 'http://127.0.0.1:8420/artifacts/?id=A-decks&v=d1',
    view: `${ORIGIN}/default/A-decks/d1/index.html`,
  };
  if (options.notes) {
    version.files.push({ path: 'notes.json', type: 'application/json', size: 80 });
    await page.route(/\/api\/artifacts\/A-decks\/versions\/d[12]\/files\/notes.json/, route => route.fulfill({
      contentType: 'text/plain', body: JSON.stringify({ intro: 'Introduce the team.', pricing: 'Private price list.\nAsk for feedback.' }),
    }));
  }
  const artifact = {
    id: 'A-decks', title: 'Pricing deck', description: 'Three slides.', kind: 'deck', project: 'site', tags: [], pinned: false,
    created_at: now - 86400, updated_at: now - 60, number: 1, latest: 'd1', by: agent, created_by: agent, thumbnail: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-decks', workspace: 'default', links: [],
    origin: { port: 8421, url: `${ORIGIN}/`, error: null }, versions: [version],
  };
  const updated = { ...version, id: 'd2', number: 2, view: version.view.replace('/d1/', '/d2/'), link: version.link.replace('d1', 'd2') };
  await page.route(/\/api\/artifacts\/A-decks(\?.*)?$/, route => route.fulfill({
    json: options.update ? { ...artifact, number: 2, latest: 'd2', versions: [updated, version] } : artifact,
  }));
  await page.route(/\/api\/artifacts\/A-decks\/comments(\?.*)?$/, route => route.fulfill({
    json: { artifact: 'A-decks', version: 'd1', number: 1, open: comments.length, comments } }));
  await page.route(`${ORIGIN}/**`, route => {
    const pin = new URL(route.request().url()).searchParams.has('pin') ? `<script data-kind="deck">${PIN_JS}</script>` : '';
    const deck = route.request().url().includes('/d2/')
      ? DECK.replace('<section id="intro">', '<section id="start"><h1>Overview</h1></section><section id="intro">')
      : DECK;
    return route.fulfill({ contentType: 'text/html', body: deck.replace('</body>', () => `<script data-imprint-deck>${DECK_JS}</script>${pin}</body>`) });
  });
  await page.goto('/artifacts/?id=A-decks' + (options.slide ? '&slide=' + options.slide : ''));
  await expect(page.frameLocator(main).locator('section[data-imprint-slide="on"]')).toHaveCount(1);
  await expect(page.getByRole('group', { name: 'Slide controls' })).toBeVisible();
  return page.frames().find(frame => frame.url().startsWith(ORIGIN) && frame.url().includes('?pin'))!;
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
  await page.getByRole('button', { name: /^Comments/ }).click();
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
    const iframe = (await page.locator(main).boundingBox())!;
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

const controls = (page: Page) => page.getByRole('group', { name: 'Slide controls' });
const notes = (page: Page) => page.getByRole('complementary', { name: 'Speaker notes' });
const list = (page: Page) => page.getByRole('navigation', { name: 'Slides' });
const selected = (page: Page) => list(page).locator('[aria-current="step"]');

for (const width of [1440, 390]) {
  for (const scheme of ['light', 'dark'] as const) {
    test.describe('deck at ' + width + ' in ' + scheme, () => {
      test.use({ viewport: { width, height: width === 390 ? 844 : 900 }, colorScheme: scheme });

      test('a link selects a slide, previews and private notes follow keyboard controls', async ({ page }) => {
        await page.context().grantPermissions(['clipboard-write', 'clipboard-read']);
        const frame = await open(page, [], { slide: 'pricing', notes: true });
        await expect.poll(() => seen(frame)).toBe('pricing');
        await expect(controls(page)).toContainText('2 of 3');
        await expect(selected(page)).toHaveAccessibleName('Slide 2: Plans and prices');
        await expect(notes(page)).toContainText('Private price list.');
        const stage = (await page.locator(main).boundingBox())!;
        const rail = (await list(page).boundingBox())!;
        const aside = (await notes(page).boundingBox())!;
        if (width === 390) {
          expect(stage.width).toBeGreaterThan(340);
          expect(aside.y).toBeGreaterThan(stage.y + stage.height);
          expect(rail.y).toBeGreaterThan(aside.y);
        } else {
          expect(rail.x + rail.width).toBeLessThan(stage.x);
          expect(aside.x).toBeGreaterThan(stage.x + stage.width);
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
        await expect(page.frameLocator('iframe[title="Plans and prices"]').locator('[data-imprint-slide="on"]')).toHaveId('pricing');
        await controls(page).getByRole('button', { name: 'Copy slide link' }).press('Enter');
        await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('http://127.0.0.1:8420/artifacts/?id=A-decks&v=d1&slide=pricing');
        await controls(page).getByRole('button', { name: 'Next slide' }).press('Space');
        await expect.poll(() => seen(frame)).toBe('next');
        await expect(notes(page)).toContainText('No notes for this slide');
        await expect(controls(page).getByRole('button', { name: 'Next slide' })).toBeDisabled();
        await controls(page).getByRole('button', { name: 'Previous slide' }).press('Enter');
        await expect.poll(() => seen(frame)).toBe('pricing');
        await list(page).getByRole('button', { name: 'Slide 1: Welcome' }).press('Enter');
        await expect.poll(() => seen(frame)).toBe('intro');
        await expect(notes(page)).toContainText('Introduce the team.');
        await notes(page).getByRole('button', { name: 'Hide speaker notes' }).press('Enter');
        await expect(notes(page)).toHaveCount(0);
        await controls(page).getByRole('button', { name: 'Slides' }).press('Enter');
        await expect(list(page)).toHaveCount(0);
        await controls(page).getByRole('button', { name: 'Speaker notes' }).press('Enter');
        await expect(notes(page)).toContainText('Introduce the team.');
      });

      for (const mode of ['native', 'overlay']) {
        test('full screen with ' + mode + ' keeps the slide, takes clicks and keys, and leaves on Escape', async ({ page }) => {
          if (mode === 'overlay') await page.addInitScript(() => { Element.prototype.requestFullscreen = () => Promise.reject(new Error('Refused')); });
          const frame = await open(page, [], { notes: true });
          await expect(notes(page)).toContainText('Introduce the team.');
          await page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: 'Full screen' }).click();
          const stage = page.locator('[data-fullscreen]');
          await expect(stage).toHaveAttribute('data-fullscreen', mode);
          await expect(notes(page)).toHaveCount(0);
          await expect(list(page)).toHaveCount(0);
          await expect(page.locator(main)).not.toHaveAttribute('allow', /fullscreen/);
          await page.keyboard.press('ArrowRight');
          await expect.poll(() => seen(frame)).toBe('pricing');
          const rect = (await page.locator(main).boundingBox())!;
          await page.mouse.click(rect.x + rect.width * 0.7, rect.y + rect.height / 2);
          await expect.poll(() => seen(frame)).toBe('next');
          await page.mouse.click(rect.x + rect.width * 0.2, rect.y + rect.height / 2);
          await expect.poll(() => seen(frame)).toBe('pricing');
          await page.keyboard.press('Escape');
          await expect(stage).toHaveCount(0);
          await expect(notes(page)).toContainText('Private price list.');
          await expect(selected(page)).toHaveAccessibleName('Slide 2: Plans and prices');
        });
      }
    });
  }
}

test('live Versions keep the same slide by id after insertion and fall back when it goes', async ({ page }) => {
  const options = { update: false, slide: 'pricing', notes: true };
  await open(page, [], options);
  await expect(controls(page)).toContainText('2 of 3');
  await notes(page).getByRole('button', { name: 'Hide speaker notes' }).click();
  await expect(controls(page).getByRole('button', { name: 'Speaker notes' })).toBeFocused();
  options.update = true;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(controls(page)).toContainText('3 of 4');
  await expect(notes(page)).toHaveCount(0);
  await controls(page).getByRole('button', { name: 'Speaker notes' }).press('Enter');
  await expect(page.frameLocator(main).locator('[data-imprint-slide="on"]')).toHaveId('pricing');
  await expect(notes(page)).toContainText('Private price list.');
  await list(page).getByRole('button', { name: 'Slide 1: Overview' }).click();
  await page.getByRole('button', { name: /Version 2.*choose another/ }).click();
  await page.getByRole('menuitem').filter({ hasText: 'v1' }).click();
  await expect(controls(page)).toContainText('1 of 3');
  await expect(page.frameLocator(main).locator('[data-imprint-slide="on"]')).toHaveId('intro');
});

test('preview frames and malformed messages cannot change the active slide or read notes', async ({ page }) => {
  await open(page, [], { notes: true });
  const preview = page.frameLocator('iframe[title="Plans and prices"]');
  await expect(preview.locator('[data-imprint-slide="on"]')).toHaveId('pricing');
  await preview.locator('body').evaluate(() => {
    window.parent.postMessage({ imprint: 'deck', v: 1, type: 'slide', index: 2, id: 'next' }, '*');
  });
  await page.frameLocator(main).locator('body').evaluate(() => {
    window.parent.postMessage({ imprint: 'deck', v: 1, type: 'slide', index: 999, id: 'pricing' }, '*');
    window.parent.postMessage({ imprint: 'deck', v: 1, type: 'ready', seq: 1000, slides: [{ id: 'spoof', title: 'Bad' }], index: 0 }, '*');
  });
  await expect(controls(page)).toContainText('1 of 3');
  await expect(notes(page)).toContainText('Introduce the team.');
  await expect(preview.locator('body')).not.toContainText('Introduce the team.');
});
