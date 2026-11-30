import { test, expect, type Page } from '@playwright/test';
import { base } from './ui-fixtures';

// Hosted Cursor sessions (ADR 0277): New Cursor session on Live starts one,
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

const prompt = { id: 'p1', kind: 'permission', tool: 'execute', title: '`pytest -q`', description: 'Not in allowlist: pytest', preview: null,
  options: [{ id: '0', name: 'Allow once', kind: 'allow_once' }, { id: '2', name: 'Reject', kind: 'reject_once' }], created_at: now - 3 };

const entries = [
  { kind: 'prompt', id: 'p1', n: 1, at: now - 50, text: 'Fix the tax rounding' },
  { kind: 'reply', id: 'r2', n: 2, at: now - 40, text: 'Running the **tests** first.' },
  { kind: 'tool', id: 't3', n: 3, at: now - 30, call: 't3', tool: 'execute', label: 'Running', detail: 'ls', input: 'ls' },
  { kind: 'result', id: 'x4', n: 4, at: now - 29, call: 't3', text: 'cart.py\ntax.py', error: false },
  { kind: 'permission', id: 'a5', n: 5, at: now - 20, text: 'You chose Allow once', detail: 'ls', decision: 'allowed', call: 't3' },
];

async function mockHosted(page: Page, { running = 0, max = 4 } = {}) {
  const asked: { method: string; path: string; body: unknown }[] = [];
  let started = false;
  let answered = false;
  await page.route('**/api/agents/live', route => route.fulfill({ json: { now, device: 'device-a', agents: [], others: [], today: [],
    counts: { needs_answer: 0, working: 0, waiting: 0, idle: 0, others: 0 } } }));
  await page.route(/\/api\/agents\/hosted(\/.*)?(\?.*)?$/, async route => {
    const request = route.request();
    const url = new URL(request.url());
    const body = request.postData() ? JSON.parse(request.postData()!) : null;
    asked.push({ method: request.method(), path: url.pathname + url.search, body });
    const path = url.pathname;
    if (path === '/api/agents/hosted' && request.method() === 'POST') {
      started = true;
      return route.fulfill({ json: { session: session({ state: 'starting', title: null, queue: [{ id: 'q1', text: body.text, sent_at: now }] }) } });
    }
    if (path === '/api/agents/hosted') {
      return route.fulfill({ json: { sessions: started ? [session({ prompts: answered ? [] : [prompt] })] : [], max, running: running + (started ? 1 : 0),
        notice: 'No sandbox: commands outside your allowlist ask you' } });
    }
    if (path.endsWith('/options')) {
      return route.fulfill({ json: { client: 'cursor', label: 'Cursor CLI', workspace: 'default', modes: ['agent', 'plan', 'ask'], max, running,
        notice: 'No sandbox: commands outside your allowlist ask you',
        projects: [{ project: 'shop', path: '\\\\wsl.localhost\\Ubuntu-26.04\\home\\alex\\code\\shop', distro: 'Ubuntu-26.04',
          cwd: '/home/alex/code/shop', available: true, reason: null },
        { project: 'site', path: 'C:\\code\\site', distro: null, cwd: 'C:\\code\\site', available: false,
          reason: 'Cursor CLI sessions run inside WSL on Windows' }] } });
    }
    if (path.endsWith('/models')) {
      return route.fulfill({ json: { models: [{ id: 'auto', name: 'Auto', current: true }, { id: 'gpt-5.2', name: 'GPT-5.2', current: false }] } });
    }
    if (path.endsWith('/conversation')) {
      const after = Number(url.searchParams.get('after') ?? '0');
      const shown = session({ prompts: answered ? [] : [prompt], queue: answered ? [{ id: 'q2', text: 'Then run the linter', sent_at: now }] : [] });
      return route.fulfill({ json: { session: shown, entries: after ? [] : entries, version: 5 } });
    }
    if (path.endsWith('/answer')) {
      answered = true;
      return route.fulfill({ json: { state: 'delivered', answer: 'Allow once' } });
    }
    if (path.endsWith('/messages')) {
      return route.fulfill({ json: { message: { id: 'q2', text: body.text, sent_at: now, state: 'waiting' } } });
    }
    if (path.endsWith('/stop')) return route.fulfill({ json: { session: session({ state: 'ended', outcome: 'stopped' }) } });
    return route.fulfill({ status: 404, json: { error: 'No such hosted session on this device' } });
  });
  return asked;
}

for (const width of [1280, 390]) {
  test(`at ${width}px: New Cursor session starts one and its panel answers, queues and stops (ADR 0277)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode: 'advanced', tutorials: false });
    const asked = await mockHosted(page);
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

    // Its permission request: Allow once and Reject; the answer goes back.
    const asks = panel.getByRole('region', { name: 'It asks you' });
    await expect(asks).toContainText('`pytest -q`');
    await expect(asks).toContainText('Not in allowlist: pytest');
    await expect(asks.getByRole('button')).toHaveText(['Allow once', 'Reject']);
    await asks.getByRole('button', { name: 'Allow once' }).click();
    await expect.poll(() => asked.find(a => a.path.endsWith('/prompts/p1/answer'))?.body).toEqual({ option: '0' });
    await expect(panel.getByRole('region', { name: 'It asks you' })).toHaveCount(0);

    // While a turn runs a message waits; Stop and send now cancels the turn.
    const box = panel.getByLabel('Message to Cursor');
    await box.fill('Then run the linter');
    await panel.getByRole('button', { name: 'Send', exact: true }).click();
    await expect.poll(() => asked.filter(a => a.path.endsWith('/h1/messages')).map(a => a.body))
      .toEqual([{ text: 'Then run the linter', now: false }]);
    await expect(panel.getByRole('list', { name: 'Waiting to be sent' })).toContainText('Then run the linter');
    await box.fill('Stop, use the new table');
    await panel.getByRole('button', { name: 'Stop and send now' }).click();
    await expect.poll(() => asked.filter(a => a.path.endsWith('/h1/messages')).map(a => a.body).at(-1))
      .toEqual({ text: 'Stop, use the new table', now: true });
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
