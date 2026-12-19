import { expect, test, type Locator, type Page } from '@playwright/test';
import { base } from './ui-fixtures';

const folder = '/home/alex/code/shop';
const switchId = 'conversation-42';
const remoteControl = (within: Locator) => within.getByRole('switch', { name: 'Remote control', exact: true });

async function mockLive(page: Page) {
  const now = Math.floor(Date.now() / 1000);
  await page.clock.setFixedTime(now * 1000);
  const agent = {
    id: 'server', name: 'Rook', client: 'opencode', directory: folder, workspace: 'default', project: 'shop',
    state: 'working', started_at: now - 3600, last_seen: now, actions: [], task: null, tokens: null, transcript: true,
    activity: { kind: 'testing', label: 'Testing', since: now - 30, detail: '', long: false },
  };
  // OpenCode's main card can change conversations. Only the switch id selects the one on show.
  const control = { id: switchId, on: true, by: 'agent', at: now - 180 };
  const hosted = { ...agent, id: 'host', name: 'Scout', client: 'cursor-hosted', hosted: true,
    remote_control: { id: 'host', on: true, by: 'setting', at: now - 600 } };
  const agents = [
    { ...agent, remote_control: control }, hosted,
    { ...agent, id: 'none', name: 'Quill', remote_control: null },
    { ...agent, id: 'unknown', name: 'Finch', directory: null, remote_control: { ...control, id: 'unknown' } },
  ];
  // A paired device can use the same card id as this device and allow answers.
  const devices = [{ fingerprint: 'bbbbbbbb', name: 'bedrock', online: true, report_at: now, truncated: 0,
    answer_workspaces: ['default'], agents: [{ ...agent, name: 'Anvil' }] }];
  await page.route('**/api/agents/live', route => route.fulfill({ json: {
    now, device: 'device-a', agents, devices, others: [], today: [], counts: { working: agents.length, waiting: 0, idle: 0, others: 1 },
  } }));
  await page.route('**/api/agents/**/conversation**', route => route.fulfill({ json: {
    entries: [], messages: [], transcript: true, start: 0, next: 0, more_before: false,
  } }));
  await page.route('**/api/agents/hosted/host/conversation**', route => route.fulfill({ json: {
    session: { ...hosted, title: 'Scout', label: 'Cursor CLI', mode: 'agent', prompts: [], queue: [], notice: '' },
    entries: [], version: 1,
  } }));
  const requests: { method: string; secret: string; body: unknown }[] = [];
  await page.route('**/api/agents/remote-control', route => {
    const request = route.request();
    const body = request.postDataJSON();
    requests.push({ method: request.method(), secret: request.headers()['x-imprint-dashboard'], body });
    if (body.id === 'host') return route.fulfill({ status: 409, json: { error: 'No matching active session in this folder', sessions: [] } });
    const on = body.action === 'on';
    Object.assign(control, { on, by: on ? 'person' : null, at: on ? now : null });
    return route.fulfill({ json: { session: { ...control, directory: folder, name: agent.name, client: agent.client, workspace: 'default' } } });
  });
  return requests;
}

for (const [mode, width] of [['advanced', 1280], ['simple', 390]] as const) {
  test.describe(`Live remote control in ${mode} at ${width}px`, () => {
    test.use({ viewport: { width, height: 844 } });
    test.beforeEach(async ({ page }) => { await base(page, { mode, tutorials: false }); });

    test('the card and panel share who turned it on and change only this conversation', async ({ page }) => {
      const requests = await mockLive(page);
      await page.goto('/agents/#live');
      const card = page.getByRole('listitem', { name: 'Rook, Testing' });
      const panel = page.getByRole('dialog', { name: 'Rook' });
      const byAgent = 'Turned on by the agent, 3 min ago';
      await expect(remoteControl(card)).toBeChecked();
      await expect(remoteControl(card)).toHaveAccessibleDescription(byAgent);
      await expect(card.getByText(byAgent)).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      await card.getByRole('button', { name: 'Conversation' }).click();
      await expect(remoteControl(panel)).toBeChecked();
      await expect(remoteControl(panel)).toHaveAccessibleDescription(byAgent);
      await expect(panel.getByText(byAgent)).toBeVisible();
      // Both places must reflect the POST even if the next Live report is unavailable.
      await page.route('**/api/agents/live', route => route.fulfill({ status: 503, json: { error: 'Offline' } }));
      await remoteControl(panel).click();
      await expect(remoteControl(panel)).not.toBeChecked();
      await expect(panel.getByText(/Turned on by/)).toHaveCount(0);
      await panel.getByRole('button', { name: 'Close' }).click();
      await expect(remoteControl(card)).not.toBeChecked();
      await expect(card.getByText(/Turned on by/)).toHaveCount(0);
      await remoteControl(card).click();
      await expect(remoteControl(card)).toBeChecked();
      await expect(card.getByText('Turned on by you, just now')).toBeVisible();
      await card.getByRole('button', { name: 'Conversation' }).click();
      await expect(remoteControl(panel)).toBeChecked();
      await expect(panel.getByText('Turned on by you, just now')).toBeVisible();
      expect(await panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
      expect(requests).toEqual(['off', 'on'].map(action => ({
        method: 'POST', secret: 'test-dashboard-secret', body: { folder, action, id: switchId },
      })));
    });

    test('a hosted session keeps its setting and shows why a change failed', async ({ page }) => {
      await mockLive(page);
      await page.goto('/agents/#live');
      const card = page.getByRole('listitem', { name: 'Scout, Testing' });
      const bySetting = 'Turned on by a setting, 10 min ago';
      await expect(remoteControl(card)).toBeChecked();
      await expect(card.getByText(bySetting)).toBeVisible();
      await card.getByRole('button', { name: 'Conversation' }).click();
      const panel = page.getByRole('dialog', { name: 'Scout' });
      await expect(panel.getByText(bySetting)).toBeVisible();
      await remoteControl(panel).click();
      await expect(page.getByText('No matching active session in this folder')).toBeVisible();
      await expect(remoteControl(panel)).toBeEnabled();
      await expect(remoteControl(panel)).toBeChecked();
      await expect(panel.getByText(bySetting)).toBeVisible();
    });

    test('only available local switches appear and a change needs a folder', async ({ page }) => {
      await mockLive(page);
      await page.goto('/agents/#live');
      const noFolder = page.getByRole('listitem', { name: 'Finch, Testing' });
      await expect(remoteControl(noFolder)).toBeDisabled();
      await expect(remoteControl(noFolder)).toBeChecked();
      await expect(noFolder).toContainText("Istaryo needs the session's folder");
      for (const name of ['Anvil', 'Quill']) {
        const card = page.getByRole('listitem', { name: `${name}, Testing` });
        await expect(card).toBeVisible();
        await expect(remoteControl(card)).toHaveCount(0);
        await card.getByRole('button', { name: 'Conversation' }).click();
        const panel = page.getByRole('dialog', { name });
        await expect(panel).toBeVisible();
        await expect(remoteControl(panel)).toHaveCount(0);
        await panel.getByRole('button', { name: 'Close' }).click();
      }
    });
  });
}
