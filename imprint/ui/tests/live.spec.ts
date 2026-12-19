import { test, expect, type Page } from '@playwright/test';
import { agentsTab, base } from './ui-fixtures';
import { slack } from './slack';

// Live (ADR 0233): who is working on what on this device, from the API's
// /api/agents/live, which reads local records and transcripts without a model.

const now = Date.now() / 1000;

function agent(over: Record<string, unknown>) {
  return {
    id: 's1', board_session: 'conversation:c1', name: 'grimforge', client: 'claude-code', client_version: '2.1', model: 'claude-opus-5-5',
    directory: '/home/alex/code/shop', project: 'shop', workspace: 'default', pid: 100, started_at: now - 3600, last_seen: now,
    state: 'working', activity: { kind: 'testing', label: 'Testing', detail: 'pytest -q', since: now - 40, long: false },
    task: null, dispatched: null, actions: [], transcript: true, last_call_at: null,
    tokens: { context: 484_000, window: null, new_input: 1_200_000, cached_input: 48_300_000, output: 202_000, thinking: 50_000,
      cache_share: 0.976, partial: false, rate_limit: null },
    ...over,
  };
}

const report = (agents: { state: unknown }[], others: unknown[] = []) => ({
  now, device: 'device-a', agents, others,
  counts: { needs_answer: agents.filter(a => a.state === 'needs_answer').length,
    working: agents.filter(a => a.state === 'working').length, waiting: agents.filter(a => a.state === 'waiting').length,
    idle: agents.filter(a => a.state === 'idle').length, others: others.length },
  today: [{ client: 'claude-code', new_input: 1_000_000, cached_input: 19_000_000, output: 100_000 }],
});

const agents = () => [
  agent({ id: 'w1', name: 'grimforge', task: { id: 'T-aaaa1', title: 'Fix the tax rounding', status: 'in_progress', role: 'working',
    stalling: false, next: 'Run the tests', checkpoint_at: now - 600 },
    actions: [{ kind: 'testing', label: 'Testing', detail: 'pytest -q', at: now - 40, running: true },
      { kind: 'editing', label: 'Editing cart.py', detail: 'shop/cart.py', at: now - 90, running: false }] }),
  agent({ id: 'q1', name: 'quill', client: 'codex', model: 'gpt-6.2-sol', state: 'waiting',
    activity: { kind: 'waiting', label: 'Waiting for you', detail: '', since: now - 120, long: false },
    task: { id: 'T-bbbb2', title: 'Review the coupon field', status: 'review', role: 'reviewing', stalling: false, next: null, checkpoint_at: null },
    dispatched: { run: 'run9', role: 'review' },
    tokens: { context: 210_000, window: 475_000, new_input: 22_000, cached_input: 142_000, output: 441, thinking: 57, cache_share: 0.866,
      partial: false, rate_limit: { used_percent: 12, window_minutes: 10080, resets_at: now + 86400 } } }),
  agent({ id: 'i1', name: null, project: 'site', state: 'idle', directory: '/home/alex/code/site',
    activity: { kind: 'idle', label: 'Idle', detail: '', since: now - 45 * 60, long: false }, tokens: null, transcript: false }),
];

async function mockLive(page: Page, data = report(agents(), [{ name: 'anvil', client: 'codex', device: 'bedrock', task: 'T-cccc3',
  title: 'Upload retries', project: 'shop', status: 'in_progress', next: 'Retry on 503', progress_at: now - 300, stalling: false }])) {
  const asked: { method: string; path: string; body: unknown }[] = [];
  await page.route('**/api/agents/live', route => route.fulfill({ json: data }));
  const session = { id: 'w1', pid: 100, client: 'claude-code', client_version: '2.1', directory: '/home/alex/code/shop', workspace: 'default',
    started_at: now - 3600, last_seen: now, ended_at: null, connected: true, calls: 3, errors: 0, last_tool: 'search', agent_name: 'grimforge' };
  await page.route(/\/api\/agents\?/, route => route.fulfill({ json: { running: [session], sessions: [], next: null, total: 0,
    clients: [{ client: 'claude-code', sessions: 1, connected: 1, calls: 3, errors: 0, last_seen: now }] } }));
  await page.route('**/api/agents/w1/calls**', route => route.fulfill({ json: { session, calls: [] } }));
  // The person's messages to a session (ADR 0245).
  await page.route(/\/api\/agents\/[^/]+\/messages$/, route => {
    const request = route.request();
    const url = new URL(request.url());
    const body = request.postData() ? JSON.parse(request.postData()!) : null;
    asked.push({ method: request.method(), path: url.pathname, body });
    if (request.method() !== 'POST') return route.fulfill({ json: { messages: [] } });
    return route.fulfill({ json: { message: { id: 'm1', text: body.text, sent_at: now, state: 'waiting', via: null, delivered_at: null,
      note: null, task: url.pathname.includes('/w1/') ? 'T-aaaa1' : null } } });
  });
  await page.route('**/api/tasks/**', route => {
    const request = route.request();
    const url = new URL(request.url());
    asked.push({ method: request.method(), path: url.pathname, body: request.postData() ? JSON.parse(request.postData()!) : null });
    if (url.pathname.endsWith('/stop')) return route.fulfill({ json: { run: { id: 'run9' } } });
    if (url.pathname.endsWith('/comment')) return route.fulfill({ json: { task: {} } });
    if (url.pathname.endsWith('/board')) return route.fulfill({ json: { workspace: 'default', total: 0, autonomy: 'ready',
      columns: { backlog: [], ready: [], in_progress: [], review: [], done: [], cancelled: [] },
      options: { projects: [], tags: [], assignees: [], holders: [], features: [] } } });
    if (url.pathname.endsWith('/inbox')) return route.fulfill({ json: { comments: [], review: [] } });
    return route.fulfill({ status: 404, json: { error: `No task ${url.pathname.split('/').pop()}` } });
  });
  return asked;
}

const projectsTab = (page: Page, name: string) => page.getByRole('tab', { name, exact: true });

test('Live groups agents by project, waiting first, with what each is doing', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page);
  await page.goto('/agents/');  // Live is the page's first tab
  const strip = page.getByRole('group', { name: 'Agents right now' });
  await expect(strip).toContainText('1 waiting for you');
  await expect(strip).toContainText('1 working');
  await expect(strip).toContainText('1 on other devices');
  await expect(strip).toContainText('Claude Code 20.1M');
  const shop = page.getByRole('region', { name: 'shop, 2 agents' });
  await expect(shop.locator('li[data-agent]')).toHaveCount(2);
  await expect(shop.locator('li[data-agent]').first()).toHaveAttribute('data-agent', 'q1');
  const working = page.locator('li[data-agent="w1"]');
  await expect(working).toContainText('Testing');
  await expect(working).toContainText('pytest -q');
  await expect(working).toContainText('Working on');
  await expect(working).toContainText('Next: Run the tests');
  await expect(working).toContainText('Context484k');
  await expect(working.getByLabel('Last actions')).toContainText('Editing cart.py');
  const reviewing = page.locator('li[data-agent="q1"]');
  await expect(reviewing).toContainText('Reviewing');
  await expect(reviewing.getByRole('meter', { name: 'Context in use' })).toBeVisible();
  // The rate limit is the account's: once in the summary, not on each card.
  await expect(page.getByLabel('Tokens today on this device')).toContainText('Codex, 12% of the weekly window used');
  await expect(reviewing).not.toContainText('weekly');
  await expect(reviewing).toContainText('164k in · 87% cached · 441 out');
  await expect(page.getByRole('region', { name: 'On other devices' })).toContainText('Upload retries');
  const idle = page.locator('li[data-agent="i1"]');
  await expect(idle).toHaveCount(0);  // its project has only idle agents
  await projectsTab(page, 'Idle projects, 1').click();
  await expect(page.getByRole('region', { name: 'site, 1 agent' })).toBeVisible();
  await expect(idle).toHaveClass(/opacity-60/);
  await expect(idle).toContainText('only its Istaryo calls show');
});

test('Live lists the projects being worked on, and those with only idle agents in a tab of their own', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asleep = (id: string, over: Record<string, unknown>) => agent({ id, name: id, state: 'idle', directory: `/code/${over.project}`,
    activity: { kind: 'idle', label: 'Idle', detail: '', since: now - 45 * 60, long: false }, ...over });
  const data = { ...report([...agents(), asleep('i2', { project: 'shop' }), asleep('i3', { project: 'tools' }),
    asleep('i4', { project: 'docs', task: { id: 'T-eeee5', title: 'Rewrite the guide', status: 'in_progress', role: 'working',
      stalling: false, next: null, checkpoint_at: null } })]),
    devices: [device({ agents: [asleep('r3', { project: 'site' }), asleep('r4', { project: 'attic' }), agent({ id: 'r5', project: 'tools' })] }),
      device({ fingerprint: 'cccccccc', name: 'forge', agents: [asleep('r6', { project: 'attic' })] })] };
  await mockLive(page, data);
  await page.goto('/agents/');
  const active = projectsTab(page, 'Active projects, 3');  // shop and docs here; tools, at work on bedrock only
  const idle = projectsTab(page, 'Idle projects, 2');  // site and attic, each once over three devices
  await expect(active).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('region', { name: 'shop, 3 agents' })).toBeVisible();
  // In an active project, an agent idle for over 30 minutes still folds away.
  await expect(page.getByRole('region', { name: 'shop, 3 agents' }).getByRole('button', { name: '1 idle for over 30 minutes' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'docs, 1 agent' })).toBeVisible();  // idle, but holding a Task
  await expect(page.getByRole('region', { name: 'tools, 1 agent' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'tools on bedrock, 1 agent' })).toBeVisible();
  await expect(page.getByRole('region', { name: /^site|^attic/ })).toHaveCount(0);
  await expect(page.getByText('Only idle projects on forge.')).toBeVisible();
  await expect(page.getByRole('tabpanel', { name: 'Active projects, 3' }).getByRole('region', { name: 'docs, 1 agent' })).toBeVisible();

  await idle.click();
  await expect(page).toHaveURL(/\?projects=idle#live$/);
  await expect(page.locator('li[data-agent]')).toHaveCount(4);  // all four without a fold to open
  for (const name of ['site, 1 agent', 'site on bedrock, 1 agent', 'attic on bedrock, 1 agent', 'attic on forge, 1 agent'])
    await expect(page.getByRole('region', { name })).toBeVisible();
  await page.reload();
  await expect(idle).toHaveAttribute('aria-selected', 'true');

  // A count shows its agents whatever the tab, so the tabs step aside until every agent shows again.
  await page.getByRole('button', { name: '2 working' }).click();
  await expect(idle).toHaveCount(0);
  await expect(page.getByRole('tabpanel')).toHaveCount(0);
  await expect(page.locator('li[data-agent]')).toHaveCount(2);
  await page.getByRole('button', { name: 'Show every agent' }).click();
  await expect(idle).toHaveAttribute('aria-selected', 'true');
  await active.click();
  await expect(page).toHaveURL(/\/agents\/#live$/);
});

test('an agent that waits for you keeps its project among the active ones without a Task', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, report([agent({ id: 'w1', name: 'Rook', project: 'site', state: 'waiting', task: null,
    activity: { kind: 'idle', label: 'Waiting for you', detail: '', since: now - 120, long: false } })]));
  await page.goto('/agents/');
  await expect(projectsTab(page, 'Active projects, 1')).toBeVisible();
  await expect(page.getByRole('region', { name: 'site, 1 agent' })).toBeVisible();
});

test('the address of the idle projects shows the rest of the page when no agent runs', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const data = report([agents()[2]]);
  await mockLive(page, data);
  await page.goto('/agents/?projects=idle#live');
  await expect(projectsTab(page, 'Idle projects, 1')).toHaveAttribute('aria-selected', 'true');
  // Its last agent closes while the page is open.
  Object.assign(data, { agents: [], devices: [device({ name: 'forge', online: false, agents: [] })] });
  await expect(page.getByText('No agents are running on this device.')).toBeVisible({ timeout: slack(10_000) });
  await expect(page.getByRole('region', { name: 'On other devices' })).toBeVisible();
  await page.reload();
  await expect(page.getByText('No agents are running on this device.')).toBeVisible();
  await expect(page.getByRole('region', { name: 'On other devices' })).toBeVisible();
});

for (const mode of ['simple', 'advanced'] as const) for (const width of [360, 1280]) {
  test(`with only idle agents, Live says so and opens them (${mode}, ${width} px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await base(page, { mode, tutorials: false });
    await mockLive(page, report([agents()[2]]));
    await page.goto('/agents/#live');
    await expect(page.getByText('No project is being worked on right now.')).toBeVisible();
    await expect(page.locator('li[data-agent]')).toHaveCount(0);
    const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(await overflow()).toBeLessThanOrEqual(1);
    await page.getByRole('button', { name: 'Show 1 idle project' }).click();
    await expect(projectsTab(page, 'Idle projects, 1')).toHaveAttribute('aria-selected', 'true');
    await expect(page.locator('li[data-agent="i1"]')).toBeVisible();
    expect(await overflow()).toBeLessThanOrEqual(1);
  });
}

test('Live opens a Task, a History entry, messages an agent and stops only a Dispatched one', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockLive(page);
  await page.goto('/agents/#live');
  const working = page.locator('li[data-agent="w1"]');
  await expect(working.getByRole('button', { name: 'Stop' })).toHaveCount(0);
  await working.getByRole('button', { name: 'Message' }).click();
  await working.getByLabel('Message to grimforge').fill('Use the new tax table');
  await working.getByRole('button', { name: 'Send' }).click();
  await expect(page.getByText('Sent to grimforge')).toBeVisible();
  expect(asked.find(a => a.path === '/api/agents/w1/messages' && a.method === 'POST')?.body).toEqual({ text: 'Use the new tax table' });
  // An agent without a Task is messaged too (ADR 0245), here one in an idle project.
  await projectsTab(page, 'Idle projects, 1').click();
  const idle = page.locator('li[data-agent="i1"]');
  await idle.getByRole('button', { name: 'Message' }).click();
  await idle.getByLabel('Message to the agent').fill('Are you still there?');
  await idle.getByRole('button', { name: 'Send' }).click();
  expect(asked.find(a => a.path === '/api/agents/i1/messages' && a.method === 'POST')?.body).toEqual({ text: 'Are you still there?' });
  await projectsTab(page, 'Active projects, 1').click();
  const reviewing = page.locator('li[data-agent="q1"]');
  await reviewing.getByRole('button', { name: 'Stop' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Stop' }).click();
  await expect.poll(() => asked.some(a => a.path === '/api/tasks/dispatch/run9/stop' && a.method === 'POST')).toBe(true);
  await working.getByRole('button', { name: 'More for grimforge' }).click();
  await page.getByRole('menuitem', { name: 'Open Task' }).click();
  await expect(page).toHaveURL(/\?task=T-aaaa1#board$/);
  // The Board's drawer is modal: the tabs behind it are hidden from the accessibility tree.
  await expect(agentsTab(page, 'Board')).toHaveAttribute('aria-current', 'page');
  await page.goto('/agents/#live');
  await page.locator('li[data-agent="w1"]').getByRole('button', { name: 'More for grimforge' }).click();
  await page.getByRole('menuitem', { name: 'History' }).click();
  await expect(agentsTab(page, 'History')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page).toHaveURL(/\?session=w1#history$/);
});

test('the summary counts filter Live, leave out nothing-counts, and the list shows one row per agent', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page);
  await page.goto('/agents/#live');
  const strip = page.getByRole('group', { name: 'Agents right now' });
  await expect(strip.getByRole('button', { name: /need your answer/ })).toHaveCount(0);  // none: left out
  await strip.getByRole('button', { name: '1 working' }).click();
  await expect(strip.getByRole('button', { name: '1 working' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('li[data-agent]')).toHaveCount(1);
  await expect(page.locator('li[data-agent="w1"]')).toBeVisible();
  await expect(page.getByRole('region', { name: 'On other devices' })).toHaveCount(0);
  await strip.getByRole('button', { name: '1 on other devices' }).click();
  await expect(page.locator('li[data-agent]')).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'On other devices' })).toContainText('Upload retries');
  await strip.getByRole('button', { name: 'Show every agent' }).click();
  await expect(page.locator('li[data-agent="q1"]')).toBeVisible();

  await page.getByRole('group', { name: 'Show agents as' }).getByRole('button', { name: 'List' }).click();
  const row = page.locator('li[data-agent="w1"]');
  await expect(row).toContainText('Testing');
  await expect(row).toContainText('T-aaaa1');
  await expect(row.getByLabel('Last actions')).toHaveCount(0);  // a row keeps to what it is doing now
  await row.getByRole('button', { name: 'Message' }).click();
  await expect(row.getByLabel('Message to grimforge')).toBeVisible();
  await expect(page.locator('li[data-agent="q1"]').getByRole('button', { name: 'Stop' })).toBeVisible();
  await page.reload();  // the choice is kept in this browser
  await expect(page.getByRole('group', { name: 'Show agents as' }).getByRole('button', { name: 'List' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('li[data-agent="w1"]').getByLabel('Last actions')).toHaveCount(0);
});

test('simple mode shows Live with token figures behind Details', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  await mockLive(page);
  await page.goto('/agents/#live');
  await expect(agentsTab(page, 'History')).toHaveCount(0);
  const working = page.locator('li[data-agent="w1"]');
  await expect(working).toContainText('Testing');
  await expect(working).not.toContainText('Context');
  await expect(page.getByLabel('Tokens today on this device')).toHaveCount(0);
  await working.getByRole('button', { name: 'More for grimforge' }).click();
  await expect(page.getByRole('menuitem')).toHaveText(['Open Task']);
  await page.keyboard.press('Escape');
  await working.getByRole('button', { name: 'Details' }).click();
  await expect(working).toContainText('Context');
});

test('Live says when nothing runs and fits a phone in the dark', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: 'dark' });
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page);
  await page.goto('/agents/#live');
  await expect(page.locator('li[data-agent="w1"]')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await page.unroute('**/api/agents/live');
  await page.route('**/api/agents/live', route => route.fulfill({ json: report([]) }));
  await page.reload();
  await expect(page.getByText('No agents are running on this device.')).toBeVisible();
});

// Linked devices (ADR 0251, T-gcx0k): an online device's agents under its name, with the same cards and rows;
// an offline or not yet reported one keeps the Board-derived line, which the server already left out of what it shows.
const remoteTask = { id: 'T-cccc3', title: 'Upload retries', status: 'in_progress', role: 'working', stalling: false,
  next: 'Retry on 503', checkpoint_at: now - 300 };

function remoteAgents() {
  return [
    agent({ id: 'r1', name: 'anvil', client: 'codex', model: 'gpt-6.2-sol', directory: '/home/hunter/code/shop', task: remoteTask,
      dispatched: { run: 'run7', role: 'work' } }),
    agent({ id: 'r2', name: 'tinker', directory: '/home/hunter/code/shop', state: 'needs_answer', prompts: [permission],
      question: 'Bash: Run the tests', since: now - 20, tokens: null,
      activity: { kind: 'testing', label: 'Asks your permission', detail: '', since: now - 20, long: false, rule: 'permission',
        question: 'Bash: Run the tests', options: [], hint: 'Answer it here or in its terminal', prompt: permission } }),
  ];
}

function device(over: Record<string, unknown> = {}) {
  return { fingerprint: 'bbbbbbbb', name: 'bedrock', online: true, since: now - 3600, seen_at: now - 1, report_at: now - 2,
    agents: remoteAgents(), counts: { needs_answer: 1, waiting: 0, working: 1, idle: 0 }, truncated: 0, error: null, ...over };
}

function linked(devices = [device(), device({ fingerprint: 'cccccccc', name: 'anvil-box', report_at: null, agents: [] }),
  device({ fingerprint: 'dddddddd', name: 'attic', online: false, report_at: null, agents: [], seen_at: now - 900, error: 'The link closed' })]) {
  // The holder of T-cccc3 shows as bedrock's agent, so the server listed only anvil-box's, still to report.
  const others = [{ name: 'quill', client: 'codex', device: 'cccccccc', task: 'T-dddd4', title: 'Dark mode', project: 'site',
    status: 'in_progress', next: null, progress_at: now - 600, stalling: false }];
  return { ...report(agents(), others), devices };
}

test("Live shows a linked device's agents under its name, counted and filtered with this device's (ADR 0251)", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, linked());
  await page.goto('/agents/#live');
  const strip = page.getByRole('group', { name: 'Agents right now' });
  await expect(strip).toContainText('1 need your answer');
  await expect(strip).toContainText('2 working');
  await expect(strip).toContainText('1 waiting for you');
  await expect(strip).toContainText('3 on other devices');  // bedrock's two agents and anvil-box's holder
  const bedrock = page.getByRole('region', { name: 'On bedrock, 2 agents' });
  await expect(bedrock.getByRole('heading', { name: /On bedrock/ })).toBeVisible();
  const shop = bedrock.getByRole('region', { name: 'shop on bedrock, 2 agents' });
  await expect(shop.locator('li[data-agent]').first()).toHaveAttribute('data-agent', 'r2');  // needs your answer first
  await expect(shop.locator('li[data-agent="r1"]')).toContainText('Working on');
  await expect(shop.locator('li[data-agent="r1"]')).toContainText('Upload retries');
  await expect(page.getByRole('region', { name: 'shop, 2 agents' }).locator('li[data-agent]')).toHaveCount(2);  // this device's own
  // Not reported yet and offline: no section, the Board-derived line, under the device's name.
  await expect(page.getByRole('region', { name: /^On anvil-box/ })).toHaveCount(0);
  await expect(page.getByRole('region', { name: /^On attic/ })).toHaveCount(0);
  const others = page.getByRole('region', { name: 'On other devices' });
  await expect(others).toContainText('Dark mode');
  await expect(others).toContainText('Codex · anvil-box');
  await expect(others.getByRole('list', { name: 'Linked devices offline' })).toContainText('attic is offline (last heard 15 min ago)');

  await strip.getByRole('button', { name: '1 need your answer' }).click();
  await expect(page.locator('li[data-agent]')).toHaveCount(1);
  await expect(page.getByRole('region', { name: 'On bedrock, 1 agent' }).locator('li[data-agent="r2"]')).toBeVisible();
  await expect(others).toHaveCount(0);
  await strip.getByRole('button', { name: '2 working' }).click();
  await expect(page.locator('li[data-agent]')).toHaveCount(2);
  await expect(page.locator('li[data-agent="w1"]')).toBeVisible();
  await expect(page.locator('li[data-agent="r1"]')).toBeVisible();
  await strip.getByRole('button', { name: '3 on other devices' }).click();
  await expect(page.locator('li[data-agent]')).toHaveCount(2);  // bedrock's, not this device's
  await expect(bedrock.locator('li[data-agent]')).toHaveCount(2);
  await expect(others).toContainText('Dark mode');
  await strip.getByRole('button', { name: 'Show every agent' }).click();

  // List: the same rows as this device's, under the device.
  await page.getByRole('group', { name: 'Show agents as' }).getByRole('button', { name: 'List' }).click();
  const row = bedrock.locator('li[data-agent="r1"]');
  await expect(row).toContainText('Testing');
  await expect(row).toContainText('T-cccc3');
  await expect(row.getByRole('button', { name: 'Message' })).toBeDisabled();
  await expect(row.getByRole('button', { name: 'Stop' })).toBeDisabled();
  await expect(bedrock.locator('li[data-agent="r2"]')).toContainText("bedrock doesn't let this device answer its agents in this workspace");
  await expect(page.getByText('linked devices send what they share over their end-to-end encrypted link')).toBeVisible();
});

test("a linked device's agent is not messaged, stopped or answered from here, says why, and opens its Task", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const asked = await mockLive(page, linked());
  const answered = await mockAnswers(page);
  await page.goto('/agents/#live');
  const working = page.locator('li[data-agent="r1"]');
  for (const name of ['Message', 'Stop']) {
    const button = working.getByRole('button', { name, exact: true });
    await expect(button).toBeDisabled();
    await expect(button).toHaveAttribute("title", "bedrock doesn't let this device answer its agents in this workspace");
    await button.click({ force: true });
  }
  await expect(working.getByLabel('Message to anvil')).toHaveCount(0);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  // Its prompt shows what it asks and where to answer, with no way to answer here.
  const asking = page.locator('li[data-agent="r2"]');
  await expect(asking).toContainText('Bash: Run the tests');
  await expect(asking.getByRole('button', { name: 'Allow', exact: true })).toHaveCount(0);
  await expect(asking.getByRole('button', { name: 'Deny' })).toHaveCount(0);
  const answer = asking.getByRole('button', { name: 'Answer' });
  await expect(answer).toBeDisabled();
  await expect(asking).toContainText("bedrock doesn't let this device answer its agents in this workspace");
  await expect(asking.getByRole('button', { name: 'More for tinker' })).toHaveCount(0);  // no Task, and no History here
  // Its Task opens, since the Board syncs; History is this device's only.
  await working.getByRole('button', { name: 'More for anvil' }).click();
  await expect(page.getByRole('menuitem', { name: 'History' })).toHaveCount(0);
  await page.getByRole('menuitem', { name: 'Open Task' }).click();
  await expect(page).toHaveURL(/\?task=T-cccc3#board$/);
  expect(asked.filter(a => a.method === 'POST')).toEqual([]);
  expect(answered).toEqual([]);
});

test("the viewer can act in the permitted workspace and an open panel follows revocation", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, linked());
  await page.unroute('**/api/agents/live');
  let grants = ['default'];
  await page.route('**/api/agents/live', route => route.fulfill({ json: linked([device({
    answer_workspaces: grants,
    agents: [...remoteAgents(), agent({ id: 'outside', workspace: 'private' })],
  })]) }));
  await page.route('**/api/agents/remote/bbbbbbbb/*/conversation**', route => route.fulfill({ json: {
    client: 'claude', entries: [], start: 0, next: 0, size: 0, more_before: false, messages: [], transcript: true,
  } }));
  const actions: { path: string; body: unknown }[] = [];
  await page.route('**/api/agents/remote/bbbbbbbb/*/actions/*', route => {
    const path = new URL(route.request().url()).pathname;
    const body = route.request().postDataJSON();
    actions.push({ path, body });
    return route.fulfill({ json: path.endsWith('/answer') ? { state: 'delivered' } : path.endsWith('/stop') ? { stopped: true }
      : { message: { id: 'new', text: body.text, sent_at: now, state: 'waiting' } } });
  });
  await page.goto('/agents/#live');
  const working = page.locator('li[data-agent="r1"]');
  const asking = page.locator('li[data-agent="r2"]');
  const outside = page.locator('li[data-agent="outside"]');
  await expect(outside.getByRole('button', { name: 'Message' })).toBeDisabled();
  await working.getByRole('button', { name: 'Message' }).click();
  await working.getByLabel('Message to anvil').fill('Use the backup bucket');
  await working.getByRole('button', { name: 'Send' }).click();
  await expect(working.getByLabel('Message to anvil')).toHaveCount(0);
  await page.getByRole('group', { name: 'Show agents as' }).getByRole('button', { name: 'List' }).click();
  await expect(asking.getByRole('button', { name: 'Allow', exact: true })).toBeEnabled();
  await asking.getByRole('button', { name: 'Conversation' }).click();
  const promptPanel = page.getByRole('dialog', { name: 'tinker' });
  await promptPanel.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(promptPanel.getByTestId('prompt-answered')).toBeVisible();
  await page.keyboard.press('Escape');
  await working.getByRole('button', { name: 'Conversation' }).click();
  const panel = page.getByRole('dialog', { name: 'anvil' });
  await panel.getByLabel('Message to anvil').fill('Continue on the staging bucket');
  await panel.getByRole('button', { name: 'Send' }).click();
  await panel.getByRole('button', { name: 'Stop' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Stop' }).click();
  await expect.poll(() => actions.length).toBe(4);
  expect(actions).toEqual([
    { path: '/api/agents/remote/bbbbbbbb/r1/actions/message', body: { text: 'Use the backup bucket' } },
    { path: '/api/agents/remote/bbbbbbbb/r2/actions/answer', body: { prompt: permission.id, answer: { decision: 'allow' } } },
    { path: '/api/agents/remote/bbbbbbbb/r1/actions/message', body: { text: 'Continue on the staging bucket' } },
    { path: '/api/agents/remote/bbbbbbbb/r1/actions/stop', body: { run: 'run7' } },
  ]);
  grants = [];
  await expect(panel.getByLabel('Message to anvil')).toBeDisabled();
  await expect(panel.getByRole('button', { name: 'Stop' })).toBeDisabled();
});

test("Devices and Agents edit the same local grant", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, linked());
  const peer = {
    id: 'pair1', peer: { hostname: 'bedrock', fingerprint: 'bbbbbbbb', os: 'linux', user: 'user' },
    workspace: 'default', remote_workspace: 'default', relay: 'wss://relay.example', direction: 'both',
    enabled: true, state: 'active', created_at: now, last_seen: now, last_sync: null, last_error: '',
    lets_peer_answer: false,
  };
  await page.route('**/api/sync/peers', route => route.fulfill({ json: { peers: [peer] } }));
  await page.route('**/api/sync/peers/pair1', route => {
    const body = route.request().postDataJSON();
    expect(body.action).toBe('lets_peer_answer');
    peer.lets_peer_answer = body.enabled;
    return route.fulfill({ json: { peers: [peer] } });
  });
  await page.goto('/sync/');
  // The visible label alone names it, with the pair's workspace: one device can be paired in several.
  const grant = page.getByRole('switch', { name: 'Let bedrock answer my agents · default', exact: true });
  await expect(grant).toHaveAccessibleName('Let bedrock answer my agents · default');
  await expect(grant).not.toBeChecked();
  await grant.click();
  await expect(grant).toBeChecked();
  await page.goto('/agents/#live');
  await expect(grant).toHaveAccessibleName('Let bedrock answer my agents · default');
  await expect(grant).toBeChecked();
  await grant.click();
  await expect(grant).not.toBeChecked();
  expect(peer.lets_peer_answer).toBe(false);
});

// A remote agent's conversation (ADR 0251, T-z5222): same panel, trail from its device over the link;
// polls while open, keeps what was loaded when the device goes offline, message box disabled until Task 4.
async function mockRemoteConversation(page: Page) {
  const polls: string[] = [];
  const entries = [
    { kind: 'prompt', id: '0:p', at: now - 300, text: 'Retry the upload' },
    { kind: 'reply', id: '100:0', at: now - 290, text: 'Checking the **queue** first.' },
  ];
  // Its device keeps more messages than one frame holds: the newest come, with how many older ones did not.
  const messages = [{ id: 'm9', text: 'Use the EU bucket', sent_at: now - 200, state: 'delivered', via: 'tool',
    delivered_at: now - 190, note: null, task: null }];
  await page.route(/\/api\/agents\/remote\/bbbbbbbb\/r1\/conversation/, route => {
    const url = new URL(route.request().url());
    polls.push(url.searchParams.get('after') ?? 'first');
    if (polls.length >= 3) {
      return route.fulfill({ status: 503, json: { error: 'bedrock is offline', offline: true } });
    }
    const after = url.searchParams.get('after');
    if (after === null) {
      return route.fulfill({ json: { client: 'codex', entries, start: 0, next: 200, size: 200, more_before: false,
        messages, messages_left_out: 7, transcript: true } });
    }
    const fresh = polls.filter((p) => p !== 'first').length === 1
      ? [{ kind: 'reply', id: '200:0', at: now - 5, text: 'Queue is clear.' }] : [];
    return route.fulfill({ json: { client: 'codex', entries: fresh, start: Number(after), next: 300, size: 300,
      more_before: false, messages, messages_left_out: 7, transcript: true } });
  });
  return polls;
}

test("a linked device's Conversation opens its trail over the link, keeps it when offline, and leaves messaging disabled (ADR 0251)", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  let data = linked();
  await mockLive(page, data);
  await page.unroute('**/api/agents/live');  // what each poll reads, changed below
  await page.route('**/api/agents/live', route => route.fulfill({ json: data }));
  const polls = await mockRemoteConversation(page);
  await page.goto('/agents/#live');
  await page.locator('li[data-agent="r1"]').getByRole('button', { name: 'Conversation' }).click();
  const panel = page.getByRole('dialog', { name: 'anvil' });
  const trail = panel.getByRole('log', { name: 'Conversation with anvil' });
  await expect(trail.getByRole('article', { name: 'Prompt' })).toContainText('Retry the upload');
  await expect(trail.getByRole('article', { name: 'Reply' }).first()).toContainText('Checking the queue first.');
  await expect(panel.getByText(/Read from its transcript on bedrock/)).toBeVisible();
  await expect(trail.getByText('Queue is clear.')).toBeVisible();
  await expect(trail.getByRole('article', { name: 'Your message' })).toContainText('Use the EU bucket');
  await expect(trail.getByText(/Your 7 oldest messages to it are not shown: too much to send over the live link\. bedrock shows them all\./))
    .toBeVisible();
  await expect(panel.getByLabel('Message to anvil')).toBeDisabled();
  await expect(panel.getByRole('button', { name: 'Send' })).toBeDisabled();
  await expect(panel.getByText("bedrock doesn't let this device answer its agents in this workspace")).toBeVisible();
  // bedrock goes offline for Live too: the panel stays, says so and keeps what was loaded, past Live's next polls.
  data = linked([device({ online: false, report_at: null, agents: [] })]);
  await expect(page.locator('li[data-agent="r1"]')).toHaveCount(0);
  await expect(panel.getByText('bedrock is offline. What was already loaded stays.', { exact: true })).toBeVisible();
  await page.waitForTimeout(3500);
  await expect(panel).toBeVisible();
  await expect(panel.getByText('bedrock is offline. What was already loaded stays.', { exact: true })).toBeVisible();
  await expect(trail.getByText('Checking the queue first.')).toBeVisible();
  await expect(trail.getByText('Queue is clear.')).toBeVisible();
  // Closing the panel stops further polls.
  const beforeClose = polls.length;
  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await page.waitForTimeout(3000);
  expect(polls.length).toBe(beforeClose);
});

test("a linked device's hosted Cursor Conversation opens the peer trail, not this device's hosted panel (ADR 0251)", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const hosted = agent({
    id: 'h9', name: 'forge', client: 'cursor-hosted', hosted: true, title: 'Land the retry',
    directory: '/home/hunter/code/shop', project: 'shop', workspace: 'default',
    activity: { kind: 'thinking', label: 'Working', detail: '', since: now - 20, long: false },
  });
  let data = linked([device({ agents: [hosted], counts: { needs_answer: 0, waiting: 0, working: 1, idle: 0 } })]);
  await mockLive(page, data);
  await page.unroute('**/api/agents/live');
  await page.route('**/api/agents/live', route => route.fulfill({ json: data }));
  const remotePolls: string[] = [];
  const localHosted: string[] = [];
  await page.route(/\/api\/agents\/remote\/bbbbbbbb\/h9\/conversation/, route => {
    const url = new URL(route.request().url());
    remotePolls.push(url.searchParams.get('after') ?? 'first');
    if (remotePolls.length >= 3) {
      return route.fulfill({ status: 503, json: { error: 'bedrock is offline', offline: true } });
    }
    const after = url.searchParams.get('after');
    if (after === null) {
      // Split by version: r2, rewritten after r3 began, comes on the next poll; r3 is being written.
      return route.fulfill({ json: { client: 'cursor', entries: [
        { kind: 'prompt', id: 'p1', n: 1, v: 1, at: now - 40, text: 'Open the hosted trail' },
        { kind: 'reply', id: 'r3', n: 3, v: 3, at: now - 5, text: 'Still', open: true },
      ], start: 0, next: 3, size: 3, more_before: false, messages: [], transcript: true } });
    }
    // What changed since: r2 in its place, and r3 rewritten in place with its whole text.
    return route.fulfill({ json: { client: 'cursor', entries: [
      { kind: 'reply', id: 'r2', n: 2, v: 4, at: now - 30, text: 'Reading the **record** on bedrock.' },
      { kind: 'reply', id: 'r3', n: 3, v: 5, at: now - 5, text: 'Still writing. Done.' },
    ], start: Number(after), next: 5, size: 5, more_before: false, messages: [], transcript: true } });
  });
  await page.route(/\/api\/agents\/hosted\//, route => {
    localHosted.push(route.request().url());
    return route.fulfill({ status: 404, json: { error: 'No such hosted session on this device' } });
  });
  await page.goto('/agents/#live');
  await page.locator('li[data-agent="h9"]').getByRole('button', { name: 'Conversation' }).click();
  const panel = page.getByRole('dialog', { name: 'forge' });
  const trail = panel.getByRole('log', { name: 'Conversation with forge' });
  await expect(trail.getByRole('article', { name: 'Prompt' })).toContainText('Open the hosted trail');
  const replies = trail.getByRole('article', { name: 'Reply' });
  await expect(replies).toHaveCount(2);
  await expect(replies.nth(0)).toContainText('Reading the record on bedrock.');
  await expect(replies.nth(1)).toContainText('Still writing. Done.');
  await expect(trail.getByText('writing', { exact: true })).toHaveCount(0);
  await expect(panel.getByLabel('Message to forge')).toBeDisabled();
  await expect(panel.getByRole('button', { name: 'Send' })).toBeDisabled();
  expect(localHosted).toEqual([]);
  expect(remotePolls.length).toBeGreaterThanOrEqual(2);
  // Offline keeps the panel and what it loaded; the local hosted endpoint stays unused.
  data = linked([device({ online: false, report_at: null, agents: [] })]);
  await expect(page.locator('li[data-agent="h9"]')).toHaveCount(0);
  await expect(panel.getByText('bedrock is offline. What was already loaded stays.', { exact: true })).toBeVisible();
  await page.waitForTimeout(3500);
  await expect(panel).toBeVisible();
  await expect(trail.getByText('Reading the record on bedrock.')).toBeVisible();
  expect(localHosted).toEqual([]);
});

test("paired Live shows hosted prompt details before the host grants permission to answer", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const approval = { ...permission, id: 'hosted-approval', hosted: 'h9', client: 'cursor', expires_at: null,
    preview: 'Read fixture.txt', options: [{ kind: 'allow_once', name: 'Allow once' }] };
  const question = { ...approval, id: 'hosted-question', kind: 'question', description: 'Setup',
    questions: [{ question: 'Which colour?', multi: false, options: [{ label: 'Green' }, { label: 'Blue' }] }] };
  const hosted = agent({
    id: 'h9', name: 'forge', client: 'cursor-hosted', hosted: true, workspace: 'default', state: 'needs_answer',
    prompts: [approval, question],
    activity: { kind: 'thinking', label: 'Asks your permission', detail: '', since: now - 20, long: false,
      question: 'Read fixture.txt', prompt: approval },
  });
  let grants: string[] = [];
  await mockLive(page);
  await page.unroute('**/api/agents/live');
  await page.route('**/api/agents/live', route => route.fulfill({ json: linked([device({
    answer_workspaces: grants, agents: [hosted],
  })]) }));
  await page.route('**/api/agents/remote/bbbbbbbb/h9/conversation**', route => route.fulfill({ json: {
    client: 'cursor', entries: [], start: 0, next: 0, size: 0, more_before: false, messages: [], transcript: true,
  } }));
  const answers: unknown[] = [];
  await page.route('**/api/agents/remote/bbbbbbbb/h9/actions/answer', route => {
    answers.push(route.request().postDataJSON());
    return route.fulfill({ json: { state: 'delivered' } });
  });

  await page.goto('/agents/#live');
  const card = page.locator('li[data-agent="h9"]');
  await expect(card.getByTestId('prompt-answer').getByText('Read fixture.txt', { exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Allow once' })).toBeDisabled();
  await page.getByRole('group', { name: 'Show agents as' }).getByRole('button', { name: 'List' }).click();
  await expect(card.getByRole('button', { name: 'Allow once' })).toBeDisabled();
  await card.getByRole('button', { name: 'Conversation' }).click();
  const panel = page.getByRole('dialog', { name: 'forge' });
  await expect(panel).toContainText("Istaryo's session record on bedrock");
  await expect(panel.getByText('Which colour?', { exact: true })).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Green' })).toBeDisabled();
  await expect(panel.getByRole('button', { name: 'Skip' })).toBeDisabled();
  expect(answers).toEqual([]);

  grants = ['default'];
  await panel.getByRole('button', { name: 'Allow once' }).click();
  await panel.getByRole('button', { name: 'Green' }).click();
  await panel.getByRole('button', { name: 'Answer', exact: true }).click();
  await expect(panel.getByTestId('prompt-answered')).toHaveCount(2);
  expect(answers).toEqual([
    { prompt: approval.id, answer: { decision: 'allow' } },
    { prompt: question.id, answer: { decision: 'answer', answers: [{ options: [0] }] } },
  ]);
});

test("a linked device's agents fit a phone, and one that goes offline leaves for the Board's line", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await base(page, { mode: 'simple', tutorials: false });
  let data = linked();
  await mockLive(page, data);
  await page.unroute('**/api/agents/live');  // what each poll reads, changed below
  await page.route('**/api/agents/live', route => route.fulfill({ json: data }));
  await page.goto('/agents/#live');
  const bedrock = page.getByRole('region', { name: 'On bedrock, 2 agents' });
  await expect(bedrock.locator('li[data-agent="r1"]')).toBeVisible();
  await expect(bedrock.locator('li[data-agent="r1"]').getByRole('button', { name: 'Message' })).toBeDisabled();
  for (const layout of ['Cards', 'List']) {
    await page.getByRole('group', { name: 'Show agents as' }).getByRole('button', { name: layout }).click();
    await expect(bedrock.locator('li[data-agent="r2"]')).toContainText("bedrock doesn't let this device answer its agents in this workspace");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, layout).toBeLessThanOrEqual(1);
  }
  // bedrock goes offline: its section leaves within a poll, and its holder is back on the Board-derived line.
  const holder = { name: 'anvil', client: 'codex', device: 'bbbbbbbb', task: 'T-cccc3', title: 'Upload retries', project: 'shop',
    status: 'in_progress', next: 'Retry on 503', progress_at: now - 300, stalling: false };
  data = { ...linked([device({ online: false, report_at: null, agents: [] })]), others: [holder] };
  await expect(bedrock).toHaveCount(0);
  const others = page.getByRole('region', { name: 'On other devices' });
  await expect(others).toContainText('Upload retries');
  await expect(others).toContainText('Codex · bedrock');
  await expect(others).toContainText('bedrock is offline');
  await expect(page.locator('li[data-agent="r1"]')).toHaveCount(0);
});

test("a card shows the person's last messages and how far each got (ADR 0245)", async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const list: { state: unknown; [key: string]: unknown }[] = agents();
  list[0] = { ...list[0], messages: [
    { id: 'm1', text: 'Use the new tax table', sent_at: now - 120, state: 'delivered', via: 'tool', delivered_at: now - 100, note: null, task: 'T-aaaa1' },
    { id: 'm2', text: 'Then run the tests', sent_at: now - 30, state: 'waiting', via: null, delivered_at: null, note: null, task: null },
  ] };
  await mockLive(page, report(list));
  await page.goto('/agents/#live');
  const sent = page.locator('li[data-agent="w1"]').getByRole('list', { name: 'Your messages' });
  await expect(sent.getByRole('listitem')).toHaveCount(2);
  await expect(sent.getByRole('listitem').first()).toContainText('Told after its next tool call');
  await expect(sent.getByRole('listitem').first()).toContainText('also on T-aaaa1');
  await expect(sent.getByRole('listitem').last()).toContainText('Waiting for its next tool call');
});

test('an agent that needs your answer comes first and says what it asks (ADR 0246)', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const list: { state: unknown; [key: string]: unknown }[] = agents();
  list.push(agent({ id: 'n1', name: 'anvil', state: 'needs_answer', question: 'Which database should it use?', since: now - 50,
    activity: { kind: 'asking', label: 'Asks you to choose', detail: '', since: now - 50, long: false, rule: 'choice',
      question: 'Which database should it use?', options: ['Postgres', 'SQLite'], hint: 'Answer it in its terminal' } }));
  list.push(agent({ id: 'n2', name: 'quartz', state: 'needs_answer', question: 'Should I also update the docs?', since: now - 20,
    activity: { kind: 'asking', label: 'Asked you something', detail: '', since: now - 20, long: false, rule: 'question',
      question: 'Should I also update the docs?', options: [], hint: 'Asked you something' } }));
  await mockLive(page, report(list));
  await page.goto('/agents/#live');
  await expect(page.getByRole('group', { name: 'Agents right now' })).toContainText('2 need your answer');
  const shop = page.getByRole('region', { name: /^shop,/ });
  await expect(shop.locator('li[data-agent]').first()).toHaveAttribute('data-agent', /^n[12]$/);
  const choosing = page.locator('li[data-agent="n1"]').getByTestId('needs-answer');
  await expect(choosing).toContainText('Which database should it use?');
  await expect(choosing.getByRole('list', { name: 'Its choices' }).getByRole('listitem')).toHaveText(['Postgres', 'SQLite']);
  await expect(choosing).toContainText('Answer it in its terminal.');
  const asked = page.locator('li[data-agent="n2"]').getByTestId('needs-answer');
  await expect(asked).toContainText('Should I also update the docs?');
  await expect(asked).toContainText('Answer it in its terminal, or send it a message.');
});

// The conversation panel (ADR 0244): the whole trail from the transcript, tool
// calls folded, the person's messages with how far each got, and a box to send.
async function mockConversation(page: Page) {
  let polls = 0;
  const entries = [
    { kind: 'prompt', id: '0:p', at: now - 300, text: 'Fix the tax rounding' },
    { kind: 'reply', id: '100:0', at: now - 290, text: 'Running the **tests** first.' },
    { kind: 'tool', id: '100:c1', at: now - 289, call: 'c1', tool: 'Bash', label: 'Testing', detail: 'pytest -q', input: '{"command": "pytest -q"}' },
    { kind: 'result', id: '200:c1', at: now - 280, call: 'c1', text: '3 passed', error: false },
    { kind: 'context', id: '300:c', at: now - 200, text: "From the user, sent from Imprint's dashboard:\n- Use the new tax table", origin: 'peer' },
  ];
  const messages = [{ id: 'm1', text: 'Use the new tax table', sent_at: now - 210, state: 'delivered', via: 'inbox', delivered_at: now - 205,
    note: null, task: 'T-aaaa1', seen_at: now - 200 }];
  await page.route(/\/api\/agents\/w1\/conversation/, route => {
    const after = new URL(route.request().url()).searchParams.get('after');
    if (after === null) {
      return route.fulfill({ json: { client: 'claude', entries, start: 0, next: 400, size: 400, more_before: false, messages, transcript: true } });
    }
    polls += 1;
    const fresh = polls === 1 ? [{ kind: 'reply', id: '400:0', at: now - 5, text: 'Switched to the new table.' }] : [];
    return route.fulfill({ json: { client: 'claude', entries: fresh, start: Number(after), next: 500, size: 500, more_before: false,
      messages, transcript: true } });
  });
}

for (const [mode, width] of [['advanced', 1280], ['simple', 390]] as const) {
  test(`${mode} at ${width}px: the conversation panel shows the whole trail and sends a message (ADR 0244)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode, tutorials: false });
    const asked = await mockLive(page);
    await mockConversation(page);
    await page.goto('/agents/#live');
    await page.locator('li[data-agent="w1"]').getByRole('button', { name: 'Conversation' }).click();
    const panel = page.getByRole('dialog', { name: 'grimforge' });
    const trail = panel.getByRole('log', { name: 'Conversation with grimforge' });
    await expect(trail.getByRole('article', { name: 'Prompt' })).toContainText('Fix the tax rounding');
    await expect(trail.getByRole('article', { name: 'Reply' }).first()).toContainText('Running the tests first.');
    // A tool call is one line until opened, with its result inside.
    const tool = trail.getByRole('button', { name: /Testing\s*pytest -q/ });
    await expect(tool).toHaveAttribute('aria-expanded', 'false');
    await expect(trail.getByText('3 passed')).toHaveCount(0);
    await tool.click();
    await expect(trail.getByText('3 passed')).toBeVisible();
    await expect(trail.getByRole('button', { name: /A message delivered to its inbox/ })).toBeVisible();
    await expect(trail.getByRole('article', { name: 'Your message' }).getByTestId('message-state'))
      .toHaveText('Delivered as a peer message · seen · also on T-aaaa1');
    // What was written since shows while the panel is open.
    await expect(trail.getByText('Switched to the new table.')).toBeVisible();
    await panel.getByLabel('Message to grimforge').fill('Then run the linter');
    await panel.getByRole('button', { name: 'Send' }).click();
    await expect.poll(() => asked.find(a => a.path === '/api/agents/w1/messages' && a.method === 'POST')?.body).toEqual({ text: 'Then run the linter' });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
}

// A Cursor CLI session's trail (ADR 0276): the person's query, replies, tool
// rows that say Cursor records no results, and turn ends; only prompts and
// lines read while open have a time, and no message is marked seen.
async function mockCursorConversation(page: Page) {
  let polls = 0;
  const entries = [
    { kind: 'prompt', id: '0:p', at: now - 600, text: 'Fix the coupon field' },
    { kind: 'reply', id: '200:0', at: null, text: 'Reading the **form** first.' },
    { kind: 'tool', id: '200:1', at: null, call: null, tool: 'Read', label: 'Reading code', detail: 'coupon.tsx',
      input: '{"path": "coupon.tsx"}', no_result: true },
    { kind: 'reply', id: '400:0', at: null, text: 'Fixed it. Push?' },
    { kind: 'turn', id: '500:t', at: null, status: 'success', error: false },
    { kind: 'prompt', id: '600:p', at: now - 120, text: 'Yes, push it' },
    { kind: 'turn', id: '700:t', at: null, status: 'error', error: true },
  ];
  const messages = [{ id: 'm2', text: 'Keep the old field too', sent_at: now - 300, state: 'delivered', via: 'reply', delivered_at: now - 290,
    note: null, task: null, seen_at: null }];
  await page.route(/\/api\/agents\/k1\/conversation/, route => {
    const after = new URL(route.request().url()).searchParams.get('after');
    if (after === null) {
      return route.fulfill({ json: { client: 'cursor', entries, start: 0, next: 800, size: 800, more_before: false, messages, transcript: true } });
    }
    polls += 1;
    const fresh = polls === 1 ? [{ kind: 'reply', id: '800:0', at: now - 5, text: 'Trying the push again.' }] : [];
    return route.fulfill({ json: { client: 'cursor', entries: fresh, start: Number(after), next: 900, size: 900, more_before: false,
      messages, transcript: true } });
  });
}

for (const [mode, width] of [['advanced', 1280], ['simple', 390]] as const) {
  test(`${mode} at ${width}px: a Cursor CLI session's conversation shows its trail without tool results (ADR 0276)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await base(page, { mode, tutorials: false });
    await mockLive(page, report([agent({ id: 'k1', name: 'tinker', client: 'cursor', client_version: '2026.11.22', model: null,
      board_session: 'process:k1', tokens: null, activity: { kind: 'thinking', label: 'Thinking', detail: '', since: now - 100, long: false } })]));
    await mockCursorConversation(page);
    await page.goto('/agents/#live');
    await page.locator('li[data-agent="k1"]').getByRole('button', { name: 'Conversation' }).click();
    const panel = page.getByRole('dialog', { name: 'tinker' });
    await expect(panel).toContainText('Cursor');
    const trail = panel.getByRole('log', { name: 'Conversation with tinker' });
    await expect(trail.getByText('Its transcript is not found yet')).toHaveCount(0);
    await expect(trail.getByRole('article', { name: 'Prompt' }).first()).toContainText('Fix the coupon field');
    await expect(trail.getByRole('article', { name: 'Reply' }).first()).toContainText('Reading the form first.');
    // A tool row is never "running" and says why it has no result.
    const tool = trail.getByRole('button', { name: /Reading code\s*coupon\.tsx/ });
    await expect(tool).not.toContainText('running');
    await tool.click();
    await expect(trail.getByText('Cursor records no tool results.')).toBeVisible();
    await expect(trail.getByRole('separator', { name: 'Turn ended', exact: true })).toBeVisible();
    await expect(trail.getByRole('separator', { name: 'Turn ended: error' })).toBeVisible();
    // The message sits where it was sent, after the first turn's work, told but never marked seen.
    const message = trail.getByRole('article', { name: 'Your message' });
    await expect(message.getByTestId('message-state')).toHaveText('Told on its next Istaryo reply');
    const order = await trail.locator('article, [role="separator"]').evaluateAll(nodes =>
      nodes.map(n => n.getAttribute('aria-label') + ':' + (n.textContent ?? '').slice(0, 40)));
    expect(order.findIndex(o => o.startsWith('Your message'))).toBeGreaterThan(order.findIndex(o => o.includes('Fixed it. Push?')));
    expect(order.findIndex(o => o.startsWith('Your message'))).toBeLessThan(order.findIndex(o => o.includes('Yes, push it')));
    await expect(trail.getByText('Trying the push again.')).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
}

// Grok's and OpenCode's sessions (ADR 0478): a terminal can go on with another
// conversation, and OpenCode has one server for several at once.
test('the conversation panel starts over when a Grok session goes on with another conversation', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, report([agent({ id: 'g1', name: 'forge', client: 'grok', client_version: '2.0.21', model: 'grok-code',
    board_session: 'process:g1' })]));
  let anew = false;
  await page.route(/\/api\/agents\/g1\/conversation/, route => {
    const after = new URL(route.request().url()).searchParams.get('after');
    const text = anew ? 'Now the delivery page' : 'Fix the tax rounding';
    return route.fulfill({ json: { client: 'grok', conversation: anew ? 'two' : 'one', start: 0, next: 400, size: 400, more_before: false, messages: [],
      transcript: true, entries: after === null ? [{ kind: 'prompt', id: '0:p', at: now - 300, text }] : [] } });
  });
  await page.goto('/agents/#live');
  await expect(page.locator('li[data-agent="g1"]')).toContainText('Grok');
  await page.locator('li[data-agent="g1"]').getByRole('button', { name: 'Conversation' }).click();
  const trail = page.getByRole('log', { name: 'Conversation with forge' });
  await expect(trail.getByRole('article', { name: 'Prompt' })).toContainText('Fix the tax rounding');
  anew = true;
  await expect(trail.getByRole('article', { name: 'Prompt' })).toHaveText(/Now the delivery page/);
  await expect(trail.getByText('Fix the tax rounding')).toHaveCount(0);
});

test('OpenCode conversations that share a server are read, not written to', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, report([agent({ id: 'o1~ses_two', name: null, client: 'opencode', client_version: '2.5.1', model: 'one',
    board_session: 'process:o1~ses_two', served_by: 'o1' }), agent({ id: 'o1', name: 'smelter', client: 'opencode', served_by: 'o1' })]));
  await page.route(/\/api\/agents\/o1~ses_two\/conversation/, route => route.fulfill({ json: { client: 'opencode', conversation: 'ses_two', start: 0,
    next: 400, size: 400, more_before: false, messages: [], transcript: true, entries: [{ kind: 'prompt', id: '0:p', at: now - 300, text: 'Read the notes' }] } }));
  await page.goto('/agents/#live');
  await page.locator('li[data-agent="o1~ses_two"]').getByRole('button', { name: 'Conversation' }).click();
  const panel = page.getByRole('dialog', { name: 'OpenCode' });
  await expect(panel.getByRole('article', { name: 'Prompt' })).toContainText('Read the notes');
  await expect(panel.getByLabel('Message to OpenCode')).toBeDisabled();
  await expect(panel).toContainText('OpenCode has one connection to Istaryo for every conversation in this folder');
  await page.keyboard.press('Escape');
  await page.route(/\/api\/agents\/o1\/conversation/, route => route.fulfill({ json: { client: 'opencode', conversation: 'ses_one', start: 0,
    next: 400, size: 400, more_before: false, messages: [], transcript: true, entries: [] } }));
  await page.locator('li[data-agent="o1"]').getByRole('button', { name: 'Conversation' }).click();
  await expect(page.getByRole('dialog', { name: 'smelter' }).getByLabel('Message to smelter')).toBeDisabled();
});

// Claude Code's permission prompts and questions, answered on the card (ADR 0249).
const permission = { id: 'aaaa000011112222', tool: 'Bash', kind: 'permission', description: 'Run the tests', preview: 'npm test',
  questions: [], suggestions: ["Allow Bash(npm test:*) in this project's local settings"], created_at: now - 20, expires_at: now + 3600 };
const question = { id: 'bbbb000011112222', tool: 'AskUserQuestion', kind: 'question', description: null, preview: '', suggestions: [],
  questions: [
    { question: 'Which colour?', header: 'Colour', multi: false, options: [{ label: 'Blue', description: 'Calm' }, { label: 'Red', description: '' }] },
    { question: 'Which extras?', header: 'Extras', multi: true, options: [{ label: 'Tests', description: '' }, { label: 'Docs', description: '' }] }],
  created_at: now - 10, expires_at: now + 3600 };

function prompted(id: string, prompt: typeof permission | typeof question) {
  return agent({ id, name: id === 'p1' ? 'anvil' : 'quill', state: 'needs_answer', prompts: [prompt],
    activity: { kind: prompt.kind === 'question' ? 'asking' : 'testing', label: prompt.kind === 'question' ? 'Asks you to choose' : 'Asks your permission',
      detail: '', since: prompt.created_at, long: false, rule: prompt.kind === 'question' ? 'choice' : 'permission', question: 'x', options: [],
      hint: 'Answer it here or in its terminal', prompt } });
}

async function mockAnswers(page: Page) {
  const answered: { id: string; body: unknown }[] = [];
  await page.route(/\/api\/agents\/prompts\/[^/]+\/answer$/, route => {
    const id = new URL(route.request().url()).pathname.split('/')[4];
    answered.push({ id, body: JSON.parse(route.request().postData()!) });
    return route.fulfill({ json: { state: 'delivered' } });
  });
  return answered;
}

test('Live answers a permission prompt and a question on the card', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, report([prompted('p1', permission), prompted('p2', question)]));
  const answered = await mockAnswers(page);
  await page.goto('/agents/#live');
  await expect(page.getByRole('group', { name: 'Agents right now' })).toContainText('2 need your answer');
  const asking = page.locator('li[data-agent="p1"]');
  await expect(asking).toContainText('Asks your permission');
  await expect(asking).toContainText('Bash: Run the tests');
  await expect(asking).toContainText('npm test');
  await expect(asking).toContainText("Allow always: Allow Bash(npm test:*) in this project's local settings.");
  await asking.getByRole('button', { name: 'Deny' }).click();
  await asking.getByLabel('Why (optional)').fill('Use make test');
  await asking.getByRole('button', { name: 'Deny' }).click();
  await expect(asking.getByTestId('prompt-answered')).toBeVisible();
  expect(answered[0]).toEqual({ id: permission.id, body: { decision: 'deny', message: 'Use make test' } });

  const choosing = page.locator('li[data-agent="p2"]');
  const answer = choosing.getByRole('button', { name: 'Answer' });
  await expect(answer).toBeDisabled();
  await choosing.getByRole('group', { name: 'Which colour?' }).getByRole('button', { name: 'Blue' }).click();
  await choosing.getByRole('group', { name: 'Which colour?' }).getByRole('button', { name: 'Red' }).click();
  await expect(choosing.getByRole('button', { name: 'Red' })).toHaveAttribute('aria-pressed', 'true');
  await expect(choosing.getByRole('button', { name: 'Blue' })).toHaveAttribute('aria-pressed', 'false');
  const extras = choosing.getByRole('group', { name: 'Which extras?' });
  await extras.getByRole('button', { name: 'Tests' }).click();
  await extras.getByRole('button', { name: 'Docs' }).click();
  await choosing.getByLabel('Your own answer to: Which extras?').fill('Lint');
  await answer.click();
  await expect(choosing.getByTestId('prompt-answered')).toBeVisible();
  expect(answered[1]).toEqual({ id: question.id, body: { decision: 'answer', answers: [{ options: [1] }, { options: [0, 1], text: 'Lint' }] } });
});

// A Cursor CLI call about to be asked in its terminal: Deny here, Allow there (ADR 0277).
const cursorCall = { id: 'cccc000011112222', tool: 'Shell', kind: 'permission', description: null, preview: 'touch notes.txt',
  questions: [], suggestions: [], created_at: now - 2, expires_at: now + 8, client: 'cursor', terminal_allow: true };

test('a Cursor CLI call on the card is denied here or sent to its terminal, never allowed here', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const cursorAgent = (id: string, call: typeof cursorCall) => agent({
    id, name: id, client: 'cursor', state: 'needs_answer', prompts: [call],
    activity: { kind: 'running', label: 'Asks your permission', detail: '', since: call.created_at, long: false, rule: 'permission',
      question: 'Shell: touch notes.txt', options: [], hint: 'Deny it here, or allow it in its terminal', prompt: call } });
  await mockLive(page, report([cursorAgent('c1', cursorCall), cursorAgent('c2', { ...cursorCall, id: 'dddd000011112222' })]));
  const answered = await mockAnswers(page);
  await page.goto('/agents/#live');
  const asking = page.locator('li[data-agent="c1"]');
  await expect(asking).toContainText('touch notes.txt');
  await expect(asking).toContainText('Allow it in its terminal');
  await expect(asking.getByRole('button', { name: 'Allow', exact: true })).toHaveCount(0);
  await asking.getByRole('button', { name: 'Deny' }).click();
  await asking.getByLabel('Why (optional)').fill('Not in this folder');
  await asking.getByRole('button', { name: 'Deny' }).click();
  await expect(asking.getByTestId('prompt-answered')).toContainText('waiting for Cursor');
  expect(answered[0]).toEqual({ id: cursorCall.id, body: { decision: 'deny', message: 'Not in this folder' } });
  const other = page.locator('li[data-agent="c2"]');
  await other.getByRole('button', { name: 'Ask in the terminal now' }).click();
  await expect(other.getByTestId('prompt-answered')).toBeVisible();
  expect(answered[1]).toEqual({ id: 'dddd000011112222', body: { decision: 'terminal' } });
});

// A Codex approval request about to be asked in its terminal: Allow or Deny here, nothing else (ADR 0515).
const codexRequest = { id: 'eeee000011112222', tool: 'Bash', kind: 'permission', description: 'Allow `touch notes.txt` outside the read-only sandbox?',
  preview: 'touch notes.txt', questions: [], suggestions: [], created_at: now - 2, expires_at: now + 13, client: 'codex' };

test('a Codex request on the card is allowed or denied here before its terminal asks', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  const codexAgent = (id: string, request: typeof codexRequest) => agent({
    id, name: id, client: 'codex', state: 'needs_answer', prompts: [request],
    activity: { kind: 'running', label: 'Asks your permission', detail: '', since: request.created_at, long: false, rule: 'permission',
      question: `Bash: ${request.description}`, options: [], hint: 'Allow or deny it here; its terminal asks once this closes', prompt: request } });
  await mockLive(page, report([codexAgent('x1', codexRequest), codexAgent('x2', { ...codexRequest, id: 'ffff000011112222' })]));
  const answered = await mockAnswers(page);
  await page.goto('/agents/#live');
  const asking = page.locator('li[data-agent="x1"]');
  await expect(asking).toContainText('outside the read-only sandbox');
  await expect(asking).toContainText('touch notes.txt');
  await expect(asking).toContainText('Codex asks in its terminal if nobody answers here within 15 seconds of asking.');
  await expect(asking.getByRole('button', { name: 'Allow always' })).toHaveCount(0);
  await expect(asking.getByRole('button', { name: 'Ask in the terminal now' })).toHaveCount(0);
  await asking.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(asking.getByTestId('prompt-answered')).toContainText('waiting for Codex');
  await expect(page.getByText('Codex has it.')).toBeVisible();
  expect(answered[0]).toEqual({ id: codexRequest.id, body: { decision: 'allow' } });
  const other = page.locator('li[data-agent="x2"]');
  await other.getByRole('button', { name: 'Deny' }).click();
  await other.getByLabel('Why (optional)').fill('not today');
  await other.getByRole('button', { name: 'Deny' }).click();
  await expect(other.getByTestId('prompt-answered')).toBeVisible();
  expect(answered[1]).toEqual({ id: 'ffff000011112222', body: { decision: 'deny', message: 'not today' } });
});

test('Allow always applies Claude Code\'s suggestion, and a failed answer says why', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await mockLive(page, report([prompted('p1', permission)]));
  let first = true;
  const bodies: unknown[] = [];
  await page.route(/\/api\/agents\/prompts\/[^/]+\/answer$/, route => {
    bodies.push(JSON.parse(route.request().postData()!));
    if (first) { first = false; return route.fulfill({ status: 409, json: { error: 'This prompt was answered or has ended' } }); }
    return route.fulfill({ json: { state: 'sent' } });
  });
  await page.goto('/agents/#live');
  const asking = page.locator('li[data-agent="p1"]');
  await asking.getByRole('button', { name: 'Allow always' }).click();
  await expect(page.getByText('This prompt was answered or has ended')).toBeVisible();
  await asking.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(page.getByText('Claude Code takes it within a moment.')).toBeVisible();
  expect(bodies).toEqual([{ decision: 'allow_always' }, { decision: 'allow' }]);
});
