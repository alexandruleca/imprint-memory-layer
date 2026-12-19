import { test, expect, type Locator, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import { lineDiff, withContext, MAX_PAIRS } from '../src/lib/line-diff';
import { withoutAddresses } from '../src/lib/artifact-links';

// The Artifacts page (ADRs 0406, 0407): the library of cards, one Artifact's
// Versions in a sandboxed frame from the Artifact origin, its history, and
// what the person does with it. Mirrors imprint/artifacts_api.py.

const ORIGIN = 'http://127.0.0.1:8421/tok';
const DASHBOARD = 'http://127.0.0.1:8420/artifacts/';
const agent = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: 'Workbench' };
const peer = { kind: 'agent', name: 'runesmith', client: 'codex', device: 'dev-b', device_name: 'Laptop' };
const person = { kind: 'user', device: 'dev-a', device_name: 'Workbench' };
const now = Date.now() / 1000;

type Version = Record<string, unknown> & { id: string; number: number };
const version = (id: string, number: number, extra: Partial<Version> = {}): Version => ({
  id, number, note: `Change ${number}`, at: now - (10 - number) * 3600, by: agent, task: null, kind: 'page', entry: 'index.html',
  parent: null, restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 0,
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
    links: [] as Link[], origin: { port: 8421, url: `${ORIGIN}/` as string | null, error: null as string | null } };
}

// Public links (ADR 0412), as imprint/artifacts_api.py answers them: the
// detail's GET without addresses, the person's POSTs with them.
const SHARE_HOST = 'share.example';
type Link = {
  link: string; version: string; number: number; host: string; expires_at: number; created_at: number; created_by: unknown;
  views: number; ended: null | { reason: 'revoked' | 'expired'; at: number; by: unknown }; live: boolean;
};
const linkId = (n: number) => `link${n}`.padEnd(24, 'q');
const keyOf = (link: string) => `Key_${link.slice(4, 6)}-sEcReT${'Z'.repeat(30)}`;
const urlOf = (link: string) => `https://${link}.${SHARE_HOST}/#${keyOf(link)}`;
const available = { host: SHARE_HOST, reason: '', default_hours: 24, max_hours: 168 };
const unavailable = {
  host: null, reason: 'Your relay does not serve Public links: its operator starts it with --public-links <share host>',
  default_hours: 24, max_hours: 168,
};

/** A live link to v3 opened 7 times, one revoked, and one that expired three
 * days ago on a device that slept and recorded its end only now. */
function threeLinks(): Link[] {
  return [
    { link: linkId(3), version: 'v3a', number: 3, host: SHARE_HOST, expires_at: now + 2 * 86400, created_at: now - 3600,
      created_by: person, views: 7, ended: null, live: true },
    { link: linkId(2), version: 'v2', number: 2, host: SHARE_HOST, expires_at: now + 86400, created_at: now - 7200,
      created_by: person, views: 1, ended: { reason: 'revoked', at: now - 600, by: person }, live: false },
    { link: linkId(1), version: 'v1', number: 1, host: SHARE_HOST, expires_at: now - 3 * 86400, created_at: now - 4 * 86400,
      created_by: person, views: 0, ended: { reason: 'expired', at: now - 300, by: { kind: 'system' } }, live: false },
  ];
}

async function mockArtifacts(page: Page) {
  const state = {
    library: [] as string[], posts: [] as { path: string; body: unknown }[], detail: plans(), details: [] as string[], files: [] as string[],
    shareHost: available as typeof available | typeof unavailable, hostAsks: [] as string[],
    shares: [] as { version: string; body: unknown; secret?: string }[], addresses: 0, revokes: [] as string[],
    // The Artifact's GET, after the page first loaded it, and the addresses POST
    // answer 500 when set: a server that hiccups after a change.
    detailFails: false, detailFailures: 0, addressesFail: false,
  };
  const cards = [
    card('A-plans', 'Pricing page', { pinned: true, thumbnail: true, number: 3, latest: 'v3a', updated_at: now - 7200,
      latest_note: 'Darker header', comments_open: 2, links_live: 1, demos: 1 }),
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
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, async route => {
    state.details.push(new URL(route.request().url()).search);
    if (!state.detailFails) return route.fulfill({ json: state.detail });
    await new Promise(resolve => setTimeout(resolve, 300));
    await route.fulfill({ status: 500, json: { error: 'The server hiccupped' } });
    state.detailFailures += 1;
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
  await page.route('**/api/artifacts/links/share-host**', route => {
    state.hostAsks.push(new URL(route.request().url()).search);
    return route.fulfill({ json: state.shareHost });
  });
  // Each Version's count of live links follows the links, as the fold's does.
  const linked = (links: Link[]) => {
    state.detail = { ...state.detail, links,
      versions: state.detail.versions.map(v => ({ ...v, shared: links.filter(l => l.version === v.id && !l.ended).length })) };
  };
  const withUrls = () => ({ ...state.detail, links: state.detail.links.map(l => ({ ...l, url: urlOf(l.link) })) });
  await page.route(/\/api\/artifacts\/A-plans\/(versions\/[^/]+\/share|links(\/[^/]+\/revoke)?)(\?.*)?$/, async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace('/api/artifacts/A-plans', '');
    if (request.method() !== 'POST') return route.fulfill({ status: 405, json: { error: 'POST only' } });
    if (path.endsWith('/share')) {
      const version = path.split('/')[2];
      const body = request.postDataJSON();
      state.shares.push({ version, body, secret: request.headers()['x-imprint-dashboard'] });
      if (!state.shareHost.host) return route.fulfill({ status: 503, json: { error: state.shareHost.reason } });
      const found = state.detail.versions.find(v => v.id === version)!;
      const link = linkId(10 + state.shares.length);
      const expires_at = Date.now() / 1000 + body.hours * 3600;
      linked([{ link, version, number: found.number, host: SHARE_HOST, expires_at, created_at: Date.now() / 1000, created_by: person,
        views: 0, ended: null, live: true }, ...state.detail.links]);
      return route.fulfill({ json: { ...withUrls(),
        created: { link, url: urlOf(link), version, number: found.number, expires_at, artifact: 'A-plans' } } });
    }
    if (path.endsWith('/revoke')) {
      const link = path.split('/')[2];
      state.revokes.push(link);
      linked(state.detail.links.map(l => (l.link === link ? { ...l, live: false, ended: { reason: 'revoked' as const, at: Date.now() / 1000, by: person } } : l)));
      return route.fulfill({ json: withUrls() });
    }
    state.addresses += 1;
    if (state.addressesFail) return route.fulfill({ status: 500, json: { error: 'The server hiccupped' } });
    return route.fulfill({ json: withUrls() });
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
  await expect(cards.first()).toHaveAccessibleName(/^Pricing page, Pinned,/);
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
  await expect(frame).toHaveAttribute('src', `${ORIGIN}/default/A-plans/v3a/index.html?pin`);
  await expect(frame).toHaveAttribute('title', 'Pricing page, v3');
  const body = page.frameLocator('iframe').locator('body');
  await expect(body).toHaveAttribute('data-ran', 'yes');
  // Its scripts run with an opaque origin: no dashboard, no storage, no cookies.
  await expect(body).toHaveAttribute('data-origin', 'null');
  await expect(body).toHaveAttribute('data-parent', 'blocked');
  await expect(body).toHaveAttribute('data-storage', 'blocked');
  await expect(body).toHaveAttribute('data-cookie', 'blocked');
});

test('Versions lists every one, concurrent ones together, and opens, keeps and restores one', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const history = await versionsPanel(page);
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
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/v1/index.html?pin`);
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
  await compareShown(page, 'Compare v1 with v2');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('combobox', { name: 'Earlier Version' })).toContainText('v1');
  await expect(dialog.getByRole('combobox', { name: 'Later Version' })).toContainText('v2');
  await expect(dialog.getByRole('status')).toHaveText('1 changed line');
  await expect(dialog.locator('tr[data-change="added"]')).toHaveText(/<p>Team<\/p>/);
  await expect(dialog.locator('tr[data-change="removed"]')).toHaveCount(0);
});

/** The Artifact page's toolbar, and one of its panels opened from it (About, Versions, Comments or Share). */
const toolbar = (page: Page) => page.getByRole('toolbar', { name: 'Artifact' });
async function openPanel(page: Page, name: 'About' | 'Versions' | 'Comments' | 'Share') {
  const button = toolbar(page).getByRole('button', { name: new RegExp(`^${name}`) });
  if (await button.getAttribute('aria-pressed') !== 'true') await button.click();
  await expect(button).toHaveAttribute('aria-pressed', 'true');
}
async function versionsPanel(page: Page) {
  await openPanel(page, 'Versions');
  return page.getByRole('region', { name: /Versions/ });
}
/** Compare: the shown Version and the one before it are picked first. */
async function compareShown(page: Page, label: string) {
  const versions = await versionsPanel(page);
  await versions.getByRole('button', { name: 'Compare', exact: true }).click();
  await versions.getByRole('group', { name: 'Compare two Versions' }).getByRole('button', { name: label }).click();
}

// Fetched again as the window regains focus, as on every change an agent makes.
async function refetched(page: Page, state: { details: string[] }) {
  const before = state.details.length;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect.poll(() => state.details.length).toBeGreaterThan(before);
}

test('a link without a workspace opens the default workspace\'s Artifact whichever is active', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  await expect(page.getByRole('heading', { name: 'Pricing page', level: 1 })).toBeVisible();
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
  await compareShown(page, 'Compare v1 with v2');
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
  await expect(page.getByLabel('Pinned')).toBeVisible();
  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: 'Unpin' }).click();
  await expect.poll(() => state.posts.at(-1)).toEqual({ path: '/pin', body: { pinned: false } });
  await expect(page.getByLabel('Pinned')).toHaveCount(0);
  await page.getByRole('button', { name: 'More actions' }).click();
  await expect(page.getByRole('menuitem', { name: 'Pin', exact: true })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: 'Download v3' }))
    .toHaveAttribute('href', '/api/artifacts/A-plans/versions/v3a/download?workspace=default');
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: 'Rename' }).click();
  await page.getByRole('dialog').getByLabel('Rename').fill('Plans page');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect.poll(() => state.posts.at(-1)).toEqual({ path: '/rename', body: { title: 'Plans page' } });
  await expect(page.getByRole('heading', { name: 'Plans page', level: 1 })).toBeVisible();

  await page.getByRole('button', { name: 'More actions' }).click();
  await page.getByRole('menuitem', { name: /Link to v3/ }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${DASHBOARD}?id=A-plans&v=v3a`);
  await page.getByRole('button', { name: 'More actions' }).click();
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

test('a Version is shared for the chosen time behind a warning, and its link copies', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await mockUi(page, { mode: 'advanced', tutorials: false });
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const history = await versionsPanel(page);
  await expect(history.getByLabel('Version 2')).not.toContainText('Shared');
  await history.getByLabel('Version 2').getByRole('button', { name: 'Share' }).click();

  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('heading')).toHaveText('Share v2 of “Pricing page”');
  await expect(dialog.getByRole('alert')).toContainText('Anyone with the link can open it');
  await expect(dialog.getByRole('alert')).toContainText('No sign-in is asked');
  // From an hour to 7 days, 24 hours unless the person chooses.
  await expect(dialog.getByRole('button', { name: /^(1 hour|6 hours|24 hours|3 days|7 days)$/ })).toHaveText(
    ['1 hour', '6 hours', '24 hours', '3 days', '7 days']);
  await expect(dialog.getByRole('button', { name: '24 hours' })).toHaveAttribute('aria-pressed', 'true');
  await dialog.getByRole('button', { name: '3 days' }).click();
  await expect(dialog.getByRole('button', { name: '3 days' })).toHaveAttribute('aria-pressed', 'true');
  await expect(dialog.getByRole('button', { name: '24 hours' })).toHaveAttribute('aria-pressed', 'false');
  await expect(dialog.getByRole('checkbox', { name: 'Publish a link preview' })).toBeChecked();
  await expect(dialog.getByLabel('Public title')).toHaveValue('Pricing page');
  await dialog.getByLabel('Public description').fill('Compare plans');
  expect(state.shares).toEqual([]);
  await dialog.getByRole('button', { name: 'Create the link' }).click();

  // Asked for with the dashboard's secret, as every change of the person's.
  await expect.poll(() => state.shares).toEqual([{ version: 'v2', body: { hours: 72, preview: { title: 'Pricing page', description: 'Compare plans' } }, secret: 'test-dashboard-secret' }]);
  const url = urlOf(linkId(11));
  await expect(dialog.getByRole('heading')).toHaveText('v2 is shared');
  await expect(dialog.getByLabel('Public link')).toHaveValue(url);
  await expect(dialog).toContainText('Expires in 3 d');
  await dialog.getByRole('button', { name: 'Copy' }).click();
  await expect(dialog.getByRole('button', { name: 'Copied' })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(url);

  // It stays in the Links list, ready to copy, and its Version is marked.
  await dialog.getByRole('button', { name: 'Public links' }).click();
  const links = page.getByRole('dialog').filter({ hasText: 'Public links of' });
  const item = links.getByRole('list', { name: 'Public links' }).getByRole('listitem');
  await expect(item).toHaveCount(1);
  await expect(item).toHaveAccessibleName('Link to v2, live');
  await expect(item).toContainText('Expires in 3 d');
  await expect(item).toContainText('No views yet');
  await expect(item.getByRole('button', { name: 'Copy' })).toBeEnabled();
  await links.getByRole('button', { name: 'Done' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(history.getByLabel('Version 2')).toContainText('Shared');
});

test('switching off a preview keeps both fields out of the Public link request', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  await (await versionsPanel(page)).getByLabel('Version 1').getByRole('button', { name: 'Share' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('checkbox', { name: 'Publish a link preview' }).click();
  await expect(dialog.getByLabel('Public title')).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Create the link' }).click();
  await expect.poll(() => state.shares[0]?.body).toEqual({ hours: 24 });
});

test('the Links list shows each link\'s Version, expiry and views, ended ones greyed and without Copy', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const state = await mockArtifacts(page);
  state.detail.links = threeLinks();
  state.detail.versions[0] = { ...state.detail.versions[0], shared: 1 };
  await page.goto('/artifacts/?id=A-plans');
  await expect((await versionsPanel(page)).getByLabel('Version 3').first()).toContainText('Shared');
  expect(state.addresses).toBe(0);
  // One live link of three, at a glance in Share.
  await openPanel(page, 'Share');
  await expect(toolbar(page).getByRole('button', { name: 'Share 1' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Links at a glance' }).getByRole('listitem')).toHaveCount(3);
  expect(state.addresses).toBe(0);
  await page.getByRole('button', { name: 'Public links 1' }).click();
  // Its addresses are read as it opens, by a POST.
  await expect.poll(() => state.addresses).toBe(1);

  const list = page.getByRole('dialog').getByRole('list', { name: 'Public links' });
  await expect(list.getByRole('listitem')).toHaveCount(3);
  const live = list.getByLabel('Link to v3, live');
  await expect(live).toContainText('Live');
  await expect(live).toContainText('7 views');
  await expect(live).toContainText('Expires in 2 d');
  await expect(live).toContainText(SHARE_HOST);
  await expect(live).not.toHaveClass(/opacity-60/);
  await live.getByRole('button', { name: 'Copy' }).click();
  await expect(live.getByRole('button', { name: 'Copied' })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(urlOf(linkId(3)));

  for (const [label, text, views] of [['Link to v2, revoked', /Revoked \d+ min ago by You/, '1 view'], ['Link to v1, expired', 'Expired 3 d ago', 'No views yet']] as const) {
    const ended = list.getByLabel(label);
    await expect(ended).toContainText(text);
    await expect(ended).toContainText(views);
    await expect(ended).toHaveClass(/opacity-60/);
    await expect(ended.getByRole('button')).toHaveCount(0);
  }
});

test('revoking a link asks first, and the revoked link can no longer be copied', async ({ page }) => {
  const state = await mockArtifacts(page);
  state.detail.links = threeLinks();
  await page.goto('/artifacts/?id=A-plans');
  await openPanel(page, 'Share');
  await page.getByRole('button', { name: /^Public links/ }).click();
  const list = page.getByRole('dialog').getByRole('list', { name: 'Public links' });
  await list.getByLabel('Link to v3, live').getByRole('button', { name: 'Revoke' }).click();
  const confirm = page.getByRole('alertdialog');
  await expect(confirm).toContainText('Revoke the link to v3?');
  const details = 'Your other devices stop when the revocation reaches them or the link expires. People keep any copies they saved.';
  await expect(confirm).toContainText('This device stops serving the link now.');
  await expect(confirm).toContainText(details);
  await confirm.getByRole('button', { name: 'Cancel' }).click();
  await expect(confirm).toHaveCount(0);
  expect(state.revokes).toEqual([]);

  await list.getByLabel('Link to v3, live').getByRole('button', { name: 'Revoke' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Revoke' }).click();
  await expect.poll(() => state.revokes).toEqual([linkId(3)]);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  const notice = page.locator('[data-sonner-toast]').filter({ hasText: 'This device has stopped serving the link to v3' });
  await expect(notice).toBeVisible();
  await expect(notice).toContainText(details);
  const revoked = list.getByLabel('Link to v3, revoked');
  await expect(revoked).toContainText('Revoked');
  await expect(revoked).toContainText('7 views');
  await expect(revoked.getByRole('button')).toHaveCount(0);
  await expect(list.getByLabel(/, live$/)).toHaveCount(0);
});

test('without a relay that serves Public links, Share says why and can ask again', async ({ page }) => {
  const state = await mockArtifacts(page);
  state.shareHost = unavailable;
  await page.goto('/artifacts/?id=A-plans');
  await openPanel(page, 'Share');
  await page.getByRole('button', { name: 'New link to v3' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('heading')).toHaveText('Share v3 of “Pricing page”');
  await expect(dialog).toContainText('Public links are not available');
  await expect(dialog).toContainText(unavailable.reason);
  await expect(dialog.getByRole('button', { name: 'Create the link' })).toBeDisabled();
  await expect(dialog.getByRole('button', { name: '24 hours' })).toHaveCount(0);
  expect(state.hostAsks).toEqual(['?workspace=default']);

  // The relay's operator turned them on: asked again, past the device's cache.
  state.shareHost = available;
  await dialog.getByRole('button', { name: 'Check again' }).click();
  await expect.poll(() => state.hostAsks.at(-1)).toBe('?workspace=default&fresh=true');
  await expect(dialog).toContainText('Anyone with the link can open it');
  await expect(dialog.getByRole('button', { name: 'Create the link' })).toBeEnabled();

  // A relay that stops serving them between the two is explained too.
  state.shareHost = unavailable;
  await dialog.getByRole('button', { name: 'Create the link' }).click();
  await expect(dialog.getByRole('alert').filter({ hasText: 'Could not share it' })).toContainText(unavailable.reason);
  await expect(dialog).toContainText('Public links are not available');
  await expect(dialog.getByRole('button', { name: 'Create the link' })).toBeDisabled();
});

test('a Public link\'s address and key never go into a GET, the page\'s address or storage', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const state = await mockArtifacts(page);
  state.detail.links = threeLinks();
  const requests: { method: string; url: string; body: string }[] = [];
  page.on('request', request => requests.push({ method: request.method(), url: request.url(), body: request.postData() ?? '' }));
  await page.goto('/artifacts/?id=A-plans');
  await (await versionsPanel(page)).getByLabel('Version 1').getByRole('button', { name: 'Share' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Create the link' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Copy' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Public links' }).click();
  await expect.poll(() => state.addresses).toBe(1);
  await page.getByRole('dialog').getByLabel('Link to v3, live').getByRole('button', { name: 'Copy' }).click();
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect.poll(() => state.details.length).toBeGreaterThan(1);

  const secrets = [linkId(11), linkId(3)].flatMap(link => [urlOf(link), keyOf(link), `${link}.${SHARE_HOST}`]);
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(urlOf(linkId(3)));
  const gets = requests.filter(r => r.method === 'GET');
  expect(gets.length).toBeGreaterThan(3);
  for (const request of requests) {
    for (const secret of secrets) {
      expect(request.url).not.toContain(secret);
      expect(request.body).not.toContain(secret);
    }
  }
  const kept = await page.evaluate(() => JSON.stringify({ url: location.href, session: { ...sessionStorage }, local: { ...localStorage } }));
  for (const secret of secrets) expect(kept).not.toContain(secret);
});

test('an expired link shows when it expired, not when a device that slept past it recorded the end', async ({ page }) => {
  const state = await mockArtifacts(page);
  state.detail.links = threeLinks();
  await page.goto('/artifacts/?id=A-plans');
  await openPanel(page, 'Share');
  await page.getByRole('button', { name: /^Public links/ }).click();
  const expired = page.getByRole('dialog').getByLabel('Link to v1, expired');
  await expect(expired).toContainText('Expired 3 d ago');
  await expect(expired.locator('time').first()).toHaveAttribute('datetime', new Date((now - 3 * 86400) * 1000).toISOString());
  await expect(expired).not.toContainText(/Expired (just now|\d+ (s|min) ago)/);
});

test('a share and a revoke show at once from their answers, even when the Artifact cannot be fetched again', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  await openPanel(page, 'Share');
  await expect(page.getByText('Not shared yet.')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Public links/ })).toHaveCount(0);
  const history = await versionsPanel(page);
  await expect(history.getByLabel('Version 2')).not.toContainText('Shared');
  state.detailFails = true;
  state.addressesFail = true;

  await history.getByLabel('Version 2').getByRole('button', { name: 'Share' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Create the link' }).click();
  await expect(page.getByRole('dialog').getByRole('heading')).toHaveText('v2 is shared');
  await page.getByRole('dialog').getByRole('button', { name: 'Done' }).click();
  await expect(history.getByLabel('Version 2')).toContainText('Shared');
  await expect(toolbar(page).getByRole('button', { name: 'Share 1' })).toBeVisible();
  // The GET after it failed, and what the share's answer showed stays.
  await expect.poll(() => state.detailFailures).toBeGreaterThan(0);
  await expect(history.getByLabel('Version 2')).toContainText('Shared');

  // The list holds the new link although neither the GET nor the addresses POST answered,
  // and it copies with the address the share's answer gave.
  await openPanel(page, 'Share');
  await page.getByRole('button', { name: 'Public links 1' }).click();
  const links = page.getByRole('dialog');
  await expect(links.getByRole('alert')).toContainText('Could not read the links: The server hiccupped');
  const row = links.getByRole('list', { name: 'Public links' }).getByRole('listitem');
  await expect(row).toHaveCount(1);
  await expect(row).toHaveAccessibleName('Link to v2, live');
  await expect(row.getByRole('button', { name: 'Copy' })).toBeEnabled();

  const failures = state.detailFailures;
  await row.getByRole('button', { name: 'Revoke' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Revoke' }).click();
  await expect.poll(() => state.revokes).toEqual([linkId(11)]);
  await expect(row).toHaveAccessibleName('Link to v2, revoked');
  await expect(row.getByRole('button')).toHaveCount(0);
  await expect.poll(() => state.detailFailures).toBeGreaterThan(failures);
  await expect(row).toHaveAccessibleName('Link to v2, revoked');
  await links.getByRole('button', { name: 'Done' }).click();
  await expect(page.getByRole('button', { name: 'Public links', exact: true })).toBeVisible();
  await expect(toolbar(page).getByRole('button', { name: 'Share', exact: true })).toBeVisible();
  await expect((await versionsPanel(page)).getByLabel('Version 2')).not.toContainText('Shared');
});

/** The Artifact as every component on the page holds it, from the cache the
 * viewer reads: each distinct `artifact` prop React keeps, as JSON. */
function cachedArtifacts(page: Page) {
  return page.evaluate(() => {
    type Fiber = { memoizedProps?: { artifact?: unknown } | null; return: Fiber | null };
    const seen = new Set<unknown>();
    const found: string[] = [];
    for (const element of Array.from(document.querySelectorAll('*'))) {
      const key = Object.keys(element).find(k => k.startsWith('__reactFiber$'));
      let fiber = key ? (element as unknown as Record<string, Fiber>)[key] : null;
      while (fiber) {
        const artifact = fiber.memoizedProps?.artifact;
        if (artifact && typeof artifact === 'object' && !seen.has(artifact)) {
          seen.add(artifact);
          found.push(JSON.stringify(artifact));
        }
        fiber = fiber.return;
      }
    }
    return found;
  });
}

test('the cached Artifact never holds a Public link\'s address, even when a POST answer is all the page has', async ({ page }) => {
  // What the cache keeps of an answer: the links as the GET gives them, no `created`, the GET's origin.
  const answer = { ...plans(), links: threeLinks().map(l => ({ ...l, url: urlOf(l.link) })),
    created: { link: linkId(3), url: urlOf(linkId(3)), version: 'v3a', number: 3, expires_at: now, artifact: 'A-plans' } };
  const origin = { port: 8421, url: `${ORIGIN}/`, error: null };
  const kept = withoutAddresses(answer as never, origin);
  expect(kept.links.map(l => l.link)).toEqual(threeLinks().map(l => l.link));
  expect(kept.links[0]).toEqual(threeLinks()[0]);
  expect(kept.origin).toEqual(origin);
  expect(kept).not.toHaveProperty('created');
  for (const link of threeLinks()) expect(JSON.stringify(kept)).not.toContain(keyOf(link.link));

  // On the page: with the GETs failing, the cache holds the share's and the revoke's answers.
  const state = await mockArtifacts(page);
  state.detail.links = threeLinks();
  await page.goto('/artifacts/?id=A-plans');
  await expect(page.getByRole('heading', { name: 'Pricing page', level: 1 })).toBeVisible();
  state.detailFails = true;
  await (await versionsPanel(page)).getByLabel('Version 1').getByRole('button', { name: 'Share' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Create the link' }).click();
  await expect(page.getByRole('dialog').getByLabel('Public link')).toHaveValue(urlOf(linkId(11)));
  await page.getByRole('dialog').getByRole('button', { name: 'Public links' }).click();
  await expect.poll(() => state.addresses).toBe(1);
  const list = page.getByRole('dialog').getByRole('list', { name: 'Public links' });
  await expect(list.getByRole('listitem')).toHaveCount(4);
  await list.getByLabel('Link to v3, live').getByRole('button', { name: 'Revoke' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Revoke' }).click();
  await expect(list.getByLabel('Link to v3, revoked')).toBeVisible();
  await expect.poll(() => state.detailFailures).toBeGreaterThan(0);

  const held = await cachedArtifacts(page);
  // The revoke's answer is what the page shows, the link made before it included: only a POST gave either.
  const shown = held.map(json => JSON.parse(json) as { links?: (Link & { url?: string })[] });
  expect(shown.some(a => a.links?.some(l => l.link === linkId(11))
    && a.links?.find(l => l.link === linkId(3))?.ended?.reason === 'revoked')).toBe(true);
  for (const [i, json] of held.entries()) {
    for (const link of [linkId(11), ...threeLinks().map(l => l.link)]) {
      expect(json).not.toContain(keyOf(link));
      expect(json).not.toContain(urlOf(link));
    }
    expect(shown[i]).not.toHaveProperty('created');
    for (const link of shown[i].links ?? []) expect(link).not.toHaveProperty('url');
  }
});

test('the library is a gallery or a list, as the person last chose in this browser, and each says what waits on it', async ({ page }) => {
  const state = await mockArtifacts(page);
  await page.goto('/artifacts/');
  const list = page.getByRole('list', { name: 'Artifacts' });
  await expect(list).toHaveAttribute('data-density', 'gallery');
  const gallery = page.getByRole('button', { name: 'Gallery' });
  const rows = page.getByRole('button', { name: 'List' });
  await expect(gallery).toHaveAttribute('aria-pressed', 'true');
  const pricing = list.getByRole('link', { name: 'Pricing page' });
  await expect(pricing).toContainText('v3 · Darker header');
  await expect(pricing.getByText('2 open Comments')).toBeAttached();
  await expect(pricing.getByText('1 live Public link')).toBeAttached();
  await expect(pricing.getByText('1 Demo', { exact: true })).toBeAttached();
  // What a screen reader says of the link: its title, its pin and what waits on it.
  await expect(pricing).toHaveAccessibleName('Pricing page, Pinned, 2 open Comments, 1 live Public link, 1 Demo');
  await expect(list.getByRole('link', { name: 'Launch notes' }).locator('[data-signal]')).toHaveCount(0);
  await expect(list.getByRole('link', { name: 'Launch notes' })).toHaveAccessibleName('Launch notes');

  await rows.click();
  await expect(list).toHaveAttribute('data-density', 'list');
  await expect(rows).toHaveAttribute('aria-pressed', 'true');
  await expect(list.getByRole('link')).toHaveCount(5);
  await expect(pricing.locator('[data-signal]')).toHaveCount(3);
  await expect(pricing).toHaveAccessibleName('Pricing page, Pinned, 2 open Comments, 1 live Public link, 1 Demo');
  await page.reload();
  await expect(page.getByRole('list', { name: 'Artifacts' })).toHaveAttribute('data-density', 'list');
  await page.getByRole('button', { name: 'Gallery' }).click();
  await expect(page.getByRole('list', { name: 'Artifacts' })).toHaveAttribute('data-density', 'gallery');
  expect(state.library.length).toBeGreaterThan(0);
});

test('the panel opens beside the Artifact on Comments, and the toolbar and its tabs move between About, Versions, Comments and Share', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const panel = page.getByRole('complementary', { name: 'Artifact details' });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole('tab', { name: /Comments/ })).toHaveAttribute('aria-selected', 'true');
  await expect(toolbar(page).getByRole('button', { name: /^Comments/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('region', { name: 'Comments' })).toBeVisible();
  // Beside the Artifact: the frame and the panel do not overlap.
  const frameBox = (await page.locator('iframe').boundingBox())!;
  const panelBox = (await panel.boundingBox())!;
  expect(frameBox.x + frameBox.width).toBeLessThanOrEqual(panelBox.x);

  await panel.getByRole('tab', { name: 'About' }).click();
  await expect(toolbar(page).getByRole('button', { name: 'About' })).toHaveAttribute('aria-pressed', 'true');
  const about = page.getByRole('region', { name: 'Pricing page' });
  await expect(about).toContainText('Pricing page: what it is');
  await expect(about).toContainText('A-plans');
  await expect(about).toContainText('v3 by artificer (claude-code) on Workbench');
  await expect(about.getByRole('link', { name: 'T-ab123' })).toHaveAttribute('href', '/agents/?task=T-ab123#board');

  await toolbar(page).getByRole('button', { name: /^Versions/ }).click();
  await expect(panel.getByRole('tab', { name: /Versions/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('region', { name: /Versions/ })).toBeVisible();
  await toolbar(page).getByRole('button', { name: /^Versions/ }).click();
  await expect(panel).toHaveCount(0);
  await toolbar(page).getByRole('button', { name: /^Share/ }).click();
  await expect(page.getByRole('region', { name: 'Share' })).toContainText('Not shared yet.');
  await panel.getByRole('button', { name: 'Close the panel' }).click();
  await expect(panel).toHaveCount(0);
  for (const name of [/^Versions/, /^Comments/, /^Share/, /^About/]) {
    await expect(toolbar(page).getByRole('button', { name })).toHaveAttribute('aria-pressed', 'false');
  }
  // Comment mode needs the frame in sight; a spot it takes opens Comments again.
  await toolbar(page).getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(toolbar(page).getByRole('button', { name: 'Comment', exact: true })).toHaveAttribute('aria-pressed', 'true');
});

test('Compare picks any two Versions, the shown one and the one before it at first', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const versions = await versionsPanel(page);
  const compare = versions.getByRole('button', { name: 'Compare', exact: true });
  await compare.click();
  await expect(compare).toHaveAttribute('aria-pressed', 'true');
  const picking = versions.getByRole('group', { name: 'Compare two Versions' });
  // Concurrent Versions share a number, so each says whose it is.
  await expect(versions.getByRole('checkbox', { name: 'Compare v3 by artificer (claude-code)' })).toBeChecked();
  await expect(versions.getByRole('checkbox', { name: 'Compare v3 by runesmith (codex)' })).toBeChecked();
  await expect(versions.getByRole('checkbox', { name: 'Compare v1' })).not.toBeChecked();
  // A third pick takes the place of the earlier of the two.
  await versions.getByRole('checkbox', { name: 'Compare v1' }).click();
  await expect(versions.getByRole('checkbox', { name: 'Compare v3 by runesmith (codex)' })).not.toBeChecked();
  await versions.getByRole('checkbox', { name: 'Compare v3 by artificer (claude-code)' }).click();
  await expect(picking.getByRole('button', { name: /^Compare/ })).toBeDisabled();
  await expect(picking).toContainText('Pick two Versions to compare.');
  await versions.getByRole('checkbox', { name: 'Compare v2' }).click();
  await picking.getByRole('button', { name: 'Compare v1 with v2' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('combobox', { name: 'Earlier Version' })).toContainText('v1');
  await expect(dialog.getByRole('combobox', { name: 'Later Version' })).toContainText('v2');
  await expect(dialog.getByRole('status')).toHaveText('1 changed line');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(picking).toHaveCount(0);
});

test('the frame takes a tablet\'s or a phone\'s width, and the page\'s again', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const widths = page.getByRole('group', { name: 'Frame width' });
  const frame = page.locator('iframe');
  const full = (await frame.boundingBox())!.width;
  expect(full).toBeGreaterThan(600);
  await widths.getByRole('button', { name: /^Tablet width/ }).click();
  await expect(widths.getByRole('button', { name: /^Tablet width/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-frame-width="834"]')).toBeVisible();
  await expect.poll(async () => (await frame.boundingBox())!.width).toBeLessThanOrEqual(Math.min(834, full));
  await widths.getByRole('button', { name: /^Phone width/ }).click();
  await expect.poll(async () => Math.round((await frame.boundingBox())!.width)).toBe(390);
  await widths.getByRole('button', { name: 'Full width' }).click();
  await expect.poll(async () => Math.round((await frame.boundingBox())!.width)).toBe(Math.round(full));
});

test('Share lists the Demos saved from Presentations of the Artifact', async ({ page }) => {
  await mockArtifacts(page);
  const asked: string[] = [];
  await page.route(/\/api\/artifacts\/A-plans\/demos(\?.*)?$/, route => {
    asked.push(new URL(route.request().url()).search);
    return route.fulfill({ json: { demos: [
      { id: 'A-demo1', title: 'Pricing walkthrough', number: 2, latest: 'd2', updated_at: now - 600, presents: ['v2', 'v1'], link: null },
    ] } });
  });
  await page.goto('/artifacts/?id=A-plans');
  expect(asked).toEqual([]);
  await openPanel(page, 'Share');
  const demos = page.getByRole('list', { name: 'Demos' });
  await expect(demos.getByRole('link', { name: /Pricing walkthrough/ })).toHaveAttribute('href', '/artifacts/?id=A-demo1');
  await expect(demos.getByRole('listitem')).toContainText('v2 · of v2, v1');
  expect(asked).toEqual(['?workspace=default']);
});

test('on a phone the controls are a dock at the bottom and the panel a sheet over the Artifact', async ({ page }) => {
  await mockArtifacts(page);
  await page.setViewportSize({ width: 360, height: 760 });
  await page.goto('/artifacts/');
  await expect(page.getByRole('list', { name: 'Artifacts' }).getByRole('link')).toHaveCount(5);
  // Nothing of the library is wider than the phone.
  const overflow = () => page.evaluate(() => [document.documentElement.scrollWidth, document.getElementById('main-content')!.scrollWidth,
    document.getElementById('main-content')!.clientWidth]);
  const [doc, main, client] = await overflow();
  expect(doc).toBeLessThanOrEqual(360);
  expect(main).toBeLessThanOrEqual(client);

  await page.goto('/artifacts/?id=A-plans');
  const dock = toolbar(page);
  await expect(dock).toBeVisible();
  const box = (await dock.boundingBox())!;
  expect(box.y + box.height).toBeGreaterThan(760 - 80);
  const panel = page.getByRole('complementary', { name: 'Artifact details' });
  await expect(panel).toHaveCount(0);
  await expect(page.getByRole('group', { name: 'Frame width' })).toHaveCount(0);
  await dock.getByRole('button', { name: /^Versions/ }).click();
  await expect(panel).toHaveAttribute('data-panel-layout', 'phone');
  await expect(page.getByRole('region', { name: /Versions/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await dock.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(dock.getByRole('button', { name: 'Comment', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('status').filter({ hasText: 'Click a spot in the Artifact' })).toBeVisible();
  const [docWidth, mainWidth, clientWidth] = await overflow();
  expect(docWidth).toBeLessThanOrEqual(360);
  expect(mainWidth).toBeLessThanOrEqual(clientWidth);
});

/** The box that goes full screen, while it is. */
const fullBox = (page: Page) => page.locator('[data-fullscreen]');

test('full screen fills the screen with the Artifact, and Exit full screen or the browser leaving it ends it', async ({ page }) => {
  await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const enter = toolbar(page).getByRole('button', { name: 'Full screen' });
  await enter.click();
  await expect(fullBox(page)).toHaveAttribute('data-fullscreen', 'native');
  // The page holding the Artifact is in the browser's full screen, so it outlives the box when another Version opens,
  // and the box covers it (ADR 0428).
  expect(await page.evaluate(() => {
    const full = document.fullscreenElement;
    return !!full && !full.matches('[data-fullscreen]') && full.contains(document.querySelector('[data-fullscreen]'));
  })).toBe(true);
  const bar = page.getByRole('group', { name: 'Full screen' });
  const exit = bar.getByRole('button', { name: 'Exit full screen' });
  await expect(bar).toContainText('Pricing page');
  await expect(exit).toBeFocused();
  // Box and frame take the whole screen, without rounding.
  const screen = await page.evaluate(() => ({ width: window.innerWidth, height: window.innerHeight }));
  const frame = (await page.locator('iframe').boundingBox())!;
  expect(Math.round(frame.width)).toBe(screen.width);
  expect(await fullBox(page).evaluate((box) => getComputedStyle(box).borderRadius)).toBe('0px');
  await exit.click();
  await expect(fullBox(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => document.fullscreenElement === null)).toBe(true);
  await expect(enter).toBeFocused();

  // The browser leaves it (its own Escape): the page follows.
  await enter.click();
  await expect(fullBox(page)).toHaveAttribute('data-fullscreen', 'native');
  await page.evaluate(() => document.exitFullscreen());
  await expect(fullBox(page)).toHaveCount(0);
  await expect(bar).toHaveCount(0);
});

for (const [why, stub] of [
  ['refuses it', 'Element.prototype.requestFullscreen = function () { return Promise.reject(new TypeError("Permissions check failed")); };'],
  ['has none, as on an iPhone', 'delete Element.prototype.requestFullscreen;'],
] as const) {
  test(`when the browser ${why}, the Artifact fills the window and Escape leaves it`, async ({ page }) => {
    await page.addInitScript(stub);
    await mockArtifacts(page);
    await page.goto('/artifacts/?id=A-plans');
    const enter = toolbar(page).getByRole('button', { name: 'Full screen' });
    await enter.click();
    await expect(fullBox(page)).toHaveAttribute('data-fullscreen', 'overlay');
    const window = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }));
    expect(await fullBox(page).boundingBox()).toEqual({ x: 0, y: 0, ...window });
    await expect(page.getByRole('group', { name: 'Full screen' }).getByRole('button', { name: 'Exit full screen' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(fullBox(page)).toHaveCount(0);
    await expect(enter).toBeFocused();
    // Again, left with its button this time.
    await enter.click();
    await page.getByRole('button', { name: 'Exit full screen' }).click();
    await expect(fullBox(page)).toHaveCount(0);
  });
}

test('a full screen request left unanswered gives way to the window-filling view, for every Kind', async ({ page }) => {
  // The desktop app left the request pending while it refused full screen.
  await page.addInitScript(() => { Element.prototype.requestFullscreen = () => new Promise<void>(() => {}); });
  const state = await mockArtifacts(page);
  for (const kind of ['page', 'document', 'image', 'diagram', 'demo']) {
    state.detail = { ...plans(), kind, versions: plans().versions.map((v) => ({ ...v, kind })) };
    await page.goto(`/artifacts/?id=A-plans&kind=${kind}`);
    await toolbar(page).getByRole('button', { name: 'Full screen' }).click();
    await expect(fullBox(page), kind).toHaveCount(0);
    await expect(fullBox(page), kind).toHaveAttribute('data-fullscreen', 'overlay');
    const window = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }));
    const frame = (await page.locator('iframe').boundingBox())!;
    expect([Math.round(frame.width), Math.round(frame.height)], kind).toEqual([window.width, window.height]);
    await page.keyboard.press('Escape');
    await expect(fullBox(page), kind).toHaveCount(0);
  }
});

test('Escape in the window-filling view leaves Comment mode first, and a dialog over it first', async ({ page }) => {
  await page.addInitScript(() => { delete (Element.prototype as Partial<Element>).requestFullscreen; });
  await mockArtifacts(page);
  await page.goto('/artifacts/?id=A-plans');
  const comment = toolbar(page).getByRole('button', { name: 'Comment', exact: true });
  await comment.click();
  await expect(comment).toHaveAttribute('aria-pressed', 'true');
  await toolbar(page).getByRole('button', { name: 'Full screen' }).click();
  await expect(fullBox(page)).toHaveAttribute('data-fullscreen', 'overlay');
  // Comment mode's hint shows below the bar to leave full screen, not behind it.
  const hint = await fullBox(page).getByRole('status').filter({ hasText: /click|tap/i }).boundingBox();
  const exitBar = await page.locator('[data-fullscreen-bar]').boundingBox();
  expect(hint && exitBar && hint.y >= exitBar.y + exitBar.height).toBe(true);
  await page.keyboard.press('Escape');
  await expect(comment).toHaveAttribute('aria-pressed', 'false');
  await expect(fullBox(page)).toHaveAttribute('data-fullscreen', 'overlay');
  await page.keyboard.press('Escape');
  await expect(fullBox(page)).toHaveCount(0);
});

/** Waits until the dialog has taken the focus, as it does a frame after it shows. */
async function focusSettled(dialog: Locator) {
  await expect(dialog.locator(':focus')).toHaveCount(1);
}

test('the focus stays in the dialogs after a link is made and after a revoke', async ({ page }) => {
  const state = await mockArtifacts(page);
  state.detail.links = threeLinks();
  await page.goto('/artifacts/?id=A-plans');
  await (await versionsPanel(page)).getByLabel('Version 2').getByRole('button', { name: 'Share' }).click();
  const dialog = page.getByRole('dialog');
  // A dialog moves the focus into itself a frame after it shows, and Create the link waits for the relay's answer:
  // the person's keys go where the focus is once both are done.
  await focusSettled(dialog);
  const create = dialog.getByRole('button', { name: 'Create the link' });
  await expect(create).toBeEnabled();
  await create.focus();
  await page.keyboard.press('Enter');
  // The link takes the focus, selected, and Tab goes on to Copy.
  const field = dialog.getByLabel('Public link');
  await expect(field).toBeFocused();
  expect(await field.evaluate((input: HTMLInputElement) => [input.selectionStart, input.selectionEnd]))
    .toEqual([0, urlOf(linkId(11)).length]);
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: 'Copy' })).toBeFocused();

  await dialog.getByRole('button', { name: 'Public links' }).click();
  const links = page.getByRole('dialog').filter({ hasText: 'Public links of' });
  const revoke = links.getByLabel('Link to v3, live').getByRole('button', { name: 'Revoke' });
  await focusSettled(links);
  // The confirmation opens on its safe choice; cancelled, the focus goes back to the link's Revoke.
  await revoke.focus();
  await page.keyboard.press('Enter');
  const confirm = page.getByRole('alertdialog');
  await expect(confirm.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(confirm).toHaveCount(0);
  await expect(revoke).toBeFocused();
  // Confirmed, the button is gone with the live link: the focus goes to Done, in the dialog.
  await page.keyboard.press('Enter');
  await expect(confirm.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(confirm.getByRole('button', { name: 'Revoke' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(links.getByLabel('Link to v3, revoked')).toBeVisible();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  await expect(links.getByRole('button', { name: 'Done' })).toBeFocused();
  for (let i = 0; i < 3; i++) {
    await page.keyboard.press('Tab');
    // Past the last button, the dialog's focus guard sends the focus back to its first.
    await expect.poll(() => page.evaluate(() => !!document.activeElement?.closest('[role="dialog"]'))).toBe(true);
  }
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
