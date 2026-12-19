import { expect, test, type Page } from '@playwright/test';

test.use({ viewport: { width: 360, height: 740 } });

async function phone(page: Page, grant = true) {
  const calls: string[] = [];
  const writes: unknown[] = [];
  const prompt = { id: 'perm', kind: 'permission', tool: 'Bash', preview: 'printf hello', questions: [], suggestions: [] };
  const agent = { id: 'a', workspace: 'team', state: 'needs_answer', name: 'Field agent', prompts: [prompt], dispatched: { run: 'r' } };
  const data: Record<string, unknown> = {
    status: { pairs: [{ name: 'Laptop', workspace: 'team' }], pairing: {} },
    board: [{ id: 'T-test', project: 'field', status: 'backlog', title: 'Plans' }],
    needs: [], notes: { notes: [], total: 0 },
    live: [{ name: 'Laptop', fingerprint: 'fp', online: true, answer_workspaces: grant ? ['team'] : [], report: { agents: [agent] } }],
    artifacts: [{ id: 'paper', title: 'Brief', kind: 'page' }],
    artifact: { title: 'Brief', version: 'v', type: 'text/html', path: 'index.html', files: ['index.html'],
      text: '<p>Local preview</p><script>parent.document.title="ran"</script>', comments: [] },
  };
  await page.route('**/api/**', async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    calls.push(path);
    expect(req.headers()['x-imprint-dashboard']).toBe('unlock');
    if (path.includes('/change/')) writes.push([path.split('/').pop(), req.postDataJSON()]);
    await route.fulfill({ json: data[path.split('/').pop()!] ?? {} });
  });
  await page.goto('/satellite/#dashboard=unlock');
  await expect(page.getByRole('heading', { name: 'Board' })).toBeVisible();
  expect(page.url()).not.toContain('unlock');
  return { calls, writes };
}

test('the phone shows portable pages and writes Tasks and Notes to the local backend', async ({ page }) => {
  const { calls, writes } = await phone(page);
  await expect(page.getByRole('navigation')).toHaveCount(1);
  await expect(page.getByRole('link')).toHaveCount(0);
  await page.getByText('New Task').click();
  await page.getByLabel('Task title').fill('Plans');
  await page.getByLabel('Project').fill('field');
  await page.getByText('Add to Backlog').click();
  await expect(page.getByText('New Task')).toBeVisible();
  await page.getByRole('button', { name: 'Notes' }).click();
  await page.getByText('New Note').click();
  await page.getByLabel('Note text').fill('Local draft');
  await page.getByText('Save Note').click();
  await expect(page.getByText('New Note')).toBeVisible();
  expect(writes).toEqual([['create', { title: 'Plans', project: 'field', description: '' }],
    ['save-note', { title: '', body: 'Local draft' }]]);
  await page.getByText('More', { exact: true }).click();
  await expect(page.getByText('Skills and personas')).toBeVisible();
  await expect(page.getByText('Core memories')).toBeVisible();
  await page.getByText('Artifacts').click();
  await page.getByText('Brief').click();
  await expect(page.frameLocator('iframe').getByText('Local preview')).toBeVisible();
  await expect(page.locator('iframe')).toHaveAttribute('sandbox', '');
  expect(await page.title()).not.toBe('ran');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
  expect(calls.every(path => path.startsWith('/api/satellite/'))).toBe(true);
});

test('a canceled answer requires another native confirmation, as do messages and stops', async ({ page }) => {
  const { writes } = await phone(page);
  const approvals: unknown[] = [];
  page.on('dialog', async dialog => {
    expect(dialog.message()).toBe('agent');
    approvals.push(JSON.parse(dialog.defaultValue()));
    if (approvals.length === 1) await dialog.dismiss();
    else await dialog.accept('{"state":"delivered"}');
  });
  await page.getByText('Needs you').click();
  const allow = page.getByRole('button', { name: 'Allow', exact: true });
  await allow.click();
  await expect(page.getByText('Confirmation canceled.')).toBeVisible();
  await allow.click();
  await expect(page.getByTestId('prompt-answered')).toBeVisible();
  await page.getByLabel('Message', { exact: true }).fill('Go ahead');
  await page.getByText('Send message').click();
  await page.getByText('Stop run').click();
  const answer = { fingerprint: 'fp', op: 'answer', body: { agent: 'a', prompt: 'perm', answer: { decision: 'allow' } } };
  expect(approvals).toEqual([answer, answer, { fingerprint: 'fp', op: 'message', body: { agent: 'a', text: 'Go ahead' } },
    { fingerprint: 'fp', op: 'stop', body: { agent: 'a', run: 'r' } }]);
  expect(writes).toEqual([]);
});

test('the laptop can withhold the grant while continuing to show its agents', async ({ page }) => {
  await phone(page, false);
  await page.getByRole('button', { name: 'Live', exact: true }).click();
  await expect(page.getByText('Field agent')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Allow', exact: true })).toBeDisabled();
  await expect(page.getByText('Send message')).toHaveCount(0);
  await expect(page.getByText('Stop run')).toHaveCount(0);
});
