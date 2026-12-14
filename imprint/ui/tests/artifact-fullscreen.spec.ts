import { test, expect, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import { bar, detail, keyBatches, mockPresent, presented } from './present-fixtures';

// An Artifact's full screen (ADR 0427) in the desktop window and with a
// Presentation (ADR 0418): the window's drag handles stand down while the
// Artifact fills the screen, the full screen bar offers Present, a dialog it
// opens shows inside the browser's own full screen, and a Presentation that
// ends leaves full screen.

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
async function leftFullScreen(page: Page) {
  await expect(box(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => !!document.fullscreenElement)).toBe(false);
}

// The top bar's empty space and the sidebar header move the frameless window (globals.css).
const handles = (page: Page) => page.evaluate(() => ['header > div:first-child', 'aside > div:first-child']
  .map(s => getComputedStyle(document.querySelector(s)!).getPropertyValue('app-region')));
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
    await expect.poll(() => handles(page)).toEqual(['drag', 'drag']);

    await enter(page, mode);
    // Chromium hit-tests drag regions ahead of the page and ignores stacking: the handles under the
    // Artifact, where its bar sits at the top of the screen, would move the window instead.
    await expect.poll(() => handles(page)).toEqual(['no-drag', 'no-drag']);
    expect(await anyDrag(page)).toBe(false);
    await fullBar(page).getByRole('button', { name: 'Exit full screen' }).click();
    await leftFullScreen(page);
    await expect.poll(() => handles(page)).toEqual(['drag', 'drag']);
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
    // In the browser's own full screen only what is inside the full screen element shows.
    if (mode === 'native') expect(await naming.evaluate((dialog) => !!dialog.closest('[data-fullscreen]'))).toBe(true);
    expect(await naming.evaluate((dialog) => {
      const { x, y, width, height } = dialog.getBoundingClientRect();
      const under = document.elementFromPoint(x + width / 2, y + height / 2);
      return !!under && dialog.contains(under);
    })).toBe(true);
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
