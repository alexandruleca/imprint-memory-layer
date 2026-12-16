// PROTOTYPE (T-59vka): screenshots of the three canvas layouts. Usage: node tests/proto-shots.mjs <port> <folder>
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
const [port, out] = process.argv.slice(2), here = join(dirname(fileURLToPath(import.meta.url)), 'proto-board');
const ORIGIN = 'http://127.0.0.1:8421/tok', now = Date.now() / 1000;
const agent = { kind: 'agent', name: 'grimforge', client: 'claude-code', device: 'd', device_name: 'Northrend' };
const version = (n) => ({ id: 'c' + n, number: n, note: ['', 'First sketch', 'Added the taken-table screen', 'Warmer colours, host desk'][n], at: now - 7200 / n, by: agent, task: null, kind: 'canvas', entry: 'board.json', parent: null, restored_from: null, kept: false, pruned: false, thumbnail: false, shared: 0, size: 24000, concurrent: false, files: [{ path: 'board.json', size: 2600, type: 'application/json' }], link: 'http://127.0.0.1:8420/artifacts/?id=A-anvil&v=c' + n, view: `${ORIGIN}/default/A-anvil/c${n}/board.json` });
const artifact = { id: 'A-anvil', title: 'Gilded Anvil: table booking', description: 'Booking flow, host desk and email.', kind: 'canvas', project: 'gilded-anvil', tags: [], pinned: false, created_at: now - 86400, updated_at: now - 60, number: 3, latest: 'c3', by: agent, created_by: agent, thumbnail: false, link: 'http://127.0.0.1:8420/artifacts/?id=A-anvil', workspace: 'default', links: [], origin: { port: 8421, url: `${ORIGIN}/`, error: null }, versions: [version(3), version(2), version(1)] };
const browser = await chromium.launch();
async function shot(name, query, { dark = false, phone = false } = {}) {
  const page = await browser.newPage({ viewport: phone ? { width: 390, height: 844 } : { width: 1440, height: 900 }, deviceScaleFactor: phone ? 2 : 1.5, colorScheme: dark ? 'dark' : 'light' });
  await page.addInitScript((d) => { const u = new URL(location.href); if (u.port !== '8421') { u.hash = 'dashboard=x'; history.replaceState(null, '', u.href); try { localStorage.setItem('theme', d ? 'dark' : 'light'); } catch {} } }, dark);
  await page.route('**/api/**', r => r.fulfill({ json: {} }));
  await page.route('**/api/stream', r => r.fulfill({ status: 204 }));
  await page.route('**/api/workspaces', r => r.fulfill({ json: { active: 'default', workspaces: ['default'] } }));
  await page.route('**/api/ui', r => r.fulfill({ json: { mode: 'advanced', tutorials: false } }));
  await page.route(/\/api\/artifacts\/A-anvil(\?.*)?$/, r => r.fulfill({ json: artifact }));
  await page.route(/\/api\/artifacts\/A-anvil\/comments(\?.*)?$/, r => r.fulfill({ json: { artifact: 'A-anvil', version: 'c3', number: 3, open: 0, comments: [] } }));
  await page.route(/files\/board\.json/, r => r.fulfill({ contentType: 'text/plain', body: readFileSync(join(here, 'board.json'), 'utf8') }));
  await page.route(`${ORIGIN}/**`, r => r.fulfill({ contentType: 'text/html', body: readFileSync(join(here, 'views', new URL(r.request().url()).pathname.split('/').at(-1))) }));
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.goto(`http://127.0.0.1:${port}/artifacts/?id=A-anvil&${query}`);
  await page.waitForTimeout(1800);
  await page.screenshot({ path: `${out}/${name}.png` });
  console.log(name, errors.length ? errors : 'ok'); await page.close();
}
for (const v of ['A', 'B', 'C']) {
  await shot(`${v}-board`, `variant=${v}&screen=${v === 'C' ? 'details' : 'time'}`);
  await shot(`${v}-open`, v === 'C' ? `variant=C&page=Host%20desk&screen=tonight` : `variant=${v}&screen=details&open`);
  await shot(`${v}-dark`, `variant=${v}&screen=${v === 'C' ? 'done' : 'error'}`, { dark: true });
  await shot(`${v}-phone`, `variant=${v}&screen=time`, { phone: true });
  if (v !== 'C') await shot(`${v}-phone-open`, `variant=${v}&screen=time&open`, { phone: true });
}
await browser.close();
