import { test, expect, type Page } from '@playwright/test';
import { agentsTab, base } from './ui-fixtures';

// Mend for the person (ADRs 0314, 0315): "Mend this task" on a card's menu and in
// the drawer, the Agents page's Mend tab with this device's Mend log, and
// the daily Mend digest in Needs you, at desktop and phone widths.

const now = Date.now() / 1000;
type Task = Record<string, unknown> & { id: string; title: string; status: string };

function boardTask(over: Partial<Task> & { id: string; title: string }): Task {
  return {
    kind: 'task', description: '', project: 'shop', status: 'ready', priority: 'P2', position: null, acceptance: ['ok'], tags: [], assignees: [],
    feature: null, feature_title: null, blockers: [], open_blockers: [], tasks: [], blocking: [], blocked: null, holder: null,
    previous_holder: null, stalling: false, stale: false, worked_by: null, last_checkpoint: null, checkpoints: 0, comments: [],
    comment_count: 0, created_at: now - 3600, created_by: { kind: 'user', device: 'laptop' }, updated_at: now - 60, ended_at: null,
    status_at: now - 60, ...over,
  };
}

const tasks = () => [
  boardTask({ id: 'T-stuck', title: 'Unblock the remote agents' }),
  boardTask({ id: 'T-gone1', title: 'Old idea', status: 'cancelled', ended_at: now - 600 }),
];

type Entry = Record<string, unknown> & { id: string; at: number };
const entry = (n: number, over: Partial<Entry> = {}): Entry => ({
  id: `m${n}`, at: now - 600 * n, kind: 'pass_over', task: 'T-stuck', title: 'Unblock the remote agents', project: 'shop',
  diagnosis: `Diagnosis ${n}: T-byg45 squash-landed, so its Blocker link is stale.`, outcome: 'mended', detail: 'diagnosed the symptom',
  run: `r${n}`, live_holder: false, filed: [], ...over,
});

/** The Mend log: 25 entries, two pages of 20 and 5, the newest a refused repair, an asked mending that filed a Task, and
 * a decision made for the person, one refused and a Task left with them. */
function log(): Entry[] {
  return [
    entry(0, { outcome: 'refused', diagnosis: 'Refused remove_blocker on T-stuck: T-byg45 has not reached dev',
      detail: 'remove_blocker: not landed' }),
    entry(1, { kind: 'asked', outcome: 'mended', diagnosis: 'Nothing stops it: it waits for review.',
      filed: [{ id: 'T-filed', title: 'Blocker links outlive squash merges', status: 'backlog' }] }),
    entry(2, { outcome: 'performed', decision: 'hand_back', diagnosis: 'Performed hand_back on T-stuck: its last step is clear',
      detail: 'hand_back: handed back' }),
    entry(3, { outcome: 'refused', decision: 'settle_question', diagnosis: 'Refused settle_question on T-stuck',
      detail: 'settle_question: a security Question waits for the person' }),
    entry(4, { kind: 'waiting', outcome: 'performed', decision: 'leave_with_person',
      diagnosis: 'Left with you on T-stuck: Only you may merge pull request 41.', detail: 'leave_with_person: T-stuck stays with the person' }),
    ...Array.from({ length: 20 }, (_, i) => entry(i + 5)),
  ];
}

const digestRow = () => ({
  kind: 'digest', id: 'mend-digest:dev1:2026-12-01', task: null, title: 'Mend digest for Tue 1 Dec', since: now - 86400,
  reason: '2 mendings (1 diagnosed, 1 without a diagnosis); 1 repair performed. Filed T-filed.', workspace: 'default', project: null,
  digest: {
    day: '2026-12-01', counts: { mendings: 2, diagnosed: 1, undiagnosed: 1, performed: 1, refused: 0 }, more: 2,
    entries: [
      entry(1, { at: now - 86400, outcome: 'performed', diagnosis: 'Performed remove_blocker on T-stuck: T-byg45 is on dev' }),
      entry(2, { at: now - 90000, outcome: 'failed', diagnosis: 'ended without a diagnosis' }),
    ],
    filed: [{ id: 'T-filed', title: 'Blocker links outlive squash merges', status: 'backlog' }],
  },
});

/** /api/tasks over a small Board, the Mend log and Needs you; returns what was asked of it.
 * With `older`, the log's later pages answer only once it resolves.
 * `entries` is the live log array: tests may prepend after older pages have loaded. */
async function mockMend(page: Page, { refuse = '', older }: { refuse?: string; older?: Promise<void> } = {}) {
  const asked: { method: string; path: string; query: URLSearchParams }[] = [];
  const entries = log();
  let needs = [digestRow()];
  await page.route(/\/api\/tasks(\/.*)?(\?.*)?$/, async route => {
    const request = route.request();
    const url = new URL(request.url());
    asked.push({ method: request.method(), path: url.pathname, query: url.searchParams });
    const parts = url.pathname.split('/').slice(3);
    const list = tasks();
    if (parts[0] === 'board') {
      const columns = Object.fromEntries(['backlog', 'ready', 'in_progress', 'review', 'done', 'cancelled']
        .map(s => [s, list.filter(t => t.status === s)]));
      return route.fulfill({ json: { workspace: 'default', columns, total: list.length, autonomy: 'ready',
        options: { projects: ['shop'], tags: [], assignees: [], holders: [], features: [] } } });
    }
    if (parts[0] === 'mend-log') {
      const offset = Number(url.searchParams.get('offset') ?? 0);
      const limit = Number(url.searchParams.get('limit') ?? 20);
      if (offset > 0 && older) await older;
      const next = offset + limit < entries.length ? offset + limit : null;
      return route.fulfill({ json: { workspace: 'default', device: 'northrend', total: entries.length, offset,
        entries: entries.slice(offset, offset + limit), next } });
    }
    if (parts[0] === 'needs-you' && parts.length === 1) return route.fulfill({ json: { workspace: 'default', rows: needs } });
    if (parts[0] === 'needs-you' && parts[1] === 'dismiss') {
      const body = JSON.parse(request.postData() ?? '{}');
      const ids: string[] = body.rows ? body.rows.map((r: { id: string }) => r.id) : [body.id];
      needs = needs.filter(r => !ids.includes(r.id));
      return route.fulfill({ json: { dismissed: body.rows ? ids.length : true } });
    }
    const found = list.find(t => t.id === parts[0]);
    if (found && parts[1] === 'mend' && request.method() === 'POST') {
      if (refuse) return route.fulfill({ status: 403, json: { error: refuse } });
      return route.fulfill({ json: { run: { id: 'run1', task: found.id, client: 'claude-code', role: 'mend', started_at: now } } });
    }
    if (found && parts.length === 1) {
      return route.fulfill({ json: { task: found, history: [], related: {}, handoff: { previous_holder: null, last_checkpoint: null,
        checkpoints: [], branch: null, commit: null, files: [], conversation: null } } });
    }
    return route.fulfill({ status: 404, json: { error: 'Not here' } });
  });
  return { asked, entries };
}

async function noSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
}

for (const width of [1280, 390]) {
  test(`at ${width}px: Mend this task on the card and in the drawer starts a mending on this device`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    const { asked } = await mockMend(page);
    await page.goto('/agents/#board');

    await page.getByRole('button', { name: 'Move T-stuck' }).click();
    await page.getByRole('menu', { name: 'Move T-stuck' }).getByRole('menuitem', { name: 'Mend this task' }).click();
    await expect(page.getByText('Mending T-stuck on this device')).toBeVisible();
    await expect.poll(() => asked.filter(a => a.method === 'POST' && a.path === '/api/tasks/T-stuck/mend').length).toBe(1);

    await page.getByRole('button', { name: /^T-stuck: Unblock the remote agents/ }).click();
    const drawer = page.getByRole('dialog');
    await drawer.getByRole('button', { name: 'Mend this task' }).click();
    await expect.poll(() => asked.filter(a => a.method === 'POST' && a.path === '/api/tasks/T-stuck/mend').length).toBe(2);
    await noSidewaysScroll(page);
  });

  test(`at ${width}px: a refused mending says why, and a Cancelled task offers none`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    await mockMend(page, { refuse: 'Not started: a mending is already running (T-other, run r9): one at a time on this device' });
    await page.goto('/agents/?task=T-stuck#board');
    await page.getByRole('dialog').getByRole('button', { name: 'Mend this task' }).click();
    await expect(page.getByText('Mending not started')).toBeVisible();
    await expect(page.getByText('a mending is already running (T-other, run r9)')).toBeVisible();

    await page.goto('/agents/?task=T-gone1#board');
    await expect(page.getByRole('dialog').getByText('Old idea')).toBeVisible();
    await expect(page.getByRole('dialog').getByRole('button', { name: 'Mend this task' })).toHaveCount(0);
  });

  test(`at ${width}px: the Mend tab shows this device's log newest first, a page at a time`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    let release!: () => void;
    const { asked } = await mockMend(page, { older: new Promise<void>(done => { release = done; }) });
    await page.goto('/agents/#mend');
    await expect(agentsTab(page, 'Mend')).toHaveAttribute('aria-current', 'page');
    await expect(page.getByText('on northrend · 25 entries')).toBeVisible();
    const items = page.getByRole('list', { name: 'Mend log' }).locator(':scope > li');
    await expect(items).toHaveCount(20);
    await expect(items.first()).toContainText('Repair refused');
    await expect(items.first()).toContainText('T-byg45 has not reached dev');
    await expect(items.nth(1)).toContainText('Asked by you');
    await expect(items.nth(1)).toContainText('Filed');
    await expect(items.nth(1)).toContainText('Blocker links outlive squash merges · Backlog');
    await expect(items.nth(2)).toContainText('Decided for you');
    await expect(items.nth(3)).toContainText('Decision refused');
    await expect(items.nth(3)).toContainText('a security Question waits for the person');
    await expect(items.nth(4)).toContainText('Left with you');
    await expect(items.nth(4)).toContainText('Waited for you');
    await expect(items.nth(4)).toContainText('Only you may merge pull request 41.');
    // The next page loads as the end of the list scrolls into view, or with the button.
    const more = page.getByText('Showing 20 of 25');
    await expect(more).toBeVisible();
    await expect(page.getByRole('button', { name: /Load older entries|Loading/ })).toBeVisible();
    await more.scrollIntoViewIfNeeded();
    release();
    await expect(items).toHaveCount(25);
    await expect(page.getByText('That is every entry on this device.')).toBeVisible();
    expect(asked.filter(a => a.path === '/api/tasks/mend-log').map(a => a.query.get('offset'))).toContain('20');
    await noSidewaysScroll(page);
    // A Task in the log opens on the Board.
    await items.nth(1).getByRole('button', { name: 'T-filed' }).click();
    await expect(page).toHaveURL(/task=T-filed#board$/);
  });

  test(`at ${width}px: a new Mend log entry after older pages are loaded keeps every row`, async ({ page }) => {
    // Offset pagination: a poll that replaces the first page must not drop the
    // former twentieth row when the older page still starts after it.
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    let release!: () => void;
    const { asked, entries } = await mockMend(page, { older: new Promise<void>(done => { release = done; }) });
    await page.goto('/agents/#mend');
    const items = page.getByRole('list', { name: 'Mend log' }).locator(':scope > li');
    await expect(items).toHaveCount(20);
    const boundary = 'Diagnosis 19:';
    await expect(items.nth(19)).toContainText(boundary);
    await page.getByText('Showing 20 of 25').scrollIntoViewIfNeeded();
    release();
    await expect(items).toHaveCount(25);
    await expect(page.getByText('That is every entry on this device.')).toBeVisible();
    await expect(page.locator(`[data-mend="m19"]`)).toHaveCount(1);

    const before = asked.filter(a => a.path === '/api/tasks/mend-log' && a.query.get('offset') === '0').length;
    entries.unshift(entry(-1, {
      id: 'm-new', kind: 'asked', outcome: 'mended',
      diagnosis: 'Fresh ask after both pages loaded',
    }));
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect.poll(() => asked.filter(a => a.path === '/api/tasks/mend-log' && a.query.get('offset') === '0').length)
      .toBeGreaterThan(before);
    await expect(page.getByText('on northrend · 26 entries')).toBeVisible();
    await expect(items).toHaveCount(26);
    await expect(items.first()).toContainText('Fresh ask after both pages loaded');
    await expect(page.locator(`[data-mend="m19"]`)).toHaveCount(1);
    await expect(page.locator(`[data-mend="m20"]`)).toHaveCount(1);
    await expect(page.getByText('That is every entry on this device.')).toBeVisible();
  });

  test(`at ${width}px: the day's Mend digest is read in Needs you and ends when dismissed`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    const { asked } = await mockMend(page);
    await page.goto('/agents/#needs-you');
    const list = page.getByRole('list', { name: 'What needs you' });
    const digest = list.locator('li[data-entry="mend-digest:dev1:2026-12-01"]');
    await expect(digest).toContainText('Mend digest for Tue 1 Dec');
    await expect(digest).toContainText('2 mendings (1 diagnosed, 1 without a diagnosis); 1 repair performed.');
    const lines = digest.getByRole('list', { name: 'Mend digest for Tue 1 Dec' }).getByRole('listitem');
    await expect(lines).toHaveCount(2);
    await expect(lines.first()).toContainText('Repair performed');
    await expect(digest).toContainText('and 2 more entries');
    await expect(digest).toContainText('Blocker links outlive squash merges · Backlog');
    await expect(page.getByRole('group', { name: 'Reason' }).getByRole('button', { name: /Mend digests/ })).toBeVisible();
    await noSidewaysScroll(page);

    await digest.getByRole('button', { name: 'Open the Mend log' }).click();
    await expect(agentsTab(page, 'Mend')).toHaveAttribute('aria-current', 'page');
    await agentsTab(page, /Needs you/).click();
    await list.getByRole('button', { name: 'Dismiss: Mend digest for Tue 1 Dec' }).click();
    await expect(digest).toHaveCount(0);
    await expect.poll(() => asked.some(a => a.method === 'POST' && a.path === '/api/tasks/needs-you/dismiss')).toBe(true);
  });
}

test('the simple dashboard has no Mend tab, and its digest stays in Needs you', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  await mockMend(page);
  await page.goto('/agents/#needs-you');
  await expect(agentsTab(page, 'Mend')).toHaveCount(0);
  const digest = page.getByRole('list', { name: 'What needs you' }).locator('li[data-entry="mend-digest:dev1:2026-12-01"]');
  await expect(digest).toContainText('Blocker links outlive squash merges');
  await expect(digest.getByRole('button', { name: 'Open the Mend log' })).toHaveCount(0);
});
