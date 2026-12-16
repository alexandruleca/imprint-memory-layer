import { test, expect, type Page } from '@playwright/test';
import { agentsTab, base } from './ui-fixtures';
import { slack } from './slack';

// The Board tab of the Agents page (ADRs 0208-0212): the workspace's Tasks by
// status, moved by dragging or from a card's menu, filtered and grouped, and
// one Task's drawer. The API is a small in-memory Board that keeps its rules:
// Ready needs an acceptance criterion.

const now = Date.now() / 1000;
const STATUSES = ['backlog', 'ready', 'in_progress', 'review', 'done', 'cancelled'] as const;
type Status = (typeof STATUSES)[number];
type Task = Record<string, unknown> & { id: string; title: string; status: Status; project: string; tags: string[];
  acceptance: string[]; comments: { id: string; text: string; to: string[]; by: { kind: string }; at: number }[] };

function task(over: Partial<Task> & { id: string; title: string }): Task {
  return {
    kind: 'task', description: '', project: 'shop', status: 'backlog', priority: 'P2', position: null, acceptance: [], tags: [], assignees: [],
    feature: null, feature_title: null, blockers: [], open_blockers: [], tasks: [], blocking: [], blocked: null, holder: null,
    previous_holder: null, stalling: false, stale: false, worked_by: null, last_checkpoint: null, checkpoints: 0, comments: [],
    comment_count: 0, created_at: now - 3600, created_by: { kind: 'user', device: 'laptop' }, updated_at: now - 60, ended_at: null,
    status_at: now - 60, ...over,
  };
}

const holder = { session: 'conversation:c1', name: 'grimforge', client: 'claude-code', device: 'laptop', since: now - 1800, progress_at: now - 300 };

/** The /api/tasks routes over an in-memory Board; returns what was asked of it. */
async function mockBoard(page: Page, tasks: Task[], inbox: { comments?: unknown[]; review?: Task[] } = {}) {
  const asked: { method: string; path: string; body: Record<string, unknown> | null; query: URLSearchParams }[] = [];
  const respond = (route: Parameters<Parameters<Page['route']>[1]>[0]) => {
    const request = route.request();
    const url = new URL(request.url());
    const body = request.postData() ? JSON.parse(request.postData()!) : null;
    asked.push({ method: request.method(), path: url.pathname, body, query: url.searchParams });
    const parts = url.pathname.split('/').slice(3);  // after /api/tasks
    if (parts[0] === 'board') {
      // As the API: a Feature's status follows its Tasks, so it has no column (ADR 0242).
      const tag = url.searchParams.get('tag');
      const feature = url.searchParams.get('feature');
      const shown = tasks.filter(t => t.kind !== 'feature' && (!tag || t.tags.includes(tag)) && (!feature || t.feature === feature));
      const columns = Object.fromEntries(STATUSES.map(s => [s, shown.filter(t => t.status === s)]));
      return route.fulfill({ json: { workspace: 'default', columns, total: shown.length, autonomy: 'ready', options: {
        projects: [...new Set(tasks.map(t => t.project))], tags: [...new Set(tasks.flatMap(t => t.tags))], assignees: [], holders: ['grimforge'],
        features: tasks.filter(t => t.kind === 'feature').map(t => ({ id: t.id, title: t.title })) } } });
    }
    if (parts[0] === 'features') {
      const entries = tasks.filter(t => t.kind === 'feature').map(feature => {
        const members = tasks.filter(t => t.feature === feature.id);
        const live = members.filter(t => t.status !== 'cancelled');
        const count = (status: Status) => live.filter(t => t.status === status).length;
        return { feature, tasks: members, repositories: feature.reports, summary: { total: live.length, done: count('done'), cancelled: members.length - live.length,
          blocked: 0, stale: 0, counts: { backlog: count('backlog'), ready: count('ready'), in_progress: count('in_progress'),
            review: count('review'), done: count('done') }, finished_recently: count('done'), pace: 0, days_left: null } };
      });
      return route.fulfill({ json: { workspace: 'default', features: entries } });
    }
    if (parts[0] === 'inbox') return route.fulfill({ json: { comments: inbox.comments ?? [], review: inbox.review ?? [] } });
    if (parts[0] === 'progress') {
      const entry = (name: string, total: number, done: number, days_left: number | null) => ({ name, total, done, cancelled: 0, blocked: 0, stale: 0,
        counts: { backlog: 0, ready: total - done, in_progress: 0, review: 0, done }, finished_recently: done, pace: done / 14, days_left });
      return route.fulfill({ json: {
        projects: [entry('shop', 12, 7, 2.4), entry('site', 3, 1, null)],
        features: [{ ...entry('', 2, 1, null), id: 'T-feat1', title: 'Checkout redesign', project: 'shop' }],
      } });
    }
    if (parts.length === 0 && request.method() === 'POST') {
      const made = task({ id: 'T-new01', title: String(body.title), project: String(body.project), status: body.status ?? 'backlog',
        acceptance: body.acceptance ?? [], tags: body.tags ?? [], kind: body.kind ?? 'task', feature: body.feature ?? null,
        ...(body.platform !== undefined ? { platform: body.platform } : {}) });
      tasks.push(made);
      return route.fulfill({ json: { task: made } });
    }
    const found = tasks.find(t => t.id === parts[0]);
    if (!found) return route.fulfill({ status: 404, json: { error: `No task ${parts[0]}` } });
    if (parts.length === 1) {
      const waits = (t: Task) => (t.blockers as string[]).includes(found.id);
      const linked = tasks.filter(t => t.id !== found.id
        && (t.id === found.feature || t.feature === found.id || (found.blockers as string[]).includes(t.id) || waits(t)));
      return route.fulfill({ json: { task: { ...found, blocking: tasks.filter(waits).map(t => t.id) },
        history: [{ id: 'e1', kind: 'created', data: {}, hlc: '1', device: 'laptop', actor: 'user',
        session: null, agent: null, client: null, recorded_at: now - 3600 }], handoff: { previous_holder: null, last_checkpoint: null,
        checkpoints: [], branch: null, commit: null, files: [], conversation: null },
        related: Object.fromEntries(linked.map(t => [t.id, { title: t.title, status: t.status, priority: t.priority, project: t.project,
          stale: !!t.stale, blocked: !!t.blocked }])) } });
    }
    if (parts[1] === 'move') {
      if (found.kind === 'feature' && body.status !== 'cancelled' && found.status !== 'cancelled') {
        return route.fulfill({ status: 400, json: { error: `${found.id} is a Feature: its status follows its Tasks` } });
      }
      if (found.kind !== 'feature' && body.status === 'ready' && !found.acceptance.length) {
        return route.fulfill({ status: 400, json: { error: 'A task moves to ready only with at least one acceptance criterion' } });
      }
      found.status = body.status;
    }
    if (parts[1] === 'pickup') {  // as the API (ADR 0266): off the person, unblocked, Ready
      found.assignees = (found.assignees as string[]).filter(a => a !== 'user');
      found.blocked = null;
      if (found.status !== 'review') found.status = 'ready';
      return route.fulfill({ json: { task: found, read: 1 } });
    }
    if (parts[1] === 'edit') {
      if (body.project) found.project = body.project;
      if ('platform' in body) found.platform = body.platform;
    }
    if (parts[1] === 'link' && body.add_blockers) found.blockers = [...(found.blockers as string[]), ...body.add_blockers];
    if (parts[1] === 'comment') {
      found.comments = [...found.comments, { id: `c${found.comments.length}`, text: body.text, to: body.to, by: { kind: 'user' }, at: now }];
      found.comment_count = found.comments.length;
    }
    return route.fulfill({ json: { task: found } });
  };
  await page.route('**/api/tasks/**', respond);
  await page.route('**/api/tasks', respond);
  return asked;
}

const board = () => [
  task({ id: 'T-aaaa1', title: 'Fix the tax rounding', tags: ['cart'], acceptance: ['Totals include tax'], status: 'ready', priority: 'P1' }),
  task({ id: 'T-bbbb2', title: 'Rewrite the search box', project: 'site', tags: ['search'] }),
  task({ id: 'T-cccc3', title: 'Upload retries', status: 'in_progress', holder, comment_count: 2 }),
  task({ id: 'T-dddd4', title: 'Cache warmup', status: 'in_progress', stale: true, previous_holder: { ...holder, name: 'quill', client: 'codex' } }),
];

test('the Board tab opens from its address and lays Tasks out by status', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  // The fixture adds the dashboard secret to the fragment (ADR 0320): the page
  // takes it out of the address, keeps #board, and sends it with its API calls.
  const call = page.waitForRequest(request => new URL(request.url()).pathname.startsWith('/api/'));
  await page.goto('/agents/#board');
  expect((await call).headers()['x-imprint-dashboard']).toBe('test-dashboard-secret');
  await expect(page).toHaveURL(/\/agents\/#board$/);
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  for (const [status, count] of [['Backlog', 1], ['Ready', 1], ['In progress', 2], ['Review', 0]] as const) {
    await expect(page.getByRole('region', { name: `${status}, ${count} tasks` })).toBeVisible();
  }
  const working = page.locator('li[data-task="T-cccc3"]');
  await expect(working).toContainText('grimforge');
  await expect(page.getByRole('region', { name: 'Done, 0 tasks, folded' })).toBeVisible();
  await expect(page.locator('li[data-task="T-dddd4"]')).toContainText('Stale');
  await agentsTab(page, 'History').click();
  await expect(page).toHaveURL(/#history$/);
  // Addresses from before History had its name still open it.
  await page.goto('/agents/#sessions');
  await expect(agentsTab(page, 'History')).toHaveAttribute('aria-current', 'page');
});

test('a ready-to-go Refinement shows its scheduled move on the Board', async ({ page }) => {
  await base(page);
  const deadline = now + 3600;
  await mockBoard(page, [task({ id: 'T-ref01', title: 'Refined export', acceptance: ['Exports CSV'], ready_at: deadline })]);
  await page.goto('/agents/#board');

  const card = page.locator('[data-task="T-ref01"]');
  await expect(card).toContainText('Ready to go');
  await expect(card.locator('time')).toHaveAttribute('datetime', new Date(deadline * 1000).toISOString());
});

test('a Done Task shows landed or not landed on the card and in the drawer (ADR 0288)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const done = [
    task({ id: 'T-land1', title: 'Merged checkout', status: 'done', acceptance: ['ok'], ended_at: now - 100,
      landing: { landed: true, label: 'landed' } }),
    task({ id: 'T-land2', title: 'Waiting checkout', status: 'done', acceptance: ['ok'], ended_at: now - 100,
      landing: { landed: false, reason: 'waiting_for_your_merge', label: 'not landed: waiting for your merge',
        action: 'Merge it yourself into its base.', escalated: true,
        links: [{ label: 'Pull request', url: 'https://github.com/alex/shop/pull/84' }] } }),
  ];
  await mockBoard(page, done);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: /Show Done/ }).click();
  await expect(page.locator('li[data-task="T-land1"]')).toContainText('Landed');
  await expect(page.locator('li[data-task="T-land2"]')).toContainText('not landed: waiting for your merge');

  await page.locator('li[data-task="T-land2"]').getByRole('button', { name: /Open/ }).click();
  const drawer = page.getByRole('dialog');
  await expect(drawer.getByTestId('landing-status')).toContainText('not landed: waiting for your merge');
  await expect(drawer.getByRole('link', { name: 'Pull request' })).toHaveAttribute('href', 'https://github.com/alex/shop/pull/84');

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator('li[data-task="T-land2"]')).toBeVisible();
});

test('a new Task is created from the dialog and opens', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: 'New task' }).first().click();
  const dialog = page.getByRole('dialog', { name: 'New task' });
  await dialog.getByLabel('Title').fill('Add a coupon field');
  await dialog.getByLabel('Project').fill('shop');
  await dialog.getByRole('checkbox', { name: 'Ready for agents' }).click();
  await expect(dialog.getByText('Add at least one acceptance criterion first.')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Create task' })).toBeDisabled();
  await dialog.getByLabel('Acceptance criteria').fill('A valid coupon lowers the total');
  await dialog.getByRole('button', { name: 'Create task' }).click();
  await expect(page.getByRole('dialog', { name: /Add a coupon field/ })).toBeVisible();
  const created = asked.find(a => a.method === 'POST' && a.path === '/api/tasks');
  expect(created?.body).toMatchObject({ title: 'Add a coupon field', project: 'shop', status: 'ready', acceptance: ['A valid coupon lowers the total'] });
});

test('dragging moves a Task, and a move the Board refuses says why and stays put', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');
  const backlog = page.getByRole('region', { name: /^Backlog/ });
  const ready = page.getByRole('region', { name: /^Ready/ });
  const review = page.getByRole('region', { name: /^Review/ });
  await page.locator('li[data-task="T-bbbb2"]').dragTo(ready);
  await expect(page.getByText('T-bbbb2 stays in Backlog')).toBeVisible();
  await expect(page.getByText('at least one acceptance criterion')).toBeVisible();
  await expect(backlog.locator('li[data-task="T-bbbb2"]')).toBeVisible();
  await page.locator('li[data-task="T-aaaa1"]').dragTo(review);
  await expect(review.locator('li[data-task="T-aaaa1"]')).toBeVisible();
  expect(asked.filter(a => a.path.endsWith('/move')).map(a => a.body?.status)).toEqual(['ready', 'review']);
});

test('the card menu moves a Task without dragging', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: 'Move T-aaaa1' }).click();
  await page.getByRole('menuitem', { name: 'Review' }).click();
  await expect(page.getByRole('region', { name: /^Review/ }).locator('li[data-task="T-aaaa1"]')).toBeVisible();
  expect(asked.find(a => a.path === '/api/tasks/T-aaaa1/move')?.body).toEqual({ status: 'review' });
});

test('a late move refreshes the original Board after the filter changes', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await page.clock.setFixedTime(new Date()); // Return inside useCached's deduplication interval.
  const asked = await mockBoard(page, board());
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/tasks/T-aaaa1/move', async route => { await held; await route.fallback(); });
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: 'Move T-aaaa1' }).click();
  await page.getByRole('menuitem', { name: 'Review' }).click();
  await page.getByRole('button', { name: 'Filters' }).click();
  await page.getByRole('combobox', { name: 'Tag' }).click();
  await page.getByRole('option', { name: '#cart' }).click();
  await page.keyboard.press('Escape');
  const other = page.locator('li[data-task="T-bbbb2"]');
  await expect(other).toHaveCount(0);
  const reads = () => asked.filter(a => a.path === '/api/tasks/board');
  const before = reads().length;
  release();
  await expect.poll(() => reads().length).toBeGreaterThan(before);
  expect(reads().at(-1)?.query.get('tag')).toBeNull();
  await expect(other).toHaveCount(0);
  await page.getByRole('button', { name: 'Clear the tag filter' }).click();
  await expect(other).toBeVisible();
  expect(reads()).toHaveLength(before + 1);
});

test('filters and grouping survive a reload', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: 'Filters' }).click();
  await page.getByRole('combobox', { name: 'Tag' }).click();
  await page.getByRole('option', { name: '#cart' }).click();
  await page.keyboard.press('Escape');
  await expect(page.locator('li[data-task="T-bbbb2"]')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Filters, 1 on' })).toBeVisible();
  await expect(page.getByLabel('Filters on')).toContainText('Tag: cart');
  await page.getByRole('combobox', { name: 'Group by' }).click();
  await page.getByRole('option', { name: 'Group by project' }).click();
  await page.reload();
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('li[data-task="T-aaaa1"]')).toBeVisible();
  await expect(page.locator('li[data-task="T-bbbb2"]')).toHaveCount(0);
  await expect(page.getByRole('region', { name: /^Ready/ }).getByRole('heading', { name: 'shop' })).toBeVisible();
  await expect(page.getByLabel('Filters on')).toContainText('Tag: cart');
  expect(asked.filter(a => a.path === '/api/tasks/board').at(-1)?.query.get('tag')).toBe('cart');
});

test('the search filters the cards on screen as you type, without reloading the Board', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');
  await expect(page.locator('li[data-task="T-aaaa1"]')).toBeVisible();
  const before = asked.filter(a => a.path === '/api/tasks/board').length;
  const search = page.getByLabel('Find tasks by id, title, description, criteria or tag');
  await search.pressSequentially('upload', { delay: 40 });
  // Only the match stays, and the Board never fell back to its loading state.
  await expect(page.locator('li[data-task="T-cccc3"]')).toBeVisible();
  await expect(page.locator('li[data-task]')).toHaveCount(1);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  await search.fill('T-BBBB2');  // ids, any case
  await expect(page.locator('li[data-task]')).toHaveCount(1);
  await expect(page.locator('li[data-task="T-bbbb2"]')).toBeVisible();
  await search.fill('nothing like this');
  await expect(page.getByText('No tasks match.')).toBeVisible();
  // Typing asked the API nothing new: the search is not one of its filters.
  const boards = asked.filter(a => a.path === '/api/tasks/board');
  expect(boards.every(a => !a.query.has('text'))).toBe(true);
  expect(boards.length - before).toBeLessThanOrEqual(1);  // at most the Board's own 5-second refresh
  await expect.poll(() => page.evaluate(() => localStorage.getItem('imprint.board.view'))).toContain('nothing like this');
  await page.reload();  // The search is kept, as the other filters are.
  await expect(search).toHaveValue('nothing like this');
});

test("the drawer shows a Task and sends a comment to its holder's agent", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: /^T-cccc3: Upload retries/ }).click();
  const drawer = page.getByRole('dialog', { name: /Upload retries/ });
  await expect(drawer.getByText('grimforge (Claude Code)')).toBeVisible();
  await expect(drawer.getByText(/last progress/)).toBeVisible();
  await expect(drawer.getByRole('button', { name: /History/ })).toBeVisible();
  await expect(page).toHaveURL(/\?task=T-cccc3#board$/);
  await drawer.getByLabel('Comment', { exact: true }).fill('Use the new retry policy');
  await drawer.getByLabel('To').fill('grimforge');
  await drawer.getByRole('button', { name: 'Send' }).click();
  // In the comment list: for a moment after sending, the box still holds the same text.
  await expect(drawer.getByRole('listitem').getByText('Use the new retry policy')).toBeVisible();
  expect(asked.find(a => a.path === '/api/tasks/T-cccc3/comment')?.body).toEqual({ text: 'Use the new retry policy', to: ['grimforge'] });
});

test('simple mode shows the agents and the Board without session history, the Mend log and lease details', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  await mockBoard(page, board());
  await page.goto('/agents/');
  await expect(page.getByRole('navigation', { name: 'Forge pages' }).getByRole('link')).toHaveText(['Live', 'Needs you', 'Board', 'Features', 'Skills']);
  await expect(page.getByRole('heading', { name: 'Live', level: 1 })).toBeVisible();
  await expect(agentsTab(page, 'History')).toHaveCount(0);
  await expect(agentsTab(page, 'Live')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('note')).toHaveCount(0);
  await page.goto('/agents/?task=T-cccc3');
  const drawer = page.getByRole('dialog', { name: /Upload retries/ });
  await expect(drawer.getByText('grimforge (Claude Code)')).toBeVisible();
  await expect(drawer.getByText(/last progress/)).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: /History/ })).toHaveCount(0);
});

test('a comment addressed to the user is told on any page', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board(), { comments: [{ id: 'c9', task: 'T-cccc3', title: 'Upload retries', text: 'Which bucket should I use?',
    to: ['user'], by: { kind: 'agent', name: 'grimforge', client: 'claude-code' }, at: now - 10 }] });
  await page.goto('/');
  await expect(page.getByText('grimforge (Claude Code) on T-cccc3')).toBeVisible();
  await expect(page.getByText('Which bucket should I use?')).toBeVisible();
});

test('the Board fits a phone without scrolling the page sideways', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  await page.goto('/agents/#board');
  await expect(page.locator('li[data-task="T-aaaa1"]')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

test('what needs the user is counted and shows only those Tasks', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [...board(), task({ id: 'T-eeee5', title: 'Order emails', status: 'review' })]);
  await page.goto('/agents/#board');
  const needs = page.getByRole('group', { name: 'What needs you' });
  await expect(needs.getByRole('button', { name: '1 to review' })).toBeVisible();
  await needs.getByRole('button', { name: '1 stale' }).click();
  await expect(page.locator('li[data-task="T-dddd4"]')).toBeVisible();
  await expect(page.locator('li[data-task="T-cccc3"]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Show every task' }).click();
  await expect(page.locator('li[data-task="T-cccc3"]')).toBeVisible();
});

test('a long column scrolls on its own, its header in view', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await page.setViewportSize({ width: 1280, height: 800 });
  const many = Array.from({ length: 30 }, (_, i) => task({ id: `T-r${String(i).padStart(4, '0')}`, title: `Ready task ${i}`, status: 'ready', acceptance: ['works'] }));
  await mockBoard(page, many);
  await page.goto('/agents/#board');
  const ready = page.getByRole('region', { name: 'Ready, 30 tasks' });
  await expect(ready.locator('li[data-task]')).toHaveCount(30);
  const body = ready.locator('[data-column-body]');
  const sizes = await body.evaluate((el) => ({ scroll: el.scrollHeight, client: el.clientHeight }));
  expect(sizes.scroll).toBeGreaterThan(sizes.client);
  expect((await ready.boundingBox())!.height).toBeLessThanOrEqual(800);
  const heading = ready.getByRole('heading', { name: 'Ready' });
  const before = (await heading.boundingBox())!.y;
  const last = (await ready.locator('li[data-task="T-r0029"]').boundingBox())!.y;
  await body.evaluate((el) => el.scrollTo(0, el.scrollHeight));
  await expect.poll(async () => (await ready.locator('li[data-task="T-r0029"]').boundingBox())!.y).toBeLessThan(last);
  expect((await heading.boundingBox())!.y).toBe(before);  // the header stays while the cards scroll
});

test('Done and Cancelled unfold, and stay unfolded after a reload', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [...board(), task({ id: 'T-ffff6', title: 'Shipped thing', status: 'done', ended_at: now - 60 })]);
  await page.goto('/agents/#board');
  await page.getByRole('button', { name: 'Show Done, 1 tasks' }).click();
  await expect(page.locator('li[data-task="T-ffff6"]')).toBeVisible();
  await page.reload();
  await expect(page.locator('li[data-task="T-ffff6"]')).toBeVisible();
  await page.getByRole('button', { name: 'Fold Done' }).click();
  await expect(page.locator('li[data-task="T-ffff6"]')).toHaveCount(0);
});

test('Backlog starts open, folds away, and stays folded after a reload', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  await page.goto('/agents/#board');
  await expect(page.locator('li[data-task="T-bbbb2"]')).toBeVisible();  // a Backlog task
  await page.getByRole('button', { name: 'Fold Backlog' }).click();
  await expect(page.locator('li[data-task="T-bbbb2"]')).toHaveCount(0);
  await expect(page.getByRole('region', { name: /^Backlog, \d+ tasks, folded$/ })).toBeVisible();
  await page.reload();
  await expect(page.locator('li[data-task="T-bbbb2"]')).toHaveCount(0);
  await page.getByRole('button', { name: /^Show Backlog/ }).click();
  await expect(page.locator('li[data-task="T-bbbb2"]')).toBeVisible();
});

test("the drawer says a Feature and its Tasks are taken only when asked (ADR 0219)", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [
    ...board(),
    task({ id: 'T-feat1', title: 'Checkout redesign', kind: 'feature', status: 'ready', tasks: ['T-part1'], progress: { done: 0, total: 1 } }),
    task({ id: 'T-part1', title: 'Cart page', status: 'ready', acceptance: ['x'], feature: 'T-feat1', feature_title: 'Checkout redesign' }),
  ]);
  const hints: [string, RegExp, string][] = [
    ['T-aaaa1', /Fix the tax rounding/, 'None: any agent may take it.'],
    ['T-part1', /Cart page/, 'Agents take it when you ask for its Feature, never unasked.'],
    ['T-feat1', /Checkout redesign/, "Agents work this Feature's tasks when you ask for it, never unasked."],
  ];
  for (const [id, title, hint] of hints) {
    await page.goto(`/agents/?task=${id}#board`);
    await expect(page.getByRole('dialog', { name: title }).getByText(hint)).toBeVisible();
  }
  await page.goto('/agents/#board');
  await expect(page.getByRole('combobox', { name: /Agents take unasked/ })).toContainText('Standalone Ready and Stale tasks');
});

test("a Feature has no card on the Board, and Progress says how long is left", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [...board(), task({ id: 'T-feat1', title: 'Checkout redesign', kind: 'feature', tasks: ['T-aaaa1', 'T-bbbb2'], progress: { done: 1, total: 2 } })]);
  await page.goto('/agents/#board');
  await expect(page.locator('li[data-task="T-aaaa1"]')).toBeVisible();
  await expect(page.locator('li[data-task="T-feat1"]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Progress' }).click();
  const panel = page.getByRole('dialog', { name: 'Progress' });
  await expect(panel.getByRole('progressbar', { name: 'shop: 7 of 12 done' })).toBeVisible();
  await expect(panel.getByText('About 3 days left')).toBeVisible();
  await expect(panel.getByText('Not enough finished work to estimate yet').first()).toBeVisible();
  await expect(panel.getByText('Checkout redesign · shop')).toBeVisible();
});

test('a card copies its id without opening, and its menu copies a link to it', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  await page.goto('/agents/#board');
  await page.locator('li[data-task="T-aaaa1"]').getByRole('button', { name: 'Copy T-aaaa1' }).click();
  await expect(page.getByText('Copied T-aaaa1')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('T-aaaa1');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Move T-aaaa1' }).click();
  await page.getByRole('menuitem', { name: 'Copy link' }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/\/agents\/\?task=T-aaaa1#board$/);
});

test('the drawer links a Task to its Feature, the Feature\'s Tasks and what waits on what, and goes back', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, [
    ...board(),
    task({ id: 'T-feat1', title: 'Checkout redesign', kind: 'feature', status: 'in_progress', tasks: ['T-part1', 'T-part2'],
      progress: { done: 1, working: 0, total: 2 }, description: 'Start with T-part1, then the summary.' }),
    task({ id: 'T-part1', title: 'Cart page', status: 'done', feature: 'T-feat1', feature_title: 'Checkout redesign' }),
    task({ id: 'T-part2', title: 'Summary page', feature: 'T-feat1', feature_title: 'Checkout redesign', blockers: ['T-part1'] }),
  ]);
  await page.goto('/agents/#board');
  // The card's Feature line opens the Feature.
  await page.locator('li[data-task="T-part2"]').getByRole('button', { name: 'Checkout redesign' }).click();
  const feature = page.getByRole('dialog', { name: /Checkout redesign/ });
  await expect(feature.getByRole('heading', { name: 'Tasks in this Feature (2)' })).toBeVisible();
  await expect(feature.getByRole('button', { name: 'T-part1: Cart page, Done. Open' })).toBeVisible();
  // An id in the description opens that Task; Back returns.
  await feature.getByRole('button', { name: 'T-part1', exact: true }).click();
  const cart = page.getByRole('dialog', { name: /Cart page/ });
  await expect(cart.getByRole('heading', { name: 'Waiting on it' })).toBeVisible();
  await cart.getByRole('button', { name: 'T-part2: Summary page, Backlog. Open' }).click();
  const summary = page.getByRole('dialog', { name: /Summary page/ });
  await expect(summary.getByRole('heading', { name: 'Waits on' })).toBeVisible();
  await expect(page).toHaveURL(/\?task=T-part2#board$/);
  await summary.getByRole('button', { name: 'Back to T-part1' }).click();
  await page.getByRole('dialog', { name: /Cart page/ }).getByRole('button', { name: 'Back to T-feat1' }).click();
  await expect(page.getByRole('dialog', { name: /Checkout redesign/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Back to/ })).toHaveCount(0);
  // A Task it waits on is added by id.
  await page.goto('/agents/?task=T-bbbb2#board');
  const search = page.getByRole('dialog', { name: /Rewrite the search box/ });
  await search.getByRole('button', { name: 'Add a task it waits on' }).click();
  await search.getByLabel('Task it waits on').fill('T-aaaa1');
  await search.getByRole('button', { name: 'Add', exact: true }).click();
  expect(asked.find(a => a.path === '/api/tasks/T-bbbb2/link')?.body).toEqual({ add_blockers: ['T-aaaa1'] });
  await expect(search.getByRole('button', { name: 'T-aaaa1: Fix the tax rounding, Ready. Open' })).toBeVisible();
});

test('the drawer moves a Task to another project, a known one or a new one', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/?task=T-aaaa1#board');
  const drawer = page.getByRole('dialog', { name: /Fix the tax rounding/ });
  await drawer.getByRole('combobox', { name: 'Project' }).click();
  await page.getByRole('option', { name: 'site' }).click();
  await drawer.getByRole('combobox', { name: 'Project' }).click();
  await page.getByRole('option', { name: 'Another project…' }).click();
  await drawer.getByLabel('Project name').fill('checkout');
  await drawer.getByRole('button', { name: 'Save' }).click();
  expect(asked.filter(a => a.path === '/api/tasks/T-aaaa1/edit').map(a => a.body)).toEqual([{ project: 'site' }, { project: 'checkout' }]);
});

test("in the desktop app a Task alert opens the Agents window; that window alone has only the page's tabs and tells nothing twice (ADR 0232)", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await page.addInitScript(() => {
    const opened: string[] = [];
    Object.assign(window, { __opened: opened, electronAPI: { isElectron: true, platform: 'linux', close: () => opened.push('close'), quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {}, openAgents: (task: string) => opened.push(task) } });
  });
  await mockBoard(page, board(), { comments: [{ id: 'c9', task: 'T-cccc3', title: 'Upload retries', text: 'Which bucket should I use?',
    to: ['user'], by: { kind: 'agent', name: 'grimforge', client: 'claude-code' }, at: now - 10 }] });
  await page.goto('/');
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
  await page.getByRole('button', { name: 'Open', exact: true }).click();
  expect(await page.evaluate(() => (window as unknown as { __opened: string[] }).__opened)).toEqual(['T-cccc3']);
  await page.goto('/agents/?window=agents#board');
  await expect(page.locator('li[data-task="T-cccc3"]')).toBeVisible();
  await expect(page.getByRole('navigation', { name: 'Main' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Echo', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Settings and system' })).toHaveCount(0);
  await expect(page.getByRole('navigation', { name: 'Agents', exact: true }).getByRole('link')).toHaveText(['Live', 'Needs you', 'Board', 'Features', 'History', 'Mend']);
  await agentsTab(page, 'Features').click();
  await expect(page).toHaveURL(/\?window=agents#features$/);
  await expect(page.getByRole('navigation', { name: 'Main' })).toHaveCount(0);
  await expect(page.getByText('Which bucket should I use?')).toHaveCount(0);
  // Its window buttons close this window, not the dashboard.
  await page.getByRole('button', { name: 'Close the Agents window' }).click();
  expect(await page.evaluate(() => (window as unknown as { __opened: string[] }).__opened)).toContain('close');
});

// The Features tab (ADR 0242): Features apart from the Board's columns, each
// with its progress, what of it waits, and its Tasks in working order.
const planned = () => [
  ...board(),
  task({ id: 'T-feat1', title: 'Checkout redesign', kind: 'feature', status: 'in_progress', priority: 'P1',
    tasks: ['T-part1', 'T-part2', 'T-part3'], progress: { done: 1, working: 1, total: 3 } }),
  task({ id: 'T-part1', title: 'Cart page', status: 'done', feature: 'T-feat1', feature_title: 'Checkout redesign', ended_at: now - 600 }),
  task({ id: 'T-part2', title: 'Summary page', status: 'review', feature: 'T-feat1', feature_title: 'Checkout redesign',
    acceptance: ['x'], blockers: ['T-part1'] }),
  task({ id: 'T-part3', title: 'Receipt email', feature: 'T-feat1', feature_title: 'Checkout redesign',
    blockers: ['T-part2'], open_blockers: ['T-part2'] }),
  task({ id: 'T-feat2', title: 'Old search', kind: 'feature', status: 'done', tasks: ['T-old01'], ended_at: now - 86400,
    progress: { done: 1, working: 0, total: 1 } }),
  task({ id: 'T-old01', title: 'Index the catalogue', status: 'done', feature: 'T-feat2', feature_title: 'Old search', ended_at: now - 86400 }),
];

test('the Features tab lists each Feature with its progress, what waits, and its Tasks in working order', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, planned());
  await page.goto('/agents/#features');
  await expect(agentsTab(page, 'Features')).toHaveAttribute('aria-current', 'page');
  const open = page.getByRole('list', { name: 'Open Features' });
  const checkout = open.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'Checkout redesign' }) });
  await expect(checkout).toContainText('In progress');
  await expect(checkout).toContainText('1 of 3 done · 1 in progress');
  await expect(checkout.getByRole('progressbar', { name: 'Checkout redesign: 1 of 3 done' })).toBeVisible();
  await expect(checkout).toContainText('1 to review');
  // Unfolded while few are open: its Tasks in the order the API gives, with what each waits on.
  const steps = checkout.getByRole('list', { name: 'Tasks of Checkout redesign, in working order' });
  await expect(steps.getByRole('button')).toHaveText([/T-part1.*Cart page/, /T-part2.*Summary page/, /T-part3.*Receipt email.*waits on T-part2/]);
  // Finished Features fold away.
  await expect(page.getByRole('heading', { name: 'Old search' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Finished (1)' }).click();
  await expect(page.getByRole('heading', { name: 'Old search' })).toBeVisible();
  // A Task opens its drawer here; Show on Board filters the Board to the Feature.
  await steps.getByRole('button', { name: 'T-part2: Summary page, Review. Open' }).click();
  await expect(page.getByRole('dialog', { name: /Summary page/ })).toBeVisible();
  await expect(page).toHaveURL(/\?task=T-part2#features$/);
  await page.keyboard.press('Escape');
  await checkout.getByRole('button', { name: 'Show the tasks of Checkout redesign on the Board' }).click();
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByLabel('Filters on')).toContainText('Feature: Checkout redesign');
  await expect(page.locator('li[data-task="T-part2"]')).toBeVisible();
  await expect(page.locator('li[data-task="T-aaaa1"]')).toHaveCount(0);
});

test("a Feature's drawer says its status follows its Tasks, and offers Cancel and Reopen", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, planned());
  await page.goto('/agents/?task=T-feat1#features');
  const drawer = page.getByRole('dialog', { name: /Checkout redesign/ });
  await expect(drawer.getByTestId('feature-status')).toHaveText('In progress · follows its tasks');
  await expect(drawer.getByRole('combobox', { name: 'Status' })).toHaveCount(0);
  await expect(drawer.getByText('A Feature is Done once every task of it that was not cancelled is Done.')).toBeVisible();
  await drawer.getByRole('button', { name: 'Cancel Feature' }).click();
  expect(asked.find(a => a.path === '/api/tasks/T-feat1/move')?.body).toEqual({ status: 'cancelled' });
  await expect(drawer.getByTestId('feature-status')).toHaveText('Cancelled · set by hand');
  await drawer.getByRole('button', { name: 'Reopen Feature' }).click();
  expect(asked.filter(a => a.path === '/api/tasks/T-feat1/move').at(-1)?.body).toEqual({ status: 'backlog' });
});

test('New Feature creates a Feature, and a Task is added to it from its row', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, planned());
  await page.goto('/agents/#features');
  await page.getByRole('button', { name: 'New Feature' }).click();
  const dialog = page.getByRole('dialog', { name: 'New Feature' });
  await expect(dialog.getByLabel('Ready for agents')).toHaveCount(0);
  await dialog.getByLabel('Title').fill('Resumable uploads');
  await dialog.getByLabel('Project').fill('shop');
  await dialog.getByRole('button', { name: 'Create Feature' }).click();
  const made = asked.find(a => a.method === 'POST' && a.path === '/api/tasks');
  expect(made?.body).toMatchObject({ title: 'Resumable uploads', project: 'shop', kind: 'feature' });
  expect(made?.body).not.toHaveProperty('status');
  await expect(page.getByRole('dialog', { name: /Resumable uploads/ })).toBeVisible();
  await page.keyboard.press('Escape');
  const empty = page.getByRole('list', { name: 'Open Features' }).getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: 'Resumable uploads' }) });
  await expect(empty).toContainText('No tasks yet');
  await empty.getByRole('button', { name: 'add one' }).click();
  const adding = page.getByRole('dialog', { name: 'New task' });
  await expect(adding.getByRole('combobox', { name: 'Feature' })).toContainText('Resumable uploads');
});

test('the Features tab filters by project and remembers it', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [...planned(), task({ id: 'T-feat3', title: 'Site search', kind: 'feature', project: 'site', tasks: [],
    progress: { done: 0, working: 0, total: 0 } })]);
  await page.goto('/agents/#features');
  const open = page.getByRole('list', { name: 'Open Features' });
  await expect(open.getByRole('heading', { name: 'Site search' })).toBeVisible();
  await expect(open.getByRole('heading', { name: 'Checkout redesign' })).toBeVisible();
  await page.getByRole('combobox', { name: 'Project' }).click();
  await page.getByRole('option', { name: 'site' }).click();
  await expect(open.getByRole('heading', { name: 'Site search' })).toBeVisible();
  await expect(open.getByRole('heading', { name: 'Checkout redesign' })).toHaveCount(0);
  await expect(page.getByText(/1 open in site/)).toBeVisible();
  await page.reload();
  await expect(page.getByRole('combobox', { name: 'Project' })).toContainText('site');
  await expect(page.getByRole('list', { name: 'Open Features' }).getByRole('heading', { name: 'Checkout redesign' })).toHaveCount(0);
});

test('the drawer hands a Task waiting for the person back to agents (ADR 0266)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, [...board(), task({ id: 'T-mine1', title: 'Pick the tax table', status: 'ready',
    acceptance: ['The table is chosen'], assignees: ['user'], blocked: { reason: 'Which table?', by: { kind: 'agent', name: 'anvil' }, at: now } })]);
  await page.goto('/agents/?task=T-mine1#board');
  const drawer = page.getByRole('dialog', { name: /Pick the tax table/ });
  await expect(drawer).toContainText('Ready for pickup takes you off it, clears the block, moves it to Ready');
  await drawer.getByRole('button', { name: 'Ready for pickup' }).click();
  expect(asked.some(a => a.method === 'POST' && a.path === '/api/tasks/T-mine1/pickup')).toBe(true);
  await expect(page.getByText('T-mine1 is ready for pickup')).toBeVisible();
  await expect(drawer.getByRole('button', { name: 'Ready for pickup' })).toHaveCount(0);
});

/** A device's Dispatcher as GET /api/tasks/dispatch answers; PUTs change it and are recorded. */
async function mockDispatch(page: Page, over: Record<string, unknown> = {}) {
  const changes: Record<string, unknown>[] = [];
  const dispatch: Record<string, unknown> & { roles: string[]; role_clients: Record<string, string> } = {
    workspace: 'default', on: false, server: true, autonomy: 'ready', running: [], recent: [], roles: [],
    refine: false, held: null, next: [], devices: [], keep: false, role_clients: {}, limits: { today: 12, daily: 200, concurrency: 3 },
    clients: [{ client: 'cursor', label: 'Cursor CLI', available: true, allowed: true,
      version: '1.0', reason: null, default: false, where: null }], ...over };
  await page.route('**/api/tasks/dispatch**', route => {
    if (route.request().method() === 'PUT') {
      const body = JSON.parse(route.request().postData() ?? '{}');
      changes.push(body);
      dispatch.roles = body.roles ?? dispatch.roles;
      dispatch.on = dispatch.roles.length > 0;
      dispatch.keep = body.keep ?? dispatch.keep;
      dispatch.mend_decides = body.mend_decides ?? dispatch.mend_decides;
      dispatch.role_clients = { ...dispatch.role_clients, ...body.role_clients };
    }
    return route.fulfill({ json: dispatch });
  });
  return changes;
}

test('the Dispatcher strip is one line whose role toggles switch roles, and opens into each role with its client', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const changes = await mockDispatch(page);
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  // Folded: the roles are toggle buttons, each named once by its label.
  const pills = strip.getByRole('group', { name: 'Roles on this device' });
  for (const name of ['Mend', 'Review', 'Work', 'Refine Backlog', 'Land']) {
    await expect(pills.getByRole('button', { name, exact: true })).toHaveAttribute('aria-pressed', 'false');
  }
  await expect(strip).toContainText('Off. Switch on a role');
  await expect(strip).toContainText('12/200 today');
  await pills.getByRole('button', { name: 'Land', exact: true }).click();
  await expect.poll(() => changes.length).toBe(1);
  expect(changes[0]).toMatchObject({ roles: ['land'] });
  await expect(pills.getByRole('button', { name: 'Land', exact: true })).toHaveAttribute('aria-pressed', 'true');

  // Open: a switch per role, with its client, and Keep to this device (ADR 0272).
  await strip.getByRole('button', { name: 'More' }).click();
  const switches = ['Mend', 'Review', 'Work', 'Refine Backlog', 'Land', 'Keep to this device'];
  await expect(strip.getByRole('switch')).toHaveCount(switches.length);
  for (const name of switches) {
    await expect(strip.getByRole('switch', { name, exact: true })).toHaveAccessibleName(name);
  }
  await expect(strip.getByRole('switch', { name: 'Land', exact: true })).toBeChecked();
  await expect(strip.getByRole('switch', { name: 'Work', exact: true })).not.toBeChecked();
  const keep = strip.getByRole('switch', { name: 'Keep to this device', exact: true });
  await keep.click();
  await expect.poll(() => changes.length).toBe(2);
  expect(changes[1]).toEqual({ keep: true });
  await expect(keep).toBeChecked();
  const landClient = strip.getByRole('combobox', { name: 'Client for Land' });
  await expect(landClient).toHaveText('Any client');
  await landClient.click();
  await page.getByRole('option', { name: 'Cursor CLI' }).click();
  await expect.poll(() => changes.length).toBe(3);
  expect(changes[2]).toEqual({ role_clients: { land: 'cursor' } });
  await expect(landClient).toHaveText('Cursor CLI');
  await strip.getByRole('switch', { name: 'Work', exact: true }).click();
  await expect.poll(() => changes.length).toBe(4);
  expect(changes[3]).toMatchObject({ roles: ['land', 'work'] });

  // The browser remembers it open, until Less folds it again.
  await page.reload();
  await expect(strip.getByRole('switch', { name: 'Land', exact: true })).toBeChecked();
  await strip.getByRole('button', { name: 'Less' }).click();
  await expect(strip.getByRole('switch')).toHaveCount(0);
  await expect(pills.getByRole('button', { name: 'Work', exact: true })).toHaveAttribute('aria-pressed', 'true');
});

test('Mend has a switch to decide for the person, off until they tick it (ADR 0490)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const changes = await mockDispatch(page, { mend_decides: false });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  await strip.getByRole('button', { name: 'More' }).click();
  // With Mend off there is nothing to switch.
  const mend = strip.getByRole('switch', { name: 'Mend', exact: true });
  const decides = strip.getByRole('checkbox', { name: /Decides for you/ });
  await expect(mend).not.toBeChecked();
  await expect(decides).toHaveCount(0);
  await mend.click();
  await expect(decides).not.toBeChecked();
  await decides.click();
  await expect.poll(() => changes.length).toBe(2);
  expect(changes[1]).toEqual({ mend_decides: true });
  await expect(decides).toBeChecked();
  await decides.click();
  await expect.poll(() => changes.length).toBe(3);
  expect(changes[2]).toEqual({ mend_decides: false });
  await expect(decides).not.toBeChecked();
});

/** The strip's status requests, method and address, in order. */
async function recordDispatchReads(page: Page) {
  const asked: string[] = [];
  await page.route(/\/api\/tasks\/dispatch(\/refresh)?(\?.*)?$/, route => {
    const url = new URL(route.request().url());
    asked.push(`${route.request().method()} ${url.pathname}${url.search}`);
    return route.fallback();
  });
  return asked;
}

test('the strip checks the clients with the person\'s POST when it opens (ADR 0367)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  await mockDispatch(page);
  const asked = await recordDispatchReads(page);
  await page.goto('/agents/#board');
  await expect(page.getByRole('region', { name: 'Dispatcher', exact: true })).toContainText('12/200 today');
  expect(asked[0]).toBe('POST /api/tasks/dispatch/refresh');
  await expect.poll(() => asked.length, { timeout: slack(10_000) }).toBeGreaterThan(1);  // then the strip's poll reads
  expect(asked.slice(1)).toEqual(asked.slice(1).map(() => 'GET /api/tasks/dispatch'));
});

test('a page that can only read shows the strip from the clients\' last check (ADR 0367)', async ({ page }) => {
  await base(page);  // opened without the launch secret
  await mockBoard(page, board());
  await mockDispatch(page);
  const asked = await recordDispatchReads(page);
  await page.goto('/agents/#board');
  await expect(page.getByRole('region', { name: 'Dispatcher', exact: true })).toContainText('12/200 today');
  expect(asked).toEqual(asked.map(() => 'GET /api/tasks/dispatch'));
  expect(asked.length).toBeGreaterThan(0);
});

test('a role switch shows at once from its answer while the whole status is slow (ADR 0337)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const dispatch: Record<string, unknown> & { roles: string[] } = {
    workspace: 'default', on: false, server: true, autonomy: 'ready', running: [], recent: [], roles: [],
    refine: false, held: null, next: [], devices: [], keep: false, role_clients: {}, limits: { today: 12, daily: 200, concurrency: 3 },
    clients: [] };
  const changes: Record<string, unknown>[] = [];
  await page.route('**/api/tasks/dispatch**', async route => {
    if (route.request().method() === 'PUT') {
      const body = JSON.parse(route.request().postData() ?? '{}');
      changes.push(body);
      dispatch.roles = body.roles ?? dispatch.roles;
      dispatch.on = dispatch.roles.length > 0;
      // The switch answers with its own state only.
      return route.fulfill({ json: { workspace: 'default', on: dispatch.on, roles: dispatch.roles, refine: false,
        role_clients: {}, keep: false, keeping: [], stopgaps: [] } });
    }
    // Once switched, the whole status takes seconds, as on a busy Windows device.
    if (changes.length) await new Promise(resolve => setTimeout(resolve, slack(8000)));
    return route.fulfill({ json: dispatch }).catch(() => {});
  });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  const mend = strip.getByRole('group', { name: 'Roles on this device' }).getByRole('button', { name: 'Mend', exact: true });
  await expect(mend).toHaveAttribute('aria-pressed', 'false');
  await mend.click();
  await expect(mend).toHaveAttribute('aria-pressed', 'true', { timeout: slack(2000) });
  await expect(mend).toBeEnabled({ timeout: slack(2000) });
  expect(changes).toEqual([{ roles: ['mend'] }]);
  // The rest of the status stays shown until the new one comes.
  await expect(strip).toContainText('12/200 today');
});

test('the Dispatcher strip marks a role switch as a temporary stopgap and shows its condition (ADR 0331)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const changes = await mockDispatch(page, { roles: ['work', 'land'], stopgaps: [{ role: 'review', previous: 'on', current: 'off',
    until_kind: 'date', until_value: '2026-12-24', condition: 'until 2026-12-24' }] });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  await strip.getByRole('button', { name: 'More' }).click();
  await expect(strip).toContainText('Stopgap: back on until 2026-12-24');

  // Ticked without a condition, the switch is refused before it reaches the server.
  const temporary = strip.getByRole('checkbox', { name: 'Mark the next switch as a temporary stopgap' });
  await temporary.click();
  await strip.getByRole('switch', { name: 'Land', exact: true }).click();
  await expect(page.getByText('Give the tasks or the date that end the stopgap.')).toBeVisible();
  expect(changes).toHaveLength(0);

  await strip.getByRole('textbox', { name: 'Restore when the installed release carries these tasks' }).fill('T-99bj7,T-28cja');
  await strip.getByRole('switch', { name: 'Land', exact: true }).click();
  await expect.poll(() => changes.length).toBe(1);
  expect(changes[0]).toEqual({ roles: ['work'], until_tasks: 'T-99bj7,T-28cja' });
  // The box clears after the switch: the next one is permanent again.
  await expect(temporary).not.toBeChecked();
  await strip.getByRole('switch', { name: 'Land', exact: true }).click();
  await expect.poll(() => changes.length).toBe(2);
  expect(changes[1]).toEqual({ roles: ['work', 'land'] });
});

test('the Dispatcher strip shows one workspace claim hold, only while a role is on (ADR 0352)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const changes = await mockDispatch(page, { claim_hold: 'Bedrock paused the pairing, so it cannot receive Board changes' });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  // Every role off: a backup device shows no standing amber for the hold (T-dam8y).
  await expect(strip).toContainText('Off. Switch on a role');
  await expect(strip.getByRole('button', { name: /need a look/ })).toHaveCount(0);
  await strip.getByRole('group', { name: 'Roles on this device' }).getByRole('button', { name: 'Work', exact: true }).click();
  await expect.poll(() => changes.length).toBe(1);
  await strip.getByRole('button', { name: '1 need a look' }).click();
  await expect(strip.getByText('Dispatched claims on hold · Bedrock paused the pairing, so it cannot receive Board changes')).toHaveCount(1);
});

test('the Dispatcher strip shows this device\'s gh calls and the GitHub budget left, and what the gate holds (ADR 0326)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const reset = Math.floor(Date.now() / 1000) + 1200;
  const note = 'Optional GitHub polling waits until 11:00: 800 of 5000 GraphQL left, under the 20% floor (dispatch.github.floor).';
  await mockDispatch(page, { github: { calls: 42, by_kind: { core: 30, graphql: 12 }, deferred: 3, floor: 20, stops: [],
    budget: { core: { limit: 5000, remaining: 4321, reset, read_at: reset - 1800 },
      graphql: { limit: 5000, remaining: 800, reset, read_at: reset - 1800 } }, notes: [note] } });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  await expect(strip.getByRole('button', { name: /1 need a look/ })).toBeVisible();
  await strip.getByRole('button', { name: 'More' }).click();
  const usage = strip.getByTestId('github-usage');
  await expect(usage).toContainText('GitHub 42/h');
  await expect(usage).toContainText('REST 4,321');
  await expect(usage).toContainText('GraphQL 800');
  await expect(usage).toHaveAttribute('title', /42 gh calls from this device in the last hour \(3 held by the gate\)/);
  await expect(usage).toHaveAttribute('title', /REST 4,321 of 5,000 until/);
  await expect(strip.getByRole('list', { name: 'GitHub budget' })).toHaveText(note);
});

test('the Dispatcher strip shows a running session with Stop, and groups alike symptoms with their Tasks as chips', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const notLanded = (task: string, cause: string, action: string) => ({ kind: 'not_landed', id: `symptom:not_landed:${task}`, task,
    title: `Task ${task}`, facts: `Done but not landed for 2+ hours: ${cause}. ${action}`, reason: '', since: now - 7200, workspace: 'default', cause, action });
  const push = 'Push the Task branch so others and Land can see it.';
  await mockDispatch(page, {
    roles: ['work'], on: true,
    running: [{ id: 'r1', task: 'T-cccc3', title: 'Upload retries', role: 'work', client: 'cursor', started_at: now - 120, ended_at: null, outcome: null, detail: null }],
    next: [{ id: 'T-ffff6', title: 'Retry budget', project: 'imprint-memory-layer', client: 'cursor', role: 'work' }],
    symptoms: [
      notLanded('T-aaaa1', 'not pushed', push), notLanded('T-bbbb2', 'conflicts with the base', 'Merge the base into the Task branch.'),
      notLanded('T-dddd4', 'not pushed', push), notLanded('T-eeee5', 'not pushed', push),
      { kind: 'failures', id: 'symptom:failures:d1', task: null, title: "laptop's Dispatcher", facts: '2 Dispatched sessions failed in a row on this device.',
        since: now - 600, workspace: 'default' },
    ],
  });
  const stops: string[] = [];
  await page.route('**/api/tasks/dispatch/*/stop', route => { stops.push(route.request().url()); return route.fulfill({ json: { run: {} } }); });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  await expect(strip).toContainText('Working on T-cccc3 Upload retries · Cursor CLI');
  await strip.getByRole('button', { name: 'Stop the session on T-cccc3' }).click();
  await expect.poll(() => stops.length).toBe(1);

  // Four not landed and one failure streak: the folded strip counts them and opens on them.
  await strip.getByRole('button', { name: '5 need a look' }).click();
  // Open, Now shows the running session with its Stop and, beside it, what comes next.
  const nowPart = strip.getByRole('region', { name: 'Now', exact: true });
  await expect(nowPart.getByRole('button', { name: 'Stop the session on T-cccc3' })).toBeVisible();
  await expect(nowPart).toContainText('Next: T-ffff6 Retry budget, for Cursor CLI');
  const groups = strip.getByRole('list', { name: 'Dispatcher symptoms' }).locator(':scope > li');
  await expect(groups).toHaveCount(3);
  // The largest group first, its action said once, its Tasks as chips that open them.
  await expect(groups.nth(0)).toContainText('Not landed: not pushed');
  await expect(groups.nth(0).getByText(push)).toHaveCount(1);
  await expect(groups.nth(0).getByRole('button')).toHaveText(['T-aaaa1', 'T-dddd4', 'T-eeee5']);
  await expect(groups.nth(1)).toContainText('Not landed: conflicts with the base');
  await expect(groups.nth(2)).toContainText('2 Dispatched sessions failed in a row on this device.');
  await groups.nth(0).getByRole('button', { name: 'T-dddd4' }).click();
  await expect(page).toHaveURL(/\?task=T-dddd4#board$/);
});

test('the Dispatcher strip names a taskless device mending by its symptom title, with no empty Task button', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const title = "laptop's Dispatcher";
  await mockDispatch(page, {
    roles: ['mend'], on: true,
    running: [{ id: 'r-mend', task: '', title, role: 'mend', client: 'cursor', started_at: now - 90,
      ended_at: null, outcome: null, detail: null }],
    recent: [{ id: 'r-done', task: '', title, role: 'mend', client: 'cursor', started_at: now - 600,
      ended_at: now - 300, outcome: 'mended', detail: null }],
    next: [],
  });
  const stops: string[] = [];
  await page.route('**/api/tasks/dispatch/*/stop', route => { stops.push(route.request().url()); return route.fulfill({ json: { run: {} } }); });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  // Folded: the symptom title stands in for the missing Task id; Stop names it too.
  await expect(strip).toContainText(`Mending ${title}`);
  await expect(strip.getByRole('button', { name: `Stop the session on ${title}` })).toBeVisible();
  await expect(strip.getByRole('button', { name: '', exact: true })).toHaveCount(0);
  await strip.getByRole('button', { name: `Stop the session on ${title}` }).click();
  await expect.poll(() => stops.length).toBe(1);
  await expect(page.getByText(`Stopped the session on ${title}`)).toBeVisible();

  await strip.getByRole('button', { name: 'More' }).click();
  const nowPart = strip.getByRole('region', { name: 'Now', exact: true });
  await expect(nowPart).toContainText(title);
  await expect(nowPart.getByRole('button', { name: `Stop the session on ${title}` })).toBeVisible();
  // No nameless Task control that would clear the Board selection via open('').
  await expect(nowPart.getByRole('button', { name: '', exact: true })).toHaveCount(0);
  await expect(nowPart.getByRole('button', { name: /^T-/ })).toHaveCount(0);

  await strip.getByRole('button', { name: /Recent results/ }).click();
  const recent = strip.getByRole('list', { name: 'Recent Dispatched sessions' });
  await expect(recent).toContainText(title);
  await expect(recent).toContainText('mended: diagnosis recorded');
  await expect(recent.getByRole('button', { name: '', exact: true })).toHaveCount(0);
  await expect(recent.getByRole('button', { name: /^T-/ })).toHaveCount(0);
});

test('Needs a look groups open Land pull requests before unknown landing answers', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  const urls = [42, 43].map(n => `https://github.com/example/shop/pull/${n}`);
  await mockDispatch(page, {
    symptoms: [
      ...['T-aaaa1', 'T-bbbb2', 'T-cccc3'].map(task => ({ kind: 'not_landed', id: `symptom:${task}`,
        task, title: task, workspace: 'default', cause: 'unknown here' })),
      ...urls.map((url, i) => ({ kind: 'waiting_for_your_merge', id: `symptom:pr${i}`, task: `T-pr${i}xx`, title: 'Reviewed change',
        workspace: 'default', cause: 'waiting for your merge', action: 'Merge it yourself into its base.',
        links: [{ label: 'Pull request', url }] })),
    ],
  });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  await strip.getByRole('button', { name: '5 need a look' }).click();
  const groups = strip.getByRole('list', { name: 'Dispatcher symptoms' }).locator(':scope > li');
  await expect(groups).toHaveCount(2);
  await expect(groups.first()).toContainText('Waiting for your merge');
  await expect(groups.last()).toContainText('Unknown here');
  for (const [i, url] of urls.entries()) {
    await expect(groups.first().getByRole('link', { name: 'Pull request' }).nth(i)).toHaveAttribute('href', url);
  }
});

test('the Dispatcher strip fits a phone folded and open', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, board());
  await mockDispatch(page, { roles: ['work', 'review'], on: true,
    running: [{ id: 'r1', task: 'T-cccc3', title: 'Upload retries with a title long enough to need truncating on a phone', role: 'work',
      client: 'cursor', started_at: now - 120, ended_at: null, outcome: null, detail: null }],
    board_off: ['Laptop'],
    devices: [{ device: 'd1', name: 'a-device-with-a-rather-long-hostname.local', on: true, roles: ['refine', 'work', 'review'], at: now }],
    symptoms: ['T-aaaa1', 'T-bbbb2', 'T-dddd4'].map(task => ({ kind: 'not_landed', id: `symptom:not_landed:${task}`, task, title: task,
      facts: 'Done but not landed for 2+ hours: not pushed.', since: now - 7200, workspace: 'default', cause: 'not pushed',
      action: 'Push the Task branch so others and Land can see it.' })) });
  await page.goto('/agents/#board');
  const strip = page.getByRole('region', { name: 'Dispatcher', exact: true });
  const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  // The strip clips what overflows it, so each control must lie wholly inside the screen.
  await expect(strip.getByRole('button', { name: 'More' })).toBeInViewport({ ratio: 1 });
  await expect(strip.getByRole('button', { name: '3 not landed' })).toBeInViewport({ ratio: 1 });
  await expect(strip.getByRole('button', { name: 'Stop the session on T-cccc3' })).toBeInViewport({ ratio: 1 });
  expect(await overflow()).toBeLessThanOrEqual(1);
  await strip.getByRole('button', { name: 'More' }).click();
  await expect(strip.getByRole('switch', { name: 'Work', exact: true })).toBeVisible();
  const workClient = strip.getByRole('combobox', { name: 'Client for Work' });
  await expect(strip.getByText('Board work is off on Laptop.')).toBeVisible();
  await workClient.scrollIntoViewIfNeeded();
  await expect(workClient).toBeInViewport({ ratio: 1 });
  const stop = strip.getByRole('button', { name: 'Stop the session on T-cccc3' });
  await stop.scrollIntoViewIfNeeded();
  await expect(stop).toBeInViewport({ ratio: 1 });
  expect(await overflow()).toBeLessThanOrEqual(1);
});

test('the Features tab is in the simple dashboard too and fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await base(page, { mode: 'simple', tutorials: false });
  await mockBoard(page, planned());
  await page.goto('/agents/#features');
  await expect(agentsTab(page, 'Features')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'Checkout redesign' })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

test('a Board card shows a platform chip only when the Task has a platform', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [
    task({ id: 'T-plat1', title: 'Metal build', status: 'ready', acceptance: ['Builds'], platform: 'macos-arm64' }),
    task({ id: 'T-plat2', title: 'Any-machine job', status: 'ready', acceptance: ['Runs'] }),
  ]);
  await page.goto('/agents/#board');
  const withPlatform = page.locator('li[data-task="T-plat1"]');
  await expect(withPlatform.getByText('Apple Silicon')).toBeVisible();
  await expect(withPlatform.getByText('Apple Silicon')).toHaveAttribute('title', 'Runs only on Apple Silicon');
  await expect(page.locator('li[data-task="T-plat2"]')).not.toContainText('Apple Silicon');
  await expect(page.locator('li[data-task="T-plat2"]')).not.toContainText('Windows');
});

test('a Task explains when all its platform matches have Board work off', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockBoard(page, [
    task({ id: 'T-plat3', title: 'Mac build', platform: 'macos-arm64', platform_board_off: true }),
  ]);
  await page.goto('/agents/?task=T-plat3#board');
  await expect(page.getByRole('dialog', { name: /Mac build/ })).toContainText('Board work is off on every device that matches this platform.');
});

test("the drawer's platform selector sets and clears the Task's platform", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, [
    task({ id: 'T-plat3', title: 'Portable script', acceptance: ['Runs'], status: 'ready' }),
  ]);
  await page.goto('/agents/?task=T-plat3#board');
  const drawer = page.getByRole('dialog', { name: /Portable script/ });
  await drawer.getByRole('combobox', { name: 'Platform' }).click();
  await page.getByRole('option', { name: 'Linux', exact: true }).click();
  await drawer.getByRole('combobox', { name: 'Platform' }).click();
  await page.getByRole('option', { name: 'Any', exact: true }).click();
  expect(asked.filter(a => a.path === '/api/tasks/T-plat3/edit').map(a => a.body)).toEqual([
    { platform: 'linux' },
    { platform: null },
  ]);
});

test('the create dialog sends platform when chosen and omits it on Any', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockBoard(page, board());
  await page.goto('/agents/#board');

  await page.getByRole('button', { name: 'New task' }).first().click();
  let dialog = page.getByRole('dialog', { name: 'New task' });
  await dialog.getByLabel('Title').fill('Windows-only fix');
  await dialog.getByLabel('Project').fill('shop');
  await dialog.getByRole('combobox', { name: 'Platform' }).click();
  await page.getByRole('option', { name: 'Windows', exact: true }).click();
  await dialog.getByRole('button', { name: 'Create task' }).click();
  await expect(page.getByRole('dialog', { name: /Windows-only fix/ })).toBeVisible();
  const withPlatform = asked.find(a => a.method === 'POST' && a.path === '/api/tasks'
    && (a.body as { title?: string })?.title === 'Windows-only fix');
  expect(withPlatform?.body).toMatchObject({ title: 'Windows-only fix', platform: 'windows' });
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);

  await page.getByRole('button', { name: 'New task' }).first().click();
  dialog = page.getByRole('dialog', { name: 'New task' });
  await dialog.getByLabel('Title').fill('Runs anywhere');
  await dialog.getByLabel('Project').fill('shop');
  await expect(dialog.getByRole('combobox', { name: 'Platform' })).toContainText('Any');
  await dialog.getByRole('button', { name: 'Create task' }).click();
  const anyPlatform = asked.find(a => a.method === 'POST' && a.path === '/api/tasks'
    && (a.body as { title?: string })?.title === 'Runs anywhere');
  expect(anyPlatform?.body).toMatchObject({ title: 'Runs anywhere', project: 'shop' });
  expect(anyPlatform?.body).not.toHaveProperty('platform');
});

// Deliberately put the cards in a different order from the queue. A Feature
// can have every Task Done but still be waiting for publication.
function branchBoard() {
  const rows: Task[] = [];
  function add(id: string, title: string, stage: string, merged: number, total: number, position?: number) {
    const feature = 'T-' + id;
    const project = 'imprint';
    const branch = merged ? 'feature/' + id + '-' + title.toLowerCase().replaceAll(' ', '-') : null;
    const children = Array.from({ length: total }, (_, i) => task({
      id: 'T-' + id.slice(0, 4) + i, title: 'Step ' + (i + 1), project, feature, feature_title: title,
      status: i < merged ? 'done' : 'ready', last_checkpoint: i < merged ? { commit: 'abc1234' } : null,
      landing_commit: i < merged ? { commit: 'cde4567' } : undefined,
    }));
    rows.push(task({ id: feature, title, project, kind: 'feature', tasks: children.map(c => c.id), dispatch: true,
      status: stage === 'cancelled' ? 'cancelled' : merged === total ? 'done' : merged ? 'in_progress' : 'ready',
      branches: { imprint: { branch, base: 'dev', paused: stage === 'paused',
        verification: { head: 'a'.repeat(40), base: 'b'.repeat(40), pull: stage === 'pull' ? 'https://github.com/example/shop/pull/42' : undefined } } },
      reports: [{ project, stage, position, merged, total, remaining: total - merged, can_opt_out: !merged }],
      branch_warnings: id === 'canvs' ? [{ project, feature: 'T-decks', files: ['viewer.tsx'], tasks: [] }] : [],
    }), ...children);
  }
  add('canvs', 'Design canvases', 'tasks', 3, 7);
  add('notes', 'Shared notes', 'paused', 4, 5);
  add('decks', 'Deck viewer', 'queued', 2, 2, 2);
  add('audio', 'Continuous dictation', 'landing', 9, 9, 1);
  add('voice', 'Voice shortcuts', 'tasks', 0, 3);
  add('tests', 'Quick search', 'checks', 2, 2);
  add('revws', 'Report export', 'review', 1, 1);
  add('share', 'Team link', 'pull', 1, 1);
  add('draft', 'Draft editor', 'cancelled', 1, 2);
  return rows;
}

for (const width of [1440, 390]) for (const colorScheme of ['light', 'dark'] as const) {
  test(`Feature branches at ${width} in ${colorScheme} show the queue, cards and guarded actions`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.emulateMedia({ colorScheme });
    await base(page, { mode: colorScheme === 'light' ? 'advanced' : 'simple', tutorials: false });
    const data = branchBoard();
    const asked = await mockBoard(page, data);
    await page.goto('/agents/#features');
    const queue = page.getByRole('region', { name: 'Landing queue' });
    await expect(queue.getByRole('button')).toHaveText([/Landing now.*Continuous dictation/, /2.*Deck viewer/]);
    const card = (name: string) => page.getByRole('listitem', { name, exact: true });
    const canvas = card('Design canvases');
    await expect(canvas).toContainText('3 of 7 Tasks on branch');
    await expect(canvas).toContainText('4 Tasks still need work.');
    await expect(card('Deck viewer')).toContainText('Waiting for Continuous dictation');
    await expect(card('Quick search')).toContainText('automatic checks');
    await expect(card('Report export')).toContainText('review of the combined work');
    await expect(card('Team link').getByRole('link', { name: 'Open pull request' })).toHaveAttribute('href', /pull\/42$/);
    const first = (await canvas.boundingBox())!;
    const second = (await card('Shared notes').boundingBox())!;
    expect((await queue.boundingBox())!.y).toBeLessThan(first.y);
    expect(first.y === second.y).toBe(width === 1440);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);

    await canvas.getByRole('button', { name: 'Branch', exact: true }).click();
    await expect(canvas).toContainText('feature/canvs-design-canvases');
    await expect(canvas).toContainText('Base dev');
    await expect(canvas).toContainText('abc1234');
    await expect(canvas).toContainText('cde4567');
    await canvas.getByRole('button', { name: 'Deck viewer' }).click();
    const drawer = page.getByRole('dialog', { name: /Deck viewer/ });
    await expect(drawer).toContainText('2 of 2 Tasks on branch');
    await expect(drawer).toContainText('Waiting for Continuous dictation');
    await page.keyboard.press('Escape');
    await expect(drawer).toHaveCount(0);

    const sent = () => asked.filter(r => r.path.endsWith('/branch'));
    const dialog = page.getByRole('alertdialog');
    await canvas.getByRole('button', { name: 'Pause' }).click();
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toHaveCount(0);
    expect(sent()).toHaveLength(0);
    await expect(canvas.getByText('Land each Task on its own')).toHaveCount(0);
    for (const [title, label, action, id] of [
      ['Design canvases', 'Pause', 'pause', 'canvs'], ['Shared notes', 'Resume', 'resume', 'notes'],
      ['Voice shortcuts', 'Land each Task on its own', 'opt-out', 'voice'], ['Draft editor', 'Delete branch', 'delete', 'draft'],
    ]) {
      if (action === 'delete') await page.getByRole('button', { name: 'Finished (1)' }).click();
      const before = sent().length;
      await card(title).getByRole('button', { name: label, exact: true }).click();
      const apply = dialog.getByRole('button', { name: label, exact: true });
      await expect(dialog).toContainText(title);
      const confirm = 'feature/draft-draft-editor';
      if (action === 'delete') {
        await dialog.getByLabel('Full branch name').fill('dev');
        await expect(apply).toBeDisabled();
        await dialog.getByLabel('Full branch name').fill(confirm);
      }
      expect(sent()).toHaveLength(before);
      await apply.click();
      await expect(dialog).toHaveCount(0);
      expect(sent()).toHaveLength(before + 1);
      expect(sent().at(-1)).toMatchObject({ method: 'POST', path: `/api/tasks/T-${id}/branch`,
        body: { action, project: 'imprint', workspace: 'default', ...(action === 'delete' ? { confirm } : {}) } });
    }
  });
}
