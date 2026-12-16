// PROTOTYPE (T-t2tb5): screenshots of the three Needs-you layouts. Usage: node tests/proto-shots.mjs <port> <folder>
import { chromium } from '@playwright/test';
const [port, out] = process.argv.slice(2);
const browser = await chromium.launch();
async function shot(name, query, { dark = false, phone = false } = {}) {
  const page = await browser.newPage({ viewport: phone ? { width: 390, height: 844 } : { width: 1440, height: 900 }, deviceScaleFactor: phone ? 2 : 1.5, colorScheme: dark ? 'dark' : 'light' });
  await page.addInitScript((d) => { const u = new URL(location.href); u.hash = 'needs-you&dashboard=x'; history.replaceState(null, '', u.href); try { localStorage.setItem('theme', d ? 'dark' : 'light'); } catch {} }, dark);
  await page.route('**/api/**', r => r.fulfill({ json: {} }));
  await page.route('**/api/stream', r => r.fulfill({ status: 204 }));
  await page.route('**/api/workspaces', r => r.fulfill({ json: { active: 'default', workspaces: ['default'] } }));
  await page.route('**/api/ui', r => r.fulfill({ json: { mode: 'advanced', tutorials: false } }));
  await page.route('**/api/tasks/needs-you', r => r.fulfill({ json: { workspace: 'default', rows: ['a', 'b', 'c', 'd'].map((id) => ({ kind: 'assigned', id, task: `T-${id}`, title: id, reason: id, since: Date.now() / 1000, workspace: 'default', project: null })) } }));
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.goto(`http://127.0.0.1:${port}/agents/?${query}`);
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: phone });
  console.log(name, errors.length ? errors : 'ok'); await page.close();
}
for (const v of ['A', 'B', 'C']) {
  await shot(`${v}-desktop`, `variant=${v}`);
  await shot(`${v}-change`, `variant=${v}&change&tab=done`, { dark: true });
  await shot(`${v}-phone`, `variant=${v}`, { phone: true });
}
await browser.close();
