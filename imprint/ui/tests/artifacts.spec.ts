import { test, expect, type Page } from '@playwright/test';
import { base } from './ui-fixtures';
import { lineDiff, withContext, MAX_PAIRS } from '../src/lib/line-diff';

// The Artifacts page (ADRs 0406, 0407): the library of cards, one Artifact's
// Versions in a sandboxed frame from the Artifact origin, its history, and
// what the person does with it. Mirrors imprint/artifacts_api.py.

const ORIGIN = 'http://127.0.0.1:8421/tok';
const DASHBOARD = 'http://127.0.0.1:8420/artifacts/';
const agent = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: 'Workbench' };
const peer = { kind: 'agent', name: 'runesmith', client: 'codex', device: 'dev-b', device_name: 'Laptop' };
const now = Date.now() / 1000;

type Version = Record<string, unknown> & { id: string; number: number };
const version = (id: string, number: number, extra: Partial<Version> = {}): Version => ({
  id, number, note: `Change ${number}`, at: now - (10 - number) * 3600, by: agent, task: null, kind: 'page', entry: 'index.html',
  parent: null, restored_from: null, kept: false, pruned: false, thumbnail: false,
  files: [{ path: 'index.html', size: 120, type: 'text/html' }], size: 120, concurrent: false,
  link: `${DASHBOARD}?id=A-plans&v=${id}`, view: `${ORIGIN}/default/A-plans/${id}/index.html`, ...extra,
});
const card = (id: string, title: string, extra: Record<string, unknown> = {}) => ({
  id, title, description: `${title}: what it is and what you do with it.`, kind: 'page', project: 'site', tags: [],
  pinned: false, created_at: now - 86400, updated_at: now - 3600, number: 1, latest: `${id}-v1`, by: agent, created_by: agent,
  thumbnail: false, link: `${DASHBOARD}?id=${id}`, ...extra,
});

function plans() {
  const versions = [
    version('v3a', 3, { note: 'Darker header', task: 'T-ab123' }),
    version('v3b', 3, { note: 'Bigger prices', by: peer, concurrent: true }),
    version('v2', 2, { kept: true }),
    version('v1', 1, { note: 'First draft' }),
  ];
  versions[0].concurrent = true;
  return { ...card('A-plans', 'Pricing page', { number: 3, latest: 'v3a', pinned: true, tags: ['design'], thumbnail: true }), workspace: 'default', versions,
    origin: { port: 8421, url: `${ORIGIN}/` as string | null, error: null as string | null } };
}

async function mockArtifacts(page: Page) {
  const state = { library: [] as string[], posts: [] as { path: string; body: unknown }[], detail: plans(), details: [] as string[], files: [] as string[] };
  const cards = [
    card('A-plans', 'Pricing page', { pinned: true, thumbnail: true, number: 3, latest: 'v3a', updated_at: now - 7200 }),
    card('A-notes', 'Launch notes', { kind: 'document', project: 'launch', updated_at: now - 60, by: peer }),
    card('A-flow', 'Checkout flow', { kind: 'diagram', updated_at: now - 600 }),
    card('A-icon', 'Logo', { kind: 'svg', updated_at: now - 900 }),
    card('A-old', 'Old sketch', { kind: 'image', updated_at: now - 86400 * 9 }),
  ];
  await page.route(/\/api\/artifacts(\?.*)?$/, async route => {
    const url = new URL(route.request().url());
    state.library.push(url.search);
    const q = url.searchParams.get('q');
    const kind = url.searchParams.get('kind');
    const shown = cards.filter(c => (!q || c.title.toLowerCase().includes(q)) && (!kind || c.kind === kind));
    await route.fulfill({ json: {
      workspace: 'default', artifacts: shown, total: cards.length, search: q ? 'ranked' : '',
      options: { projects: ['launch', 'site'], kinds: ['diagram', 'document', 'image', 'page', 'svg'], tags: ['design'],
        clients: ['claude-code', 'codex'], agents: ['artificer', 'runesmith'],
        devices: [{ id: 'dev-a', name: 'Workbench' }, { id: 'dev-b', name: 'Laptop' }] },
      origin: { port: 8421, url: `${ORIGIN}/`, error: null },
    } });
  });
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, route => {
    state.details.push(new URL(route.request().url()).search);
    return route.fulfill({ json: state.detail });
  });
  await page.route('**/api/artifacts/*/versions/*/thumbnail**', route => route.fulfill({
    contentType: 'image/png',
    body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64'),
  }));
  await page.route('**/api/artifacts/A-plans/versions/*/files/**', route => {
    state.files.push(route.request().url());
    const v = route.request().url().split('/versions/')[1].split('/')[0];
    const text = v === 'v1' ? '<h1>Plans</h1>\n<p>Basic</p>\n<p>Pro</p>\n' : '<h1>Plans</h1>\n<p>Basic</p>\n<p>Team</p>\n<p>Pro</p>\n';
    return route.fulfill({ contentType: 'text/plain; charset=utf-8', body: text });
  });
  await page.route(/\/api\/artifacts\/A-plans\/.*(rename|describe|tag|pin|move|keep|restore|delete)(\?.*)?$/, async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/artifacts/A-plans', '');
    const body = route.request().postDataJSON();
    state.posts.push({ path, body });
    if (path === '/delete') return route.fulfill({ json: { deleted: 'A-plans' } });
    if (path === '/pin') state.detail = { ...state.detail, pinned: body.pinned };
    if (path === '/rename') state.detail = { ...state.detail, title: body.title };
    await route.fulfill({ json: state.detail });
  });
  // The Artifact origin: a page whose script runs and tells what it could reach.
  await page.route(`${ORIGIN}/**`, route => route.fulfill({ contentType: 'text/html', body: `<!DOCTYPE html><body><h1>Plans</h1><script>
    const reach = (f) => { try { f(); return 'reached'; } catch { return 'blocked'; } };
    document.body.dataset.ran = 'yes';
    document.body.dataset.origin = String(self.origin);
    document.body.dataset.parent = reach(() => parent.document.title);
    document.body.dataset.storage = reach(() => localStorage.length);
    document.body.dataset.cookie = reach(() => document.cookie);
  </script></body>` }));
  return state;
}

test.beforeEach(async ({ page }) => {
  await base(page);
});

test('the library shows each Artifact as a card, pinned first, and narrows by search and filters', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/');
  await expect(page.getByRole('heading', { name: /Artifacts/, level: 1 })).toContainText('5');
  const cards = page.getByRole('list', { name: 'Artifacts' }).getByRole('link');
  await expect(cards).toHaveCount(5);
  await expect(cards.first()).toHaveAccessibleName('Pricing page');
  await expect(cards.first().getByLabel('Pinned')).toBeVisible();
  // A thumbnail when there is one, else its Kind and description.
  await expect(cards.first().locator('img')).toHaveAttribute('src', /\/api\/artifacts\/A-plans\/versions\/v3a\/thumbnail/);
  await expect(page.getByRole('link', { name: 'Launch notes' })).toContainText('Launch notes: what it is');
  await expect(page.getByRole('link', { name: 'Launch notes' })).toContainText('runesmith (codex)');

  await page.getByLabel('Search Artifacts').fill('launch');
  await expect(cards).toHaveCount(1);
  expect(state.library.at(-1)).toContain('q=launch');
  await page.getByRole('button', { name: 'Clear' }).click();
  await page.getByRole('combobox', { name: 'Kind' }).click();
  await page.getByRole('option', { name: 'Diagram' }).click();
  await expect(cards).toHaveCount(1);
  await expect(cards.first()).toHaveAccessibleName('Checkout flow');
  expect(state.library.at(-1)).toContain('kind=diagram');
  await page.getByRole('combobox', { name: 'Made by' }).click();
  await page.getByRole('option', { name: 'Any codex agent' }).click();
  await expect.poll(() => state.library.at(-1)).toContain('client=codex');
});

test('an Artifact opens in a sandboxed frame from the Artifact origin that reaches nothing of the dashboard', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/artifacts/');
  await page.getByRole('link', { name: 'Pricing page' }).click();
  await expect(page).toHaveURL(/\/artifacts\/\?id=A-plans$/);
  const frame = page.locator('iframe');
  await expect(frame).toHaveAttribute('sandbox', 'allow-scripts allow-popups allow-popups-to-escape-sandbox');
  await expect(frame).toHaveAttribute('src', `${ORIGIN}/default/A-plans/v3a/index.html`);
  await expect(frame).toHaveAttribute('title', 'Pricing page, v3');
  const body = page.frameLocator('iframe').locator('body');
  await expect(body).toHaveAttribute('data-ran', 'yes');
  // Its scripts run with an opaque origin: no dashboard, no storage, no cookies.
  await expect(body).toHaveAttribute('data-origin', 'null');
  await expect(body).toHaveAttribute('data-parent', 'blocked');
  await expect(body).toHaveAttribute('data-storage', 'blocked');
  await expect(body).toHaveAttribute('data-cookie', 'blocked');
});

test('the history lists every Version, concurrent ones side by side, and opens, keeps and restores one', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const history = page.getByRole('region', { name: /History/ });
  await expect(history.getByRole('listitem')).toHaveCount(3);
  const three = history.getByRole('listitem').first();
  await expect(three.getByLabel(/^Version 3/)).toHaveCount(2);
  await expect(three).toContainText('Darker header');
  await expect(three).toContainText('Bigger prices');
  await expect(three).toContainText('runesmith (codex)');
  await expect(three).toContainText('Laptop');
  await expect(three.getByRole('link', { name: 'T-ab123' })).toHaveAttribute('href', '/agents/?task=T-ab123#board');
  await expect(history).toContainText('published at the same time on different devices');
  await expect(history.getByLabel('Version 2')).toContainText('Kept');

  await history.getByLabel('Version 1').getByRole('button', { name: 'Open' }).click();
  await expect(page).toHaveURL(/\?id=A-plans&v=v1$/);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/v1/index.html`);
  await expect(page.getByRole('status').filter({ hasText: 'You are looking at v1. The latest is v3.' })).toBeVisible();
  await expect(history.getByLabel('Version 1').getByRole('link', { name: 'Download' }))
    .toHaveAttribute('href', '/api/artifacts/A-plans/versions/v1/download?workspace=default');

  await history.getByLabel('Version 1').getByRole('button', { name: 'Keep' }).click();
  await expect.poll(() => state.posts.at(-1)).toEqual({ path: '/versions/v1/keep', body: { kept: true } });
  await page.getByRole('button', { name: 'Restore this Version' }).click();
  await expect.poll(() => state.posts.at(-1)).toEqual({ path: '/versions/v1/restore', body: {} });
  await expect(page).toHaveURL(/\?id=A-plans$/);
  // Back to the library, as the browser's back button would.
  await page.getByRole('button', { name: 'All Artifacts' }).click();
  await expect(page.getByRole('list', { name: 'Artifacts' })).toBeVisible();
});

test('two Versions of a text Artifact compare line by line', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans&v=v2');
  await page.getByRole('button', { name: 'Compare' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('combobox', { name: 'Earlier Version' })).toContainText('v1');
  await expect(dialog.getByRole('combobox', { name: 'Later Version' })).toContainText('v2');
  await expect(dialog.getByRole('status')).toHaveText('1 changed line');
  await expect(dialog.locator('tr[data-change="added"]')).toHaveText(/<p>Team<\/p>/);
  await expect(dialog.locator('tr[data-change="removed"]')).toHaveCount(0);
});

// Fetched again as the window regains focus, as on every change an agent makes.
async function refetched(page: Page, state: { details: string[] }) {
  const before = state.details.length;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect.poll(() => state.details.length).toBeGreaterThan(before);
}

test('a link without a workspace opens the default workspace\'s Artifact whichever is active', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  await expect(page.getByRole('heading', { name: 'Pricing page', level: 2 })).toBeVisible();
  expect(state.details).toContain('?workspace=default');
  expect(state.details.every((search) => search === '?workspace=default')).toBe(true);
});

test('what the person types in a dialog stays while the Artifact is fetched again', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: 'Edit the description' }).click();
  const field = page.getByRole('dialog').getByLabel('Edit the description');
  await expect(field).toHaveValue(/Pricing page: what it is/);
  await field.fill('A pricing page the person is still describing');
  await refetched(page, state);
  await expect(field).toHaveValue('A pricing page the person is still describing');
});

test('comparing keeps its lines while the Artifact is fetched again', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans&v=v2');
  await page.getByRole('button', { name: 'Compare' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('status')).toHaveText('1 changed line');
  const read = state.files.length;
  await refetched(page, state);
  await page.waitForTimeout(300);
  expect(state.files.length).toBe(read);
  await expect(dialog.getByRole('status')).toHaveText('1 changed line');
});

test('the person pins, renames, copies links and deletes with a confirmation', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Unpin' }).click();
  await expect.poll(() => state.posts.at(-1)).toEqual({ path: '/pin', body: { pinned: false } });
  await expect(page.getByRole('button', { name: 'Pin', exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: 'Rename' }).click();
  await page.getByRole('dialog').getByLabel('Rename').fill('Plans page');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect.poll(() => state.posts.at(-1)).toEqual({ path: '/rename', body: { title: 'Plans page' } });
  await expect(page.getByRole('heading', { name: 'Plans page', level: 2 })).toBeVisible();

  await page.getByRole('button', { name: 'Copy link' }).click();
  await page.getByRole('menuitem', { name: /Link to v3/ }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${DASHBOARD}?id=A-plans&v=v3a`);
  await page.getByRole('button', { name: 'Copy link' }).click();
  await page.getByRole('menuitem', { name: /Artifact link/ }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${DASHBOARD}?id=A-plans`);

  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await expect(page.getByRole('alertdialog')).toContainText('cannot be undone');
  expect(state.posts.some(p => p.path === '/delete')).toBe(false);
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click();
  await expect.poll(() => state.posts.at(-1)?.path).toBe('/delete');
  await expect(page).toHaveURL(/\/artifacts\/$/);
});

test('a link to a pruned Version says so, and a stopped origin is explained', async ({ page }) => {
  const state = await mockArtifacts(page);
  state.detail.versions[3] = { ...state.detail.versions[3], pruned: true, view: null };
  await page.goto('/artifacts/?id=A-plans&v=v1');
  await expect(page.getByText('v1 was pruned: only its line in the history is left.')).toBeVisible();
  await expect(page.locator('iframe')).toHaveCount(0);
  state.detail = { ...plans(), origin: { port: 8421, url: null, error: 'Port 8421 is taken by another program' } };
  state.detail.versions = state.detail.versions.map(v => ({ ...v, view: null }));
  await page.goto('/artifacts/?id=A-plans');
  await expect(page.getByText('Artifacts cannot be shown on this device: Port 8421 is taken by another program')).toBeVisible();
});

test('Home shows the four newest Artifacts', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/');
  const row = page.getByRole('region', { name: 'Newest Artifacts' });
  await expect(row.getByRole('listitem')).toHaveCount(4);
  await expect(row.getByRole('link', { name: 'All 5' })).toHaveAttribute('href', '/artifacts/');
  await expect(row.getByRole('listitem').getByRole('link')).toHaveText([/Launch notes/, /Checkout flow/, /Logo/, /Pricing page/]);
  await row.getByRole('link', { name: 'Launch notes' }).click();
  await expect(page).toHaveURL(/\/artifacts\/\?id=A-notes$/);
});

test('the line diff keeps both texts in order and marks each change', () => {
  const marks = (a: string, b: string) => lineDiff(a, b)!.map(l => `${l.kind[0]}${l.before ?? '-'}:${l.after ?? '-'} ${l.text}`);
  expect(marks('a\nb\nc\n', 'a\nb\nc')).toEqual(['s1:1 a', 's2:2 b', 's3:3 c']);
  expect(marks('a\nc', 'a\nb\nc')).toEqual(['s1:1 a', 'a-:2 b', 's2:3 c']);
  expect(marks('x\na\nb', 'a\nb\ny')).toEqual(['r1:- x', 's2:1 a', 's3:2 b', 'a-:3 y']);
  expect(marks('a\r\nold\r\nz', 'a\nnew\nz')).toEqual(['s1:1 a', 'r2:- old', 'a-:2 new', 's3:3 z']);
  expect(marks('', 'one')).toEqual(['a-:1 one']);
  // Every line of both texts appears once, in order.
  const before = Array.from({ length: 40 }, (_, i) => `line ${i}`);
  const after = before.filter((_, i) => i % 7).concat(['tail']);
  const diff = lineDiff(before.join('\n'), after.join('\n'))!;
  expect(diff.filter(l => l.kind !== 'added').map(l => l.text)).toEqual(before);
  expect(diff.filter(l => l.kind !== 'removed').map(l => l.text)).toEqual(after);
  // Unchanged runs longer than the context fold into gaps.
  const folded = withContext(lineDiff(before.join('\n'), before.map((l, i) => (i === 20 ? 'changed' : l)).join('\n'))!, 3);
  expect(folded.map(r => (r.kind === 'gap' ? `gap ${r.count}` : r.kind))).toEqual(
    ['gap 17', 'same', 'same', 'same', 'removed', 'added', 'same', 'same', 'same', 'gap 16']);
  // Texts too different to compare in reasonable time and memory are refused.
  const side = Math.ceil(Math.sqrt(MAX_PAIRS)) + 1;
  expect(lineDiff(Array.from({ length: side }, (_, i) => `a${i}`).join('\n'), Array.from({ length: side }, (_, i) => `b${i}`).join('\n'))).toBeNull();
});
