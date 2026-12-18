import { test, expect, type Page } from '@playwright/test';
import { base } from './ui-fixtures';

// Model connections (imprint/connections.py): the person's own servers and
// company APIs, managed from the simple and the advanced Settings.

const KINDS = [
  { id: 'server', title: 'Your own or another server', url: '' },
  { id: 'anthropic', title: 'Anthropic (Claude)', url: 'https://api.anthropic.com/v1' },
];
type Connection = Record<string, unknown> & { id: string; name: string };
const home = (rest: Record<string, unknown> = {}): Connection => ({
  id: 'c1', name: 'Home server', kind: 'server', kind_title: KINDS[0].title, url: 'http://10.0.0.5:8000/v1', host: '10.0.0.5', model: 'big',
  context: 65536, max_tokens: 4096, key_in: 'keychain', key_from_env: '', used_by: [], exposed: false, ...rest,
});

async function connections(page: Page, start: Connection[] = []) {
  let rows = start;
  const requests: { method: string; path: string; body: Record<string, unknown> | null }[] = [];
  const listing = () => ({ connections: rows, kinds: KINDS, defaults: { context: 65536, max_tokens: 4096 } });
  await page.route('**/api/settings/simple', route => route.fulfill({ json: { groups: [{ id: 'assistant', title: 'Assistant', desc: 'The model that answers.', advanced: [], items: [
    { id: 'assistant-runs', title: 'Where the assistant runs', desc: 'Where.', desktop: false, kind: 'choice', selected: 0, locked: '', keys: [], options: [
      { label: 'On this computer', detail: 'Private.', unavailable: '' },
      ...rows.map(row => ({ label: row.name, detail: `${row.model} at ${row.host}`, unavailable: '' })),
    ] },
    { id: 'assistant-connections', title: 'Model connections', desc: 'Servers you can use.', desktop: false, kind: 'connections' },
  ] }] } }));
  await page.route('**/api/connections**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const body = request.postData() ? request.postDataJSON() : null;
    if (request.method() !== 'GET') requests.push({ method: request.method(), path, body });
    if (path.endsWith('/test')) {
      return route.fulfill({ json: body.key === 'wrong' ? { ok: false, text: 'The server refused the key.', models: [] }
        : { ok: true, text: 'Connected: 1 model found.', models: [{ id: 'big', context: 524288 }] } });
    }
    if (request.method() === 'POST') {
      if (rows.some(row => row.name === body.name)) return route.fulfill({ status: 400, json: { error: `There is already a connection named ${body.name}` } });
      rows = [...rows, home({ name: body.name, model: body.model, used_by: body.use ?? [] })];
    }
    if (request.method() === 'PUT') rows = rows.map(row => ({ ...row, name: body.name, key_in: body.key === '' ? '' : row.key_in }));
    if (request.method() === 'DELETE') rows = [];
    await route.fulfill({ json: listing() });
  });
  return requests;
}

test('a server is tested, added and offered as the assistant', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  const requests = await connections(page);
  await page.goto('/settings/');
  await page.getByRole('button', { name: 'Add a connection' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('Home server');
  await dialog.getByLabel('Address').fill('http://10.0.0.5:8000/v1');
  await dialog.getByLabel('Key', { exact: true }).fill('wrong');
  await dialog.getByRole('button', { name: 'Test' }).click();
  await expect(dialog.getByRole('status')).toHaveText('The server refused the key.');
  await dialog.getByLabel('Key', { exact: true }).fill('sk-right');
  await dialog.getByRole('button', { name: 'Test' }).click();
  await expect(dialog.getByRole('status')).toHaveText('Connected: 1 model found.');
  // The one model it has is filled in, with a context that is not its whole half million.
  await expect(dialog.getByLabel('Model', { exact: true })).toHaveValue('big');
  await expect(dialog.getByLabel('Context, in tokens')).toHaveValue('131072');
  await dialog.getByRole('button', { name: 'Add connection' }).click();
  await expect(dialog).toBeHidden();
  expect(requests.at(-1)).toEqual({ method: 'POST', path: '/api/connections', body: {
    kind: 'server', name: 'Home server', model: 'big', url: 'http://10.0.0.5:8000/v1', context: 131072, max_tokens: 4096, key: 'sk-right', use: ['chat'] } });
  const list = page.getByRole('list', { name: 'Model connections' });
  await expect(list).toContainText('Chat and Echo');
  await expect(list).toContainText("Key saved in this computer's keychain");
  await expect(page.getByRole('radio', { name: /Home server/ })).toBeVisible();
  await expect(page.locator('body')).not.toContainText('sk-right');
});

test('a saved key stays unless it is replaced or removed', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  const requests = await connections(page, [home()]);
  await page.goto('/settings/');
  const edit = page.getByRole('button', { name: 'Edit Home server' });
  await edit.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('Key', { exact: true })).toHaveValue('');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(requests.at(-1)!.method).toBe('PUT');
  expect(requests.at(-1)!.body).not.toHaveProperty('key');
  await edit.click();
  await dialog.getByRole('checkbox', { name: 'Remove the saved key' }).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(requests.at(-1)!.body).toHaveProperty('key', '');
  await expect(page.getByRole('list', { name: 'Model connections' })).toContainText('No key');
});

test('what the server refuses is shown and the form stays', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: false });
  await connections(page, [home()]);
  await page.goto('/settings/');
  await page.getByRole('button', { name: 'Add a connection' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('Home server');
  await dialog.getByLabel('Address').fill('http://10.0.0.6:8000/v1');
  await dialog.getByLabel('Model', { exact: true }).fill('big');
  await dialog.getByRole('button', { name: 'Add connection' }).click();
  await expect(dialog.getByRole('alert')).toHaveText('There is already a connection named Home server');
  await expect(dialog.getByLabel('Address')).toHaveValue('http://10.0.0.6:8000/v1');
});

test('the advanced page lists them too, and removing one in use says what happens', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  await page.route('**/api/config', route => route.fulfill({ json: { settings: [] } }));
  const requests = await connections(page, [home({ used_by: ['chat', 'recaps'], url: 'http://models.example.com/v1', exposed: true })]);
  await page.goto('/settings/#connections');
  await expect(page.getByText('This address is not encrypted')).toBeVisible();
  await page.getByRole('button', { name: 'Remove Home server' }).click();
  const confirm = page.getByRole('alertdialog');
  await expect(confirm).toContainText("Chat and Echo and Session recaps will use this computer's own model again.");
  await confirm.getByRole('button', { name: 'Remove' }).click();
  await expect(page.getByRole('list', { name: 'Model connections' })).toBeHidden();
  expect(requests).toEqual([{ method: 'DELETE', path: '/api/connections/c1', body: null }]);
});

test('the form fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 640 });
  await base(page, { mode: 'simple', tutorials: false });
  await connections(page);
  await page.goto('/settings/');
  await page.getByRole('button', { name: 'Add a connection' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Add connection' }).scrollIntoViewIfNeeded();
  await expect(dialog.getByRole('button', { name: 'Add connection' })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
