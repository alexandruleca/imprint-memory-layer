import { expect, test } from '@playwright/test';
import { base } from './ui-fixtures';

for (const mode of ['simple', 'advanced'] as const) {
  test(`Forge can leave Board work and rejoin it in ${mode} mode`, async ({ page }) => {
    const ui = { mode, tutorials: false, board: true };
    await base(page, ui);
    const label = 'Board work on this device';
    const groups = () => [{ id: 'agents', title: 'Forge', desc: '', advanced: [], items: [
      { id: 'board-work', title: label, desc: '', kind: 'switch', on: ui.board, locked: '', keys: ['tasks.enabled'] },
    ] }];
    await page.route('**/api/settings/simple', route => route.fulfill({ json: { groups: groups() } }));
    await page.route('**/api/settings/simple/board-work', route => {
      ui.board = route.request().postDataJSON().on;
      return route.fulfill({ json: { keys: ['tasks.enabled'], groups: groups() } });
    });
    await page.route('**/api/config', route => route.fulfill({ json: { settings: [
      { key: 'tasks.enabled', value: ui.board, default: true, type: 'bool', source: 'config', env: 'IMPRINT_TASKS_ENABLED', desc: label, choices: [] },
      { key: 'dispatch.concurrency', value: 2, default: 2, type: 'int', source: 'default', env: '', desc: 'Agents at once', choices: [] },
    ] } }));
    await page.route('**/api/config/tasks.enabled', route => {
      ui.board = String(route.request().postDataJSON().value) === 'true';
      return route.fulfill({ json: { ok: true, value: ui.board } });
    });

    const forge = page.getByRole('navigation', { name: 'Forge pages' });
    const settings = mode === 'advanced' ? '/settings/#settings-tasks' : '/settings/';
    for (const enabled of [false, true]) {
      await page.goto(settings);
      const toggle = page.getByRole('switch', { name: label });
      await toggle.click();
      await expect(toggle).toBeChecked({ checked: enabled });
      if (!enabled) await expect(page.getByRole('button', { name: 'Dispatcher' })).toHaveCount(0);
      await page.goto('/agents/?task=T-abcde#board');
      await expect(forge.getByRole('link', { name: 'Live', exact: true })).toBeVisible();
      for (const name of ['Board', 'Features']) {
        await expect(forge.getByRole('link', { name, exact: true })).toHaveCount(enabled ? 1 : 0);
      }
      if (!enabled) {
        await expect(forge.getByRole('link', { name: 'Live', exact: true })).toHaveAttribute('aria-current', 'page');
        if (mode === 'advanced') await expect(forge.getByRole('link', { name: 'History' })).toBeVisible();
      }
    }
  });
}
