import { test, expect, type Page } from '@playwright/test';
import { AREAS, PAGES, TAB_AREAS, areaEntries, homeEntries } from '../src/lib/pages';
import { agentsTab, base } from './ui-fixtures';

// The dashboard's navigation (ADR 0442): a top row with Home, three tabs, the
// Echo button and the gear, and below it the open page's siblings.

const main = (page: Page) => page.getByRole('navigation', { name: 'Main' });
const row = (page: Page, area: string) => page.getByRole('navigation', { name: `${area} pages`, exact: true });
const echo = (page: Page) => page.getByRole('button', { name: 'Echo', exact: true });
const gear = (page: Page) => page.getByRole('button', { name: 'Settings and system' });
const advanced = { mode: 'advanced', tutorials: false } as const;
const simple = { mode: 'simple', tutorials: false } as const;

/** Well-formed empty answers for the pages whose first read of `{}` would fail. */
async function empty(page: Page) {
  await page.route('**/api/graph?**', route => route.fulfill({ json: { scope: 'root', center: '', nodes: [], edges: [] } }));
  await page.route('**/api/agents?**', route => route.fulfill({ json: { running: [], sessions: [], next: null, total: 0, clients: [] } }));
  await page.route('**/api/schedule**', route => route.fulfill({ json: { entries: [], total: 0, next: null } }));
  await page.route('**/api/recordings', route => route.fulfill({ json: { recordings: [], default_project: '' } }));
  await page.route('**/api/tasks/mend-log?**', route => route.fulfill({ json: { workspace: 'default', device: 'here', total: 0, offset: 0, entries: [], next: null } }));
}

async function needsYou(page: Page, count: number) {
  const now = Date.now() / 1000;
  await page.route('**/api/tasks/needs-you', route => route.fulfill({ json: { total: count, workspace: 'default', rows: Array.from({ length: count }, (_, i) => (
    { id: `r${i}`, kind: 'assigned', task: `T-aaaa${i}`, title: `Task ${i}`, workspace: 'default', project: 'shop', since: now - i, text: '' })) } }));
}

test('every page but Home is listed in one area, in both dashboards as the table says', () => {
  for (const page of PAGES) expect(!!page.area, page.href).toBe(page.href !== '/');
  for (const isSimple of [true, false]) {
    const listed = AREAS.flatMap(area => areaEntries(area, isSimple));
    expect(new Set(listed.map(entry => entry.page.href))).toEqual(new Set(PAGES.filter(page => page.area && (!isSimple || page.simple)).map(page => page.href)));
    // No two links of an area share a name, and none is called like its area unless it is the area's only or first page.
    for (const area of AREAS) {
      const names = areaEntries(area, isSimple).map(entry => entry.name);
      expect(names.length, `${area} has pages`).toBeGreaterThan(0);
      expect(new Set(names).size, area).toBe(names.length);
      expect(names.indexOf(area), area).toBeLessThanOrEqual(0);
    }
  }
});

test('the top row opens each area, and the row below lists the open page and its siblings', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.goto('/queue/');
  await expect(main(page).getByRole('link')).toHaveText(['Istaryo', ...TAB_AREAS]);
  await expect(page.locator('aside')).toHaveCount(0);
  await expect(row(page, 'Settings').getByRole('link')).toHaveText(['Settings', 'Devices and sync', 'Queue', 'Commands']);
  await expect(row(page, 'Settings').getByRole('link', { name: 'Queue' })).toHaveAttribute('aria-current', 'page');
  await expect(gear(page)).toHaveAttribute('aria-current', 'true');

  await main(page).getByRole('link', { name: 'Imprint' }).click();
  await expect(page).toHaveURL(/\/search\/$/);
  await expect(row(page, 'Imprint').getByRole('link')).toHaveText(areaEntries('Imprint', false).map(entry => entry.name));
  await expect(main(page).getByRole('link', { name: 'Imprint' })).toHaveAttribute('aria-current', 'true');
  await expect(gear(page)).not.toHaveAttribute('aria-current');

  await main(page).getByRole('link', { name: 'Forge' }).click();
  await expect(page).toHaveURL(/\/agents\/#live$/);
  await expect(row(page, 'Forge').getByRole('link')).toHaveText(['Live', 'Needs you', 'Board', 'Features', 'History', 'Mend', 'Skills']);

  // Artifacts is one page: no row below, and its tab is the page.
  await main(page).getByRole('link', { name: 'Artifacts' }).click();
  await expect(page).toHaveURL(/\/artifacts\/$/);
  await expect(main(page).getByRole('link', { name: 'Artifacts' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('navigation', { name: / pages$/ })).toHaveCount(0);
  const top = (await page.locator('main').boundingBox())!.y;
  expect(top).toBe((await page.locator('header').first().boundingBox())!.height);

  // The logo is Home, whose row jumps to the daily pages of every area.
  await main(page).getByRole('link', { name: 'Istaryo home' }).click();
  await expect(page.getByRole('heading', { name: 'Dashboard', level: 1 })).toBeVisible();
  await expect(main(page).getByRole('link', { name: 'Istaryo home' })).toHaveAttribute('aria-current', 'page');
  await expect(row(page, 'Everyday').getByRole('link')).toHaveText(['Search', 'Notes', 'Projects', 'Chat', 'Live agents', 'Needs you', 'Board', 'Artifacts']);
  expect(homeEntries(false).map(entry => entry.name)).toEqual(['Search', 'Notes', 'Projects', 'Chat', 'Live agents', 'Needs you', 'Board', 'Artifacts']);
  await row(page, 'Everyday').getByRole('link', { name: 'Board' }).click();
  await expect(page).toHaveURL(/\/agents\/#board$/);
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'Board', level: 1 })).toBeVisible();
});

test('a tab reopens the page last used there, also after a reload', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.goto('/graph/');
  await expect(row(page, 'Imprint').getByRole('link', { name: 'Graph' })).toHaveAttribute('aria-current', 'page');
  await main(page).getByRole('link', { name: 'Forge' }).click();
  await agentsTab(page, 'History').click();
  await expect(page).toHaveURL(/#history$/);
  await main(page).getByRole('link', { name: 'Imprint' }).click();
  await expect(page).toHaveURL(/\/graph\/$/);
  await page.reload();
  await main(page).getByRole('link', { name: 'Forge' }).click();
  await expect(page).toHaveURL(/\/agents\/#history$/);
  await expect(page.getByRole('heading', { name: 'History', level: 1 })).toBeVisible();
});

test("a page the simple dashboard does not list is not what its tab reopens", async ({ page }) => {
  await base(page, simple);
  await empty(page);
  await page.addInitScript(() => localStorage.setItem('imprint.nav.last', JSON.stringify({ Imprint: '/graph', Forge: 'nonsense' })));
  await page.goto('/reminders/');
  // The mode is known, and with it which pages the dashboard lists.
  await expect(row(page, 'Echo').getByRole('link')).not.toHaveCount(0);
  await main(page).getByRole('link', { name: 'Imprint' }).click();
  await expect(page).toHaveURL(/\/search\/$/);
  await main(page).getByRole('link', { name: 'Forge' }).click();
  await expect(page).toHaveURL(/\/agents\/#live$/);
});

test("Forge's links open the Agents page's tabs in place, and Back goes to the one before", async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await needsYou(page, 3);
  await page.goto('/agents/?needs=assigned#needs-you');
  await expect(agentsTab(page, /Needs you/)).toHaveAttribute('aria-current', 'page');
  await expect(agentsTab(page, /Needs you/)).toHaveAccessibleName('Needs you 3 waiting');
  await agentsTab(page, 'Board').click();
  // In place: the address's filters stay.
  await expect(page).toHaveURL(/\/agents\/\?needs=assigned#board$/);
  await expect(page.getByRole('heading', { name: 'Board', level: 1 })).toBeVisible();
  await agentsTab(page, 'Mend').click();
  await expect(page.getByRole('heading', { name: 'Mend', level: 1 })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Board', level: 1 })).toBeVisible();
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Needs you', level: 1 })).toBeVisible();
  await expect(agentsTab(page, /Needs you/)).toHaveAttribute('aria-current', 'page');
  // The count shows on Forge's other page too.
  await row(page, 'Forge').getByRole('link', { name: 'Skills' }).click();
  await expect(row(page, 'Forge').getByRole('link', { name: 'Skills' })).toHaveAttribute('aria-current', 'page');
  await expect(agentsTab(page, /Needs you/)).toHaveAccessibleName('Needs you 3 waiting');
  await expect(agentsTab(page, /Needs you/)).not.toHaveAttribute('aria-current');
});

test('the Echo button opens a question box and its pages, closes on Escape, and is current on them', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.goto('/search/');
  await expect(row(page, 'Imprint').getByRole('link')).not.toHaveCount(0);
  await echo(page).press('Enter');
  const panel = page.getByRole('dialog', { name: 'Echo' });
  await expect(panel.getByRole('textbox', { name: 'Ask Echo' })).toBeFocused();
  await expect(panel.getByRole('link')).toHaveText([/^Chat/, /^Voice/, /^Reminders/, /^Recordings/]);
  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await expect(echo(page)).toBeFocused();

  await echo(page).click();
  await panel.getByRole('link', { name: /^Recordings/ }).click();
  await expect(page).toHaveURL(/\/recordings\/$/);
  await expect(panel).toHaveCount(0);
  await expect(echo(page)).toHaveAttribute('aria-current', 'true');
  await expect(row(page, 'Echo').getByRole('link')).toHaveText(['Chat', 'Voice', 'Reminders', 'Recordings']);
  await expect(row(page, 'Echo').getByRole('link', { name: 'Recordings' })).toHaveAttribute('aria-current', 'page');
  await expect(main(page).locator('[aria-current]')).toHaveCount(0);
});

test('a question from the Echo menu starts a new chat, from any page and from Chat itself', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  const now = Date.now() / 1000;
  const sessions = [{ id: 'old', title: 'Earlier chat', created_at: now - 60, updated_at: now - 60 }];
  const asked: { session_id: string; message: string }[] = [];
  await page.route('**/api/chat/status', route => route.fulfill({ json: { provider: 'local', model_ready: true, model_path: '', model_file: 'm.gguf', error: null } }));
  await page.route('**/api/chat/sessions', route => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { sessions } });
    const session = { id: `new${sessions.length}`, title: 'New chat', created_at: now, updated_at: now };
    sessions.unshift(session);
    return route.fulfill({ json: session });
  });
  await page.route('**/api/chat/sessions/*', route => route.fulfill({ json: { ...sessions[0], messages: [] } }));
  await page.route('**/api/chat', route => {
    asked.push(route.request().postDataJSON());
    return route.fulfill({ contentType: 'text/event-stream', body: `data: ${JSON.stringify({ type: 'token', text: `Answer ${asked.length}.` })}\n\ndata: {"type":"done"}\n\n` });
  });
  await page.goto('/search/');
  await expect(row(page, 'Imprint').getByRole('link')).not.toHaveCount(0);
  const ask = async (text: string) => {
    await echo(page).click();
    await page.getByRole('textbox', { name: 'Ask Echo' }).fill(text);
    await page.keyboard.press('Enter');
  };
  await ask('What did we decide about retries?');
  await expect(page).toHaveURL(/\/chat\/$/);  // the question stays out of the address
  await expect(page.getByText('Answer 1.')).toBeVisible();
  await ask('And about backups?');
  await expect(page.getByText('Answer 2.')).toBeVisible();
  await expect(page.getByText('Answer 1.')).toHaveCount(0);
  expect(asked).toEqual([
    { session_id: 'new1', message: 'What did we decide about retries?' },
    { session_id: 'new2', message: 'And about backups?' },
  ]);
  // A reload opens the chat; it does not ask again.
  await page.reload();
  await expect(page.getByRole('heading', { name: 'And about backups?' }).or(page.getByRole('heading', { name: 'New chat' })).first()).toBeVisible();
  expect(asked).toHaveLength(2);
});

test("the gear holds this device's pages and the installed version, and closes on Escape", async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.route('**/api/version', route => route.fulfill({ json: { version: 'v1.2.3' } }));
  await page.goto('/search/');
  await expect(row(page, 'Imprint').getByRole('link')).not.toHaveCount(0);
  await gear(page).press('Enter');
  const menu = page.getByRole('menu');
  await expect(menu.getByRole('menuitem')).toHaveText(['Settings', 'Devices and sync', 'Queue', 'Commands']);
  await expect(menu).toContainText('Istaryo v1.2.3');
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(gear(page)).toBeFocused();
  await gear(page).click();
  await menu.getByRole('menuitem', { name: 'Commands' }).click();
  await expect(page).toHaveURL(/\/commands\/$/);
  await gear(page).click();
  await expect(menu.getByRole('menuitem', { name: 'Commands' })).toHaveAttribute('aria-current', 'page');
});

test('the simple dashboard has its plain names and shorter lists', async ({ page }) => {
  await base(page, simple);
  await empty(page);
  await page.goto('/voice/');
  await expect(main(page).getByRole('link')).toHaveText(['Istaryo', 'Imprint', 'Forge', 'Artifacts']);
  // Echo is the area; the page where it talks is Voice, so one name never means both.
  await expect(row(page, 'Echo').getByRole('link')).toHaveText(['Chat', 'Voice', 'Reminders', 'Recordings']);
  await gear(page).click();
  await expect(page.getByRole('menu').getByRole('menuitem')).toHaveText(['Settings', 'Devices']);
  await page.getByRole('menuitem', { name: 'Devices' }).click();
  await expect(row(page, 'Settings').getByRole('link')).toHaveText(['Settings', 'Devices']);
  await main(page).getByRole('link', { name: 'Forge' }).click();
  await expect(row(page, 'Forge').getByRole('link')).toHaveText(['Live', 'Needs you', 'Board', 'Features', 'Skills']);
  await main(page).getByRole('link', { name: 'Istaryo home' }).click();
  await expect(row(page, 'Everyday').getByRole('link')).toHaveText(['Search', 'Notes', 'Library', 'Chat', 'Live agents', 'Needs you', 'Board', 'Artifacts']);
});

test('until the mode is known the row of pages is empty and keeps its place, so no other dashboard flashes', async ({ page }) => {
  await base(page, simple);
  await empty(page);
  let answer = () => {};
  const answered = new Promise<void>(resolve => { answer = resolve; });
  await page.route('**/api/ui', async route => { await answered; await route.fulfill({ json: simple }); });
  await page.goto('/search/');
  await expect(row(page, 'Imprint')).toBeAttached();
  await expect(row(page, 'Imprint').getByRole('link')).toHaveCount(0);
  const before = (await page.locator('main').boundingBox())!.y;
  answer();
  await expect(row(page, 'Imprint').getByRole('link')).toHaveText(['Search', 'Notes', 'Library', 'About you']);
  expect((await page.locator('main').boundingBox())!.y).toBe(before);
});

test('every tab opens at its top, and the one already open is no step back', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 360 });
  await base(page, advanced);
  await empty(page);
  await needsYou(page, 10);
  const scroller = page.locator('#main-content');
  await page.goto('/agents/#needs-you');
  await expect(page.getByRole('heading', { name: 'Needs you', level: 1 })).toBeVisible();
  await expect.poll(() => scroller.evaluate(el => { el.scrollTo(0, 400); return el.scrollTop; })).toBeGreaterThan(200);
  await agentsTab(page, 'Board').click();
  await expect(page.getByRole('heading', { name: 'Board', level: 1 })).toBeInViewport();
  expect(await scroller.evaluate(el => el.scrollTop)).toBe(0);

  await agentsTab(page, 'Board').click();
  await page.goBack();
  await expect(page).toHaveURL(/#needs-you$/);
});

test('a link out of the Agents page keeps the Agents window its tabs, the way back', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.addInitScript(() => Object.assign(window, { electronAPI: { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {} } }));
  await page.route('**/api/queue**', route => route.fulfill({ json: { queued: [], recent: [], active: { id: 'j1', command: 'learn', state: 'running', phase: 'embedding',
    processed: 3, total: 112, unit: 'conversations', created_at: 1, started_at: 1 } } }));
  await page.goto('/agents/?window=agents#board');
  await page.getByRole('link', { name: /Open the queue/ }).click();
  await expect(page).toHaveURL(/\/queue\/$/);
  await expect(main(page)).toHaveCount(0);
  await expect(gear(page)).toHaveCount(0);
  // A reload there, as after an update, keeps them too.
  await page.reload();
  await expect(page.getByRole('navigation', { name: 'Agents', exact: true })).toBeVisible();
  await expect(main(page)).toHaveCount(0);
  await page.getByRole('navigation', { name: 'Agents', exact: true }).getByRole('link', { name: 'Live' }).click();
  await expect(page).toHaveURL(/\/agents\/#live$/);
  await expect(page.getByRole('heading', { name: 'Live', level: 1 })).toBeVisible();
  await expect(main(page)).toHaveCount(0);
});

test('a browser tab shows the Agents window only where its address says so', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.goto('/agents/?window=agents#board');
  await expect(page.getByRole('navigation', { name: 'Agents', exact: true })).toBeVisible();
  await page.goto('/queue/');
  await expect(main(page)).toBeVisible();
  await expect(gear(page)).toBeVisible();
});

test('the skip link moves the focus to the page and leaves the open tab open', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  await page.goto('/agents/#features');
  await expect(page.getByRole('heading', { name: 'Features', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Skip to content' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#main-content')).toBeFocused();
  await expect(page).toHaveURL(/\/agents\/#features$/);
  await expect(agentsTab(page, 'Features')).toHaveAttribute('aria-current', 'page');
});

test("before its scripts run the Agents window does not show the dashboard's navigation", async ({ page }) => {
  await page.route('**/_next/static/**/*.js', route => route.abort());
  await page.goto('/agents/');
  await expect(main(page)).toBeVisible();
  await page.goto('/agents/?window=agents#board');
  await expect(page.locator('header').first()).toBeVisible();
  await expect(main(page)).toBeHidden();
  await expect(echo(page)).toBeHidden();
  await expect(gear(page)).toBeHidden();
});

test('a link to another tab of the open Agents page moves the page and the navigation together', async ({ page }) => {
  await base(page, advanced);
  await empty(page);
  const now = Date.now() / 1000;
  await page.route('**/api/tasks/inbox**', route => route.fulfill({ json: { review: [], comments: [
    { id: 'c1', task: 'T-cccc3', title: 'Upload retries', text: 'Which bucket should I use?', to: ['user'], by: { kind: 'agent', name: 'grimforge', client: 'claude-code' }, at: now - 10 }] } }));
  await page.goto('/agents/#live');
  await expect(page.getByRole('heading', { name: 'Live', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'Open', exact: true }).click();
  await expect(page).toHaveURL(/\?task=T-cccc3#board$/);
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'Board', level: 1, includeHidden: true })).toBeAttached();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

  test('one button holds the areas, the open page is in view and an edge shows that more follow', async ({ page }) => {
    await base(page, advanced);
    await empty(page);
    await page.goto('/agents/#live');
    await expect(main(page).getByRole('link', { name: 'Forge' })).toBeHidden();
    const pages = row(page, 'Forge');
    await expect(agentsTab(page, 'Live')).toBeInViewport({ ratio: 1 });
    await expect(page.locator('[data-more="after"]')).toBeVisible();
    await expect(page.locator('[data-more="before"]')).toHaveCount(0);

    // A page far along the row is brought into view, with the arrow back.
    await page.goto('/skills/');
    await expect(pages.getByRole('link', { name: 'Skills' })).toBeInViewport({ ratio: 1 });
    await expect(page.locator('[data-more="before"]')).toBeVisible();
    await expect(page.locator('[data-more="after"]')).toHaveCount(0);
    // Keyboard: each link that takes the focus scrolls clear of the fading edge.
    await pages.getByRole('link', { name: 'Live' }).focus();
    await expect(agentsTab(page, 'Live')).toBeInViewport({ ratio: 1 });

    await page.getByRole('button', { name: 'Area: Forge' }).click();
    await expect(page.getByRole('menuitem')).toHaveText(['Home', 'Imprint', 'Forge', 'Artifacts', 'Echo', 'Settings']);
    await page.getByRole('menuitem', { name: 'Artifacts' }).click();
    await expect(page).toHaveURL(/\/artifacts\/$/);
    // Artifacts has no siblings, yet the way to the other areas stays.
    await page.getByRole('button', { name: 'Area: Artifacts' }).click();
    await page.getByRole('menuitem', { name: 'Settings' }).click();
    await expect(row(page, 'Settings').getByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
});

test('a small phone keeps every control of the top row with a job, an update and the read-only note', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await base(page); // Without the person's secret, so the page is read-only.
  await page.route('**/api/update', route => route.fulfill({ json: { current: 'v0.19.0', latest: 'v0.20.0', update_available: true, method: 'windows-setup', running: false, log: [] } }));
  await page.route('**/api/queue**', route => route.fulfill({ json: { queued: [], recent: [], active: { id: 'j1', command: 'learn', state: 'running', phase: 'embedding',
    processed: 3, total: 112, unit: 'conversations', created_at: 1, started_at: 1 } } }));
  await page.goto('/search/');
  await expect(page.getByTestId('person-acting-closed')).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole('link', { name: /Open the queue/ })).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole('button', { name: 'Update to v0.20.0' })).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole('button', { name: 'Workspace: default' })).toBeInViewport({ ratio: 1 });
  await expect(gear(page)).toBeInViewport({ ratio: 1 });
  for (const part of ['html', 'header']) expect(await page.locator(part).first().evaluate(el => el.scrollWidth - el.clientWidth), part).toBe(0);
});

// The desktop window goes down to 800 pixels (ui-electron/main.js).
for (const width of [800, 1024, 1280, 1400]) {
  test(`the desktop window's top row fits ${width} pixels with everything in it`, async ({ page }) => {
    await page.setViewportSize({ width, height: 600 });
    await base(page, advanced);
    await empty(page);
    await page.addInitScript(() => Object.assign(window, { electronAPI: { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {},
      getCompanionState: async () => ({ open: false, pinned: false }), onCompanionState: () => () => {},
      getWakeState: async () => ({ listening: true, reason: '', intent: { enabled: true, battery: 'pause' } }), onWakeState: () => () => {} } }));
    await page.route('**/api/workspaces', route => route.fulfill({ json: { active: 'a-rather-long-workspace-name', workspaces: ['default', 'a-rather-long-workspace-name'] } }));
    await page.route('**/api/update', route => route.fulfill({ json: { current: 'v0.19.0', latest: 'v0.20.0', update_available: true, method: 'windows-setup', running: false, log: [] } }));
    await page.route('**/api/queue**', route => route.fulfill({ json: { queued: [], recent: [], active: { id: 'j1', command: 'learn', state: 'running', phase: 'embedding',
      processed: 3, total: 112, unit: 'conversations', created_at: 1, started_at: 1 } } }));
    await page.goto('/agents/#board');
    await expect(page.getByRole('button', { name: 'Update to v0.20.0' })).toBeVisible();
    await expect(page.getByRole('status', { name: 'Listening for Hey Echo' })).toBeVisible();
    await expect(page.getByRole('switch', { name: 'Floating Echo' })).toBeVisible();
    await expect(page.getByRole('link', { name: /Open the queue/ })).toBeVisible();
    const controls = await page.locator('header').first().evaluate(header => [...header.querySelectorAll('a, button, [role="switch"]')]
      .map(el => ({ name: el.getAttribute('aria-label') ?? el.textContent ?? '', box: el.getBoundingClientRect() }))
      .filter(({ box }) => box.width > 0).map(({ name, box }) => ({ name, left: box.left, right: box.right })).sort((a, b) => a.left - b.left));
    expect(controls.length).toBeGreaterThan(12);
    for (const [i, control] of controls.entries()) {
      expect(control.right, control.name).toBeLessThanOrEqual(width);
      if (i) expect(control.left, `${controls[i - 1].name} | ${control.name}`).toBeGreaterThanOrEqual(controls[i - 1].right - 0.5);
    }
    // Artifacts has no second row, so there the top row alone moves the window.
    await main(page).getByRole('link', { name: 'Artifacts' }).click();
    await expect(page).toHaveURL(/\/artifacts\/$/);
    const handles = page.locator('[data-drag-handle]');
    await expect(handles).toHaveCount(1);
    expect((await handles.boundingBox())!.width).toBeGreaterThanOrEqual(40);
    expect(await page.locator('header').first().evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
  });
}
