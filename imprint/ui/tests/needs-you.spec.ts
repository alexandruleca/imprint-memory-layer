import { test, expect, type Page } from '@playwright/test';
import { base } from './ui-fixtures';

// The Needs-you list (ADRs 0241, 0248): rows grouped into one entry per Task,
// the first five on Home and the Board, and the whole list on the Agents
// page's tab, filtered, paged and dismissed one entry or all at once.

const now = Date.now() / 1000;
type Row = { kind: string; id: string; task: string | null; title: string; reason: string; since: number | null; workspace: string; project?: string | null };

const row = (over: Partial<Row> & { id: string }): Row => ({
  kind: 'assigned', task: null, title: 'A task', reason: 'Assigned to you.', since: now - 600, workspace: 'default', project: 'shop', ...over,
});

/** Three reasons on T-many, an answer, eleven assigned Tasks over two projects, and a comment from another workspace. */
function rows(): Row[] {
  return [
    row({ kind: 'comment', id: 'c1', task: 'T-many1', title: 'Fix the tax rounding', reason: 'anvil (codex) wrote to you: Which table?', since: now - 60 }),
    row({ kind: 'comment', id: 'c2', task: 'T-many1', title: 'Fix the tax rounding', reason: 'anvil (codex) wrote to you: And rounding?', since: now - 120 }),
    row({ kind: 'assigned', id: 'assigned:T-many1:1', task: 'T-many1', title: 'Fix the tax rounding', since: now - 7200 }),
    row({ kind: 'answer', id: 'answer:s1:5', task: null, title: 'grimforge', reason: 'grimforge asks: Ship it?', since: now - 30000 }),
    ...Array.from({ length: 11 }, (_, i) => row({ id: `assigned:T-as${String(i).padStart(3, '0')}:1`, task: `T-as${String(i).padStart(3, '0')}`,
      title: `Assigned task ${i}`, since: now - 1000 - i, project: i % 2 ? 'site' : 'shop' })),
    row({ kind: 'comment', id: 'c9', task: 'T-else1', title: 'Elsewhere', reason: 'quill wrote to you: hi', since: now - 50, workspace: 'research' }),
  ];
}

/** The list and its dismissals; with `fail`, every dismissal is refused. */
async function mockNeedsYou(page: Page, list: Row[] = rows(), { fail = false } = {}) {
  const dismissed: Record<string, unknown>[] = [];
  let current = [...list];
  await page.route('**/api/tasks/needs-you', route => route.fulfill({ json: { workspace: 'default', rows: current } }));
  await page.route('**/api/tasks/needs-you/dismiss', route => {
    const body = JSON.parse(route.request().postData() ?? '{}');
    dismissed.push(body);
    if (fail) return route.fulfill({ status: 500, json: { error: 'The Board could not be written.' } });
    const ids: string[] = body.rows ? body.rows.map((r: Row) => r.id) : [body.id];
    current = current.filter(r => !ids.includes(r.id));
    return route.fulfill({ json: { dismissed: body.rows ? ids.length : true } });
  });
  await page.route('**/api/tasks/board**', route => route.fulfill({ json: { workspace: 'default', total: 0, autonomy: 'ready',
    columns: { backlog: [], ready: [], in_progress: [], review: [], done: [], cancelled: [] },
    options: { projects: [], tags: [], assignees: [], holders: [], features: [] } } }));
  return dismissed;
}

test('Home shows the first five entries, one per Task, and leads to the whole list', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockNeedsYou(page);
  await page.goto('/');
  const card = page.locator('[data-tour="home-needs-you"]');
  await expect(card.getByRole('heading', { name: 'Needs you (14)' })).toBeVisible();  // 16 rows, 14 entries
  const list = card.getByRole('list', { name: 'What needs you' });
  await expect(list.locator(':scope > li')).toHaveCount(5);
  // The agent waiting for an answer comes first though it is the oldest: it is blocked.
  await expect(list.locator(':scope > li').first()).toContainText('grimforge asks: Ship it?');
  const many = list.locator('li[data-entry="T-many1"]');
  await expect(many).toContainText('Which table?');
  await many.getByRole('button', { name: '2 more' }).click();
  await expect(many.getByRole('list', { name: 'More for T-many1' }).getByRole('listitem')).toHaveCount(2);
  await card.getByRole('button', { name: '2 comments: show them all' }).click();
  await expect(page).toHaveURL(/\/agents\/\?needs=comment#needs-you$/);
  await expect(page.getByRole('tab', { name: /Needs you/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('group', { name: 'Reason' }).getByRole('button', { name: 'Comments 2' })).toHaveAttribute('aria-pressed', 'true');
});

test('the tab filters by reason, project and text, and pages ten entries at a time', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockNeedsYou(page);
  await page.goto('/agents/#needs-you');
  await expect(page.getByRole('tab', { name: /Needs you/ })).toContainText('14');
  const list = page.getByRole('list', { name: 'What needs you' });
  const entries = list.locator(':scope > li');
  await expect(entries).toHaveCount(10);
  await expect(page.getByRole('navigation', { name: 'Needs-you pages' })).toContainText('1–10 of 14');
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(entries).toHaveCount(4);
  await expect(page.getByRole('navigation', { name: 'Needs-you pages' })).toContainText('11–14 of 14');

  const reasons = page.getByRole('group', { name: 'Reason' });
  await reasons.getByRole('button', { name: 'Assigned 12' }).click();
  await expect(page.getByRole('navigation', { name: 'Needs-you pages' })).toContainText('1–10 of 12');  // back to the first page
  await expect(list.locator('li[data-entry="T-many1"]')).toContainText('Assigned to you.');  // only that reason's row
  await expect(list.locator('li[data-entry="T-many1"]')).not.toContainText('Which table?');

  await page.getByRole('combobox', { name: 'Project' }).click();
  await page.getByRole('option', { name: 'site' }).click();
  await expect(entries).toHaveCount(5);
  await expect(page.getByRole('navigation', { name: 'Needs-you pages' })).toHaveCount(0);

  await page.getByRole('textbox', { name: 'Find in what needs you' }).fill('task 3');
  await expect(entries).toHaveCount(1);
  await expect(entries.first()).toContainText('Assigned task 3');
  await page.getByRole('textbox', { name: 'Find in what needs you' }).fill('nothing like this');
  await expect(page.getByText('Nothing matches')).toBeVisible();
  await page.getByRole('button', { name: 'Clear filters' }).first().click();
  await expect(page.getByRole('navigation', { name: 'Needs-you pages' })).toContainText('1–10 of 14');
});

test("an entry's dismissal takes all its rows in one call, and Dismiss all asks first", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const dismissed = await mockNeedsYou(page);
  await page.goto('/agents/#needs-you');
  const list = page.getByRole('list', { name: 'What needs you' });
  await list.getByRole('button', { name: 'Dismiss all 3: Fix the tax rounding' }).click();
  await expect(list.locator('li[data-entry="T-many1"]')).toHaveCount(0);
  expect(dismissed[0]).toEqual({ rows: [{ id: 'c1', workspace: 'default' }, { id: 'c2', workspace: 'default' },
    { id: 'assigned:T-many1:1', workspace: 'default' }] });

  // One reason's entries, all at once, after the person confirms it.
  await page.getByRole('group', { name: 'Reason' }).getByRole('button', { name: 'Comments 1' }).click();
  await page.getByRole('button', { name: 'Dismiss it' }).click();
  const confirm = page.getByRole('alertdialog');
  await expect(confirm).toContainText('Only what the filters show is dismissed.');
  await confirm.getByRole('button', { name: 'Dismiss' }).click();
  await expect.poll(() => dismissed.length).toBe(2);
  expect(dismissed[1]).toEqual({ id: 'c9', workspace: 'research' });  // the other workspace's comment, in its own workspace
  await expect(page.getByText('Dismissed 1 entry')).toBeVisible();

  await page.getByRole('group', { name: 'Reason' }).getByRole('button', { name: /^All/ }).click();
  await page.getByRole('button', { name: 'Dismiss all 12' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Keep them' }).click();
  expect(dismissed).toHaveLength(2);
  await page.getByRole('button', { name: 'Dismiss all 12' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Dismiss' }).click();
  await expect(page.getByText('Nothing waits for you.')).toBeVisible();
  expect((dismissed[2].rows as Row[]).length).toBe(12);
});

test('Dismiss all takes entries of several workspaces in one call', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const dismissed = await mockNeedsYou(page);
  await page.goto('/agents/#needs-you');
  // Two comments on T-many1 here, and one from the research workspace.
  await page.getByRole('group', { name: 'Reason' }).getByRole('button', { name: 'Comments 2' }).click();
  await page.getByRole('button', { name: 'Dismiss all 2', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Dismiss' }).click();
  await expect(page.getByText('Dismissed 2 entries')).toBeVisible();
  expect(dismissed).toHaveLength(1);
  expect(Object.keys(dismissed[0])).toEqual(['rows']);
  expect((dismissed[0].rows as Row[]).map(r => `${r.workspace}/${r.id}`).sort()).toEqual(['default/c1', 'default/c2', 'research/c9']);
});

test('a refused Dismiss all says so, never that it dismissed, and keeps the entries', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  // One workspace's entries, so the request is the same before and after the fix: only what the person is told differs.
  const dismissed = await mockNeedsYou(page, rows().filter(r => r.workspace === 'default'), { fail: true });
  await page.goto('/agents/#needs-you');
  await page.getByRole('button', { name: 'Dismiss all 13', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Dismiss' }).click();
  await expect(page.getByText('Not dismissed')).toBeVisible();
  await expect(page.getByText('The Board could not be written.')).toBeVisible();
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(1);  // the failure, and no "Dismissed 13 entries"
  await expect(page.getByText(/^Dismissed \d+ entr/)).toHaveCount(0);
  const list = page.getByRole('list', { name: 'What needs you' });
  await expect(list.locator('li[data-entry]')).toHaveCount(10);  // back on the first page
  expect(dismissed).toHaveLength(1);
});

test('the Board shows five one-line entries and its See all opens the tab', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockNeedsYou(page);
  await page.goto('/agents/#board');
  const card = page.locator('[data-tour="home-needs-you"]');
  await expect(card.getByRole('list', { name: 'What needs you' }).locator(':scope > li')).toHaveCount(5);
  await card.getByRole('button', { name: 'See all 14' }).click();
  await expect(page).toHaveURL(/#needs-you$/);
  await expect(page.getByRole('navigation', { name: 'Needs-you pages' })).toContainText('1–10 of 14');
  // The fold stays where the person left it.
  await page.getByRole('tab', { name: 'Board' }).click();
  await card.getByRole('button', { name: 'Needs you (14)' }).click();
  await expect(card.getByRole('list', { name: 'What needs you' })).toHaveCount(0);
  await page.reload();
  await expect(page.locator('[data-tour="home-needs-you"]').getByRole('list', { name: 'What needs you' })).toHaveCount(0);
});

test('the simple dashboard lists the Needs-you tab too', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  await mockNeedsYou(page, []);
  await page.goto('/agents/#needs-you');
  await expect(page.getByRole('tab', { name: /Needs you/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText('Nothing waits for you.')).toBeVisible();
});
