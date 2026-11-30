import { test, expect } from '@playwright/test';
import { base } from './ui-fixtures';

// A Needs-you row answers the Claude Code prompt it carries (ADRs 0241, 0249).

const now = Date.now() / 1000;
const prompt = { id: 'cccc000011112222', tool: 'Edit', kind: 'permission', description: null, preview: 'src/cart.py\nTAX = 0.2',
  questions: [], suggestions: ['Accept edits without asking for this session'], created_at: now - 30, expires_at: now + 3600,
  session: 'c0nv1', cwd: '/home/alex/code/shop' };

test('a Needs-you row answers the prompt it carries and leaves once answered', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: false });
  let rows = [{ kind: 'answer', id: `prompt:${prompt.id}`, task: null, title: 'Claude Code in /home/alex/code/shop',
    reason: 'Claude Code asks: Edit: src/cart.py', since: now - 30, workspace: 'default', prompt }];
  await page.route('**/api/tasks/needs-you', route => route.fulfill({ json: { workspace: 'default', rows } }));
  const answered: unknown[] = [];
  await page.route(/\/api\/agents\/prompts\/[^/]+\/answer$/, route => {
    answered.push(JSON.parse(route.request().postData()!));
    rows = [];
    return route.fulfill({ json: { state: 'delivered' } });
  });
  await page.goto('/');
  const list = page.getByRole('list', { name: 'What needs you' });
  await expect(list).toContainText('Claude Code asks: Edit: src/cart.py');
  await expect(list).toContainText('TAX = 0.2');
  await expect(list).toContainText('Allow always: Accept edits without asking for this session.');
  await list.getByRole('button', { name: 'Allow always' }).click();
  await expect(page.getByText('Allowed always')).toBeVisible();
  expect(answered).toEqual([{ decision: 'allow_always' }]);
  await expect(page.getByText('Nothing waits for you.')).toBeVisible();  // the list asks again once answered
});
