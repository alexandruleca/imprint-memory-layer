import { test, expect, type Page } from '@playwright/test';
import { base } from './ui-fixtures';

// Hosted Cursor sessions (ADR 0278): New Cursor session on Live starts one,
// its panel shows Imprint's own record of it, answers its permission requests
// and sends messages, which wait while a turn runs unless sent now.

const now = Date.now() / 1000;

function session(over: Record<string, unknown> = {}) {
  return {
    id: 'h1', client: 'cursor', label: 'Cursor CLI', project: 'shop', workspace: 'default', folder: '/home/alex/code/shop',
    distro: 'Ubuntu-26.04', model: null, mode: 'agent', title: 'Fix the tax rounding', state: 'working', turn_at: now - 10,
    started_at: now - 60, ended_at: null, outcome: null, detail: null, last_at: now - 2, sandbox: false,
    notice: 'No sandbox: commands outside your allowlist ask you', queue: [], prompts: [], ...over,
  };
}

// Its request as ADR 0249's store keeps it (ADR 0281): Cursor's own choices, and the entry Allow always adds.
const prompt = { id: 'p1', kind: 'permission', tool: 'Shell', description: 'Not in allowlist: pytest', preview: 'pytest -q', questions: [],
  suggestions: ["Always allow `Shell(pytest)` (adds it to Cursor's allowlist for every session)"], created_at: now - 3, expires_at: null,
  session: 'h1', cwd: '/home/alex/code/shop', client: 'cursor', terminal_allow: null, hosted: 'h1', project: 'shop',
  allowlist: ['Shell(pytest)'],
  options: [{ name: 'Allow once', kind: 'allow_once' }, { name: 'Allow always', kind: 'allow_always' }, { name: 'Reject', kind: 'reject_once' }] };
const ALWAYS = "Always allow Shell(pytest) (adds it to Cursor's allowlist for every session)";
const question = { ...prompt, id: 'q1', kind: 'question', tool: 'Question', description: 'Setup', preview: '', suggestions: [], allowlist: [],
  options: [], questions: [
    { question: 'Which database?', header: '', multi: false, options: [{ label: 'Postgres', description: '' }, { label: 'SQLite', description: '' }] },
    { question: 'Which extras?', header: '', multi: true,
      options: [{ label: 'Redis', description: '' }, { label: 'Search', description: '' }, { label: 'Queue', description: '' }] }] };

const entries = [
  { kind: 'prompt', id: 'p1', n: 1, at: now - 50, text: 'Fix the tax rounding' },
  { kind: 'reply', id: 'r2', n: 2, at: now - 40, text: 'Running the **tests** first.' },
  { kind: 'tool', id: 't3', n: 3, at: now - 30, call: 't3', tool: 'execute', label: 'Running', detail: 'ls', input: 'ls' },
  { kind: 'result', id: 'x4', n: 4, at: now - 29, call: 't3', text: 'cart.py\ntax.py', error: false },
  { kind: 'permission', id: 'a5', n: 5, at: now - 20, text: 'You chose Allow once', detail: 'ls', decision: 'allowed', call: 't3' },
];

async function mockHosted(page: Page, {
  running = 0, max = 4, existing = null as Record<string, unknown> | null, holdMessages,
}: { running?: number; max?: number; existing?: Record<string, unknown> | null; holdMessages?: Promise<void> } = {}) {
  const asked: { method: string; path: string; body: unknown }[] = [];
  let started = false;
  let answered = false;
  // A session started on a Task (ADR 0295) has no title of Cursor's yet: it goes by its Task.
  let onTask: { id: string; title: string } | null = null;
  // Answered where every prompt is: /api/agents/prompts, as Claude Code's are (ADR 0281).
  await page.route(/\/api\/agents\/prompts\/[^/]+\/answer$/, route => {
    const url = new URL(route.request().url());
    asked.push({ method: 'POST', path: url.pathname, body: JSON.parse(route.request().postData()!) });
    answered = true;
    return route.fulfill({ json: { state: 'delivered' } });
  });
  await page.route('**/api/agents/live', route => {
    const pending = answered ? undefined : (existing?.prompts as (typeof prompt | typeof question)[] | undefined)?.[0];
    const label = pending?.kind === 'question' ? 'Asks you to choose' : 'Asks your permission';
    const agents = existing ? [{
      id: 'h1', client: 'cursor-hosted', hosted: true, directory: '/home/alex/code/shop', project: 'shop',
      started_at: now - 60, last_seen: now, state: pending ? 'needs_answer' : 'working', task: null,
      actions: [], tokens: null, transcript: true, prompts: pending ? [pending] : [],
      activity: { kind: 'thinking', label: pending ? label : 'Working', since: now - 3, prompt: pending },
    }] : [];
    return route.fulfill({ json: { now, device: 'device-a', agents, others: [], today: [],
      counts: { needs_answer: pending ? 1 : 0, working: existing && !pending ? 1 : 0, waiting: 0, idle: 0, others: 0 } } });
  });
  await page.route(/\/api\/agents\/hosted(\/.*)?(\?.*)?$/, async route => {
    const request = route.request();
    const url = new URL(request.url());
    const body = request.postData() ? JSON.parse(request.postData()!) : null;
    asked.push({ method: request.method(), path: url.pathname + url.search, body });
    const path = url.pathname;
    if (path === '/api/agents/hosted' && request.method() === 'POST') {
      started = true;
      if (body.task) onTask = { id: body.task, title: 'Fix the tax rounding' };
      return route.fulfill({ json: { session: session({ state: 'starting', title: null, task: onTask,
        queue: [{ id: 'q1', text: body.text || 'The Task', sent_at: now }] }) } });
    }
    if (path === '/api/agents/hosted') {
      const shown = existing ? [session({ ...existing, prompts: answered ? [] : existing.prompts })]
        : started ? [session({ prompts: answered ? [] : [prompt] })] : [];
      return route.fulfill({ json: { sessions: shown, max, running: running + shown.length,
        notice: 'No sandbox: commands outside your allowlist ask you' } });
    }
    if (path.endsWith('/options')) {
      // A Task's project the list lacks comes first, with why it cannot run here.
      const elsewhere = url.searchParams.get('project') === 'elsewhere' ? [{ project: 'elsewhere', path: null, distro: null, cwd: null,
        available: false, reason: 'No folder is known for elsewhere on this device: map one with `imprint workspace map elsewhere <dir>`' }] : [];
      return route.fulfill({ json: { client: 'cursor', label: 'Cursor CLI', workspace: 'default', modes: ['agent', 'plan', 'ask'], max, running,
        notice: 'No sandbox: commands outside your allowlist ask you',
        projects: [...elsewhere, { project: 'shop', path: '\\\\wsl.localhost\\Ubuntu-26.04\\home\\alex\\code\\shop', distro: 'Ubuntu-26.04',
          cwd: '/home/alex/code/shop', available: true, reason: null },
        { project: 'site', path: 'C:\\code\\site', distro: null, cwd: 'C:\\code\\site', available: false,
          reason: 'Cursor CLI sessions run inside WSL on Windows' }] } });
    }
    if (path.endsWith('/models')) {
      return route.fulfill({ json: { models: [{ id: 'auto', name: 'Auto', current: true }, { id: 'gpt-5.2', name: 'GPT-5.2', current: false }] } });
    }
    if (path.endsWith('/conversation')) {
      const after = Number(url.searchParams.get('after') ?? '0');
      const shown = session({ prompts: answered ? [] : [prompt], queue: answered ? [{ id: 'q2', text: 'Then run the linter', sent_at: now }] : [],
        ...(onTask ? { task: onTask, title: null } : {}) });
      return route.fulfill({ json: { session: shown, entries: after ? [] : entries, version: 5 } });
    }
    if (path.endsWith('/messages')) {
      await holdMessages;
      return route.fulfill({ json: { message: { id: 'q2', text: body.text, sent_at: now, state: 'waiting' } } });
    }
    if (path.endsWith('/stop')) return route.fulfill({ json: { session: session({ state: 'ended', outcome: 'stopped' }) } });
    return route.fulfill({ status: 404, json: { error: 'No such hosted session on this device' } });
  });
  return asked;
}

for (const width of [1280, 390]) {
  test(`at ${width}px: New Cursor session starts one and its panel answers, queues and stops (ADR 0278)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    const firstSend = Promise.withResolvers<void>();
    const asked = await mockHosted(page, { holdMessages: firstSend.promise });
    await page.goto('/agents/#live');
    const strip = page.getByRole('region', { name: 'Hosted Cursor sessions' });
    await strip.getByRole('button', { name: 'New Cursor session' }).click();
    const form = page.getByRole('dialog', { name: 'New Cursor session' });
    await expect(form.getByRole('combobox', { name: 'Project' })).toContainText('shop');
    await expect(form.getByText('Runs in WSL Ubuntu-26.04, in /home/alex/code/shop')).toBeVisible();
    await expect(form.getByTestId('no-sandbox')).toHaveText('No sandbox: commands outside your allowlist ask you');
    await form.getByRole('combobox', { name: 'Model' }).click();
    await page.getByRole('option', { name: 'GPT-5.2' }).click();
    await form.getByRole('button', { name: 'Plan' }).click();
    await expect(form.getByRole('button', { name: 'Plan' })).toHaveAttribute('aria-pressed', 'true');
    const start = form.getByRole('button', { name: 'Start' });
    await expect(start).toBeDisabled();
    await form.getByLabel('First message').fill('Fix the tax rounding');
    await start.click();
    await expect.poll(() => asked.find(a => a.method === 'POST' && a.path === '/api/agents/hosted')?.body)
      .toEqual({ project: 'shop', text: 'Fix the tax rounding', model: 'gpt-5.2', mode: 'plan' });

    // The panel opens on the new session: Imprint's record, tool calls folded with their results.
    const panel = page.getByRole('dialog', { name: 'Fix the tax rounding' });
    const trail = panel.getByRole('log', { name: 'Conversation with Fix the tax rounding' });
    await expect(trail.getByRole('article', { name: 'Prompt' })).toContainText('Fix the tax rounding');
    await expect(trail.getByRole('article', { name: 'Reply' })).toContainText('Running the tests first.');
    const tool = trail.getByRole('button', { name: /Running\s*ls/ });
    await expect(tool).toHaveAttribute('aria-expanded', 'false');
    await tool.click();
    await expect(trail.getByText('tax.py')).toBeVisible();
    await expect(trail.getByText('You chose Allow once')).toBeVisible();
    await expect(panel.getByTestId('no-sandbox')).toBeVisible();
    await expect(panel.getByTestId('hosted-state')).toHaveText('Working');

    // Its permission request: Cursor's three choices, Allow always saying what it adds for every session.
    const asks = panel.getByRole('region', { name: 'It asks you' });
    await expect(asks).toContainText('Shell: Not in allowlist: pytest');
    await expect(asks).toContainText('pytest -q');
    await expect(asks.getByRole('button')).toHaveText(['Allow once', ALWAYS, 'Reject']);
    await asks.getByRole('button', { name: ALWAYS }).click();
    await expect.poll(() => asked.find(a => a.path === '/api/agents/prompts/p1/answer')?.body).toEqual({ decision: 'allow_always' });
    await expect(panel.getByRole('region', { name: 'It asks you' })).toHaveCount(0);

    // While a turn runs a message waits; Stop and send now cancels the turn.
    const box = panel.getByLabel('Message to Cursor');
    await box.fill('Then run the linter');
    const send = panel.getByRole('button', { name: 'Send', exact: true });
    await send.click();
    await expect.poll(() => asked.filter(a => a.path.endsWith('/h1/messages')).map(a => a.body))
      .toEqual([{ text: 'Then run the linter', now: false }]);
    await expect(send).toBeDisabled();
    await box.fill('Stop, use the new table');
    firstSend.resolve();
    await expect(send).toBeEnabled();
    await expect(box).toHaveValue('Stop, use the new table');
    await expect(panel.getByRole('list', { name: 'Waiting to be sent' })).toContainText('Then run the linter');
    await panel.getByRole('button', { name: 'Stop and send now' }).click();
    await expect.poll(() => asked.filter(a => a.path.endsWith('/h1/messages')).map(a => a.body).at(-1))
      .toEqual({ text: 'Stop, use the new table', now: true });
    await expect(box).toHaveValue('');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);

    await panel.getByRole('button', { name: 'Stop session' }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Stop' }).click();
    await expect.poll(() => asked.some(a => a.method === 'POST' && a.path === '/api/agents/hosted/h1/stop')).toBe(true);
  });
}

test('the start form says when agents.hosted_max is reached and starts nothing', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockHosted(page, { running: 2, max: 2 });
  await page.goto('/agents/#live');
  await page.getByRole('button', { name: 'New Cursor session' }).click();
  const form = page.getByRole('dialog', { name: 'New Cursor session' });
  await expect(form.getByTestId('hosted-full')).toContainText('2 of 2 hosted sessions are running');
  await form.getByLabel('First message').fill('Hello');
  await expect(form.getByRole('button', { name: 'Start' })).toBeDisabled();
  expect(asked.some(a => a.method === 'POST')).toBe(false);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

for (const width of [1280, 390]) {
  test(`at ${width}px: a hosted session's question is answered on its Live card, several options where it allows (ADR 0281)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    const asked = await mockHosted(page, { existing: { prompts: [question] } });
    await page.goto('/agents/#live');
    const row = page.getByRole('listitem', { name: /^Cursor \(hosted\),/ });
    await expect(row.getByText('Asks you to choose')).toBeVisible();
    const form = row.getByRole('form', { name: 'Answer its question' });
    await expect(form).toContainText('Setup');
    await expect(form.getByText('(choose any)')).toHaveCount(1);
    // Cursor takes only its options: no typed answer, and Skip instead of Decline.
    await expect(form.getByRole('textbox')).toHaveCount(0);
    await expect(form.getByRole('button', { name: 'Decline' })).toHaveCount(0);
    const answer = form.getByRole('button', { name: 'Answer' });
    await expect(answer).toBeDisabled();
    await form.getByRole('group', { name: 'Which database?' }).getByRole('button', { name: 'SQLite' }).click();
    await form.getByRole('group', { name: 'Which extras?' }).getByRole('button', { name: 'Redis' }).click();
    await form.getByRole('group', { name: 'Which extras?' }).getByRole('button', { name: 'Queue' }).click();
    await answer.click();
    await expect.poll(() => asked.find(a => a.path === '/api/agents/prompts/q1/answer')?.body)
      .toEqual({ decision: 'answer', answers: [{ options: [1] }, { options: [0, 2] }] });
    await expect(row.getByText('Asks you to choose')).toHaveCount(0);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
}

test('a hosted request without an exact allowlist entry can still be approved once', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockHosted(page, { existing: { prompts: [{
    ...prompt, description: 'Shell allowlist is empty', allowlist: [], suggestions: [],
  }] } });
  await page.goto('/agents/#live');
  const row = page.getByRole('listitem', { name: /^Cursor \(hosted\),/ });
  await expect(row.getByText('Always allow is unavailable because the exact Cursor allowlist entries could not be shown.')).toBeVisible();
  await expect(row.getByRole('button', { name: 'Always allow' })).toHaveCount(0);
  await expect(row.getByRole('button', { name: 'Reject' })).toBeVisible();
  await row.getByRole('button', { name: 'Allow once' }).click();
  await expect.poll(() => asked.find(a => a.path === '/api/agents/prompts/p1/answer')?.body)
    .toEqual({ decision: 'allow' });
});

test('Skip leaves a hosted session\'s questions unanswered', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockHosted(page, { existing: { prompts: [question] } });
  await page.goto('/agents/#live');
  const row = page.getByRole('listitem', { name: /^Cursor \(hosted\),/ });
  await row.getByRole('button', { name: 'Skip' }).click();
  await expect.poll(() => asked.find(a => a.path === '/api/agents/prompts/q1/answer')?.body).toEqual({ decision: 'skip' });
});

// ── Work on this in Cursor (ADR 0295) and the simple dashboard's New Cursor session ──

type BoardTask = Record<string, unknown> & { id: string; title: string; status: string };

function boardTask(over: Partial<BoardTask> & { id: string; title: string }): BoardTask {
  return {
    kind: 'task', description: '', project: 'shop', status: 'ready', priority: 'P2', position: null, acceptance: [], tags: [], assignees: [],
    feature: null, feature_title: null, blockers: [], open_blockers: [], tasks: [], blocking: [], blocked: null, holder: null,
    previous_holder: null, stalling: false, stale: false, worked_by: null, last_checkpoint: null, checkpoints: 0, comments: [],
    comment_count: 0, created_at: now - 3600, created_by: { kind: 'user', device: 'laptop' }, updated_at: now - 60, ended_at: null,
    status_at: now - 60, ...over,
  };
}

const holder = { session: 'conversation:c1', name: 'grimforge', client: 'claude-code', device: 'laptop', since: now - 1800, progress_at: now - 300 };

const tasks = () => [
  boardTask({ id: 'T-tax01', title: 'Fix the tax rounding', acceptance: ['Totals round half up', 'The tests pass', 'No float math',
    'Invoices match', 'Docs say so'], assignees: ['user'] }),
  boardTask({ id: 'T-far02', title: 'Index the archive', project: 'elsewhere' }),
  boardTask({ id: 'T-held3', title: 'Upload retries', status: 'in_progress', holder }),
  boardTask({ id: 'T-stal4', title: 'Cache warmup', status: 'in_progress', holder: { ...holder, name: 'quill' }, stale: true }),
  boardTask({ id: 'T-done5', title: 'Old work', status: 'done', ended_at: now - 600 }),
];

/** /api/tasks over a small Board: its columns and each Task's details. */
async function mockTasks(page: Page, list: BoardTask[]) {
  await page.route(/\/api\/tasks(\/.*)?(\?.*)?$/, route => {
    const url = new URL(route.request().url());
    const parts = url.pathname.split('/').slice(3);
    if (parts[0] === 'board') {
      const columns = Object.fromEntries(['backlog', 'ready', 'in_progress', 'review', 'done', 'cancelled']
        .map(s => [s, list.filter(t => t.status === s)]));
      return route.fulfill({ json: { workspace: 'default', columns, total: list.length, autonomy: 'ready',
        options: { projects: [...new Set(list.map(t => t.project))], tags: [], assignees: ['user'], holders: ['grimforge'], features: [] } } });
    }
    const found = list.find(t => t.id === parts[0]);
    if (found && parts.length === 1) {
      return route.fulfill({ json: { task: found, history: [], related: {}, handoff: { previous_holder: null, last_checkpoint: null,
        checkpoints: [], branch: null, commit: null, files: [], conversation: null } } });
    }
    // Like the API for what this Board does not keep (the Dispatcher, Needs you): nothing here.
    return route.fulfill({ status: 404, json: { error: 'Not here' } });
  });
}

for (const width of [1280, 390]) {
  test(`at ${width}px: Work on this in Cursor starts a session on the Task and opens its panel (ADR 0295)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    const asked = await mockHosted(page);
    await mockTasks(page, tasks());
    await page.goto('/agents/#board');

    // Held by a live session: not offered; a Stale claim is taken over, so it is.
    const menu = (id: string) => page.getByRole('menu', { name: `Move ${id}` });
    await page.getByRole('button', { name: 'Move T-held3' }).click();
    await expect(menu('T-held3').getByRole('menuitem', { name: 'Copy id' })).toBeVisible();
    await expect(menu('T-held3').getByRole('menuitem', { name: 'Work on this in Cursor' })).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(menu('T-held3')).toHaveCount(0);
    await page.getByRole('button', { name: 'Move T-stal4' }).click();
    await expect(menu('T-stal4').getByRole('menuitem', { name: 'Work on this in Cursor' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(menu('T-stal4')).toHaveCount(0);

    await page.getByRole('button', { name: 'Move T-tax01' }).click();
    await menu('T-tax01').getByRole('menuitem', { name: 'Work on this in Cursor' }).click();
    const form = page.getByRole('dialog', { name: 'Work on this in Cursor' });
    const shown = form.getByTestId('hosted-task');
    await expect(shown).toContainText('T-tax01 Fix the tax rounding');
    await expect(shown.getByRole('listitem')).toHaveText(['Totals round half up', 'The tests pass', 'No float math', 'Invoices match', 'and 1 more']);
    await expect(form.getByTestId('hosted-task-place')).toHaveText('shop: runs in WSL Ubuntu-26.04, in /home/alex/code/shop');
    await expect(form.getByText('It is assigned to you: starting takes you off it, so Cursor can claim it.')).toBeVisible();
    await expect(form.getByTestId('no-sandbox')).toBeVisible();
    await expect(form.getByRole('combobox', { name: 'Project' })).toHaveCount(0);
    await expect.poll(() => asked.some(a => a.path === '/api/agents/hosted/options?project=shop')).toBe(true);
    // The Task is the message: Start needs nothing typed.
    await form.getByRole('button', { name: 'Ask' }).click();
    await form.getByLabel('Anything to add').fill('Mind the old invoices');
    await form.getByRole('button', { name: 'Start' }).click();
    await expect.poll(() => asked.find(a => a.method === 'POST' && a.path === '/api/agents/hosted')?.body)
      .toEqual({ task: 'T-tax01', text: 'Mind the old invoices', model: null, mode: 'ask' });

    // The new session's panel opens over the Board, named by its Task until Cursor names it.
    const panel = page.getByRole('dialog', { name: 'T-tax01: Fix the tax rounding' });
    await expect(panel.getByRole('log', { name: 'Conversation with T-tax01: Fix the tax rounding' })).toBeVisible();
    await expect(panel.getByTestId('no-sandbox')).toBeVisible();
    await expect(page).toHaveURL(/#board$/);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
}

test("the Task's drawer offers it too, and a project without a folder here cannot start", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockHosted(page);
  await mockTasks(page, tasks());
  // Done: the drawer does not offer it.
  await page.goto('/agents/?task=T-done5#board');
  const done = page.getByRole('dialog', { name: 'Old work' });
  await expect(done.getByRole('combobox', { name: 'Status' })).toContainText('Done');
  await expect(done.getByRole('button', { name: 'Work on this in Cursor' })).toHaveCount(0);
  await page.keyboard.press('Escape');

  await page.goto('/agents/?task=T-far02#board');
  const drawer = page.getByRole('dialog', { name: 'Index the archive' });
  await drawer.getByRole('button', { name: 'Work on this in Cursor' }).click();
  await expect(drawer).toHaveCount(0);
  const form = page.getByRole('dialog', { name: 'Work on this in Cursor' });
  await expect(form.getByTestId('hosted-task')).toContainText('No acceptance criteria yet');
  await expect(form.getByTestId('hosted-task-place')).toContainText('elsewhere: No folder is known for elsewhere on this device');
  await expect(form.getByRole('button', { name: 'Start' })).toBeDisabled();
  expect(asked.some(a => a.method === 'POST')).toBe(false);
  // No models are asked for a project that cannot run here.
  expect(asked.some(a => a.path.startsWith('/api/agents/hosted/models'))).toBe(false);
});

for (const width of [1280, 390]) {
  test(`at ${width}px: the simple dashboard's Tasks page offers New Cursor session with the same panel (ADR 0295)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'simple', tutorials: false });
    const asked = await mockHosted(page);
    await page.goto('/agents/');
    await expect(page.getByRole('heading', { name: 'Tasks', level: 1 })).toBeVisible();
    const strip = page.getByRole('region', { name: 'Hosted Cursor sessions' });
    await strip.getByRole('button', { name: 'New Cursor session' }).click();
    const form = page.getByRole('dialog', { name: 'New Cursor session' });
    await expect(form.getByRole('combobox', { name: 'Project' })).toContainText('shop');
    await expect(form.getByTestId('no-sandbox')).toBeVisible();
    await form.getByLabel('First message').fill('Fix the tax rounding');
    await form.getByRole('button', { name: 'Start' }).click();
    await expect.poll(() => asked.find(a => a.method === 'POST' && a.path === '/api/agents/hosted')?.body)
      .toEqual({ project: 'shop', text: 'Fix the tax rounding', model: null, mode: 'agent' });
    const panel = page.getByRole('dialog', { name: 'Fix the tax rounding' });
    await expect(panel.getByRole('log', { name: 'Conversation with Fix the tax rounding' }).getByRole('article', { name: 'Reply' }))
      .toContainText('Running the tests first.');
    await expect(panel.getByLabel('Message to Cursor')).toBeVisible();
    await page.keyboard.press('Escape');
    // Running hosted sessions are Live cards (ADR 0283), not a list under this strip.
    await expect(strip.getByRole('button', { name: 'New Cursor session' })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
}
