// The Public link viewer in a real browser (ADR 0412): the relay binary on
// loopback with --public-links share.localhost:<port> --public-links-open and
// a block list, provider.py as the person's device, and Chromium, for which
// http://*.localhost is a secure context, so service workers and WebCrypto
// run without TLS.
//
//   go build -o /tmp/imprint . &&
//   node cmd/share/testdata/browser.mjs --relay /tmp/imprint --python .venv/bin/python \
//     --playwright imprint/ui/node_modules/playwright-core [--chromium PATH] [--out DIR] [--only presentations|demos|presence|follow|decks|legacy-deck|canvas|legacy-canvas]
//
// It exits non-zero when a check fails and writes screenshots to --out.
// Presentations (ADR 0418) are checked in present-checks.mjs, with its own
// stand-in device; --only presentations runs those alone, and --only demos
// the Demo (ADR 0419) alone. Presence (ADR 0425) is checked in
// presence-checks.mjs, with the stand-in device as its hub, after the
// Presentations, or alone with --only presence; it needs a relay that
// forwards presence. Following in the visitor's own copy (ADR 0426) is
// checked in follow-checks.mjs, after presence, or alone with --only follow.

import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {once} from 'node:events';
import {get} from 'node:http';
import {mkdirSync, readFileSync, renameSync, utimesSync, writeFileSync} from 'node:fs';
import {createServer} from 'node:net';
import {createRequire} from 'node:module';
import {dirname, join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

import {checkPresentations} from './present-checks.mjs';
import {checkCanvasFollow} from './canvas-checks.mjs';
import {checkDeckFollow} from './deck-checks.mjs';
import {checkFollowing} from './follow-checks.mjs';
import {checkPresence} from './presence-checks.mjs';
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
  // The visitor Comments the stand-in device received and answered (section 12).
  const received = [];
  createInterface({input: provider.stdout}).on('line', (text) => {
    try {
      const line = JSON.parse(text);
      if (line.comment) received.push(line.comment);
    } catch {
      // the first line names the links
    }
  });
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
    check('the banner says who shared it and warns', /Shared by an Istaryo user/.test(banner) &&
      /Don't enter passwords or personal details here/.test(banner) && /Available until/.test(banner), banner.replace(/\s+/g, ' ').trim());
    check('the tab shows the title', (await page.title()) === 'Pricing plans — test vector · shared with Istaryo', await page.title());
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
    check('the banner is still there', /Shared by an Istaryo user/.test(await page.textContent('.banner')));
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


  // 13. Visitor Comments (ADR 0417): the Comment tool over the page frame,
  // sealed in the viewer, taken by the device, for every Kind.
  if (options.only !== 'presence' && options.only !== 'follow') {
    const vectors = JSON.parse(readFileSync(join(here, 'channel-seal-vectors.json'), 'utf8'));
    const fromB64 = (text) => [...Buffer.from(text, 'base64url')];

    // The seal follows the shared vector byte for byte.
    {
      const {page} = await framed(context, 'comment-page', 'index.html');
      const sealed = await page.evaluate(async ({key, link, plain, nonce}) =>
        window.__imprintCommentSeal(new Uint8Array(key), link, plain, new Uint8Array(nonce)), {
        key: fromB64(vectors.link_key), link: vectors.link_id, plain: vectors.comment.plain,
        nonce: fromB64(vectors.comment.sealed).slice(0, 12)});
      check('the viewer seals a Comment as the vector says', sealed === vectors.comment.sealed, sealed.slice(0, 40));
      await page.close();
    }

    const visitorID = /^[A-Za-z0-9_-]{22}$/;
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    async function arrived(link, count) {
      return waitFor(`Comment ${count} through ${link}`, async () => {
        const found = received.filter((item) => item.link === link);
        return found.length >= count ? found[count - 1] : null;
      });
    }
    // The viewer's word on a Comment once Send was pressed.
    async function outcome(page) {
      return page.waitForFunction(() => {
        const box = document.querySelector('#ic-status');
        const text = box ? box.textContent : '';
        return /Sent\.|could not be delivered|did not take|has ended|Too many|too long/.test(text) ? text : null;
      }, null, {timeout: 30000}).then((handle) => handle.jsonValue());
    }
    async function pinTool(frame) {
      await frame.waitForFunction(() => window.__imprintPin === true, null, {timeout: 15000});
      await wait(200); // its ready message reaches the viewer
    }
    async function pins(frame) {
      return frame.evaluate(() => {
        const host = document.querySelector('[data-imprint-pins]');
        return host ? [...host.shadowRoot.querySelectorAll('.pin')].map((pin) => pin.textContent) : [];
      });
    }
    // Where to click in the page, in the viewer's coordinates.
    async function centerOf(frame, selector) {
      const box = await (await frame.$(selector)).boundingBox();
      return {x: box.x + box.width / 2, y: box.y + box.height / 2};
    }
    async function wordAt(page, frame, word) {
      const rect = await frame.evaluate((word) => {
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          const at = node.nodeValue.indexOf(word);
          if (at === -1) continue;
          const range = document.createRange();
          range.setStart(node, at);
          range.setEnd(node, at + word.length);
          const box = range.getBoundingClientRect();
          return {x: box.left + box.width / 2, y: box.top + box.height / 2};
        }
        return null;
      }, word);
      const frameBox = await (await page.$('iframe')).boundingBox();
      return {x: frameBox.x + rect.x, y: frameBox.y + rect.y};
    }
    // comment writes one Comment: the name when asked, the spot (or the
    // whole page) and the text, then Send; returns what the viewer said.
    async function comment(page, frame, {name = 'Eek', at = null, text}) {
      await page.click('#ic-comment');
      if (await page.isVisible('#ic-name')) {
        await page.fill('#ic-name', name);
        await page.click('#ic-name-save');
      }
      if (at) {
        await frame.waitForFunction(() => {
          const host = document.querySelector('[data-imprint-pins]');
          return (host && host.shadowRoot.querySelector('.catch')) || document.documentElement.style.cursor === 'text';
        }, null, {timeout: 10000});
        const point = await at();
        await page.mouse.click(point.x, point.y);
      } else {
        if (!await page.isVisible('#ic-text')) await page.click('#ic-whole');
      }
      await page.waitForSelector('#ic-text', {timeout: 10000});
      await page.fill('#ic-text', text);
      await page.click('#ic-send');
      return outcome(page);
    }

    // A page: the name is asked once, the element under the click is the
    // spot, and the pin stays drawn.
    {
      const {page, response, frame} = await framed(context, 'comment-page', 'index.html');
      check('the viewer still connects to its own origin alone',
        /(^|; )connect-src 'self'(;|$)/.test(response.headers()['content-security-policy']));
      await pinTool(frame);
      check('the Comment tool is in the banner', await page.isVisible('.banner #ic-comment'));
      // While picking, a spot from anywhere but the page's frame is ignored.
      await page.click('#ic-comment');
      await page.fill('#ic-name', 'Eek');
      await page.click('#ic-name-save');
      await page.evaluate(() => window.postMessage({imprint: 'pin', v: 1, type: 'spot',
        pin: {type: 'element', path: '', x: 0.5, y: 0.5}, at: {x: 1, y: 1}}, '*'));
      await wait(300);
      check('a spot from another window than the page frame is ignored', !(await page.isVisible('#ic-text')));
      // Nor from another window of the page's own origin: a frame the page
      // opens inside itself passes the origin check, not the source one.
      await frame.evaluate(() => new Promise((done) => {
        const inner = document.createElement('iframe');
        inner.name = 'ic-inner';
        document.body.appendChild(inner);
        setTimeout(done, 300);
      }));
      const inner = await waitFor('the page\'s inner frame', async () => page.frames().find((f) => f.name() === 'ic-inner'));
      const innerOrigin = await inner.evaluate(() => self.origin);
      await inner.evaluate(() => window.top.postMessage({imprint: 'pin', v: 1, type: 'spot',
        pin: {type: 'element', path: '', x: 0.5, y: 0.5}, at: {x: 1, y: 1}}, '*'));
      await wait(300);
      check('a spot from another frame of the page\'s own origin is ignored',
        innerOrigin === pageOrigin('comment-page') && !(await page.isVisible('#ic-text')), innerOrigin);
      await frame.evaluate(() => document.querySelector('iframe[name="ic-inner"]').remove());
      await page.keyboard.press('Escape');
      let said = await comment(page, frame, {at: () => centerOf(frame, '#total'), text: 'The total looks wrong.'});
      let got = await arrived('comment-page', 1);
      check('a pinned Comment reaches the device, which keeps it',
        /^Sent\./.test(said) && got.status === 'accepted' && got.plain.text === 'The total looks wrong.' &&
        got.plain.name === 'Eek' && visitorID.test(got.plain.visitor) && /^v[0-9a-z]{10}$/.test(got.plain.version) &&
        got.plain.pin.type === 'element' && /p:nth-of-type\(1\)$/.test(got.plain.pin.path), `${said}; ${JSON.stringify(got)}`);
      check('its pin is drawn in the page and it is listed', JSON.stringify(await pins(frame)) === '["1"]' &&
        (await page.textContent('#ic-list')).includes('The total looks wrong.'), JSON.stringify(await pins(frame)));
      const visitor = got.plain.visitor;
      said = await comment(page, frame, {text: 'Nice page overall.'});
      got = await arrived('comment-page', 2);
      check('a Comment on the whole page, under the same visitor id, without asking the name again',
        /^Sent\./.test(said) && got.plain.pin === null && got.plain.visitor === visitor && got.plain.name === 'Eek',
        JSON.stringify(got));
      // A page's own message posing as the pin tool while nobody picks opens nothing.
      await page.click('.ic-close');
      await frame.evaluate(() => window.parent.postMessage({imprint: 'pin', v: 1, type: 'spot',
        pin: {type: 'element', path: '', x: 0.5, y: 0.5}, at: {x: 1, y: 1}}, '*'));
      await wait(300);
      check('a spot the page sends unasked opens nothing', !(await page.isVisible('#ic-panel')));
      await page.screenshot({path: join(out, 'comment-page.png')});
      // Another visit in this browser: the name, the visitor and the Comments are remembered.
      await page.reload();
      const again = await waitFor('the reloaded frame', async () => page.frames().find((f) => f.url() === `${pageOrigin('comment-page')}/index.html`));
      await pinTool(again);
      await again.waitForFunction(() => document.querySelector('[data-imprint-pins]'), null, {timeout: 10000});
      check('a reload lists the visitor\'s own Comments and draws their pins',
        (await page.textContent('#ic-mine')) === 'Your Comments (2)' && JSON.stringify(await pins(again)) === '["1"]',
        `${await page.textContent('#ic-mine')}, pins ${JSON.stringify(await pins(again))}`);
      await page.click('#ic-comment');
      check('the name is not asked again', !(await page.isVisible('#ic-name')) && await page.isVisible('#ic-whole'));
      await page.close();
    }

    // Every other Kind: a passage in a document or code, a point on a picture,
    // an element of a diagram's view.
    for (const [name, kind, at] of [
      ['comment-document', 'passage', (page, frame) => wordAt(page, frame, 'Monday')],
      ['comment-code', 'passage', (page, frame) => wordAt(page, frame, 'prices')],
      ['comment-diagram', 'element', (page, frame) => centerOf(frame, 'main')],
      ['comment-svg', 'point', (page, frame) => centerOf(frame, 'img, svg')],
      ['comment-image', 'point', (page, frame) => centerOf(frame, 'img')],
    ]) {
      const {page, frame} = await framed(context, name, '.imprint-view.html');
      await pinTool(frame);
      const said = await comment(page, frame, {name: 'Bob', at: () => at(page, frame), text: `About the ${kind}.`});
      const got = await arrived(name, 1);
      const pin = got.plain.pin || {};
      const placed = kind === 'point' ? Math.abs(pin.x - 0.5) < 0.1 && Math.abs(pin.y - 0.5) < 0.1
        : kind === 'passage' ? pin.quote === (name === 'comment-document' ? 'Monday' : 'prices') : !!pin.path;
      check(`a ${name.slice(8)} takes a ${kind} spot and the device keeps the Comment`,
        /^Sent\./.test(said) && got.status === 'accepted' && pin.type === kind && placed, `${said}; ${JSON.stringify(got)}`);
      if (name === 'comment-document') await page.screenshot({path: join(out, 'comment-document.png')});
      await page.close();
    }

    // The device refuses a Comment through a link that ended: the visitor
    // reads why, and the text stays.
    {
      const {page, frame} = await framed(context, 'comment-ended', 'index.html');
      await pinTool(frame);
      const said = await comment(page, frame, {text: 'Too late?'});
      const got = await arrived('comment-ended', 1);
      check('a refused Comment shows the device\'s reason and keeps the text',
        /did not take this Comment: That Public link has ended/.test(said) && got.status === 'refused' &&
        (await page.inputValue('#ic-text')) === 'Too late?', said);
      await page.screenshot({path: join(out, 'comment-refused.png')});
      await page.close();
    }

    // No device online: the Comment is not delivered, the text is kept, and
    // it goes out once a device is back.
    {
      const {page, frame} = await framed(context, 'comment-vanish', 'index.html');
      await pinTool(frame);
      await waitFor('the device to withdraw the link', async () => (await status(`${links['comment-vanish'].id}.${host}`, '/bundle')) === 503);
      const said = await comment(page, frame, {text: 'Is anyone there?'});
      check('with no device online the viewer says the Comment was not delivered and keeps it',
        /could not be delivered: none of the devices sharing this page is online/.test(said) &&
        (await page.inputValue('#ic-text')) === 'Is anyone there?' && !received.some((item) => item.link === 'comment-vanish'), said);
      await page.screenshot({path: join(out, 'comment-offline.png')});
      // The device comes back; a reload still holds the unsent text.
      check('the device announces the link again', (await status(`${links['comment-return'].id}.${host}`, '/bundle')) === 404);
      await waitFor('the link back', async () => (await status(`${links['comment-vanish'].id}.${host}`, '/bundle')) === 200);
      await page.reload();
      await page.waitForSelector('#ic-text', {timeout: 15000});
      check('a reload brings the unsent Comment back', (await page.inputValue('#ic-text')) === 'Is anyone there?');
      await page.click('#ic-send');
      const sent = await outcome(page);
      const got = await arrived('comment-vanish', 1);
      check('sent again, it reaches the device', /^Sent\./.test(sent) && got.status === 'accepted' &&
        got.plain.text === 'Is anyone there?', `${sent}; ${JSON.stringify(got)}`);
      await page.close();
    }

    if (classic || options.only === 'canvas' || options.only === 'legacy-canvas') {
      let count = 0;
      for (const width of [1440, 390]) {
        const session = await browser.newContext({viewport: {width, height: width === 390 ? 844 : 900}});
        const {page, frame} = await framed(session, 'comment-canvas', '.imprint-view.html');
        page.setDefaultTimeout(12000);
        if (options.only === 'legacy-canvas') {
          check('old relay shows a readable screen list and notes', (await frame.innerText('body')).includes('Check prices'));
          await frame.click('a[href="basket.html"]');
          await frame.waitForSelector('h1:text("Your basket")');
        } else {
          const card = page.locator('[data-screen="home"]');
          await card.waitFor();
          const x = (await card.boundingBox()).x;
          await page.mouse.move(x + 15, (await card.boundingBox()).y + 22);
          await page.mouse.down();
          await page.mouse.move(x + 60, (await card.boundingBox()).y + 22, {steps: 3});
          await page.mouse.up();
          check('dragging a screen pans the view', Math.abs((await card.boundingBox()).x - x - 45) < 1);
          const beforeZoom = (await card.boundingBox()).width;
          await page.getByRole('button', {name: '+', exact: true}).click();
          check('zoom enlarges the screen at ' + width, (await card.boundingBox()).width > beforeZoom);
          await page.getByRole('button', {name: 'Fit', exact: true}).click();
          check('a visitor cannot edit the layout', Math.abs((await card.boundingBox()).x - x) < 1 &&
            !await page.locator('.canvas-view :is(textarea,input,[contenteditable=true])').count());
          check('a visitor cannot post a board change', await page.evaluate(async () =>
            !(await fetch('/api/artifacts/shared/arrange', {method:'POST', body:'{}'})).ok));
          await page.screenshot({path:join(out, 'canvas-' + width + '.png')});
          await card.click();
          await page.locator('.canvas-alone iframe').contentFrame().getByText('Buy').waitFor();
          await page.getByRole('button', {name:'Board', exact:true}).click();
          await page.getByRole('button', {name:'Play', exact:true}).click();
          const active = page.locator('.canvas-alone iframe').contentFrame();
          await active.getByText('Buy').click();
          await active.getByText('Your basket').waitFor();
          await page.getByRole('button', {name:'Back', exact:true}).click();
          await active.getByText('Buy').waitFor();
          const sent = await comment(page, frame, {text:'Canvas ' + width});
          const got = await arrived('comment-canvas', ++count);
          check('canvas visitor comments at ' + width, got.plain.text === 'Canvas ' + width && sent.includes('Sent.'));
        }
        await session.close();
      }
      if (options.only !== 'legacy-canvas') await checkCanvasFollow({browser, port, host, check, waitFor, status});
    }

    // Decks through the current relay and the v0.78.0 relay (legacy-deck).
    if (classic || options.only === 'decks' || options.only === 'legacy-deck') {
      for (const width of [1440, 390]) {
        const session = await browser.newContext({viewport: {width, height: width === 390 ? 844 : 900}});
        const {page, frame} = await framed(session, 'comment-deck', 'index.html');
        check('the shared deck has no speaker notes', !((await frame.content()).includes('speaker-only-marker')));
        if (options.only === 'legacy-deck') {
          const ys = await frame.$$eval('body > section', (slides) => slides.map((slide) => slide.getBoundingClientRect().top));
          check('the older relay shows all slides in document order at ' + width,
            ys.length === 3 && ys[0] < ys[1] && ys[1] < ys[2] && await frame.locator('#end').isVisible());
        } else {
          await frame.waitForSelector('#start[data-imprint-slide="on"]');
          const next = page.getByRole('button', {name: 'Next slide'});
          const previous = page.getByRole('button', {name: 'Previous slide'});
          await next.click();
          await frame.waitForSelector('#cost[data-imprint-slide="on"]');
          check('the visitor turns a slide at ' + width, !(await frame.locator('#start').isVisible()) &&
            await page.textContent('#slide-count') === '2 / 3' &&
            await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
          await page.screenshot({path: join(out, 'deck-' + width + '.png')});
          if (width === 390) {
            await pinTool(frame);
            const said = await comment(page, frame, {at: () => centerOf(frame, '#cost h1'), text: 'Is tax included?'});
            const got = await arrived('comment-deck', 1);
            check('the stored visitor Comment names the second slide',
              /^Sent\./.test(said) && got.details?.includes('slide cost ') && got.details.includes('Pricing') && got.details.includes('Is tax included?'),
              got.plain?.pin?.path);
            await page.click('.ic-close');
          }
          await previous.click();
          await frame.waitForSelector('#start[data-imprint-slide="on"]');
          check('the first slide has no predecessor', await previous.isDisabled());
        }
        await session.close();
      }
      if (options.only !== 'legacy-deck') await checkDeckFollow({browser, port, host, check, waitFor, status});
    }
  }
  // 15. A Demo (ADR 0419): the device's bundle holds the player as its
  // entry, the recorded events and the presented Version's files under
  // presented/. The player replays the page from those files, at its own
  // origin, with nothing of the page running, and moves through it.
  if (classic || options.only === 'demos') {
    const {page, frame} = await framed(context, 'demo', '.imprint-view.html');
    await frame.waitForFunction(() => document.documentElement.hasAttribute('data-ready'), null, {timeout: 30000})
      .catch((error) => { throw new Error(`${error.message}; console:\n${consoleLog.join('\n')}`); });
    const replay = await waitFor('the replay\'s frame', async () => frame.childFrames()[0]);
    await replay.waitForSelector('#total', {timeout: 15000});
    check('the Demo replays the presented page in the Public link',
      (await replay.textContent('#total')) === '27,500 EUR' && (await frame.title()) === 'Launch walkthrough', await frame.title());
    let looks = null;
    const styled = await waitFor('the presented files', async () => {
      looks = await replay.evaluate(() => [getComputedStyle(document.querySelector('h1')).color,
        document.getElementById('logo').naturalWidth, document.getElementById('logo').currentSrc,
        [...document.querySelectorAll('link')].map((link) => link.href)]);
      return looks[0] === 'rgb(119, 170, 51)' && looks[1] === 48;
    }).catch(() => false);
    check('its style and picture come from the presented files the Demo carries', styled, JSON.stringify(looks));
    check('nothing of the recorded page runs in the replay', (await replay.textContent('#runs')) === '1' &&
      (await replay.evaluate(() => document.querySelectorAll('script').length)) === 0);
    check('the player\'s page has no pin tool, so Comments are on the whole Demo',
      !(await frame.evaluate(() => !!document.querySelector('script[src="/.imprint/pin.js"]'))));
    const chapters = await frame.$$eval('nav[aria-label="Chapters"] button', (buttons) => buttons.map((b) => b.textContent));
    check('its Chapters are listed', chapters.join('|') === '0:00Overview|0:01Pricing', chapters.join('|'));
    await frame.getByRole('slider', {name: 'Timeline'}).fill('4000');
    const stepped = await waitFor('the last step', async () => (await replay.textContent('#step')) === 'Step 3 of 3').catch(() => false);
    const marks = await frame.$$eval('[data-annotation]', (found) => found.map((node) => node.textContent));
    check('scrubbing to its end shows the page as it ended, with the callout', stepped && marks.join('|') === 'Our launch',
      `${await replay.textContent('#step')}; ${marks.join('|')}`);
    await page.screenshot({path: join(out, 'demo.png')});
    await page.close();
  }
  await context.close();

  // 14. Presentations, with their own device and link.
  if (!options.only || options.only === 'presentations') {
    await checkPresentations({browser, port, host, check, waitFor, out, status});
  }
  // 16. Presence in a Presentation (ADR 0425): visitors' names, pointers
  // and pings through the stand-in device as the hub.
  if (!options.only || options.only === 'presentations' || options.only === 'presence') {
    await checkPresence({browser, port, host, check, waitFor, out, status});
  }
  // 17. Following in the visitor's own copy (ADR 0426), at a phone's size
  // while the person presents at a desktop's.
  if (!options.only || options.only === 'presentations' || options.only === 'follow') {
    await checkFollowing({browser, port, host, check, waitFor, out, status});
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
