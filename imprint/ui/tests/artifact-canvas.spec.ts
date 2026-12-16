import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, type Page } from '@playwright/test';
import { fit, readBoard, runningIn, screenAt, zoomed } from '../src/lib/canvas-board';
import { base, mockUi } from './ui-fixtures';

// A canvas (ADR 0470) on the Artifact page: the board and the list of its pages and screens beside it, panned and
// zoomed by mouse, trackpad, touch and keyboard; one screen alone at its real size; each screen an agent's page in a
// sandboxed frame of its own, which runs only while it is near the view.

const PIN = readFileSync(join(__dirname, '..', '..', 'artifacts', 'pin.js'), 'utf8');
const BRIDGE = readFileSync(join(__dirname, '..', '..', 'artifacts', 'canvas.js'), 'utf8');
const ORIGIN = 'http://127.0.0.1:8421/tok';
const CSP = `default-src 'none'; script-src ${ORIGIN}/ 'unsafe-inline' 'unsafe-eval'; style-src ${ORIGIN}/ 'unsafe-inline'; connect-src ${ORIGIN}/; `
  + 'sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox';
const now = Date.now() / 1000;
const agent = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: 'Workbench' };

type Screen = { id: string; title: string; page: string; file: string; x: number; y: number; width: number; height: number };
const screen = (id: string, title: string, page: string, x: number, y = 0, width = 390, height = 844): Screen =>
  ({ id, title, page, file: `views/${id}.html`, x, y, width, height });
const BOARD = {
  screens: [screen('home', 'Home', 'Booking', 0), screen('time', 'Pick a time', 'Booking', 440), screen('done', 'Booked', 'Booking', 880),
    screen('tonight', 'Tonight', 'Host desk', 0, 0, 1280, 800)],
  notes: [{ id: 'memo', page: 'Booking', x: 0, y: 920, text: 'Three steps.\n<b>No more.</b>' }],
};
/** Forty screens, eight to a row. */
const WIDE = { screens: Array.from({ length: 40 }, (_, i) => screen(`s${i}`, `Screen ${i}`, 'All', (i % 8) * 1000, Math.floor(i / 8) * 1000)) };

const html = (id: string) => `<!DOCTYPE html><html><head><title>${id}</title><style>body{margin:0;background:#fdf6ec;font:24px sans-serif}</style></head>
<body><h1>${id}</h1><button>Count</button><input><div id="next"><span>Next step</span></div><p id="ran">no script</p><script>
document.getElementById('ran').textContent = 'script ran';
${id === 'time' ? "document.querySelector('input').focus(); document.getElementById('ran').textContent = 'took the focus';" : ''}
var n = 0; document.querySelector('button').onclick = function () { this.textContent = 'Count ' + (++n); };
</script></body></html>`;

async function open(page: Page, board: object = BOARD, versions: Record<string, object> = {}, links: object[] = []) {
  const made = (id: string, number: number) => ({
    id, number, note: '', at: now - 3600, by: agent, task: null, kind: 'canvas', entry: 'board.json', parent: null, restored_from: null, kept: false,
    pruned: false, thumbnail: false, shared: 0, size: 200, concurrent: false, files: [{ path: 'board.json', size: 200, type: 'application/json' }],
    link: `http://127.0.0.1:8420/artifacts/?id=A-canvs&v=${id}`, view: `${ORIGIN}/default/A-canvs/${id}/board.json?view`,
  });
  const boards: Record<string, object> = { c1: board, ...versions };
  const all = Object.keys(boards).map((id, i) => made(id, i + 1)).reverse();
  await page.route(/\/api\/artifacts\/A-canvs(\?.*)?$/, route => route.fulfill({ json: {
    id: 'A-canvs', title: 'Table booking', description: 'A flow.', kind: 'canvas', project: 'anvil', tags: [], pinned: false,
    created_at: now - 86400, updated_at: now - 60, number: all.length, latest: all[0].id, by: agent, created_by: agent, thumbnail: false,
    link: 'http://127.0.0.1:8420/artifacts/?id=A-canvs', workspace: 'default', links, origin: { port: 8421, url: `${ORIGIN}/`, error: null }, versions: all,
  } }));
  await page.route(/\/api\/artifacts\/A-canvs\/comments(\?.*)?$/, route => route.fulfill({
    json: { artifact: 'A-canvs', version: 'c1', number: 1, open: 0, comments: [] } }));
  await page.route(/\/versions\/\w+\/files\/board\.json/, route => route.fulfill({
    contentType: 'text/plain', body: JSON.stringify(boards[route.request().url().match(/versions\/(\w+)\//)![1]]) }));
  await page.route(`${ORIGIN}/**`, route => route.fulfill({
    contentType: 'text/html', headers: { 'content-security-policy': CSP }, body: html(route.request().url().match(/views\/(\w+)\.html/)![1])
      .replace('</body>', () => (route.request().url().includes('?prototype') ? '<script>' + BRIDGE + '</script>' : '')
        + (new URL(route.request().url()).searchParams.has('pin') ? '<script data-kind="page">' + PIN + '</script>' : '') + '</body>') }));
  await page.goto('/artifacts/?id=A-canvs' + (all.length > 1 ? '&v=c1' : ''));
}

const boardOf = (page: Page) => page.getByRole('group', { name: /^Board: / });
const list = (page: Page) => page.getByRole('navigation', { name: 'Screens' });
const controls = (page: Page) => page.getByRole('group', { name: 'Board controls' });
const placed = (page: Page, id: string) => page.locator(`[data-screen="${id}"]`);
const live = (page: Page) => page.locator('[data-screen] iframe');
const inBoard = async (page: Page, id: string) => (await placed(page, id).boundingBox())!;
const alone = (page: Page, title: string) => page.locator(`iframe[title="${title}"]:not([data-screen] iframe, nav iframe)`);
/** Once the board has stopped gliding. */
async function still(page: Page) {
  let last = '';
  await expect.poll(async () => {
    const at = await page.locator('[data-screen]').first().evaluate(e => e.parentElement!.style.transform), same = at === last;
    last = at;
    return same && !!at;
  }, { intervals: [120] }).toBe(true);
}
async function inView(page: Page, id: string) {
  const at = await inBoard(page, id), board = (await boardOf(page).boundingBox())!;
  return at.x >= board.x && at.y >= board.y && at.x + at.width <= board.x + board.width + 1 && at.y + at.height <= board.y + board.height + 1;
}

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

test('the arithmetic of the view', () => {
  const view = fit({ x: 100, y: 50, width: 2000, height: 1000 }, { width: 1072, height: 900 });
  expect(view).toEqual({ k: 0.5, x: 536 - 550, y: 440 - 275 });  // between the titles' room and the button's
  expect(fit({ x: 0, y: 0, width: 100, height: 100 }, { width: 1000, height: 1000 }).k).toBe(1);  // never enlarged
  const closer = zoomed(view, 2, { x: 300, y: 200 });
  expect(closer.k).toBe(1);
  expect((300 - closer.x) / closer.k).toBeCloseTo((300 - view.x) / view.k);  // the point under the pointer stays
  const row = [screen('a', 'A', 'P', 0), screen('b', 'B', 'P', 5000), screen('c', 'C', 'P', 100)];
  const size = { width: 1000, height: 800 };
  expect(runningIn(row, { x: 0, y: 0, k: 1 }, size).map(s => s.id)).toEqual(['a', 'c']);
  expect(runningIn(row, { x: 0, y: 0, k: 0.15 }, size).map(s => s.id)).toEqual(['a', 'b', 'c']);
  expect(runningIn(row, { x: 0, y: 0, k: 0.05 }, size)).toEqual([]);  // too small to tell apart
  expect(screenAt(row, { x: 0, y: 0, k: 1 }, { x: 200, y: 10 })?.id).toBe('c');  // the one on top
  expect(screenAt(row, { x: 0, y: 0, k: 1 }, { x: 900, y: 10 })).toBeUndefined();
  for (const bad of [null, '', '[]', '{"screens":[]}', '{"screens":[{"id":"a"}]}', '{"screens":[null]}',
    JSON.stringify({ screens: [{ ...row[0], x: 'left' }] }), JSON.stringify({ screens: row, notes: {} })]) expect(readBoard(bad), String(bad)).toBeNull();
  expect(readBoard(JSON.stringify({ screens: row }))).toEqual({ screens: row, notes: [] });
});

const SIZES = { desktop: { width: 1440, height: 900 }, phone: { width: 390, height: 844 } };
for (const [size, viewport] of Object.entries(SIZES)) {
  for (const scheme of ['light', 'dark'] as const) {
    test(`a board opens whole, its pages switch and one screen opens at its real size and back (${size}, ${scheme})`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.addInitScript(theme => { try { localStorage.setItem('imprint.theme', theme); } catch { /* a screen has no storage */ } }, scheme);
      await open(page);
      await expect(boardOf(page)).toHaveAccessibleName('Board: Booking');
      expect(await page.evaluate(() => document.documentElement.classList.contains('dark'))).toBe(scheme === 'dark');
      for (const id of ['home', 'time', 'done']) {
        expect(await inView(page, id), id).toBe(true);
        await expect(placed(page, id).frameLocator('iframe').locator('#ran')).toHaveText(id === 'time' ? 'took the focus' : 'script ran');
      }
      const whole = await inBoard(page, 'time');
      // A note is text, not markup, and leaves the screens uncovered.
      const note = page.locator('[data-note="memo"]');
      await expect(note).toHaveText('Three steps.\n<b>No more.</b>');
      expect((await note.boundingBox())!.y).toBeGreaterThan((await inBoard(page, 'home')).y + (await inBoard(page, 'home')).height);

      await list(page).getByRole('button', { name: 'Host desk' }).click();
      await expect(boardOf(page)).toHaveAccessibleName('Board: Host desk');
      await expect(placed(page, 'home')).toHaveCount(0);
      expect(await inView(page, 'tonight')).toBe(true);
      await expect(controls(page).getByRole('button', { name: 'Open screen' })).toBeDisabled();

      // From the list, a screen on another page comes into view, as large as it fits.
      await list(page).getByRole('button', { name: 'Pick a time' }).click();
      await expect(boardOf(page)).toHaveAccessibleName('Board: Booking');
      await still(page);
      expect(await inView(page, 'time')).toBe(true);
      const shown = await inBoard(page, 'time');
      expect(shown.width).toBeGreaterThan(whole.width);
      const before = await page.locator('[data-screen="time"]').evaluate(e => e.parentElement!.style.transform);

      await controls(page).getByRole('button', { name: 'Open screen' }).click();
      const frame = alone(page, 'Pick a time');
      const box = (await frame.boundingBox())!;
      expect([box.width, box.height]).toEqual([390, 844]);
      expect(await frame.contentFrame().locator('body').evaluate(() => innerWidth)).toBe(390);
      await frame.contentFrame().getByRole('button', { name: 'Count' }).click();
      await expect(frame.contentFrame().getByRole('button')).toHaveText('Count 1');
      await expect(controls(page)).toContainText('390 × 844');
      await controls(page).getByRole('button', { name: 'Next screen' }).click();
      await expect(alone(page, 'Booked')).toBeVisible();
      await expect(controls(page).getByRole('button', { name: 'Next screen' })).toBeDisabled();
      await controls(page).getByRole('button', { name: 'Previous screen' }).click();

      await controls(page).getByRole('button', { name: 'Back to the board' }).click();
      await expect(frame).toHaveCount(0);
      await expect(boardOf(page)).toBeFocused();
      expect(await inBoard(page, 'time')).toEqual(shown);
      expect(await page.locator('[data-screen="time"]').evaluate(e => e.parentElement!.style.transform)).toBe(before);
      await controls(page).getByRole('button', { name: 'Fit' }).click();
      await still(page);
      for (const id of ['home', 'time', 'done']) expect(await inView(page, id), id).toBe(true);
      // Nothing sticks out of the page.
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);
    });
  }
}

test('the mouse and a trackpad pan and zoom the board, and a click picks a screen', async ({ page }) => {
  await open(page);
  const board = (await boardOf(page).boundingBox())!;
  const start = await inBoard(page, 'home');
  // A drag that starts on a screen moves the board: its page is not the one that gets it.
  await page.mouse.move(start.x + 50, start.y + 50);
  await page.mouse.down();
  await page.mouse.move(start.x + 110, start.y + 80, { steps: 4 });
  await page.mouse.up();
  let at = await inBoard(page, 'home');
  expect([at.x - start.x, at.y - start.y]).toEqual([60, 30]);
  await expect(page.locator('[data-picked]')).toHaveCount(0);

  await page.mouse.wheel(20, -15);  // a trackpad's two fingers
  await expect.poll(async () => (await inBoard(page, 'home')).x - at.x).toBe(-20);
  expect((await inBoard(page, 'home')).y - at.y).toBe(15);

  // Control and the wheel, which is also a trackpad's pinch, zoom around the pointer.
  at = await inBoard(page, 'home');
  const spot = { x: at.x + at.width / 2, y: at.y + at.height / 2 };
  await page.mouse.move(spot.x, spot.y);
  await page.keyboard.down('Control');
  await page.mouse.wheel(0, -20);
  await page.keyboard.up('Control');
  await expect.poll(async () => (await inBoard(page, 'home')).width / at.width).toBeCloseTo(Math.exp(0.2), 2);
  const closer = await inBoard(page, 'home');
  expect(Math.abs(closer.x + closer.width / 2 - spot.x)).toBeLessThan(1.5);
  expect(Math.abs(closer.y + closer.height / 2 - spot.y)).toBeLessThan(1.5);
  expect(await page.evaluate(() => visualViewport!.scale)).toBe(1);

  await page.mouse.click(spot.x, spot.y);
  await expect(page.locator('[data-picked]')).toHaveAttribute('data-screen', 'home');
  await expect(list(page).getByRole('button', { name: 'Home' })).toHaveAttribute('aria-current', 'true');
  await page.mouse.click(board.x + 8, board.y + 8);
  await expect(page.locator('[data-picked]')).toHaveCount(0);
  await page.mouse.dblclick(spot.x, spot.y);
  await expect(alone(page, 'Home')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(alone(page, 'Home')).toHaveCount(0);

  await controls(page).getByTitle('Show at 100%').click();
  await still(page);
  await expect(controls(page).getByTitle('Show at 100%')).toHaveText('100%');
  expect((await inBoard(page, 'home')).width).toBeCloseTo(390, 0);
});

test('the keyboard pans, zooms, fits, changes pages and opens a screen', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await open(page);
  // "Pick a time" takes the focus as it loads, and the board's keys work all the same.
  await expect(placed(page, 'time').frameLocator('iframe').locator('#ran')).toHaveText('took the focus');
  await expect.poll(() => page.evaluate(() => document.activeElement?.tagName)).not.toBe('IFRAME');
  const start = await inBoard(page, 'home');
  await boardOf(page).focus();
  for (const key of ['ArrowRight', 'ArrowRight', 'ArrowLeft', 'ArrowDown']) await page.keyboard.press(key);
  let at = await inBoard(page, 'home');
  expect([at.x - start.x, at.y - start.y]).toEqual([-80, -80]);
  await page.keyboard.press('+');
  at = await inBoard(page, 'home');
  expect(at.width / start.width).toBeCloseTo(1.25, 2);
  await page.keyboard.press('-');
  await page.keyboard.press('0');
  expect(await inBoard(page, 'home')).toEqual(start);
  await page.keyboard.press('PageDown');
  await expect(boardOf(page)).toHaveAccessibleName('Board: Host desk');
  await page.keyboard.press('PageDown');
  await expect(boardOf(page)).toHaveAccessibleName('Board: Host desk');
  await page.keyboard.press('PageUp');
  await expect(boardOf(page)).toHaveAccessibleName('Board: Booking');
  await list(page).getByRole('button', { name: 'Booked' }).press('Enter');
  await boardOf(page).focus();
  await page.keyboard.press('Enter');
  await expect(alone(page, 'Booked')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(boardOf(page)).toBeFocused();
});

test('a screen reaches neither the dashboard nor another screen', async ({ page }) => {
  await open(page);
  await expect(placed(page, 'done').frameLocator('iframe').locator('#ran')).toHaveText('script ran');
  const at = page.url();
  for (const opened of [false, true]) {
    if (opened) {
      await page.mouse.dblclick(...await inBoard(page, 'home').then(b => [b.x + 20, b.y + 20] as [number, number]));
      await expect(alone(page, 'Home')).toBeVisible();
    }
    const home = opened ? await (await alone(page, 'Home').elementHandle())!.contentFrame() : await (await placed(page, 'home').locator('iframe').elementHandle())!.contentFrame();
    const tried = await home!.evaluate(async () => {
      const attempt = async (what: () => unknown) => { try { return `reached: ${await what()}`; } catch { return 'refused'; } };
      const others = Array.from({ length: parent.length }, (_, i) => parent[i]).filter(w => w !== window);
      return {
        others: others.length,
        dashboard: [await attempt(() => parent.document.title), await attempt(() => parent.localStorage.length),
          await attempt(() => { parent.location.href = 'about:blank'; }), await attempt(() => fetch(`${'http://127.0.0.1'}:8420/api/status`).then(r => r.status)),
          await attempt(() => localStorage.length), await attempt(() => document.cookie)],
        screens: await Promise.all(others.flatMap(w => [attempt(() => w.document.body.textContent), attempt(() => { w.location.href = 'about:blank'; })])),
      };
    });
    expect(tried.others).toBeGreaterThan(2);
    expect(new Set(tried.dashboard)).toEqual(new Set(['refused']));
    expect(new Set(tried.screens)).toEqual(new Set(['refused']));
  }
  await page.waitForTimeout(200);
  expect(page.url()).toBe(at);
  expect(page.frames().some(f => f.url() === 'about:blank')).toBe(false);
});

test('screens out of view do not run, nor do screens too small to tell apart', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize(SIZES.desktop);
  await open(page, WIDE);
  await expect(live(page)).toHaveCount(40);
  await list(page).getByRole('button', { name: 'Screen 0', exact: true }).click();
  // At this size the view holds the first screen and the edge of its neighbours.
  await expect.poll(() => live(page).count()).toBeLessThan(8);
  await expect(placed(page, 's0').locator('iframe')).toHaveCount(1);
  await expect(placed(page, 's39').locator('iframe')).toHaveCount(0);
  expect(page.frames().filter(f => f.url().endsWith('/s39.html'))).toHaveLength(0);
  await list(page).getByRole('button', { name: 'Screen 39' }).click();
  await expect(placed(page, 's39').locator('iframe')).toHaveCount(1);
  await expect(placed(page, 's0').locator('iframe')).toHaveCount(0);
  await controls(page).getByRole('button', { name: 'Fit' }).click();
  await boardOf(page).focus();
  for (let i = 0; i < 6; i++) await page.keyboard.press('-');
  await expect(live(page)).toHaveCount(0);
});

test('another Version keeps the place on the board, and a board that cannot be read says so', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const moved = { ...BOARD, screens: BOARD.screens.map(s => (s.id === 'home' ? { ...s, x: -60 } : s)) };
  await open(page, BOARD, { c2: moved, c3: { screens: [] } });
  await list(page).getByRole('button', { name: 'Pick a time' }).click();
  const at = await inBoard(page, 'time');
  const openVersion = async (number: number) => {
    await page.getByRole('button', { name: /^Version \d/ }).click();
    await page.getByRole('menuitem', { name: new RegExp(`^v${number}`) }).click();
  };
  await openVersion(2);
  await expect(page.locator('iframe[src*="/c2/"]').first()).toBeAttached();
  await expect(page.locator('[data-picked]')).toHaveAttribute('data-screen', 'time');
  expect(await inBoard(page, 'time')).toEqual(at);
  await openVersion(3);
  await expect(page.getByRole('alert').filter({ hasText: 'Could not read this canvas’s board.' })).toBeVisible();
});

for (const mode of ['native', 'overlay'] as const) {
  test(`full screen shows the board alone, with its keys and its list one press away (${mode})`, async ({ page }) => {
    if (mode === 'overlay') await page.addInitScript(() => { Element.prototype.requestFullscreen = () => Promise.reject(new TypeError('Refused')); });
    await open(page);
    await expect(list(page)).toBeVisible();
    await page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: 'Full screen' }).click();
    await expect(page.locator('[data-fullscreen]')).toHaveAttribute('data-fullscreen', mode);
    await expect(list(page)).toHaveCount(0);
    await expect(boardOf(page)).toBeFocused();
    await still(page);
    const bar = (await page.getByRole('group', { name: 'Full screen' }).boundingBox())!;
    for (const id of ['home', 'time', 'done']) {
      expect(await inView(page, id), id).toBe(true);
      expect((await inBoard(page, id)).y - 20, id).toBeGreaterThan(bar.y + bar.height);  // its title is below the bar
    }
    await page.keyboard.press('PageDown');
    await expect(boardOf(page)).toHaveAccessibleName('Board: Host desk');
    await controls(page).getByRole('button', { name: 'Screens' }).click();
    await list(page).getByRole('button', { name: 'Tonight' }).click();
    await controls(page).getByRole('button', { name: 'Open screen' }).click();
    await expect(alone(page, 'Tonight')).toBeVisible();
    // Escape leaves full screen first, with the screen still open.
    await page.keyboard.press('Escape');
    if (mode === 'native') await page.evaluate(() => document.fullscreenElement && document.exitFullscreen());
    await expect(page.locator('[data-fullscreen]')).toHaveCount(0);
    await expect(alone(page, 'Tonight')).toBeVisible();
  });
}

for (const [size, viewport] of Object.entries(SIZES)) {
  test.describe('Arrange on ' + size, () => {
    const phone = size === 'phone';
    test.use({ viewport, hasTouch: phone, isMobile: phone });
    test('drag, resize, use keys and change notes in one Save, reporting a removed screen', async ({ page }) => {
      const writes: { body: { base: string; changes: Record<string, unknown>[] }; secret: string }[] = [];
      await page.route(/\/A-canvs\/arrange/, (route) => {
        const request = route.request();
        writes.push({ body: request.postDataJSON(), secret: request.headers()['x-imprint-dashboard'] });
        return route.fulfill({ json: { saved: true, latest: 'c3', number: 3, skipped: ['time'] } });
      });
      await open(page);
      await page.getByRole('button', { name: 'Arrange' }).click();
      const editor = page.getByRole('dialog', { name: 'Arrange canvas' });
      const home = editor.locator('[data-item="home"]');
      const choose = editor.getByLabel('Selected item');
      const drag = async (target: typeof home) => {
        const b = (await target.boundingBox())!, x = b.x + b.width / 2, y = b.y + b.height / 2;
        if (phone) {
          const cdp = await page.context().newCDPSession(page);
          await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
          await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + 23, y: y + 20 }] });
          await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
          await cdp.detach();
        } else {
          await page.mouse.move(x, y);
          await page.mouse.down();
          await page.mouse.move(x + 23, y + 20, { steps: 4 });
          await page.mouse.up();
        }
      };
      await expect(home).toBeVisible();
      await drag(home);
      const x = editor.getByLabel('x', { exact: true });
      await expect(x).not.toHaveValue('0');
      await editor.getByRole('button', { name: 'Undo' }).click();
      await expect(x).toHaveValue('0');
      await editor.getByRole('button', { name: 'Redo' }).click();
      await expect(x).not.toHaveValue('0');
      await drag(home.locator('[data-resize]'));
      const width = editor.getByLabel('width');
      await expect(width).not.toHaveValue('390');
      const resized = Number(await width.inputValue());
      await home.press('Alt+Shift+ArrowRight');
      await expect(width).toHaveValue(String(resized + 10));
      await editor.locator('[data-item="time"]').press('ArrowDown');
      await expect(editor.getByLabel('y', { exact: true })).toHaveValue('1');
      await choose.selectOption('memo');
      await editor.getByLabel('Note text').fill('Revised');
      await editor.getByRole('button', { name: 'Delete note' }).click();
      await expect(editor.locator('[data-item="memo"]')).toHaveCount(0);
      await page.keyboard.press('Control+z');
      await expect(editor.locator('[data-item="memo"]')).toHaveText('Revised');
      await page.keyboard.press('Control+Shift+z');
      await editor.getByRole('button', { name: 'Add note' }).click();
      await editor.getByLabel('Note text').fill('Check availability');
      expect(writes).toEqual([]);
      await editor.getByRole('button', { name: 'Save' }).click();
      await expect(editor).toHaveCount(0);
      await expect(page.getByText(/Skipped Pick a time/)).toBeVisible();
      expect(writes).toHaveLength(1);
      expect(writes[0].secret).toBe('test-dashboard-secret');
      expect(writes[0].body.base).toBe('c1');
      expect(writes[0].body.changes).toEqual([
        { op: 'screen', id: 'home', x: expect.any(Number), y: expect.any(Number), width: resized + 10, height: expect.any(Number) },
        { op: 'screen', id: 'time', y: 1 },
        expect.objectContaining({ op: 'add', page: 'Booking', text: 'Check availability' }),
        { op: 'remove', id: 'memo' },
      ]);
    });

    test('a failed save keeps the edits and asks before leaving', async ({ page }) => {
      await page.route(/\/A-canvs\/arrange/, (route) => route.fulfill({ status: 409, json: { error: 'Could not save' } }));
      await open(page);
      await page.getByRole('button', { name: 'Arrange' }).click();
      const editor = page.getByRole('dialog', { name: 'Arrange canvas' });
      await editor.locator('[data-item="home"]').press('Shift+ArrowRight');
      await editor.getByRole('button', { name: 'Save' }).click();
      await expect(editor.getByRole('alert')).toBeVisible();
      page.once('dialog', d => d.dismiss());
      await page.keyboard.press('Escape');
      await expect(editor.getByLabel('x', { exact: true })).toHaveValue('10');
      expect(await page.evaluate(() => !window.dispatchEvent(new Event('beforeunload', { cancelable: true })))).toBe(true);
      page.once('dialog', d => d.accept());
      await editor.getByRole('button', { name: 'Cancel' }).click();
      await expect(editor).toHaveCount(0);
    });
  });
}

test.describe('by touch', () => {
  test.use({ viewport: SIZES.phone, hasTouch: true, isMobile: true });

  test('a finger pans, two zoom, a tap picks and a screen opens', async ({ page }) => {
    await open(page);
    await expect(live(page)).toHaveCount(3);
    const cdp = await page.context().newCDPSession(page);
    const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', ...points: [number, number][]) =>
      cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y], id) => ({ x, y, id })) });
    const start = await inBoard(page, 'home');
    const [x, y] = [start.x + 20, start.y + 20];
    await touch('touchStart', [x, y]);
    for (let i = 1; i <= 5; i++) await touch('touchMove', [x + i * 8, y + i * 6]);
    await touch('touchEnd');
    await expect.poll(async () => (await inBoard(page, 'home')).x - start.x).toBe(40);
    expect((await inBoard(page, 'home')).y - start.y).toBe(30);

    const before = await inBoard(page, 'home');
    await touch('touchStart', [150, 400]);
    await touch('touchStart', [150, 400], [250, 400]);
    for (let i = 1; i <= 5; i++) await touch('touchMove', [150 - i * 10, 400], [250 + i * 10, 400]);
    await touch('touchEnd');
    await expect.poll(async () => (await inBoard(page, 'home')).width / before.width).toBeCloseTo(2, 1);
    expect(await page.evaluate(() => visualViewport!.scale)).toBe(1);  // the board zoomed, not the page
    await expect(page.locator('[data-picked]')).toHaveCount(0);

    await controls(page).getByRole('button', { name: 'Fit' }).tap();
    await still(page);
    const time = await inBoard(page, 'time');
    await page.touchscreen.tap(time.x + time.width / 2, time.y + time.height / 2);
    await expect(page.locator('[data-picked]')).toHaveAttribute('data-screen', 'time');
    await placed(page, 'time').getByRole('button', { name: 'Open' }).tap();
    await expect(alone(page, 'Pick a time')).toBeVisible();
    // The screen's left edge is on the phone: nothing beside it pushed it away.
    expect((await alone(page, 'Pick a time').boundingBox())!.x).toBeLessThan(12);
  });
});

const FLOW = { start: 'time', screens: [
  { ...BOARD.screens[0], links: [{ selector: '#next', to: 'done' }] },
  { ...BOARD.screens[1], links: [{ selector: '#next', to: 'home' }, { selector: '#removed', to: 'done' }] },
  ...BOARD.screens.slice(2),
] };

for (const [size, viewport] of Object.entries(SIZES)) {
  test('Play follows a three-screen flow on ' + size, async ({ page }) => {
    await page.setViewportSize(viewport);
    await open(page, FLOW);
    await expect(page.locator('[data-links] > path')).toHaveCount(3);
    await page.getByText('1 broken link').click();
    await expect(page.getByText('Pick a time · #removed → done')).toBeVisible();
    await expect(page.locator('[data-links] > path[stroke-dasharray]')).toHaveCount(1);
    await page.getByText('1 broken link').click();
    await page.getByRole('button', { name: 'Link arrows' }).click();
    await expect(page.locator('[data-links]')).toHaveCount(0);
    const play = page.getByRole('button', { name: 'Play', exact: true });
    const player = page.getByRole('region', { name: 'Prototype' });
    const frame = player.locator('iframe').contentFrame();
    await play.click();
    await expect(frame.locator('h1')).toHaveText('time');
    const box = (await player.locator('iframe').boundingBox())!;
    expect([box.width, box.height]).toEqual([390, 844]);
    await frame.getByText('Count', { exact: true }).click();
    await expect(frame.getByText('Count 1')).toBeVisible();
    await frame.getByText('Next step').click();
    await expect(frame.locator('h1')).toHaveText('home');
    await expect(frame.locator('#next')).toHaveAttribute('tabindex', '0');
    await frame.locator('#next').press('Enter');
    await expect(frame.locator('h1')).toHaveText('done');
    await player.getByRole('button', { name: 'Back' }).click();
    await expect(frame.locator('h1')).toHaveText('home');
    await player.getByRole('button', { name: 'Restart' }).click();
    await expect(frame.locator('h1')).toHaveText('time');
    await expect(player.getByRole('button', { name: 'Back' })).toBeDisabled();
    await frame.locator('input').press('Escape');
    await expect(boardOf(page)).toBeVisible();
    await list(page).getByRole('button', { name: 'Booked' }).click();
    await play.click();
    await expect(frame.locator('h1')).toHaveText('done');
    await player.getByRole('button', { name: 'Exit prototype' }).press('Escape');
    await expect(boardOf(page)).toBeFocused();
  });
}

test('only the active sandbox can follow one of its declared links', async ({ page }) => {
  await open(page, FLOW);
  await page.getByRole('button', { name: 'Play', exact: true }).click();
  const player = page.getByRole('region', { name: 'Prototype' });
  const active = player.locator('iframe').contentFrame();
  await expect(active.locator('#next')).toHaveAttribute('tabindex', '0');
  await placed(page, 'time').locator('iframe').contentFrame().locator('body').evaluate(() =>
    parent.postMessage({ type: 'imprint:canvas:open', to: 'home' }, '*'));
  await active.locator('body').evaluate(() => {
    for (const to of ['https://outside.invalid/', 'gone', 'tonight']) parent.postMessage({ type: 'imprint:canvas:open', to }, '*');
  });
  await active.getByText('Count', { exact: true }).click();
  await expect(active.getByText('Count 1')).toBeVisible();
  await expect(active.locator('h1')).toHaveText('time');
  await active.locator('#next').press('Space');
  await expect(active.locator('h1')).toHaveText('home');
  for (const file of ['../page.html', '//outside.invalid/page.html', 'https://outside.invalid/page.html']) {
    expect(readBoard(JSON.stringify({ screens: [{ ...BOARD.screens[0], file }] }))).toBeNull();
  }
});

test('Comment on the board or a screen element, binding it to the sending screen', async ({ page }) => {
  await open(page);
  const pins: unknown[] = [];
  await page.route(/\/A-canvs\/comments(\?.*)?$/, route => {
    if (route.request().method() === 'POST') pins.push(route.request().postDataJSON().pin);
    return route.fulfill({ json: { artifact: 'A-canvs', version: 'c1', number: 1, open: 0, comments: [] } });
  });
  const button = page.getByRole('button', { name: 'Comment', exact: true });
  const save = async (text: string) => {
    const form = page.getByRole('form', { name: 'New Comment' });
    await form.getByLabel('Your Comment').fill(text);
    await form.getByRole('button', { name: 'Save' }).click();
    await expect(form).toHaveCount(0);
  };
  await expect(live(page)).toHaveCount(3);
  await button.click();
  const screen = placed(page, 'home').locator('iframe').contentFrame();
  await expect(screen.locator('[data-imprint-pins] .catch')).toHaveCount(1);
  await screen.locator('h1').click({ force: true });
  await save('Shorten');
  expect(pins[0]).toMatchObject({ type: 'element', screen: 'home', path: 'h1:nth-of-type(1)' });
  await button.click();
  await boardOf(page).click({ position: { x: 8, y: 170 } });
  await save('Add a step');
  expect(pins[1]).toMatchObject({ type: 'board', page: 'Booking', x: expect.any(Number), y: expect.any(Number) });
});

test('Present sends board bounds and the opened screen without recording sandbox content', async ({ page }) => {
  const events: { k: string; view?: { screen: string | null; x: number } }[] = [];
  await page.route('**/api/config/share.presenter_name', route => route.fulfill({ json: { value: 'Alex' } }));
  await page.route(/\/A-canvs\/links\/\w+\/present.*/, async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/events')) {
      await new Promise(resolve => setTimeout(resolve, 3000));
      return route.fulfill({ contentType: 'text/event-stream', body: '' });
    }
    if (path.endsWith('/frames')) events.push(...route.request().postDataJSON().events);
    return route.fulfill({ json: { presentation: '0011223344556677' } });
  });
  await open(page, BOARD, {}, [{ link: 'abcdefghijklmnopqrstuvwx', version: 'c1', number: 1, host: 'share.example.com',
    expires_at: now + 3600, created_at: now - 60, created_by: { kind: 'user' }, views: 1, ended: null, live: true }]);
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  const views = () => events.filter(e => e.k === 'canvas').map(e => e.view);
  await expect.poll(views).toContainEqual(expect.objectContaining({ screen: null, page: 'home', width: expect.any(Number) }));
  const before = views().at(-1)?.x;
  await boardOf(page).press('ArrowRight');
  await expect.poll(() => views().at(-1)?.x).not.toBe(before);
  await list(page).getByRole('button', { name: 'Home' }).click();
  await controls(page).getByRole('button', { name: 'Open screen' }).click();
  await expect.poll(() => views().at(-1)?.screen).toBe('home');
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  expect(events.some(e => e.k === 'rr')).toBe(false);
  expect(JSON.stringify(events)).not.toContain(ORIGIN);
});
