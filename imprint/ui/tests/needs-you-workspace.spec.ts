import { test, expect } from '@playwright/test';
import { base } from './ui-fixtures';

// An agent's use_workspace for a folder this device has not approved waits in Needs you,
// where the person approves or declines it (ADR 0378).

const now = Date.now() / 1000;
const request = { id: 'abcd000011112222', workspace: 'beta', folder: '/home/alex/code/app', file: '/home/alex/code/app/.imprint/workspace.json',
  session: 'conversation:c0nv1', client: 'claude-code', asked_at: now - 40, overlaps: [] as string[] };
const row = (approval: typeof request) => ({ kind: 'workspace', id: `workspace:${approval.id}`, task: null,
  title: `Use workspace ${approval.workspace} for ${approval.folder}`,
  reason: `claude-code asks to approve this folder as a root of workspace '${approval.workspace}' on this device and write .imprint/workspace.json there.`,
  since: approval.asked_at, workspace: 'default', approval });

test('the person approves an agent\'s workspace request in Needs you, and it leaves the list', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  let rows = [row(request)];
  await page.route('**/api/tasks/needs-you', route => route.fulfill({ json: { workspace: 'default', rows } }));
  const approved: unknown[] = [];
  await page.route(/\/api\/workspace\/requests\/[^/]+\/approve$/, route => {
    approved.push(JSON.parse(route.request().postData()!));
    rows = [];
    return route.fulfill({ json: { workspace: 'beta', project: request.folder, file: request.file, root_added: true, overlaps: [] } });
  });
  await page.goto('/');
  const list = page.getByRole('list', { name: 'What needs you' });
  await expect(list).toContainText('Use workspace beta for /home/alex/code/app');
  await expect(list.getByTestId('workspace-approval')).toContainText('imprint workspace use beta');
  await list.getByRole('button', { name: 'Approve', exact: true }).click();
  await expect(page.getByText('/home/alex/code/app uses workspace beta')).toBeVisible();
  expect(approved).toEqual([{ allow_overlap: false }]);
  await expect(page.getByText('Nothing waits for you.')).toBeVisible();
});

for (const width of [1280, 390]) {
  test(`at ${width}px: a request that would share the folder says so, and Decline changes nothing`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await base(page, { mode: 'advanced', tutorials: false });
    let rows = [row({ ...request, overlaps: ['alpha'] })];
    await page.route('**/api/tasks/needs-you', route => route.fulfill({ json: { workspace: 'default', rows } }));
    const declined: string[] = [];
    await page.route(/\/api\/workspace\/requests\/[^/]+\/decline$/, route => {
      declined.push(route.request().url());
      rows = [];
      return route.fulfill({ json: { workspace: 'beta', folder: request.folder, declined: true } });
    });
    await page.goto('/');
    const list = page.getByRole('list', { name: 'What needs you' });
    await expect(list.getByTestId('workspace-approval')).toContainText('shared with alpha');
    await expect(list.getByTestId('workspace-approval').getByRole('button')).toHaveText(['Approve and share', 'Decline']);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
    await list.getByRole('button', { name: 'Decline' }).click();
    await expect(page.getByText('Nothing changed in /home/alex/code/app.')).toBeVisible();
    expect(declined).toHaveLength(1);
    expect(declined[0]).toContain(`/api/workspace/requests/${request.id}/decline`);
  });
}
