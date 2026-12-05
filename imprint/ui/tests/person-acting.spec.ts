import { test, expect } from '@playwright/test';
import { mockUi } from './ui-fixtures';

/** Person-acting secret lifetime after a reload (ADR 0330): the desktop app
 * re-supplies the fragment; a browser tab that loses it stays readable and
 * says how to reopen. */

test('a reload that re-supplies the fragment keeps person-acting (desktop policy)', async ({ page }) => {
  // The fixture's init script re-adds #dashboard= on every load, as the desktop
  // app does on reload (ADR 0330).
  const secrets: string[] = [];
  await page.route('**/api/**', async route => {
    const secret = route.request().headers()['x-imprint-dashboard'];
    if (secret) secrets.push(secret);
    await route.fulfill({ json: {} });
  });
  await page.route('**/api/stream', route => route.fulfill({ status: 204 }));
  await page.route('**/api/workspaces', route => route.fulfill({
    json: { active: 'default', workspaces: ['default'] },
  }));
  await mockUi(page, { mode: 'advanced', tutorials: false });
  await page.goto('/agents/');
  await expect(page.getByTestId('person-acting-closed')).toHaveCount(0);
  await expect.poll(() => secrets.includes('test-dashboard-secret')).toBe(true);
  secrets.length = 0;
  await page.reload();
  await expect(page.getByTestId('person-acting-closed')).toHaveCount(0);
  await expect.poll(() => secrets.includes('test-dashboard-secret')).toBe(true);
});

test('reloading a browser tab without the launcher leaves person-acting read-only', async ({ page }) => {
  await page.route('**/api/**', route => route.fulfill({ json: {} }));
  await page.route('**/api/stream', route => route.fulfill({ status: 204 }));
  await page.route('**/api/workspaces', route => route.fulfill({
    json: { active: 'default', workspaces: ['default'] },
  }));
  await page.route('**/api/ui', route => route.fulfill({ json: { mode: 'advanced', tutorials: false } }));
  await page.goto('/agents/#dashboard=test-dashboard-secret&board');
  await expect(page.getByTestId('person-acting-closed')).toHaveCount(0);
  // Fragment already consumed; a browser reload has no launcher to restore it.
  await page.reload();
  const notice = page.getByTestId('person-acting-closed');
  await expect(notice).toBeVisible();
  await expect(notice).toContainText('imprint ui open');
  await expect(notice).toContainText('desktop app');
});

test('desktop IPC seed keeps person-acting after a reload without the fragment (ADR 0368)', async ({ page }) => {
  const secrets: string[] = [];
  await page.addInitScript(() => {
    Object.assign(window, {
      electronAPI: {
        isElectron: true,
        platform: 'linux',
        personActingSecret: () => 'ipc-dashboard-secret',
        close() {}, quit() {}, minimize() {}, maximize() {},
        openCompanion() {}, closeCompanion() {}, pinCompanion() {},
      },
    });
  });
  await page.route('**/api/**', async route => {
    const secret = route.request().headers()['x-imprint-dashboard'];
    if (secret) secrets.push(secret);
    await route.fulfill({ json: {} });
  });
  await page.route('**/api/stream', route => route.fulfill({ status: 204 }));
  await page.route('**/api/workspaces', route => route.fulfill({
    json: { active: 'default', workspaces: ['default'] },
  }));
  await page.route('**/api/ui', route => route.fulfill({ json: { mode: 'advanced', tutorials: false } }));
  // No #dashboard= on the address: as after location.reload() stripped it.
  await page.goto('/agents/');
  await expect(page.getByTestId('person-acting-closed')).toHaveCount(0);
  await expect.poll(() => secrets.includes('ipc-dashboard-secret')).toBe(true);
});
