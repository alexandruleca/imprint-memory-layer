import { test, expect, type Locator, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { base } from './ui-fixtures';
import { comment, detail, LINK, mockPresent, startPresenting } from './present-fixtures';
import { mockDemo, ready, recording } from './demo-fixtures';
import { dashboardSummary, overviewGraph, PRICING, qdrantTopic, SEARCH_HITS, SEARCH_QUERY, THUMBS } from './site-shots-data';

// Writes the website's dashboard screenshots (site/src/assets) from the
// dashboard as built in out/, with demo data only: devices alice-laptop and
// sam-workstation, users alice and sam, workspaces team/handbook/default and
// the projects in site-shots-data.ts. Build the dashboard first
// (npx next build --webpack), then run it on purpose:
//   SITE_SHOTS=1 npx playwright test site-shots --workers=1
// The Artifacts screenshots (site/src/assets/artifacts) show Northwind's
// pricing page, made by alice-laptop's agent and presented by Alice.

test.skip(!process.env.SITE_SHOTS, 'Writes the website screenshots; run with SITE_SHOTS=1');
test.use({
  viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2, locale: 'en-US', timezoneId: 'UTC', colorScheme: 'light',
});

const ASSETS = join(__dirname, '..', '..', '..', 'site', 'src', 'assets');
const VERSION = '0.76.0';
// The public relay (DEFAULT_RELAY_HOST in imprint/sync_ws.py), the one the
// sync page says its sessions went through; paired devices show its host.
const PUBLIC_RELAY = 'wss://sync.quentistaryo.com';
const ALICE = { hostname: 'alice-laptop', fingerprint: 'ff2f7d42', user: 'alice', os: 'linux' };
const SAM = { hostname: 'sam-workstation', fingerprint: '559e885f', user: 'sam', os: 'linux' };
const SERVE_CODE = 'f5b9c62d-CYHSeQEC';
const PAIR_CODE = '3a82f033-OKTmbzR9';

/** The shell every page needs, the advanced dashboard without tutorials. */
async function shell(page: Page, workspaces: string[] = ['default', 'team', 'handbook']) {
  await base(page, { mode: 'advanced', tutorials: false });
  await page.route('**/api/ping', route => route.fulfill({ json: { ok: true } }));
  await page.route('**/api/version', route => route.fulfill({ json: { version: VERSION } }));
  await page.route('**/api/workspaces', route => route.fulfill({ json: { active: 'default', workspaces } }));
  await page.route('**/api/desktop-learn/history', route => route.fulfill({ json: { seen: {}, count: 0 } }));
  await page.route('**/api/sync/peers', route => route.fulfill({ json: { peers: [] } }));
}

/** Nothing moving, nothing focused, no pointer over anything. */
async function settle(page: Page) {
  await page.mouse.move(1, 999);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.evaluate(() => document.fonts.ready);
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(0);
  // Dialogs and panels zoom and fade in: wait for every finite animation.
  await page.evaluate(() => Promise.all(document.getAnimations()
    .filter(animation => animation.effect?.getComputedTiming().iterations !== Infinity)
    .map(animation => animation.finished.catch(() => undefined))));
}

async function windowShot(page: Page, name: string) {
  await settle(page);
  const path = join(ASSETS, name);
  mkdirSync(dirname(path), { recursive: true });
  await page.screenshot({ path, animations: 'disabled', caret: 'hide' });
}

async function cropShot(page: Page, element: Locator, name: string) {
  await settle(page);
  const path = join(ASSETS, name);
  mkdirSync(dirname(path), { recursive: true });
  await element.screenshot({ path, animations: 'disabled', caret: 'hide' });
}

// ── Recall: the whole dashboard window ─────────────────────────

test('graph: four projects linked by shared topics, the qdrant topic open', async ({ page }) => {
  await shell(page);
  await page.route('**/api/graph?**', route => route.fulfill({ json: overviewGraph() }));
  await page.route('**/api/topic/**', route => route.fulfill({ json: qdrantTopic() }));
  await page.goto('/graph/');
  const view = page.locator('[data-graph-view="graph"][data-ready="true"]:not([data-nodes="0"])');
  await expect(view).toBeVisible({ timeout: 20_000 });
  // The graph is framed on the whole canvas; move it left, clear of the details panel.
  await page.mouse.move(330, 200);
  await page.mouse.down();
  await page.mouse.move(110, 200, { steps: 12 });
  await page.mouse.up();
  const box = (await view.boundingBox())!;
  const at = await view.evaluate(el => (el as HTMLElement & { graphDebug: { screenOf(id: string): [number, number] | null } })
    .graphDebug.screenOf('topic:qdrant'));
  expect(at).not.toBeNull();
  await page.mouse.click(box.x + at![0], box.y + at![1]);
  const details = page.getByRole('complementary', { name: 'Topic details' });
  await expect(details.getByRole('heading', { name: 'qdrant' })).toBeVisible();
  await expect(details.getByText('Topic · 1,572 memories')).toBeVisible();
  await expect(details.getByText('Loading…')).toHaveCount(0);
  await expect(details.getByText('Why did we move Qdrant to server mode?')).toBeVisible();
  await windowShot(page, 'dashboard-graph.png');
});

test('search: ranked results for a question about Qdrant, the first open', async ({ page }) => {
  await shell(page);
  await page.route('**/api/search?**', route => route.fulfill({ json: { nodes: SEARCH_HITS } }));
  await page.goto(`/search/?q=${encodeURIComponent(SEARCH_QUERY)}`);
  await expect(page.getByRole('status').filter({ hasText: `6 results for “${SEARCH_QUERY}”` })).toBeVisible();
  const details = page.getByRole('region', { name: 'Memory details' });
  await expect(details.getByText('Semantic similarity: 0.812 · ranking signal')).toBeVisible();
  await expect(details.getByText('Content fingerprint: b41f0c9e27d3')).toBeVisible();
  await windowShot(page, 'dashboard-search.png');
});

test('overview: the Home page with totals and breakdowns', async ({ page }) => {
  await shell(page);
  await page.route('**/api/dashboard**', route => route.fulfill({ json: dashboardSummary(Date.now() / 1000) }));
  await page.goto('/');
  await expect(page.getByRole('region', { name: 'Overview' }).getByText('9,988')).toBeVisible();
  await expect(page.getByText('Updated just now')).toBeVisible();
  await windowShot(page, 'dashboard-overview.png');
});

// ── Sync & share: element crops of the Sync page ───────────────

const sse = (events: object[]) => events.map(event => `data: ${JSON.stringify(event)}\n\n`).join('');
const stream = (events: object[]) => ({ headers: { 'content-type': 'text/event-stream' }, body: sse(events) });
const liveCard = (page: Page) => page.locator('section[aria-labelledby="live-sync-title"]');
const pairedCard = (page: Page) => page.locator('section[aria-labelledby="paired-devices-title"]');

/** The Serve form on alice-laptop: workspace team, Send only. */
async function serveForm(page: Page) {
  await page.goto('/sync/#live');
  const card = liveCard(page);
  const served = card.getByRole('combobox', { name: 'Workspace to serve' });
  await expect(served).toContainText('default (active)');
  await served.click();
  await page.getByRole('option', { name: 'team' }).click();
  await expect(served).toContainText('team');
  await card.getByRole('radio', { name: /^Send only/ }).check();
  return card;
}

const room = { type: 'room', room_id: 'f5b9c62d', pin: 'CYHSeQEC', code: SERVE_CODE, target: SERVE_CODE, session_id: 's1', workspace: 'team', pull: true, push: false };

test('sync: serve setup, code and approval on alice-laptop', async ({ page }) => {
  await shell(page);
  let events: object[] = [];
  await page.route('**/api/sync/serve', route => route.fulfill(stream(events)));
  await page.route('**/api/sync/cancel', route => route.fulfill({ json: { ok: true } }));

  const card = await serveForm(page);
  await cropShot(page, card, 'sync/serve-setup.png');

  events = [room, { type: 'status', status: 'waiting' }];
  await card.getByRole('button', { name: 'Start Serving' }).click();
  await expect(card.getByText(SERVE_CODE, { exact: true })).toBeVisible();
  await cropShot(page, card, 'sync/serve-code.png');

  await page.reload();
  await serveForm(page);
  events = [room, { type: 'status', status: 'waiting' }, { type: 'approval_required', ...SAM }];
  await card.getByRole('button', { name: 'Start Serving' }).click();
  await expect(card.getByText('Incoming Sync Request')).toBeVisible();
  await expect(card.getByText(`fingerprint: ${SAM.fingerprint}`)).toBeVisible();
  await cropShot(page, card, 'sync/serve-approve.png');
});

/** The Receive form on sam-workstation, filled in. */
async function receiveForm(page: Page, code: string, workspace: string) {
  await page.goto('/sync/#live');
  const card = liveCard(page);
  await card.getByRole('tab', { name: /Receive/ }).click();
  await card.getByLabel('Code', { exact: true }).fill(code);
  await card.getByLabel('Workspace on this device').fill(workspace);
  return card;
}

const joined = [
  { type: 'session', session_id: 's2', workspace: 'from-alice' },
  { type: 'status', status: 'handshake_ok' },
  { type: 'peer_connected', ...ALICE },
  { type: 'plan', pull: true, push: false, skipped: ['push skipped (this machine is receive-only)'] },
  { type: 'workspace_created', workspace: 'from-alice' },
];
const pulled = { memories: { inserted: 4000, skipped: 0 }, facts: { inserted: 2, skipped: 0 } };

test('sync: receiving into a new workspace on sam-workstation', async ({ page }) => {
  await shell(page, ['default']);
  let events: object[] = [];
  await page.route('**/api/sync/receive', route => route.fulfill(stream(events)));
  await page.route('**/api/sync/cancel', route => route.fulfill({ json: { ok: true } }));

  let card = await receiveForm(page, SERVE_CODE, 'from-alice');
  events = [...joined, { type: 'progress', phase: 'receive', dataset: 'memories', done: 500, total: 4000 }];
  await card.getByRole('button', { name: 'Connect' }).click();
  await expect(card.getByText('500/4000')).toBeVisible();
  await expect(card.getByText('Created workspace “from-alice”.')).toBeVisible();
  await cropShot(page, card, 'sync/receive-progress.png');

  await page.reload();
  card = await receiveForm(page, SERVE_CODE, 'from-alice');
  events = [...joined, { type: 'status', status: 'storing' }, { type: 'pull_complete', stats: pulled }, { type: 'done', pull_stats: pulled, push_stats: null }];
  await card.getByRole('button', { name: 'Connect' }).click();
  await expect(card.getByText('Sync Complete')).toBeVisible();
  await expect(card.getByText(/^Pulled:/)).toBeVisible();
  await cropShot(page, card, 'sync/receive-done.png');
});

test('sync: a two-way join asks before sending, and pairing is opted into', async ({ page }) => {
  await shell(page, ['default', 'from-alice']);
  await page.route('**/api/sync/receive', route => route.fulfill(stream([
    { type: 'session', session_id: 's3', workspace: 'from-alice' },
    { type: 'status', status: 'handshake_ok' },
    { type: 'peer_connected', ...ALICE },
    { type: 'confirm_push', workspace: 'from-alice', ...ALICE },
  ])));
  await page.route('**/api/sync/cancel', route => route.fulfill({ json: { ok: true } }));

  let card = await receiveForm(page, SERVE_CODE, 'from-alice');
  await card.getByRole('radio', { name: /^Two-way/ }).check();
  await card.getByRole('button', { name: 'Connect' }).click();
  await expect(card.getByText('Send this workspace?')).toBeVisible();
  await expect(card.getByText(`fingerprint: ${ALICE.fingerprint}`)).toBeVisible();
  await cropShot(page, card, 'sync/receive-confirm.png');

  await page.reload();
  card = await receiveForm(page, PAIR_CODE, 'from-alice');
  await expect(card.getByRole('radio', { name: /^Receive only/ })).toBeChecked();
  await card.getByRole('checkbox', { name: /Enable automatic sync with this device/ }).check();
  await expect(card.getByText('Syncs “from-alice”. The active workspace is not changed.')).toBeVisible();
  await cropShot(page, card, 'sync/pair-opt-in.png');
});

/** A pairing as GET /api/sync/peers lists it. */
function pairing(peer: typeof ALICE, extra: Record<string, unknown>) {
  const now = Date.now() / 1000;
  return {
    id: `pair-${peer.fingerprint}`, peer, relay: PUBLIC_RELAY, enabled: true, state: 'active',
    created_at: now - 2 * 86400, last_sync: now - 12, last_checked: null, last_seen: now - 5, last_error: '',
    last_result: null, activity: null, lets_peer_answer: false, ...extra,
  };
}

test('sync: paired devices, paused, forgotten', async ({ page }) => {
  await shell(page);
  let peers = [pairing(SAM, { workspace: 'team', remote_workspace: 'from-alice', direction: 'send' })];
  await page.route('**/api/sync/peers', route => route.fulfill({ json: { peers } }));

  await page.goto('/sync/');
  const card = pairedCard(page);
  await expect(card.getByText('Automatic sync enabled · last sync just now')).toBeVisible();
  await cropShot(page, card, 'sync/paired-devices.png');

  // The dialog opens in the middle of the window: a taller one puts it over
  // empty page, so its rounded corners show no text from behind.
  await page.setViewportSize({ width: 1600, height: 1400 });
  await card.getByRole('button', { name: `Actions for ${SAM.hostname}` }).click();
  await page.getByRole('menuitem', { name: 'Forget on both devices…' }).click();
  const dialog = page.getByRole('alertdialog', { name: 'Forget this device on both sides?' });
  await expect(dialog).toContainText('ALL paired workspaces');
  await cropShot(page, dialog, 'sync/forget-dialog.png');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toHaveCount(0);
  await page.setViewportSize({ width: 1600, height: 1000 });

  peers = [pairing(SAM, { workspace: 'team', remote_workspace: 'from-alice', direction: 'send', state: 'forget_pending', enabled: false })];
  await page.reload();
  await expect(card.getByText('Removal pending', { exact: true })).toBeVisible();
  await cropShot(page, card, 'sync/forget-pending.png');

  // The same pairing as sam-workstation sees it, paused there.
  peers = [pairing(ALICE, { workspace: 'from-alice', remote_workspace: 'team', direction: 'receive', enabled: false })];
  await page.reload();
  await expect(card.getByText('Automatic sync paused on this device · last sync just now')).toBeVisible();
  await cropShot(page, card, 'sync/paired-paused.png');
});

// ── Artifacts: the Artifacts and Presentations page ────────────

const ALICE_AGENT = { kind: 'agent', name: 'artificer', client: 'claude-code', device: 'dev-a', device_name: ALICE.hostname };
const SAM_AGENT = { kind: 'agent', name: 'runesmith', client: 'codex', device: 'dev-b', device_name: SAM.hostname };
const PLAN_BUTTON = { type: 'element', path: 'section:nth-of-type(1) > div:nth-of-type(2) > button:nth-of-type(1)', x: 0.5, y: 0.5 };
const HEADLINE = { type: 'element', path: 'header:nth-of-type(1) > h1:nth-of-type(1)', x: 0.8, y: 0.3 };

/** The dashboard's content beside its sidebar, which every page shares. */
async function contentShot(page: Page, name: string) {
  await settle(page);
  const box = await page.locator('main').first().boundingBox();
  if (!box) throw new Error('No main element to capture');
  const path = join(ASSETS, name);
  mkdirSync(dirname(path), { recursive: true });
  const size = page.viewportSize()!;
  await page.screenshot({ path, animations: 'disabled', caret: 'hide', clip: { x: box.x, y: 0, width: size.width - box.x, height: size.height } });
}

/** present-fixtures' Artifact, made on alice-laptop for the northwind project. */
async function northwind(page: Page) {
  const ours = () => JSON.parse(JSON.stringify(detail()).replaceAll('Workbench', ALICE.hostname).replaceAll('"project":"site"', '"project":"northwind"'));
  await page.route(/\/api\/artifacts\/A-plans(\?.*)?$/, route => route.fulfill({ json: ours() }));
  await page.route(/\/api\/artifacts\/A-plans\/links(\?.*)?$/, route => {
    const now = ours();
    return route.fulfill({ json: { ...now, links: now.links.map((link: Record<string, unknown>) => ({ ...link, url: `https://${LINK}.share.example.com/#key` })) } });
  });
}

const artifactComments = (now: number) => [
  comment('C-7k2pq', 'Make the Team plan say “Most popular”', { pin: PLAN_BUTTON, here: PLAN_BUTTON, at: now - 1800 }),
  comment('C-3fd8m', 'Shorter headline? “Plans for every team”', { pin: HEADLINE, here: HEADLINE, at: now - 5400 }),
  comment('C-9xq2a', 'Can we show yearly prices too?', { author: { kind: 'visitor', name: 'Sam' }, pin: null, here: null, where: 'whole', at: now - 600 }),
];

test('artifacts: the library, as cards with thumbnails', async ({ page, context }) => {
  await shell(page);
  const now = Date.now() / 1000;
  const thumbs: Record<string, Buffer> = {};
  const painter = await context.newPage();
  await painter.setViewportSize({ width: 960, height: 600 });
  for (const [id, html] of Object.entries(THUMBS)) {
    await painter.setContent(html);
    thumbs[id] = await painter.screenshot();
  }
  await painter.close();
  const card = (id: string, title: string, kind: string, ago: number, extra: Record<string, unknown> = {}) => ({
    id, title, description: `${title}.`, kind, project: 'northwind', tags: [], pinned: false, created_at: now - 86400 * 3,
    updated_at: now - ago, number: 1, latest: `${id}-v`, by: ALICE_AGENT, created_by: ALICE_AGENT, thumbnail: true,
    link: `http://127.0.0.1:8420/artifacts/?id=${id}`, ...extra,
  });
  const cards = [
    card('A-plans', 'Pricing page', 'page', 3600, { pinned: true, number: 4, latest_note: 'Team plan stands out', comments_open: 2, links_live: 1, demos: 1 }),
    card('A-dash', 'Q3 metrics', 'page', 1200, { by: SAM_AGENT, number: 2 }),
    card('A-launch', 'Launch plan', 'document', 5400, { comments_open: 1 }),
    card('A-flow', 'Checkout flow', 'diagram', 7200, { number: 3 }),
    card('A-onboard', 'Onboarding mockup', 'page', 86400, { by: SAM_AGENT, links_live: 1 }),
    card('A-arch', 'Architecture', 'diagram', 86400 * 2),
    card('A-notes', 'Release notes 2.4', 'document', 86400 * 2, { by: SAM_AGENT }),
    card('A-logo', 'Logo', 'svg', 86400 * 3),
  ];
  await page.route(/\/api\/artifacts(\?.*)?$/, route => route.fulfill({ json: {
    workspace: 'default', artifacts: cards, total: cards.length, search: '',
    options: { projects: ['northwind'], kinds: ['diagram', 'document', 'page', 'svg'], tags: [], clients: ['claude-code', 'codex'],
      agents: ['artificer', 'runesmith'], devices: [{ id: 'dev-a', name: ALICE.hostname }, { id: 'dev-b', name: SAM.hostname }] },
    origin: { port: 8421, url: 'http://127.0.0.1:8421/tok/', error: null },
  } }));
  await page.route('**/api/artifacts/*/versions/*/thumbnail**', route => {
    const id = new URL(route.request().url()).pathname.split('/')[3];
    return route.fulfill({ contentType: 'image/png', body: thumbs[id] });
  });
  await page.goto('/artifacts/');
  await expect(page.getByText('Release notes 2.4')).toBeVisible();
  await expect(page.locator('img[src*="/thumbnail"]').first()).toBeVisible();
  await contentShot(page, 'artifacts/library.png');
});

test('artifacts: Comments pinned to spots of the pricing page', async ({ page }) => {
  await shell(page);
  await mockPresent(page, { name: 'Alice', comments: artifactComments(Date.now() / 1000), entry: PRICING });
  await northwind(page);
  await page.goto('/artifacts/?id=A-plans');
  await expect(page.getByRole('button', { name: 'Close the panel' })).toBeVisible();
  await expect(page.getByText('Make the Team plan say')).toBeVisible();
  await expect(page.frameLocator('iframe').first().getByText('Simple plans for every team')).toBeVisible();
  await contentShot(page, 'artifacts/comments.png');
});

test('artifacts: the Share panel with a live Public link', async ({ page }) => {
  await shell(page);
  await mockPresent(page, { name: 'Alice', comments: artifactComments(Date.now() / 1000), entry: PRICING });
  await northwind(page);
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: /^Share/ }).first().click();
  await expect(page.getByRole('list', { name: 'Links at a glance' })).toBeVisible();
  // The dialog opens in the middle of the window: one this tall puts it over
  // the empty end of the page, so its rounded corners show no text from behind.
  await page.setViewportSize({ width: 1600, height: 2600 });
  // Unfold the links list: the Version each shows, its views and when it ends.
  await page.getByRole('button', { name: /^Public links/ }).click();
  const dialog = page.getByRole('dialog', { name: /^Public links of/ });
  await expect(dialog.getByRole('button', { name: /^Revoke/ })).toBeVisible();
  await cropShot(page, dialog, 'artifacts/share.png');
});

test('artifacts: presenting, with three visitors pointing', async ({ page }) => {
  await shell(page);
  const state = await mockPresent(page, { name: 'Alice', entry: PRICING });
  await northwind(page);
  const frame = await startPresenting(page, state);
  const visitor = (id: number, name: string, extra = {}) => ({ id, name, following: false, hidden: false, touch: false, where: null, ...extra });
  const sam = visitor(9, 'Sam', { following: true });
  const third = visitor(12, 'Visitor 3', { where: { page: 'index.html', heading: 'Plans' } });
  const mia = visitor(21, 'Mia', { following: true });
  await page.getByRole('button', { name: 'Close the panel' }).click();
  // Sam and Mia follow; Visitor 3 looks around on their own.
  state.push({ type: 'visitors', count: 2 });
  state.push({ type: 'presence', visitors: [sam, third, mia] });
  const box = await frame.evaluate(() => {
    const r = document.querySelector('.plan.hot button')!.getBoundingClientRect();
    return { x: r.x + r.width * 0.7, y: r.y + r.height * 0.5 };
  });
  state.push({ type: 'pointers', p: [
    { id: sam.id, at: { page: 'index.html', spot: HEADLINE, view: { x: 420, y: 205 } } },
    { id: third.id, at: { page: 'index.html', spot: PLAN_BUTTON } },
    { id: mia.id, at: { page: 'index.html', spot: { type: 'element', path: 'section:nth-of-type(1) > div:nth-of-type(3)', x: 0.6, y: 0.3 }, view: { x: box.x + 230, y: box.y - 120 } } },
  ] });
  // No ping: its ripple shows 3 s and its "Visitor 3 pinged" toast 6 s, and settle() waits for every toast
  // to go, so the capture would show neither and only wait longer.
  await expect(page.locator('[data-presence-pointer]')).toHaveCount(3, { timeout: 10_000 });
  await contentShot(page, 'artifacts/present.png');
});

test('artifacts: a Demo replaying with its Chapters', async ({ page }) => {
  await shell(page);
  // The recording's presenter is Alice, as on the rest of the site.
  const demo = recording();
  await mockDemo(page, {
    manifest: { ...demo.manifest, presenter: 'Alice' },
    events: demo.events.replaceAll('"name":"Alex"', '"name":"Alice"'),
  });
  await page.goto('/artifacts/?id=A-demo1');
  await ready(page);
  await page.getByRole('button', { name: 'Close the panel' }).click();
  await contentShot(page, 'artifacts/demo.png');
});
