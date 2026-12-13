// The Public link viewer in a real browser (ADR 0412): the relay binary on
// loopback with --public-links share.localhost:<port> --public-links-open and
// a block list, provider.py as the person's device, and Chromium, for which
// http://*.localhost is a secure context, so service workers and WebCrypto
// run without TLS.
//
//   go build -o /tmp/imprint . &&
//   node cmd/share/testdata/browser.mjs --relay /tmp/imprint --python .venv/bin/python \
//     --playwright imprint/ui/node_modules/playwright-core [--chromium PATH] [--out DIR] [--only presentations]
//
// It exits non-zero when a check fails and writes screenshots to --out.
// Presentations (ADR 0418) are checked in present-checks.mjs, with its own
// stand-in device; --only presentations runs those alone.

import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {once} from 'node:events';
import {get} from 'node:http';
import {mkdirSync, renameSync, utimesSync, writeFileSync} from 'node:fs';
import {createServer} from 'node:net';
import {createRequire} from 'node:module';
import {dirname, join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

import {checkPresentations} from './present-checks.mjs';
import {Device} from './present-device.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const options = Object.fromEntries(
  process.argv.slice(2).reduce((pairs, arg, i, all) => (arg.startsWith('--') ? [...pairs, [arg.slice(2), all[i + 1]]] : pairs), []));
for (const required of ['relay', 'python', 'playwright']) {
  if (!options[required]) throw new Error(`--${required} is required`);
}
const out = resolve(options.out || join(here, '..', '..', '..', 'tmp-share-browser'));
mkdirSync(out, {recursive: true});
const {chromium} = createRequire(import.meta.url)(resolve(options.playwright));

const results = [];
function check(name, ok, detail = '') {
  results.push({name, ok, detail});
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail ? ` — ${detail}` : ''}`);
}

async function freePort() {
  const server = createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const {port} = server.address();
  server.close();
  return port;
}

// status asks the relay for path under a Host header of our choosing.
function status(hostHeader, path) {
  return new Promise((done, fail) => {
    const request = get({host: '127.0.0.1', port, path, headers: {host: hostHeader}}, (response) => {
      response.resume();
      done(response.statusCode);
    });
    request.on('error', fail);
  });
}

async function waitFor(what, test, ms = 15000) {
  const end = Date.now() + ms;
  for (;;) {
    try {
      const value = await test();
      if (value) return value;
    } catch {
      // not yet
    }
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await new Promise((r) => setTimeout(r, 100));
  }
}

const port = await freePort();
const host = `share.localhost:${port}`;
const children = [];
function start(command, args, name) {
  const child = spawn(command, args, {stdio: ['ignore', 'pipe', 'pipe']});
  children.push(child);
  child.stderr.on('data', (data) => writeFileSync(join(out, `${name}.log`), data, {flag: 'a'}));
  return child;
}
process.on('exit', () => children.forEach((child) => child.kill()));

let browser;
try {
  const blockList = join(out, 'share-block');
  writeFileSync(blockList, '# Public links taken down\n');
  // Changed as docs/docker.md says, a new list moved over the old one; dated
  // a while back, since the relay leaves a list changed in the last 2 seconds
  // for a later check.
  const replaceBlockList = (text) => {
    writeFileSync(`${blockList}.new`, text);
    const earlier = new Date(Date.now() - 5000);
    utimesSync(`${blockList}.new`, earlier, earlier);
    renameSync(`${blockList}.new`, blockList);
  };
  const relay = start(options.relay, ['relay', '--port', String(port), '--public-links', host, '--public-links-open',
    '--public-links-block', blockList], 'relay');
  relay.stdout.on('data', (data) => writeFileSync(join(out, 'relay.log'), data, {flag: 'a'}));
  const health = await waitFor('the relay', async () => (await fetch(`http://127.0.0.1:${port}/health`)).json());
  check('/health reports the share host', health.public_links === host, JSON.stringify(health));

  const provider = start(options.python, [join(here, 'provider.py'), `ws://127.0.0.1:${port}/_share`], 'provider');
  const [line] = await Promise.race([
    once(createInterface({input: provider.stdout}), 'line'),
    once(provider, 'exit').then(([code]) => { throw new Error(`provider.py exited ${code}`); }),
  ]);
  const links = JSON.parse(line);
  const viewerURL = (name, key = links[name].key) => `http://${links[name].id}.${host}/${key === null ? '' : '#' + key}`;
  const pageOrigin = (name) => `http://${links[name].id}-p.${host}`;
  // The relay takes the announce before the first visitor: the provider sent
  // it before printing, and a 503 now would only mean it is not read yet.
  await waitFor('the announce', async () => (await status(`${links.gone.id}.${host}`, '/bundle')) === 410);

  browser = await chromium.launch({executablePath: options.chromium, headless: true});

  // The viewer's states: the page in front of the frame, or what went wrong.
  async function state(context, url, {framed = true} = {}) {
    const page = await context.newPage();
    const response = await page.goto(url);
    const found = await page.waitForFunction((framed) => {
      const box = document.querySelector('.state[data-state]');
      if (box) return {state: box.dataset.state, text: box.textContent};
      return framed && document.querySelector('iframe') ? {state: 'framed'} : null;
    }, framed, {timeout: 30000}).then((handle) => handle.jsonValue());
    return {page, response, found};
  }

  async function framed(context, name, entry) {
    const {page, response, found} = await state(context, viewerURL(name));
    if (found.state !== 'framed') throw new Error(`${name}: ${JSON.stringify(found)}`);
    const frame = await waitFor(`the ${name} frame at ${entry}`, async () =>
      page.frames().find((f) => f.url() === `${pageOrigin(name)}/${entry}`)).catch((error) => {
      throw new Error(`${error.message}; frames ${page.frames().map((f) => f.url())}; console:\n${consoleLog.join('\n')}`);
    });
    await frame.waitForLoadState('load');
    return {page, response, frame};
  }

  // The Public link checks below, unless --only names another part.
  const classic = !options.only;
  const context = await browser.newContext();
  const entryHeaders = {};
  context.on('response', async (response) => {
    if (response.fromServiceWorker()) entryHeaders[response.url()] = await response.allHeaders();
  });
  const popups = [];
  const consoleLog = [];
  context.on('page', (page) => page.on('console', (message) => consoleLog.push(`${message.type()} ${message.text()}`)));

  // 1. The bundle vector: a multi-file page whose script fetches data.json.
  if (classic) {
    const {page, response, frame} = await framed(context, 'page', 'index.html');
    const headers = response.headers();
    check('viewer CSP names the page origin',
      headers['content-security-policy'].includes(`frame-src ${pageOrigin('page')};`), headers['content-security-policy']);
    check('viewer headers', headers['referrer-policy'] === 'no-referrer' && headers['x-robots-tag'] === 'noindex, nofollow' &&
      headers['cache-control'] === 'no-store, no-transform' && headers['x-content-type-options'] === 'nosniff');
    await frame.waitForFunction(() => document.querySelectorAll('#plans li').length > 0, null, {timeout: 15000});
    const items = await frame.$$eval('#plans li', (els) => els.map((el) => el.textContent));
    check('the page fetched data.json through its service worker', items.length > 100, `${items.length} plans, first "${items[0]}"`);
    const color = await frame.$eval('h1', (el) => getComputedStyle(el).color);
    check('its stylesheet loaded', color === 'rgb(119, 170, 51)', color);
    const banner = await page.textContent('.banner');
    check('the banner says who shared it and warns', /Shared by an Imprint user/.test(banner) &&
      /Don't enter passwords or personal details here/.test(banner) && /Available until/.test(banner), banner.replace(/\s+/g, ' ').trim());
    check('the tab shows the title', (await page.title()) === 'Pricing plans — test vector · shared with Imprint', await page.title());
    const csp = entryHeaders[`${pageOrigin('page')}/index.html`]?.['content-security-policy'] || '';
    check('the entry carries the Artifact policy', csp.includes("connect-src 'self'") && csp.includes('https://cdn.jsdelivr.net') &&
      csp.includes(`frame-ancestors http://${links.page.id}.${host}`) && csp.includes('sandbox allow-scripts allow-same-origin'), csp);
    await page.screenshot({path: join(out, 'page.png')});
    // A second visit finds the service worker already in place.
    await page.reload();
    const again = await waitFor('the reloaded frame', async () => page.frames().find((f) => f.url() === `${pageOrigin('page')}/index.html`));
    await again.waitForFunction(() => document.querySelectorAll('#plans li').length > 0, null, {timeout: 15000});
    check('a reload shows the page again', true);
    await page.close();
  }

  // 2. The view vector: a document whose entry is .imprint-view.html and
  // whose last sealed chunk is a full one.
  if (classic) {
    const {page, frame} = await framed(context, 'view', '.imprint-view.html');
    const text = (await frame.textContent('body')).replace(/\s+/g, ' ').trim();
    check('a full last chunk decrypts and the dotted entry is served', text.length > 20, text.slice(0, 120));
    await page.screenshot({path: join(out, 'view.png')});
    await page.close();
  }

  // 3. What a page may try against the viewer and the visitor.
  if (classic) {
    const {page, frame} = await framed(context, 'probe', 'index.html');
    page.on('popup', (popup) => popups.push(popup));
    await frame.waitForFunction(() => document.body.dataset.done === '1', null, {timeout: 15000});
    const probe = JSON.parse(await frame.textContent('#out'));
    console.log('     probe:', JSON.stringify(probe));
    check('the page fetches its own files', probe.fetch === 'fetched through the service worker' && probe.dotted === true && probe.missing === 404);
    check('the page cannot read the viewer\'s DOM', String(probe.parentDom).startsWith('blocked'), probe.parentDom);
    check('the page cannot read the viewer\'s address', String(probe.parentHref).startsWith('blocked'), probe.parentHref);
    await page.waitForTimeout(500);
    check('the page cannot navigate the top', page.url() === viewerURL('probe'), `${probe.topNavigation}; top is ${page.url()}`);
    check('the page opens no popups', probe.popup.startsWith('blocked') && popups.length === 0, probe.popup);
    check('the page reaches no other origin', probe.otherOrigin === 'blocked');
    check('the page gets no referrer', probe.referrer === '', JSON.stringify(probe.referrer));
    check('the page runs on its own origin under the worker', probe.origin === pageOrigin('probe') && probe.controlled === true, probe.origin);
    check('the page cannot replace itself with an error', (await page.$('.state')) === null && (await page.$('iframe')) !== null);
    check('the banner is still there', /Shared by an Imprint user/.test(await page.textContent('.banner')));
    await page.screenshot({path: join(out, 'probe.png')});
    await page.close();
  }

  // 4. After a visit, the page's own address opened in a tab of the same
  // browser: the service worker controls that origin now, and refuses.
  if (classic) {
    const page = await context.newPage();
    const response = await page.goto(`${pageOrigin('page')}/index.html`);
    const text = (await page.textContent('body')).replace(/\s+/g, ' ').trim();
    check('after a visit, the page opened in a tab shows nothing of it',
      response.status() === 403 && response.fromServiceWorker() && /only inside its Public link/.test(text) &&
      (await page.$('#plans')) === null && (await page.evaluate(() => window.top === window)),
      `${response.status()}, from the service worker: ${response.fromServiceWorker()}: ${text}`);
    await page.goto(`${pageOrigin('probe')}/docs/.imprint-view.html`);
    const dotted = (await page.textContent('body')).replace(/\s+/g, ' ').trim();
    check('nor any other of its files as a document', /only inside its Public link/.test(dotted), dotted);
    await page.close();
  }

  // 5. Past its expiry, the page origin serves nothing and keeps nothing.
  if (classic) {
    const {page, frame} = await framed(context, 'brief', 'index.html');
    await frame.waitForFunction(() => document.body.dataset.done === '1', null, {timeout: 15000});
    const before = await frame.evaluate(async () => (await fetch('data/info.json')).status);
    await page.waitForTimeout(10000);
    const after = await frame.evaluate(async () => (await fetch('data/info.json')).status);
    const left = await frame.evaluate(async () => ({
      caches: await caches.keys(), workers: (await navigator.serviceWorker.getRegistrations()).length}));
    check('past its expiry the worker serves nothing and removes the files and itself',
      before === 200 && after === 410 && left.caches.length === 0 && left.workers === 0,
      `before ${before}, after ${after}, left ${JSON.stringify(left)}`);
    await page.close();
  }

  // 6. A link revoked after a visit: the viewer removes what that visit left.
  if (classic) {
    const {page, frame} = await framed(context, 'revocable', 'index.html');
    const kept = await frame.evaluate(async () => caches.keys());
    await page.close();
    const {page: again, found} = await state(context, viewerURL('revocable'));
    const top = await context.newPage();
    await top.goto(`${pageOrigin('revocable')}/`);
    const left = await waitFor('the revoked link\'s files to go', async () => {
      const now = await top.evaluate(async () => ({
        caches: await caches.keys(), workers: (await navigator.serviceWorker.getRegistrations()).length}));
      return now.caches.length === 0 && now.workers === 0 ? now : null;
    }, 10000).catch(() => null);
    check('a revoked link: the viewer says so and removes the files and the worker',
      kept.includes('imprint-share') && found.state === 'gone' && left !== null,
      `kept ${JSON.stringify(kept)}, ${found.state}, left ${JSON.stringify(left)}`);
    await top.close();
    await again.close();
  }

  // 7. A 404 comes from one device that lacks the page: the files the
  // visitor's other tabs of the link may be showing stay.
  if (classic) {
    const {page, frame} = await framed(context, 'lacking', 'index.html');
    const kept = await frame.evaluate(async () => caches.keys());
    const {page: again, found} = await state(context, viewerURL('lacking'));
    await again.waitForTimeout(1500);
    const still = await frame.evaluate(async () => ({
      caches: await caches.keys(), workers: (await navigator.serviceWorker.getRegistrations()).length,
      status: (await fetch('data.json')).status}));
    check('a 404 from one device leaves the page in another tab as it is',
      kept.includes('imprint-share') && found.state === 'missing' && still.caches.includes('imprint-share') &&
      still.workers === 1 && still.status === 200, `${found.state}, still ${JSON.stringify(still)}`);
    await again.close();
    await page.close();
  }

  // 8. A link its relay's operator takes down after a visit: the viewer says
  // who ended it and removes what the visit left; removing the id brings the
  // link back (ADR 0414).
  if (classic) {
    const {page, frame} = await framed(context, 'takedown', 'index.html');
    const kept = await frame.evaluate(async () => caches.keys());
    await page.close();
    replaceBlockList(`# Public links taken down\n${links.takedown.id}  # reported 2026-12-12\n`);
    const {page: again, found} = await state(context, viewerURL('takedown'));
    const top = await context.newPage();
    await top.goto(`${pageOrigin('takedown')}/`);
    const left = await waitFor('the taken-down link\'s files to go', async () => {
      const now = await top.evaluate(async () => ({
        caches: await caches.keys(), workers: (await navigator.serviceWorker.getRegistrations()).length}));
      return now.caches.length === 0 && now.workers === 0 ? now : null;
    }, 10000).catch(() => null);
    check('a taken-down link: the viewer says the operator took it down and removes the files and the worker',
      kept.includes('imprint-share') && found.state === 'takendown' &&
      /taken down by the relay's operator/.test(found.text) && left !== null,
      `kept ${JSON.stringify(kept)}, ${found.state}: ${found.text || ''}, left ${JSON.stringify(left)}`);
    await again.screenshot({path: join(out, 'state-takendown.png')});
    await top.close();
    await again.close();
    replaceBlockList('# Public links taken down\n');
    const back = await framed(context, 'takedown', 'index.html').catch((error) => ({error}));
    check('a link taken off the block list shows again', !back.error, back.error ? String(back.error) : '');
    if (back.page) await back.page.close();
  }

  // 9. What goes wrong, as the visitor sees it.
  const randomID = 'aaaaaaaaaaaaaaaaaaaaaaaa';
  if (classic) for (const [name, url, want] of [
    ['a bundle with one bit flipped', viewerURL('tampered'), 'decrypt'],
    ['a bundle cut at a chunk boundary', viewerURL('truncated'), 'decrypt'],
    ['a wrong key', viewerURL('page', links.probe.key), 'decrypt'],
    ['no key', viewerURL('page', null), 'key'],
    ['a mangled key', viewerURL('page', links.page.key.slice(1)), 'key'],
    ['a revoked link', viewerURL('gone'), 'gone'],
    ['a link no device holds', `http://${randomID}.${host}/#${links.page.key}`, 'offline'],
  ]) {
    const {page, found} = await state(context, url);
    check(`${name}: ${want}`, found.state === want, `${found.state}: ${found.text || ''}`);
    if (['decrypt', 'offline', 'gone', 'key'].includes(found.state)) {
      await page.screenshot({path: join(out, `state-${found.state}-${name.replace(/\W+/g, '-')}.png`)});
    }
    await page.close();
  }

  // 10. The page origin alone shows nothing.
  if (classic) {
    const page = await context.newPage();
    const fresh = await browser.newContext();
    const other = await fresh.newPage();
    const response = await other.goto(`${pageOrigin('page')}/index.html`);
    check('the relay serves no page file', response.status() === 404);
    await other.goto(`${pageOrigin('page')}/`);
    const said = await other.textContent('#status');
    check('the bootstrap alone opens nothing', /only inside its Public link/.test(said), said);
    await fresh.close();
    await page.close();
  }

  // 11. A browser without service workers is told so.
  if (classic) {
    const blocked = await browser.newContext({serviceWorkers: 'block'});
    const {page, found} = await state(blocked, viewerURL('page'), {framed: false});
    check('no service workers: browser', found.state === 'browser', `${found.state}: ${found.text || ''}`);
    await page.screenshot({path: join(out, 'state-browser.png')});
    await blocked.close();
  }
  // 12. A link whose devices are all offline: the viewer asks again by
  // itself (every half second here, about every 30 s for visitors) and
  // opens the page once a device comes back and announces it.
  if (classic) {
    const secret = (label) => createHash('sha256').update(`imprint share browser test: ${label}`).digest();
    const late = new Device({linkKey: secret('late key'), proof: secret('late proof'), title: 'Back online',
      files: {'index.html': {type: 'text/html', text: '<!doctype html><meta charset="utf-8"><h1 id="late">Back online</h1>\n'}},
      expiresAt: Math.floor(Date.now() / 1000) + 3600});
    const patient = await browser.newContext();
    await patient.addInitScript(() => {
      self.__imprintShareRetry = 500;
      // Each alert a screen reader would read out again.
      self.__imprintAlerts = 0;
      new MutationObserver((records) => {
        for (const record of records) {
          for (const node of record.addedNodes) {
            if (node.nodeType === 1 && node.getAttribute('role') === 'alert') self.__imprintAlerts += 1;
          }
        }
      }).observe(document, {childList: true, subtree: true});
    });
    const page = await patient.newPage();
    await page.goto(`http://${late.id}.${host}/#${secret('late key').toString('base64url')}`);
    const before = await page.waitForFunction(() => {
      const box = document.querySelector('.state[data-state]');
      return box && {state: box.dataset.state, text: box.textContent.replace(/\s+/g, ' ').trim()};
    }, null, {timeout: 15000}).then((handle) => handle.jsonValue());
    await page.screenshot({path: join(out, 'state-offline-waiting.png')});
    await page.waitForTimeout(1500);
    const alerts = await page.evaluate(() => self.__imprintAlerts);
    check('the offline screen is shown once, not again at every ask', alerts === 1, `${alerts} alerts`);
    await late.announce(`ws://127.0.0.1:${port}/_share`);
    const opened = await waitFor('the page once its device is back', async () =>
      page.frames().find((f) => f.url() === `http://${late.id}-p.${host}/index.html`), 15000).catch(() => null);
    const text = opened ? await opened.textContent('#late').catch(() => null) : null;
    check('an offline link opens by itself once a device comes back',
      before.state === 'offline' && /opens here by itself/.test(before.text) && text === 'Back online',
      `${before.state}: ${before.text}; then ${text}`);
    await patient.close();
    late.socket.close();
  }

  await context.close();

  // 13. Presentations, with their own device and link.
  if (!options.only || options.only === 'presentations') {
    await checkPresentations({browser, port, host, check, waitFor, out, status});
  }
} catch (error) {
  check('the run', false, error.stack || String(error));
} finally {
  if (browser) await browser.close();
  children.forEach((child) => child.kill());
}

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length} passed, ${failed.length} failed; screenshots in ${out}`);
process.exit(failed.length ? 1 : 0);
