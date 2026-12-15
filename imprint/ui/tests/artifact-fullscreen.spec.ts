import { test, expect, type Locator, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import { bar, comment, detail, keyBatches, mockPresent, ORIGIN, presented } from './present-fixtures';

// An Artifact's full screen (ADR 0427) in the desktop window and with a
// Presentation (ADR 0418): the window's drag handles stand down while the
// Artifact fills the screen, the full screen bar offers Present, a dialog it
// opens shows inside the browser's own full screen, and a Presentation that
// ends leaves full screen (ADR 0428). Full screen survives the switch to the
// presented Version, toasts show inside it, and its bar fits a phone. The
// keyboard stays off what the box covers while it is full, and reaches it
// again once full screen ends, from the button that asked for it.

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

const MODES = ['native', 'overlay'] as const;
type Mode = typeof MODES[number];

/** The browser's own full screen, or the window-filling view where the browser refuses it. */
async function inMode(page: Page, mode: Mode) {
  if (mode === 'overlay') await page.addInitScript(() => { Element.prototype.requestFullscreen = () => Promise.reject(new TypeError('Refused')); });
}
const box = (page: Page) => page.locator('[data-fullscreen]');
const fullBar = (page: Page) => page.getByRole('group', { name: 'Full screen' });
async function enter(page: Page, mode: Mode) {
  await page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: 'Full screen' }).click();
  await expect(box(page)).toHaveAttribute('data-fullscreen', mode);
}
/** Still full screen: in the browser's own, the element in it holds the Artifact. */
async function inFullScreen(page: Page, mode: Mode) {
  await expect(box(page)).toHaveAttribute('data-fullscreen', mode);
  if (mode === 'native') {
    await expect.poll(() => page.evaluate(() => !!document.fullscreenElement?.contains(document.querySelector('[data-fullscreen]')))).toBe(true);
  }
  await expect(fullBar(page)).toBeVisible();
}
/** Whether it shows: in the browser's own full screen only what is inside its element does, whatever the DOM
 * says of visibility, and nothing else lies over its centre. */
const showsOnTop = (locator: Locator) => locator.evaluate((drawn) => {
  const full = document.fullscreenElement;
  if (full && !full.contains(drawn)) return false;
  const { x, y, width, height } = drawn.getBoundingClientRect();
  const under = document.elementFromPoint(x + width / 2, y + height / 2);
  return !!under && drawn.contains(under);
});
const toastOf = (page: Page, text: string) => page.locator('[data-sonner-toast]').filter({ hasText: text });

// The Artifact at v3 with two older Versions, opened at v2, and these links.
const OTHER = 'zyxwvutsrqponmlkjihgfedc';
async function atV2(page: Page, links: ReturnType<typeof detail>['links']) {
  const shown = detail();
  const [v3] = shown.versions;
  const older = (number: number) => ({ ...v3, id: `p${number}`, number, note: `Change ${number}`, shared: 0,
    link: `http://127.0.0.1:8420/artifacts/?id=A-plans&v=p${number}`, view: `${ORIGIN}/default/A-plans/p${number}/index.html` });
  const json = { ...shown, versions: [v3, older(2), older(1)], links };
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, route => route.fulfill({ json }));
  await page.route(/\/api\/artifacts\/A-plans\/links(\?.*)?$/, route => route.fulfill({
    json: { ...json, links: links.map(link => ({ ...link, url: `https://${link.link}.share.example.com/#key` })) },
  }));
  await page.goto('/artifacts/?id=A-plans&v=p2');
}

async function leftFullScreen(page: Page) {
  await expect(box(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => !!document.fullscreenElement)).toBe(false);
}

/** Where the focus is: on the page itself, in the box that fills the screen (a control or the frame), or on
 * something the box covers. */
const focused = (page: Page) => page.evaluate(() => {
  const active = document.activeElement;
  if (!active || active === document.body) return 'page';
  const name = active.getAttribute('aria-label') || active.getAttribute('title') || active.textContent?.trim() || active.tagName;
  return `${active.closest('[data-fullscreen]') ? 'box' : 'covered'}: ${name}`;
});
const covered = (went: string[]) => went.filter((at) => at.startsWith('covered'));

/** Presses `key` from Exit full screen until the focus comes round to it again, at most 30 times, and gives where it
 * went on the way. A covered control that takes the focus gets Enter, as from someone who cannot see where it went. */
async function walk(page: Page, key: 'Tab' | 'Shift+Tab') {
  const exit = fullBar(page).getByRole('button', { name: 'Exit full screen' });
  await exit.focus();
  await expect(exit).toBeFocused();
  const went: string[] = [];
  for (let step = 0; step < 30; step++) {
    await page.keyboard.press(key);
    const at = await focused(page);
    went.push(at);
    if (at.startsWith('covered')) {
      await page.keyboard.press('Enter');
      break;
    }
    if (at === 'box: Exit full screen') break;
  }
  return went;
}

/** Once full screen has ended nothing is left inert: the page's controls and the navigation's take the focus again. */
async function reachableAgain(page: Page) {
  await expect(page.locator('[inert]')).toHaveCount(0);
  for (const control of [
    page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: 'About' }),
    page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Artifacts' }),
  ]) {
    await control.focus();
    await expect(control).toBeFocused();
  }
}

// The top row's empty space moves the frameless window (globals.css); Artifacts has no row of pages below it.
const handles = (page: Page) => page.evaluate(() => [...document.querySelectorAll('[data-drag-handle]')]
  .map(el => getComputedStyle(el).getPropertyValue('app-region')));
const anyDrag = (page: Page) => page.evaluate(() => [...document.querySelectorAll('*')]
  .some(el => getComputedStyle(el).getPropertyValue('app-region') === 'drag'));

for (const mode of MODES) {
  test(`${mode}: in the desktop window the drag handles stand down in full screen, so Exit full screen takes clicks`, async ({ page }) => {
    await page.addInitScript(() => {
      Object.assign(window, { electronAPI: { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {} } });
    });
    await inMode(page, mode);
    await mockPresent(page, { name: 'Alex' });
    await page.goto('/artifacts/?id=A-plans');
    await expect(page.getByRole('toolbar', { name: 'Artifact' })).toBeVisible();
    await expect.poll(() => handles(page)).toEqual(['drag']);

    await enter(page, mode);
    // Chromium hit-tests drag regions ahead of the page and ignores stacking: the handles under the
    // Artifact, where its bar sits at the top of the screen, would move the window instead.
    await expect.poll(() => handles(page)).toEqual(['no-drag']);
    expect(await anyDrag(page)).toBe(false);
    await fullBar(page).getByRole('button', { name: 'Exit full screen' }).click();
    await leftFullScreen(page);
    await expect.poll(() => handles(page)).toEqual(['drag']);
  });

  test(`${mode}: Present starts from the full screen bar, and Stop leaves full screen`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: 'Alex' });
    await page.goto('/artifacts/?id=A-plans');
    await enter(page, mode);

    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    await expect(bar(page)).toBeVisible();
    await presented(page);
    await expect.poll(() => keyBatches(state).length).toBeGreaterThan(0);
    // Still full screen while presenting, with the presenter's tools in the box and Present gone from the bar.
    await expect(box(page)).toHaveAttribute('data-fullscreen', mode);
    expect(await bar(page).evaluate((drawn) => !!drawn.closest('[data-fullscreen]'))).toBe(true);
    await expect(fullBar(page).getByRole('button', { name: 'Present' })).toHaveCount(0);

    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect.poll(() => state.stops).toBe(1);
    await leftFullScreen(page);
    await reachableAgain(page);
  });

  test(`${mode}: a Presentation started before full screen leaves it when it stops`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: 'Alex' });
    await page.goto('/artifacts/?id=A-plans');
    await page.getByRole('button', { name: 'Present', exact: true }).click();
    await presented(page);
    await enter(page, mode);
    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect.poll(() => state.stops).toBe(1);
    await leftFullScreen(page);
  });

  test(`${mode}: the name for visitors is asked inside full screen, and cancelling it stays there`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: '' });
    await page.goto('/artifacts/?id=A-plans');
    await enter(page, mode);

    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    const naming = page.getByRole('dialog', { name: 'Your name for visitors' });
    await expect(naming).toBeVisible();
    await expect.poll(() => showsOnTop(naming)).toBe(true);
    await naming.getByRole('button', { name: 'Cancel' }).click();
    await expect(naming).toHaveCount(0);
    // Nothing ran, so full screen stays.
    await expect(box(page)).toHaveAttribute('data-fullscreen', mode);

    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    await naming.getByLabel('Your name').fill('Alex');
    await naming.getByRole('button', { name: 'Present' }).click();
    await expect(bar(page)).toBeVisible();
    await expect.poll(() => state.name).toBe('Alex');
    await expect(box(page)).toHaveAttribute('data-fullscreen', mode);
  });

  test(`${mode}: Present of another Version's only live link keeps full screen as that Version opens, and Stop leaves it`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: 'Alex' });
    await atV2(page, detail().links);
    await enter(page, mode);
    await expect(fullBar(page)).toContainText('v2');

    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    await expect(bar(page)).toContainText('Presenting v3');
    await expect.poll(() => keyBatches(state).length).toBeGreaterThan(0);
    await inFullScreen(page, mode);
    await expect(fullBar(page)).toContainText('v3');
    // The controls of the Version that opened are under the box from the start.
    expect(covered(await walk(page, 'Shift+Tab'))).toEqual([]);

    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect.poll(() => state.stops).toBe(1);
    await leftFullScreen(page);
    await reachableAgain(page);
  });

  test(`${mode}: a link to another Version chosen in the links list keeps full screen, and Stop leaves it`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: 'Alex' });
    const [own] = detail().links;
    // Two live links, neither to v2: Present asks which.
    await atV2(page, [own, { ...own, link: OTHER, version: 'p1', number: 1 }]);
    await enter(page, mode);

    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    const list = page.getByRole('dialog');
    await expect.poll(() => showsOnTop(list)).toBe(true);
    await list.getByRole('listitem', { name: 'Link to v3, live' }).getByRole('button', { name: 'Present' }).click();
    await expect(bar(page)).toContainText('Presenting v3');
    await expect.poll(() => state.starts).toBe(1);
    await inFullScreen(page, mode);
    expect(covered(await walk(page, 'Tab'))).toEqual([]);

    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect.poll(() => state.stops).toBe(1);
    await leftFullScreen(page);
    await reachableAgain(page);
  });

  test(`${mode}: a refused start says why inside full screen, which stays`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: 'Alex', refuse: true });
    await page.goto('/artifacts/?id=A-plans');
    await enter(page, mode);

    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    await expect.poll(() => state.starts).toBe(1);
    const reason = toastOf(page, 'Could not present the link');
    await expect(reason).toContainText('No relay connection announced the link');
    await expect.poll(() => showsOnTop(reason)).toBe(true);
    // The page's one toaster, moved rather than doubled.
    await expect(page.locator('[data-sonner-toaster]')).toHaveCount(1);
    await inFullScreen(page, mode);
    await expect(fullBar(page).getByRole('button', { name: 'Present' })).toBeVisible();
  });

  test(`${mode}: a visitor's ping shows inside full screen, and its Go to works there`, async ({ page }) => {
    await inMode(page, mode);
    const state = await mockPresent(page, { name: 'Alex' });
    await page.goto('/artifacts/?id=A-plans');
    await enter(page, mode);
    await fullBar(page).getByRole('button', { name: 'Present' }).click();
    const frame = await presented(page);
    await expect.poll(() => keyBatches(state).length).toBeGreaterThan(0);

    const ben = { id: 12, name: 'Ben', following: false, hidden: false, touch: false, where: { page: 'index.html', heading: 'Pricing' } };
    state.push({ type: 'presence', visitors: [ben] });
    // Below the view: Go to scrolls there.
    state.push({ type: 'ping', id: ben.id, at: { page: 'index.html', spot: { type: 'element', path: 'h2:nth-of-type(1)', x: 0.25, y: 0.5 } } });
    const notice = toastOf(page, 'Ben pinged');
    await expect.poll(() => showsOnTop(notice)).toBe(true);
    await notice.getByRole('button', { name: 'Go to' }).click();
    await expect.poll(() => frame.evaluate(() => scrollY)).toBeGreaterThan(0);
    await inFullScreen(page, mode);
  });

  // The review's case: Shift+Tab from Exit full screen reached Restore this Version under the box, and Enter restored it.
  for (const [what, open] of [
    ['a text-only page at v2, with a live link to v3', (page: Page) => atV2(page, detail().links)],
    ['the page at v3, whose toolbar offers Present', (page: Page) => page.goto('/artifacts/?id=A-plans')],
    ['the page at v3 on a phone, under its dock', async (page: Page) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto('/artifacts/?id=A-plans');
    }],
  ] as const) {
    test(`${mode}: Tab and Shift+Tab go round the box past the frame of ${what}, never to a control the box covers`, async ({ page }) => {
      await inMode(page, mode);
      const state = await mockPresent(page, { name: 'Alex' });
      const restores: string[] = [];
      page.on('request', (request) => { if (new URL(request.url()).pathname.endsWith('/restore')) restores.push(request.url()); });
      await open(page);
      await enter(page, mode);

      for (const key of ['Shift+Tab', 'Tab'] as const) {
        const went = await walk(page, key);
        const path = `${key}: ${went.join(' > ')}`;
        expect(covered(went), path).toEqual([]);
        // Past the frame: round to Exit full screen, or out of the page where nothing the keyboard reaches comes
        // before the frame (Chromium then gives the focus back to a frame with nothing to focus inside, as the v2 page).
        const frame = went.findIndex((at) => at.startsWith('box: Pricing page, v'));
        expect(frame, path).toBeGreaterThanOrEqual(0);
        expect(went.slice(frame).some((at) => at === 'box: Exit full screen' || at === 'page'), path).toBe(true);
      }
      expect(restores).toEqual([]);
      expect(state.starts).toBe(0);
      await inFullScreen(page, mode);
    });
  }

  test(`${mode}: the controls under the box take the focus again once Exit full screen or Escape ends it`, async ({ page }) => {
    await inMode(page, mode);
    await mockPresent(page, { name: 'Alex' });
    await atV2(page, detail().links);
    const leave = {
      exit: () => fullBar(page).getByRole('button', { name: 'Exit full screen' }).click(),
      // Escape leaves the window-filling view; in its own full screen the browser takes Escape and leaves it.
      escape: () => mode === 'overlay' ? page.keyboard.press('Escape') : page.evaluate(() => document.exitFullscreen()),
    };
    for (const [how, done] of Object.entries(leave)) {
      await enter(page, mode);
      // Round to Exit full screen, where Escape is heard: in the frame it is the Artifact's.
      const went = await walk(page, 'Tab');
      expect(covered(went), how).toEqual([]);
      expect(went.at(-1), how).toBe('box: Exit full screen');
      await done();
      await leftFullScreen(page);
      await reachableAgain(page);
      const restore = page.getByRole('button', { name: 'Restore this Version' });
      await restore.focus();
      await expect(restore, how).toBeFocused();
    }
  });

  // A later review's case: the page is narrow enough for the phone's dock, and the browser's own full screen of that
  // page was not, as with a small window on a larger screen. Ending it left the focus on the body, the dock that had
  // asked for it made again, and Tab started the dock over.
  test(`${mode}: in a page narrower than the screen Exit full screen gives the focus back to the dock's Full screen, and Tab goes on from there`, async ({ page }) => {
    await page.setViewportSize({ width: 800, height: 720 });
    await inMode(page, mode);
    await mockPresent(page, { name: 'Alex' });
    await page.goto('/artifacts/?id=A-plans');
    // The test browser's full screen is as wide as its window: a narrower page stands in for the small window.
    await page.addStyleTag({ content: '#main-content { max-width: 576px; }' });
    const dock = page.getByRole('toolbar', { name: 'Artifact' });
    const open = dock.getByRole('button', { name: 'Full screen' });
    const more = dock.getByRole('button', { name: 'More actions' });
    await expect(open).toBeVisible();
    // The dock, not the toolbar: only the toolbar offers the frame's width.
    await expect(page.getByRole('group', { name: 'Frame width' })).toHaveCount(0);
    // Where Tab goes from Full screen before full screen.
    await open.focus();
    await page.keyboard.press('Tab');
    await expect(more).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect(open).toBeFocused();

    await page.keyboard.press('Enter');
    await expect(box(page)).toHaveAttribute('data-fullscreen', mode);
    await expect(fullBar(page).getByRole('button', { name: 'Exit full screen' })).toBeFocused();
    await page.keyboard.press('Enter');
    await leftFullScreen(page);
    // Where the keyboard left it, before anything moves the focus by hand.
    await expect(open).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(more).toBeFocused();
    await expect(page.getByRole('group', { name: 'Frame width' })).toHaveCount(0);
  });

  test(`${mode}: on a 320 pixel screen every control of the full screen bar fits`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await inMode(page, mode);
    await mockPresent(page, { name: 'Alex', comments: [comment('C-a1b2c', 'Tighten the heading')] });
    await page.goto('/artifacts/?id=A-plans');
    await enter(page, mode);

    const buttons = fullBar(page).getByRole('button');
    await expect(buttons).toHaveCount(3);
    for (const name of ['1 open', 'Present', 'Exit full screen']) await expect(fullBar(page).getByRole('button', { name })).toBeVisible();
    for (const button of await buttons.all()) {
      const bounds = (await button.boundingBox())!;
      expect(bounds.x, await button.innerText()).toBeGreaterThanOrEqual(0);
      expect(bounds.x + bounds.width, await button.innerText()).toBeLessThanOrEqual(320);
    }
  });
}

test('the full screen bar offers no Present for a Version without a live link', async ({ page }) => {
  await mockPresent(page, { name: 'Alex' });
  // The same Artifact, its only link ended.
  const shown = detail();
  const ended = { ...shown, links: shown.links.map((l) => ({ ...l, live: false, ended: { reason: 'revoked', at: Date.now() / 1000, by: null } })) };
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, route => route.fulfill({ json: ended }));
  await page.goto('/artifacts/?id=A-plans');
  await enter(page, 'native');
  await expect(fullBar(page).getByRole('button', { name: 'Exit full screen' })).toBeVisible();
  await expect(fullBar(page).getByRole('button', { name: 'Present' })).toHaveCount(0);
});
