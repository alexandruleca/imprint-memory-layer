import { test, expect, type Page } from '@playwright/test';
import { agentsTab, base } from './ui-fixtures';

// Needs you once Mend decides for the person (ADR 0497): why each entry needs
// them, what Mend looks at first, and what it settled with a way to change it,
// at desktop and phone widths, in light and dark.

const now = Date.now() / 1000;
type Row = Record<string, unknown> & { id: string };
const row = (over: Row): Row => ({ kind: 'assigned', task: null, title: 'A task', reason: 'Assigned to you.', since: now - 600,
  workspace: 'default', project: 'shop', ...over });

const rows = (): Row[] => [
  row({ kind: 'comment', id: 'c1', task: 'T-voice', title: 'Record the voice', reason: 'anvil (codex) wrote to you: the script is ready.',
    mend: { state: 'left', why: 'Only you can record your voice.' } }),
  row({ id: 'assigned:T-mine1:1', task: 'T-mine1', title: 'Pick a name', mend: { state: 'yours', why: 'You took this task yourself.' } }),
  row({ kind: 'comment', id: 'c2', task: 'T-soon1', title: 'Which table', reason: 'anvil (codex) wrote to you: Which table?', since: now - 60,
    mend: { state: 'looking', why: null } }),
];

type Decision = Record<string, unknown> & { id: string };
const decision = (over: Decision): Decision => ({ task: 'T-store', title: 'Keep the orders', project: 'shop', status: 'ready', decision: 'settle_question',
  at: now - 900, why: 'ADR 12 settles it.', did: '"Which store?" → SQLite', changed: null, ways: ['answer', 'take'], kept: null, question: null, ...over });
const decisions = (): Decision[] => [
  decision({ id: 'd1', question: { id: 'q1', text: 'Which store?', options: ['SQLite', 'Postgres'], picked: 0 } }),
  decision({ id: 'd2', task: 'T-block', title: 'Ship the labels', decision: 'correct_blockers', did: 'Blockers: removed T-done1', why: 'It landed.', ways: ['undo', 'take'] }),
  decision({ id: 'd3', task: 'T-done2', title: 'Tidy the cart', decision: 'clear_block', did: 'No longer Blocked: "The vendor answers"', why: 'They did.',
    status: 'done', ways: ['follow_up'], kept: 'The work is done: say what you want instead, and it becomes a new Task' }),
];

async function mock(page: Page, { list = rows(), made = decisions() }: { list?: Row[]; made?: Decision[] } = {}) {
  const asked: { path: string; body: Record<string, unknown> }[] = [];
  await page.route('**/api/tasks/needs-you', route => route.fulfill({ json: { workspace: 'default', rows: list } }));
  await page.route(/\/api\/tasks\/decisions(\?|$)/, route => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'));
    return route.fulfill({ json: { total: made.length, offset, entries: made.slice(offset, offset + 20), next: offset + 20 < made.length ? offset + 20 : null } });
  });
  await page.route('**/api/tasks/*/decisions/*', route => {
    const path = new URL(route.request().url()).pathname, body = route.request().postDataJSON();
    asked.push({ path, body });
    const entry = made.find(d => path.endsWith(`/${d.id}`))!;
    if (body.text === 'refuse me') return route.fulfill({ status: 400, json: { error: 'Its Blockers changed since.' } });
    const follow_up = body.how === 'follow_up' ? 'T-again' : null;
    Object.assign(entry, { ways: [], changed: { how: body.how, at: now, follow_up } });
    return route.fulfill({ json: { how: body.how, task: {}, reopened: body.how === 'answer', follow_up } });
  });
  return asked;
}
const show = (page: Page, name: RegExp) => page.getByRole('group', { name: 'What to show' }).getByRole('button', { name });

for (const [width, height] of [[1440, 900], [390, 844]]) {
  for (const colorScheme of ['light', 'dark'] as const) {
    test.describe(`at ${width}px, ${colorScheme}`, () => {
      test.use({ viewport: { width, height }, colorScheme });

      test('each entry says why it needs the person, and what Mend looks at first waits apart', async ({ page }) => {
        await base(page, { mode: 'advanced', tutorials: false });
        await mock(page);
        await page.goto('/agents/#needs-you');
        await expect(show(page, /For you 2/)).toHaveAttribute('aria-pressed', 'true');
        await expect(agentsTab(page, /Needs you/)).toContainText('2');
        const list = page.getByRole('list', { name: 'What needs you' });
        await expect(list.locator(':scope > li')).toHaveCount(2);
        await expect(list.locator('li[data-entry="T-voice"]')).toContainText('Why you: Only you can record your voice.');
        await expect(list.locator('li[data-entry="T-mine1"]')).toContainText('You took this task yourself.');
        await show(page, /Mend looks first 1/).click();
        await expect(page).toHaveURL(/show=looking/);
        await expect(page.getByRole('list', { name: 'What Mend looks at first' })).toContainText('Which table');
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      });

      test('what Mend settled is listed with its reason, and Change gives another answer', async ({ page }) => {
        await base(page, { mode: 'advanced', tutorials: false });
        const asked = await mock(page);
        await page.goto('/agents/?show=settled#needs-you');
        const item = page.locator('[data-decision="d1"]');
        await expect(item).toContainText('Answered a question');
        await expect(item).toContainText('"Which store?" → SQLite');
        await expect(item).toContainText('ADR 12 settles it.');
        await item.getByRole('button', { name: /^Change/ }).click();
        const choices = item.getByRole('group', { name: 'What to do instead' });
        await expect(choices.getByRole('button', { name: 'SQLite' })).toHaveCount(0);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        await choices.getByRole('button', { name: 'Postgres' }).click();
        await expect(item).toContainText('You answered differently');
        await expect(item.getByRole('button', { name: /^Change/ })).toHaveCount(0);
        expect(asked).toEqual([{ path: '/api/tasks/T-store/decisions/d1', body: { how: 'answer', option: 2 } }]);
      });
    });
  }
}

test('a decision is undone, and finished work gets a task in the person\'s words', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mock(page);
  await page.goto('/agents/?show=settled#needs-you');
  const blockers = page.locator('[data-decision="d2"]');
  await blockers.getByRole('button', { name: /^Change/ }).click();
  await blockers.getByRole('button', { name: 'Undo it' }).click();
  await expect(blockers).toContainText('You undid this');
  const done = page.locator('[data-decision="d3"]');
  await done.getByRole('button', { name: /^Change/ }).click();
  await expect(done.getByRole('button', { name: 'Give me the task' })).toHaveCount(0);
  const words = done.getByLabel('What you want instead on T-done2');
  await words.fill('refuse me');
  await done.getByRole('button', { name: 'Create the task' }).click();
  await expect(page.getByText('Its Blockers changed since.')).toBeVisible();  // refused: nothing changed
  await words.fill('Wait for the vendor');
  await done.getByRole('button', { name: 'Create the task' }).click();
  await expect(done).toContainText('T-again');
  expect(asked.map(a => a.body)).toEqual([{ how: 'undo' }, { how: 'follow_up', text: 'refuse me' }, { how: 'follow_up', text: 'Wait for the vendor' }]);
});

test('a long list comes twenty at a time', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mock(page, { made: Array.from({ length: 25 }, (_, i) => decision({ id: `n${i}`, title: `Decision ${i}` })) });
  await page.goto('/agents/?show=settled#needs-you');
  const items = page.getByRole('list', { name: 'What Mend settled for you' }).locator(':scope > li');
  await expect(items).toHaveCount(20);
  await page.getByRole('navigation', { name: 'Pages of what Mend settled' }).getByRole('button', { name: 'Next page' }).click();
  await expect(items).toHaveCount(5);
});

test('without Mend the tab is the one list it was', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mock(page, { list: [row({ id: 'assigned:T-a:1', task: 'T-a' })], made: [] });
  await page.goto('/agents/#needs-you');
  await expect(page.getByRole('list', { name: 'What needs you' }).locator(':scope > li')).toHaveCount(1);
  await expect(page.getByRole('group', { name: 'What to show' })).toHaveCount(0);
});

test('Home counts what needs the person, says why, and that Mend looks at more', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mock(page);
  await page.goto('/');
  const card = page.locator('[data-tour="home-needs-you"]');
  await expect(card.getByRole('heading', { name: 'Needs you (2)' })).toBeVisible();
  await expect(card).toContainText('Only you can record your voice.');
  await expect(card).toContainText('Mend looks at 1 more thing before it reaches you.');
});

test('the day\'s digest lists the decisions and leads to them', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mock(page, { list: [row({ kind: 'digest', id: 'mend-digest:d:2026-12-01', title: 'Mend digest for Tue 1 Dec', reason: '1 decision made for you.',
    digest: { day: '2026-12-01', counts: { mendings: 0, diagnosed: 0, undiagnosed: 0, performed: 0, refused: 0, decided: 1 }, entries: [], more: 0, filed: [],
      decisions: [{ task: 'T-store', title: 'Keep the orders', decision: 'settle_question', why: 'ADR 12 settles it.', at: now - 86400 }] } })] });
  await page.goto('/agents/#needs-you');
  const made = page.getByRole('list', { name: 'Mend digest for Tue 1 Dec: decided for you' });
  await expect(made).toContainText('Answered a question');
  await expect(made).toContainText('ADR 12 settles it.');
  await page.getByRole('button', { name: 'See or change its decisions' }).click();
  await expect(page.getByRole('list', { name: 'What Mend settled for you' })).toBeVisible();
});
