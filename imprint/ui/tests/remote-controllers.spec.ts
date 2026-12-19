import { expect, test, type Locator, type Page } from '@playwright/test';
import { base } from './ui-fixtures';

// Devices → Controllers (ADR 0510): the browsers paired with this device by
// QR, their permissions and workspaces, and the pairing of a new one.

const SECRET = 'test-dashboard-secret';
const QR = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 29 29" role="img" aria-label="QR code" shape-rendering="crispEdges">'
  + '<rect width="29" height="29" fill="#fff"/><path fill="#000" d="M4,4h7v7h-7zM18,4h7v7h-7zM4,18h7v7h-7z"/></svg>';
const TOKEN = 'one-time-token-Zx81';
const MISMATCH = 'That is not the code this pairing shows: compare both screens again';

type Call = { method: string; path: string; secret?: string; body?: unknown };
type Controller = {
  id: string; name: string; permissions: string[]; workspaces: string[]; relay: string; paired_at: number;
  last_seen: number | null; revoked_at: number | null; expired: boolean; passkey: boolean; usable: boolean;
};
type PairingState = 'waiting' | 'arrived' | 'paired' | 'cancelled' | 'expired';

/** The controllers and pairings that /api/remote serves, which a test changes as it goes. */
async function mockRemote(page: Page) {
  const now = Math.floor(Date.now() / 1000);
  const controller = (id: string, name: string, extra: Partial<Controller>): Controller => ({
    id, name, permissions: ['see', 'write', 'approve', 'stop'], workspaces: ['default'], relay: 'wss://relay.example',
    paired_at: now - 3 * 86400, last_seen: now - 120, revoked_at: null, expired: false, passkey: true, usable: true, ...extra,
  });
  const state = {
    controllers: [
      controller('c-old', 'Old phone', { revoked_at: now - 86400, usable: false }),
      controller('c-pixel', 'Pixel 9', {}),
      controller('c-tablet', 'Kitchen tablet', { permissions: ['see'], workspaces: ['default', 'team'], passkey: false }),
      controller('c-laptop', 'Work laptop browser', { last_seen: now - 40 * 86400, expired: true, usable: false }),
    ],
    pairings: 0,
    pairing: { id: '', state: 'waiting' as PairingState, code: null as string | null, suggested_name: null as string | null },
    /** Answers the next confirm with this refusal, once. */
    refuse: '',
  };
  const calls: Call[] = [];
  const view = () => ({ ...state.pairing, relay: 'wss://relay.example', expires_at: now + 600,
    controller: state.pairing.state === 'paired' ? 'c-new' : null });
  await page.route('**/api/sync/peers', route => route.fulfill({ json: { peers: [] } }));
  await page.route('**/api/remote/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api\/remote/, '');
    const method = request.method();
    const body = request.postData() ? request.postDataJSON() : undefined;
    calls.push({ method, path, secret: request.headers()['x-imprint-dashboard'], ...(body === undefined ? {} : { body }) });
    if (method === 'GET' && path === '/controllers') {
      return route.fulfill({ json: { controllers: state.controllers, permissions: ['see', 'write', 'approve', 'stop', 'start'],
        defaults: ['see', 'write', 'approve', 'stop'], workspaces: ['default', 'team'], active: 'default' } });
    }
    if (method === 'POST' && path === '/pairings') {
      state.pairings += 1;
      state.pairing = { id: `p-${state.pairings}`, state: 'waiting', code: null, suggested_name: null };
      const url = `https://viewer.example/remote/#r=wss%3A%2F%2Frelay.example&d=device&t=${TOKEN}`;
      return route.fulfill({ json: { pairing: { ...view(), url, qr: QR } } });
    }
    const pairing = path.match(/^\/pairings\/([^/]+)(?:\/(confirm|cancel))?$/);
    if (pairing && pairing[1] === state.pairing.id) {
      if (pairing[2] === 'cancel') state.pairing.state = 'cancelled';
      if (pairing[2] === 'confirm') {
        if (state.refuse) {
          const error = state.refuse;
          state.refuse = '';
          return route.fulfill({ status: 400, json: { error } });
        }
        const choices = body as { name: string; permissions: string[]; workspaces: string[] };
        const added = controller('c-new', choices.name, { permissions: choices.permissions, workspaces: choices.workspaces,
          paired_at: now, last_seen: now, passkey: false });
        state.controllers = [added, ...state.controllers];
        state.pairing.state = 'paired';
        return route.fulfill({ json: { controller: added } });
      }
      return route.fulfill({ json: { pairing: view() } });
    }
    const changed = path.match(/^\/controllers\/([^/]+)(\/revoke)?$/);
    const found = changed && state.controllers.find((c) => c.id === changed[1]);
    if (found && method === 'PATCH') {
      Object.assign(found, body);
      return route.fulfill({ json: { controller: found } });
    }
    if (found && changed[2]) {
      Object.assign(found, { revoked_at: now, usable: false });
      return route.fulfill({ json: { controller: found } });
    }
    return route.fulfill({ status: 404, json: { error: 'No such pairing' } });
  });
  return { state, calls, writes: () => calls.filter((call) => call.method !== 'GET') };
}

const region = (page: Page) => page.getByRole('region', { name: 'Controllers' });
const row = (page: Page, name: string) => region(page).getByRole('listitem').filter({ hasText: name });

async function noSideways(page: Page, width: number, dialog?: Locator) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  if (!dialog) return;
  expect(await dialog.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  const box = (await dialog.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(width);
}

for (const [mode, width] of [['advanced', 1280], ['simple', 390]] as const) {
  test.describe(`Controllers in ${mode} at ${width}px`, () => {
    test.use({ viewport: { width, height: 844 } });
    test.beforeEach(async ({ page }) => { await base(page, { mode, tutorials: false }); });

    test('the list shows each controller, its permissions, workspaces and state', async ({ page }) => {
      await mockRemote(page);
      await page.goto('/sync/');
      await expect(region(page)).toContainText('A controller is a browser');
      await expect(region(page)).toContainText('needs its passkey');
      const rows = region(page).getByRole('listitem');
      // Usable ones first, in the API's order, then the ones that no longer work.
      await expect(rows).toHaveCount(4);
      await expect(rows.nth(0)).toContainText('Pixel 9');
      await expect(rows.nth(1)).toContainText('Kitchen tablet');
      await expect(rows.nth(2)).toContainText('Old phone');
      await expect(rows.nth(3)).toContainText('Work laptop browser');

      const pixel = row(page, 'Pixel 9');
      await expect(pixel).toContainText('Active');
      await expect(pixel).toContainText('Passkey');
      await expect(pixel).not.toContainText('No passkey');
      await expect(pixel).toContainText('Permissions: SeeWriteApproveStop');
      await expect(pixel).toContainText('Last seen 2 min ago');
      await expect(pixel.getByRole('button', { name: 'Actions for Pixel 9' })).toBeVisible();

      const tablet = row(page, 'Kitchen tablet');
      await expect(tablet).toContainText('No passkey: it cannot allow');
      await expect(tablet).toContainText('Workspaces: default, team');

      const old = row(page, 'Old phone');
      await expect(old).toContainText('Revoked');
      await expect(old).toContainText(/Revoked \S.*: the browser must pair again/);
      await expect(old.getByRole('button')).toHaveCount(0);
      const laptop = row(page, 'Work laptop browser');
      await expect(laptop).toContainText('Expired');
      await expect(laptop).toContainText('Unused for 30 days: the browser must pair again');
      await expect(laptop.getByRole('button')).toHaveCount(0);
      await noSideways(page, width);
    });

    test('adding one shows a QR, then the code to compare, and pairs with the chosen name and scope', async ({ page }) => {
      const remote = await mockRemote(page);
      await page.goto('/sync/');
      await region(page).getByRole('button', { name: 'Add a controller' }).click();
      const dialog = page.getByRole('dialog', { name: 'Add a controller' });

      const qr = dialog.getByRole('img', { name: 'QR code that pairs a controller' });
      await expect(qr).toBeVisible();
      // An image of the server's SVG, never markup in the page.
      expect(decodeURIComponent((await qr.getAttribute('src'))!.replace(/^data:image\/svg\+xml;charset=utf-8,/, ''))).toBe(QR);
      await expect(dialog.locator('svg[aria-label="QR code"]')).toHaveCount(0);
      await expect.poll(() => qr.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
      expect((await qr.boundingBox())!.width).toBeGreaterThanOrEqual(240);
      await expect(dialog).toContainText("Scan with your phone's camera");
      await expect(dialog.getByText(/^Expires in (10:00|9:\d\d)$/)).toBeVisible();
      // The link holds the one-time token: offered to copy, never shown.
      await expect(dialog).not.toContainText(TOKEN);
      await expect(dialog.getByRole('button', { name: 'Copy link' })).toBeVisible();
      await expect(dialog.getByRole('button', { name: 'Pair controller' })).toHaveCount(0);
      await noSideways(page, width, dialog);

      Object.assign(remote.state.pairing, { state: 'arrived', code: 'K7P2QX', suggested_name: 'Pixel 10' });
      await expect(dialog.getByText('K7P2QX', { exact: true })).toBeVisible();
      await expect(qr).toHaveCount(0);
      await expect(dialog.getByText(/^Confirm within \d+:\d\d$/)).toBeVisible();
      const name = dialog.getByRole('textbox', { name: 'Name' });
      await expect(name).toHaveValue('Pixel 10');
      for (const permission of ['See', 'Write', 'Approve', 'Stop']) {
        await expect(dialog.getByRole('checkbox', { name: permission, exact: true })).toBeChecked();
      }
      const start = dialog.getByRole('checkbox', { name: 'Start', exact: true });
      await expect(start).not.toBeChecked();
      await expect(start).toHaveAccessibleDescription(/needs a grant on each device/);
      await expect(dialog.getByRole('checkbox', { name: 'default (active)' })).toBeChecked();
      await expect(dialog.getByRole('checkbox', { name: 'team' })).not.toBeChecked();

      // Nothing is sent until the person says the phone shows the same code.
      const pair = dialog.getByRole('button', { name: 'Pair controller' });
      await expect(pair).toBeDisabled();
      await dialog.getByRole('checkbox', { name: /My phone shows the same code/ }).check();
      await name.fill('');
      await expect(dialog.getByText('Name the controller.')).toBeVisible();
      await expect(pair).toBeDisabled();
      await name.fill('My Pixel');
      await dialog.getByRole('checkbox', { name: 'Write', exact: true }).uncheck();
      await start.check();
      await dialog.getByRole('checkbox', { name: 'default (active)' }).uncheck();
      await expect(dialog.getByText('Choose at least one workspace.')).toBeVisible();
      await expect(pair).toBeDisabled();
      await dialog.getByRole('checkbox', { name: 'team' }).check();
      await dialog.getByRole('checkbox', { name: 'default (active)' }).check();
      await noSideways(page, width, dialog);

      // A refusal is shown in the dialog, which stays open to try again.
      remote.state.refuse = MISMATCH;
      await pair.click();
      await expect(dialog.getByRole('alert')).toHaveText(MISMATCH);
      await expect(dialog).toBeVisible();

      await pair.click();
      await expect(page.getByText('Paired My Pixel')).toBeVisible();
      await expect(dialog).toHaveCount(0);
      await expect(row(page, 'My Pixel')).toContainText('Permissions: SeeApproveStopStart');
      await expect(row(page, 'My Pixel')).toContainText('default, team');

      const confirm = { code: 'K7P2QX', name: 'My Pixel', permissions: ['see', 'approve', 'stop', 'start'], workspaces: ['default', 'team'] };
      expect(remote.writes()).toEqual([
        { method: 'POST', path: '/pairings', secret: SECRET },
        { method: 'POST', path: '/pairings/p-1/confirm', secret: SECRET, body: confirm },
        { method: 'POST', path: '/pairings/p-1/confirm', secret: SECRET, body: confirm },
      ]);
      // Reading the pairing shows the code, so it acts for the person too.
      const reads = remote.calls.filter((call) => call.path === '/pairings/p-1' && call.method === 'GET');
      expect(reads.length).toBeGreaterThan(0);
      expect(reads.every((call) => call.secret === SECRET)).toBe(true);
    });

    test('cancelling or closing the dialog cancels the pairing; an expired one starts again', async ({ page }) => {
      const remote = await mockRemote(page);
      await page.goto('/sync/');
      const add = region(page).getByRole('button', { name: 'Add a controller' });
      const dialog = page.getByRole('dialog', { name: 'Add a controller' });
      const qr = dialog.getByRole('img', { name: 'QR code that pairs a controller' });

      await add.click();
      await expect(qr).toBeVisible();
      await dialog.getByRole('button', { name: 'Cancel' }).click();
      await expect(dialog).toHaveCount(0);
      await expect.poll(() => remote.writes()).toEqual([
        { method: 'POST', path: '/pairings', secret: SECRET },
        { method: 'POST', path: '/pairings/p-1/cancel', secret: SECRET },
      ]);

      // From the keyboard, Escape closes it the same way, after the browser arrived too.
      await add.focus();
      await page.keyboard.press('Enter');
      await expect(qr).toBeVisible();
      Object.assign(remote.state.pairing, { state: 'arrived', code: 'AB12CD' });
      await expect(dialog.getByText('AB12CD', { exact: true })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(dialog).toHaveCount(0);
      await expect.poll(() => remote.writes().slice(2)).toEqual([
        { method: 'POST', path: '/pairings', secret: SECRET },
        { method: 'POST', path: '/pairings/p-2/cancel', secret: SECRET },
      ]);

      await add.click();
      await expect(qr).toBeVisible();
      remote.state.pairing.state = 'expired';
      await expect(dialog.getByText('The code expired before it was confirmed. Start again for a new code.')).toBeVisible();
      await expect(qr).toHaveCount(0);
      await dialog.getByRole('button', { name: 'Start again' }).click();
      await expect(qr).toBeVisible();
      expect(remote.state.pairing.id).toBe('p-4');
      remote.state.pairing.state = 'cancelled';
      await expect(dialog.getByText('This pairing was cancelled. Start again for a new code.')).toBeVisible();
      await expect(dialog.getByRole('button', { name: 'Cancel' })).toHaveCount(0);
      await dialog.getByRole('button', { name: 'Close' }).click();
      await expect(dialog).toHaveCount(0);
      // Nothing to cancel once it ended.
      expect(remote.writes().slice(4)).toEqual([
        { method: 'POST', path: '/pairings', secret: SECRET },
        { method: 'POST', path: '/pairings', secret: SECRET },
      ]);
    });

    test('permissions and workspaces change in a dialog that sends only what changed', async ({ page }) => {
      const remote = await mockRemote(page);
      await page.goto('/sync/');
      await row(page, 'Kitchen tablet').getByRole('button', { name: 'Actions for Kitchen tablet' }).click();
      await page.getByRole('menuitem', { name: 'Edit permissions…' }).click();
      const dialog = page.getByRole('dialog', { name: 'Edit Kitchen tablet' });
      const save = dialog.getByRole('button', { name: 'Save' });
      await expect(dialog.getByRole('checkbox', { name: 'See', exact: true })).toBeChecked();
      await expect(dialog.getByRole('checkbox', { name: 'Write', exact: true })).not.toBeChecked();
      await expect(dialog.getByRole('checkbox', { name: 'team' })).toBeChecked();
      await expect(save).toBeDisabled();
      await dialog.getByRole('checkbox', { name: 'Write', exact: true }).check();
      await dialog.getByRole('checkbox', { name: 'Approve', exact: true }).check();
      await noSideways(page, width, dialog);
      await save.click();
      await expect(dialog).toHaveCount(0);
      await expect(page.getByText('Saved Kitchen tablet')).toBeVisible();
      await expect(row(page, 'Kitchen tablet')).toContainText('Permissions: SeeWriteApprove');
      expect(remote.writes()).toEqual([
        { method: 'PATCH', path: '/controllers/c-tablet', secret: SECRET, body: { permissions: ['see', 'write', 'approve'] } },
      ]);
    });

    test('revoking asks first, then the controller stops at once', async ({ page }) => {
      const remote = await mockRemote(page);
      await page.goto('/sync/');
      const actions = row(page, 'Pixel 9').getByRole('button', { name: 'Actions for Pixel 9' });
      await actions.focus();
      await page.keyboard.press('Enter');
      const revoke = page.getByRole('menuitem', { name: 'Revoke…' });
      await expect(revoke).toBeVisible();
      await page.keyboard.press('ArrowUp');  // wraps to the last item
      await expect(revoke).toBeFocused();
      await page.keyboard.press('Enter');
      const dialog = page.getByRole('alertdialog', { name: 'Revoke Pixel 9?' });
      await expect(dialog).toContainText('revoked at once');
      await expect(dialog).toContainText('the browser must pair again');
      await noSideways(page, width, dialog);
      await dialog.getByRole('button', { name: 'Cancel' }).click();
      await expect(dialog).toHaveCount(0);
      expect(remote.writes()).toEqual([]);

      await actions.click();
      await page.getByRole('menuitem', { name: 'Revoke…' }).click();
      await dialog.getByRole('button', { name: 'Revoke', exact: true }).click();
      await expect(dialog).toHaveCount(0);
      await expect(page.getByText('Revoked Pixel 9')).toBeVisible();
      await expect(row(page, 'Pixel 9')).toContainText('Revoked');
      await expect(row(page, 'Pixel 9').getByRole('button')).toHaveCount(0);
      expect(remote.writes()).toEqual([{ method: 'POST', path: '/controllers/c-pixel/revoke', secret: SECRET }]);
    });
  });
}
