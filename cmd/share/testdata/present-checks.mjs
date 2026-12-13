// browser.mjs's Presentation checks (ADR 0418): a stand-in device
// (present-device.mjs) announces its own link on the relay and presents the
// page recorded in presentation.json; visitors follow it in Chromium at two
// window sizes, stop following, catch up, recover from a gap and from 1012
// and 1013 closes, and see it end. On a second link, what cannot be followed
// (a browser without raw deflate, a replica that cannot run, a channel lost
// at every key batch) leaves visitors on their own copy without asking the
// device again and again, and an end keeps its reason behind a large batch.

import {createHash, randomBytes} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

import {Device} from './present-device.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const recording = JSON.parse(readFileSync(join(here, 'presentation.json'), 'utf8'));
const secret = (label) => createHash('sha256').update(`imprint share browser test: ${label}`).digest();

// Spots on the recorded page, in the pin protocol's shape.
const HEADING = {type: 'element', path: 'section:nth-of-type(2) > h2:nth-of-type(1)', x: 0.5, y: 0.5};
const BUTTON = {type: 'element', path: 'section:nth-of-type(2) > div:nth-of-type(1) > button:nth-of-type(1)', x: 0.5, y: 0.5};
const TOTAL = {type: 'passage', quote: '27,500 EUR', prefix: 'Total for the first year: ', suffix: ' Next step'};
const YEAR = {type: 'passage', quote: 'first year', prefix: 'Total for the ', suffix: ': 27,500 EUR'};
const CARD = {type: 'element', path: 'section:nth-of-type(2) > div:nth-of-type(1)', x: 0.6, y: 0.25};
const TITLE = {type: 'element', path: 'header:nth-of-type(1) > h1:nth-of-type(1)', x: 0.2, y: 0.5};

// exactView makes a context's visitors choose the Exact view, as the Exact
// view button keeps it for the tab (ADR 0426): these checks are of the
// replica. follow-checks.mjs checks following in the visitor's own copy.
export function exactView(context) {
  return context.addInitScript(() => {
    if (/-p\./.test(location.hostname)) return;
    let kept = null;
    try {
      kept = JSON.parse(sessionStorage.getItem('imprint-presence') || 'null');
    } catch {
      kept = null;
    }
    if (!kept || kept.exact === undefined) sessionStorage.setItem('imprint-presence', JSON.stringify({...kept, exact: true}));
  });
}

export function findNode(node, id) {
  if (node.attributes && node.attributes.id === id) return node;
  for (const child of node.childNodes || []) {
    const found = findNode(child, id);
    if (found) return found;
  }
  return null;
}

// In the replica frame: what the replayed page shows, where the person's
// pointer is and what is under it, and where the marks are, in this
// frame's pixels.
export function readReplica() {
  const wrapper = document.querySelector('.replayer-wrapper');
  const iframe = wrapper && wrapper.querySelector('iframe');
  const doc = iframe && iframe.contentDocument;
  if (!doc || !doc.getElementById('step')) return null;
  const frame = iframe.getBoundingClientRect();
  const scale = frame.width / Number(iframe.getAttribute('width'));
  const toScreen = (rect, fx = 0, fy = 0) => ({x: frame.left + (rect.left + fx * rect.width) * scale,
    y: frame.top + (rect.top + fy * rect.height) * scale});
  const mouse = wrapper.querySelector('.replayer-mouse');
  const tip = mouse.getBoundingClientRect();
  const pointing = wrapper.classList.contains('pointing') && getComputedStyle(mouse).display !== 'none';
  const under = pointing ? doc.elementFromPoint((tip.left - frame.left) / scale, (tip.top - frame.top) / scale) : null;
  const logo = doc.getElementById('logo');
  const callout = document.querySelector('[data-annotation="a-callout"]');
  const heading = doc.querySelector('#pricing h2');
  const pins = Array.from(document.querySelectorAll('.pin'), (pin) => ({
    id: pin.dataset.comment, label: pin.textContent, visitor: pin.classList.contains('visitor')}));
  return {
    step: doc.getElementById('step').textContent,
    runs: doc.getElementById('runs').textContent,
    scripts: doc.querySelectorAll('script').length,
    sandbox: iframe.getAttribute('sandbox'),
    scrollY: iframe.contentWindow.scrollY,
    logo: {width: logo.naturalWidth, blob: logo.src.startsWith('blob:')},
    card: getComputedStyle(doc.getElementById('card')).backgroundImage,
    canvas: (() => {
      const pixel = doc.getElementById('chart').getContext('2d').getImageData(175, 30, 1, 1).data;
      return Array.from(pixel);
    })(),
    scale,
    width: Number(iframe.getAttribute('width')),
    who: wrapper.querySelector('.who-name') && wrapper.querySelector('.who-name').textContent,
    badge: wrapper.querySelector('.who .badge') && wrapper.querySelector('.who .badge').textContent,
    pointing,
    under: under && under.closest('[id]') ? under.closest('[id]').id : null,
    callout: callout && heading ? {at: callout.getBoundingClientRect(), want: toScreen(heading.getBoundingClientRect(), 0.5, 0.5)} : null,
    highlights: document.querySelectorAll('.highlight').length,
    arrows: document.querySelectorAll('svg.arrow').length,
    pins,
    bubbles: Array.from(document.querySelectorAll('.bubble'), (b) => b.textContent),
  };
}

export async function checkPresentations({browser, port, host, check, waitFor, out, status}) {
  const files = recording.files;
  const device = new Device({linkKey: secret('present key'), proof: secret('present proof'), files,
    title: 'Launch plan', expiresAt: Math.floor(Date.now() / 1000) + 86400});
  await device.announce(`ws://127.0.0.1:${port}/_share`);
  await waitFor('the presentation link', async () => (await status(`${device.id}.${host}`, '/bundle')) === 200);
  const viewerURL = `http://${device.id}.${host}/#${Buffer.from(secret('present key')).toString('base64url')}`;
  const pageOrigin = `http://${device.id}-p.${host}`;

  // The device's view: the first session up to "joined", then where it ended.
  const session = recording.events.slice(0, recording.joined);
  const ended = recording.events.slice(recording.joined);
  let phase = 1;
  let marks = [];
  let comments = [];
  let chapter = 'Pricing';
  let where = 'Pricing';
  const meta = {k: 'meta', name: 'Alex', version: 'v-demo0', base: recording.base};
  const now = () => Date.now();
  const shifted = (event, delta) => ({...event, timestamp: event.timestamp + delta});
  const sendKey = async () => {
    const snapshot = phase === 1 ? session.slice(0, 2) : ended;
    const delta = now() - snapshot[0].timestamp;
    await device.send([meta, ...snapshot.map((e) => ({k: 'rr', e: shifted(e, delta)})), ...marks, ...comments,
      {k: 'chapter', title: chapter, t: now()}, {k: 'where', heading: where, t: now()}], {key: true});
    if (phase === 2) {
      // The pointer, over the year's total, in the second snapshot's ids.
      const total = findNode(ended[1].data.node, 'total');
      const last = session.filter((e) => e.type === 3 && e.data.source === 1).pop().data.positions.at(-1);
      await device.send([{k: 'rr', e: {type: 3, data: {source: 1, positions: [{x: last.x, y: last.y, id: total.id, timeOffset: 0}]},
        timestamp: now() + 50}}]);
    }
  };
  device.onSnapshot = () => {
    sendKey().catch((error) => console.log('device:', error));
  };
  marks = [
    {k: 'annotation', id: 'a-callout', op: 'add', shape: 'callout', pin: HEADING, text: 'Prices start here', t: now()},
    {k: 'annotation', id: 'a-highlight', op: 'add', shape: 'highlight', pin: TOTAL, text: '', t: now()},
    {k: 'annotation', id: 'a-arrow', op: 'add', shape: 'arrow', pin: CARD, to: BUTTON, text: 'Then this', t: now()},
  ];
  comments = [
    {k: 'comment', id: 'c1', op: 'add', pin: YEAR, label: '1', author: 'visitor', name: 'Eek', text: 'Is this date fixed?', t: now()},
    {k: 'comment', id: 'c2', op: 'add', pin: TITLE, label: '2', author: 'person', name: 'Alex', text: 'Welcome, all.', t: now()},
  ];
  device.present();
  await sendKey();

  // Requests for the stand-in base, or for the copy's files that failed.
  const strays = [];
  async function visit(name, viewport, route) {
    const context = await browser.newContext({viewport});
    await exactView(context);
    context.on('request', (request) => {
      if (request.url().includes('version.imprint.invalid')) strays.push(request.url());
    });
    context.on('response', (response) => {
      if (response.url().startsWith(pageOrigin) && response.status() >= 400) strays.push(`${response.status()} ${response.url()}`);
    });
    const sockets = [];
    if (route) await context.routeWebSocket(/\/\.imprint\/present$/, (ws) => route(ws, sockets));
    const page = await context.newPage();
    const log = [];
    page.on('console', (message) => log.push(`${message.type()} ${message.text()}`));
    await page.goto(viewerURL);
    const replica = await waitFor(`${name}'s replica`, async () =>
      page.frames().find((f) => f.url() === `${pageOrigin}/.imprint/replica`), 30000).catch((error) => {
      throw new Error(`${error.message}; frames ${page.frames().map((f) => f.url())}; console:\n${log.join('\n')}`);
    });
    return {context, page, replica, sockets, log};
  }
  const read = (visitor) => visitor.replica.evaluate(readReplica);
  // The scale that fits the person's window into the visitor's frame.
  const fit = async (visitor) => {
    const box = await visitor.page.evaluate(() => document.getElementById('stage').getBoundingClientRect().toJSON());
    return Math.min(box.width / recording.viewport.width, box.height / recording.viewport.height);
  };
  const until = (what, visitor, test, ms = 20000) => waitFor(what, async () => {
    const state = await read(visitor);
    return state && test(state) ? state : null;
  }, ms).catch(async (error) => {
    throw new Error(`${error.message}: ${JSON.stringify(await read(visitor).catch(() => null))}; console:\n${visitor.log.join('\n')}`);
  });
  const bar = (visitor) => visitor.page.evaluate(() => ({
    shown: !document.getElementById('present').hidden,
    who: document.getElementById('present-who').textContent,
    chapter: document.getElementById('present-chapter').textContent,
    chip: document.getElementById('present-where').hidden ? null : document.getElementById('present-where').textContent,
    following: document.getElementById('present-follow').getAttribute('aria-pressed') === 'true',
    replica: (() => {
      const frame = document.querySelector('iframe.replica');
      return frame ? (frame.classList.contains('behind') ? 'behind' : 'shown') : 'none';
    })(),
    page: document.querySelector('iframe:not(.replica)').classList.contains('behind') ? 'behind' : 'shown',
    notice: document.getElementById('present-notice').hidden ? null : document.getElementById('present-notice-text').textContent,
    comment: document.getElementById('present-comment').hidden ? null : document.getElementById('present-comment').textContent.replace(/\s+/g, ' ').trim(),
  }));

  // 1. A visitor of a link being presented follows by default. Once the
  // snapshot shows, the device streams the rest of the session at its pace.
  const wide = await visit('a wide visitor', {width: 1280, height: 800});
  await until('the first snapshot', wide, (s) => s.step === 'Step 1 of 3');
  const delta = now() - session[1].timestamp;
  for (const event of session.slice(2)) await device.send([{k: 'rr', e: shifted(event, delta)}]);
  let state = await until('the first session replayed', wide, (s) => s.step === 'Step 3 of 3' && s.under === 'total');
  let shown = await bar(wide);
  check('a visitor of a presented link sees who presents and follows by default',
    shown.shown && shown.who === 'Alex is presenting' && shown.following && shown.replica === 'shown' && shown.page === 'behind',
    JSON.stringify(shown));
  check('the replica replays the person\'s view, and scripts never run in it',
    state.runs === '1' && state.scripts === 0 && state.sandbox === 'allow-same-origin', JSON.stringify(state));
  check('the replica shows the visitor\'s own copy of the files',
    state.logo.width === 48 && state.logo.blob && /url\("blob:/.test(state.card) && !strays.length,
    `${JSON.stringify(state.logo)} ${state.card} ${strays.join(', ')}`);
  check('a sampled canvas is drawn in the replica', state.canvas[2] === 235 && state.canvas[3] === 255, JSON.stringify(state.canvas));
  let fitted = await fit(wide);
  check('at 1280x800 the replica fits the visitor\'s window, the person\'s labelled pointer on the year\'s total',
    Math.abs(state.scale - fitted) < 0.01 && state.who === 'Alex' && state.under === 'total',
    `scale ${state.scale} (${fitted}), under ${state.under}`);
  check('the Chapter shows', shown.chapter === 'Chapter: Pricing', shown.chapter);
  const near = (a, b) => Math.abs(a.x - b.x) < 2 && Math.abs(a.y - b.y) < 2;
  check('Annotations draw at their spots in the replica',
    state.callout && near(state.callout.at, state.callout.want) && state.highlights >= 1 && state.arrows === 1 &&
    state.bubbles.includes('Prices start here') && state.bubbles.includes('Then this'),
    JSON.stringify({callout: state.callout, highlights: state.highlights, arrows: state.arrows, bubbles: state.bubbles}));
  check('Comment pins draw without their text',
    JSON.stringify(state.pins) === JSON.stringify([{id: 'c1', label: '1', visitor: true}, {id: 'c2', label: '2', visitor: false}]),
    JSON.stringify(state.pins));
  await wide.replica.click('.pin[data-comment="c1"]');
  shown = await waitFor('the comment card', async () => ((await bar(wide)).comment ? bar(wide) : null));
  check('a pin opens its Comment in the viewer', /1 · Eek/.test(shown.comment) && /Is this date fixed\?/.test(shown.comment), shown.comment);
  await wide.page.click('#present-comment-close');
  await wide.page.screenshot({path: join(out, 'present-follow-1280.png')});

  // 2. Follow off shows the visitor's own live copy and where the person is.
  await wide.page.click('#present-follow');
  shown = await bar(wide);
  const own = wide.page.frames().find((f) => f.url() === `${pageOrigin}/index.html`);
  check('Follow off shows the visitor\'s own copy, live, and where the person is',
    !shown.following && shown.replica === 'behind' && shown.page === 'shown' && shown.chip === 'Alex is at Pricing' &&
    (await own.textContent('#runs')) === '1' && (await own.textContent('#step')) === 'Step 1 of 3', JSON.stringify(shown));
  await wide.page.screenshot({path: join(out, 'present-unfollowed.png')});
  chapter = 'Timeline';
  where = 'Timeline';
  comments.push({k: 'comment', id: 'c3', op: 'add', pin: HEADING, label: '3', author: 'visitor', name: 'Ana', text: 'Later?', t: now()});
  await device.send([{k: 'chapter', title: chapter, t: now()}, {k: 'where', heading: where, t: now()}, comments[2]]);
  shown = await waitFor('the chip to move', async () => ((await bar(wide)).chip === 'Alex is at Timeline' ? bar(wide) : null))
    .catch(() => bar(wide));
  check('the chip follows the person\'s heading', shown.chip === 'Alex is at Timeline' && shown.chapter === 'Chapter: Timeline',
    JSON.stringify(shown));
  await wide.page.click('#present-follow');
  state = await until('the replica to catch up', wide, (s) => s.pins.length === 3);
  shown = await bar(wide);
  check('Follow on snaps back to the person\'s current view', shown.following && shown.replica === 'shown' &&
    shown.page === 'behind' && shown.chip === null && state.pins.some((pin) => pin.id === 'c3'), JSON.stringify(shown));

  // 3. A visitor who joins late starts from a key batch of the current state.
  phase = 2;
  const narrow = await visit('a narrow late visitor', {width: 375, height: 812});
  state = await until('the late visitor\'s replica', narrow, (s) => s.under === 'total');
  check('a late visitor catches up from a key batch: the person\'s current page, scroll and pointer',
    state.step === 'Step 3 of 3' && state.scrollY === recording.ended.scrollY && state.pins.length === 3, JSON.stringify(state));
  fitted = await fit(narrow);
  check('at 375x812 the replica is scaled to fit, the labelled pointer on the same spot of content',
    Math.abs(state.scale - fitted) < 0.01 && state.under === 'total' && state.who === 'Alex', `scale ${state.scale} (${fitted}), under ${state.under}`);
  const narrowShown = await bar(narrow);
  check('the late visitor sees the current Chapter', narrowShown.chapter === 'Chapter: Timeline' && narrowShown.who === 'Alex is presenting',
    JSON.stringify(narrowShown));
  state = await until('the wide visitor after the new key batch', wide, (s) => s.under === 'total');
  check('a visitor already following stays on the same spot through another\'s key batch', state.step === 'Step 3 of 3', state.under);
  await narrow.page.screenshot({path: join(out, 'present-follow-375.png')});
  await wide.page.screenshot({path: join(out, 'present-follow-1280-late.png')});

  // 4. A gap in the pieces, and the relay's 1013 and 1012 closes: the viewer
  // asks for a fresh key batch, which brings the replica back.
  let drop = false;
  const faulty = await visit('a visitor on a lossy path', {width: 1024, height: 700}, (ws, sockets) => {
    const server = ws.connectToServer();
    sockets.push({ws, server});
    server.onMessage((message) => {
      if (drop && JSON.parse(message).type === 'frame') {
        drop = false;
        return;
      }
      ws.send(message);
    });
    ws.onMessage((message) => server.send(message));
  });
  await until('the lossy visitor\'s replica', faulty, (s) => s.under === 'total');
  drop = true;
  await device.send([{k: 'where', heading: 'Timeline', t: now()}]);
  await device.send([{k: 'where', heading: 'Timeline', t: now()}]);
  await waitFor('a new connection after the gap', async () => faulty.sockets.length === 2);
  state = await until('the replica after the gap', faulty, (s) => s.under === 'total');
  check('a gap in the counters drops the replica and a fresh key batch brings it back', faulty.sockets.length === 2,
    `${faulty.sockets.length} connections`);
  for (const code of [1013, 1012]) {
    const before = faulty.sockets.length;
    const {ws, server} = faulty.sockets.at(-1);
    server.close({code: 1000});
    ws.close({code, reason: code === 1013 ? 'fell behind' : 'draining'});
    await waitFor(`a reconnection after ${code}`, async () => faulty.sockets.length === before + 1, 15000).catch(() => null);
    state = await until(`the replica after ${code}`, faulty, (s) => s.under === 'total').catch(() => null);
    check(`a ${code} close reconnects to a fresh key batch`, faulty.sockets.length === before + 1 && state !== null,
      `${faulty.sockets.length - before} new connections`);
  }
  await faulty.context.close();

  // 5. The end leaves visitors on their own copy with a notice.
  device.stop();
  shown = await waitFor('the end', async () => ((await bar(wide)).notice ? bar(wide) : null));
  const narrowEnd = await bar(narrow);
  check('the end leaves every visitor on their own copy with a notice',
    !shown.shown && shown.replica === 'none' && shown.page === 'shown' &&
    shown.notice === 'Alex stopped presenting. You\'re on your own copy of the page.' &&
    narrowEnd.replica === 'none' && narrowEnd.notice === shown.notice, `${JSON.stringify(shown)} ${JSON.stringify(narrowEnd)}`);
  await wide.page.screenshot({path: join(out, 'present-ended.png')});

  // 6. A new Presentation of the same link, followed again, ended by an end
  // event in its stream.
  phase = 2;
  device.present();
  await sendKey();
  shown = await waitFor('the second Presentation', async () => ((await bar(wide)).replica === 'shown' ? bar(wide) : null));
  wide.replica = await waitFor('the new replica frame', async () =>
    wide.page.frames().find((f) => f.url() === `${pageOrigin}/.imprint/replica` && !f.isDetached()));
  state = await until('the second Presentation\'s replica', wide, (s) => s.under === 'total');
  check('a new Presentation of the link is followed again', shown.shown && shown.following && shown.notice === null, JSON.stringify(shown));
  await device.send([{k: 'end', reason: 'stopped'}]);
  shown = await waitFor('the end event', async () => ((await bar(wide)).notice ? bar(wide) : null));
  check('an end event in the stream ends it as the relay\'s end does', !shown.shown && shown.replica === 'none' && /stopped presenting/.test(shown.notice),
    JSON.stringify(shown));
  device.stop();
  await wide.context.close();
  await narrow.context.close();
  device.socket.close();

  // 7. What cannot be followed leaves the visitor on their own copy and
  // stops asking the device for key batches: a browser without raw deflate,
  // a replica that cannot run, a channel whose every key batch is lost. And
  // the relay's end, then state false, keeps the end's reason while a large
  // batch is still being opened. A link of its own, so the counts are its.
  const trouble = new Device({linkKey: secret('trouble key'), proof: secret('trouble proof'), files,
    title: 'Trouble', expiresAt: Math.floor(Date.now() / 1000) + 86400});
  await trouble.announce(`ws://127.0.0.1:${port}/_share`);
  await waitFor('the trouble link', async () => (await status(`${trouble.id}.${host}`, '/bundle')) === 200);
  const troubleURL = `http://${trouble.id}.${host}/#${Buffer.from(secret('trouble key')).toString('base64url')}`;
  const troubleOrigin = `http://${trouble.id}-p.${host}`;
  // One batch at a time, so the pieces' counters reach the relay in order.
  let sending = Promise.resolve();
  const sendTrouble = (events, options) => {
    const sent = sending.then(() => trouble.send(events, options));
    sending = sent.catch(() => {});
    return sent;
  };
  // A key batch without meta first is lost, every time (present.js's Opener).
  let keyless = false;
  const troubleKey = () => {
    const delta = now() - session[0].timestamp;
    const snapshot = session.slice(0, 2).map((e) => ({k: 'rr', e: shifted(e, delta)}));
    return sendTrouble(keyless ? snapshot : [meta, ...snapshot], {key: true});
  };
  trouble.onSnapshot = () => {
    troubleKey().catch((error) => console.log('trouble device:', error));
  };
  trouble.present();
  async function troubleVisit(setup) {
    const context = await browser.newContext({viewport: {width: 1024, height: 700}});
    await exactView(context);
    if (setup) await setup(context);
    const page = await context.newPage();
    const sockets = [];
    page.on('websocket', (ws) => {
      if (ws.url().endsWith('/.imprint/present')) sockets.push(ws);
    });
    await page.goto(troubleURL);
    await waitFor('the trouble link\'s own copy', async () => page.frames().find((f) => f.url() === `${troubleOrigin}/index.html`), 30000);
    return {context, page, sockets};
  }
  const onOwnCopy = (seen) => seen.shown && seen.replica === 'none' && seen.page === 'shown' && !seen.following;

  // A browser with DecompressionStream but without 'deflate-raw', as
  // Chromium 80 to 102: it could open no batch.
  const old = await troubleVisit((context) => context.addInitScript(() => {
    const Native = self.DecompressionStream;
    self.DecompressionStream = class extends Native {
      constructor(format) {
        if (format === 'deflate-raw') throw new TypeError(`Unsupported compression format: '${format}'`);
        super(format);
      }
    };
  }));
  await old.page.waitForTimeout(3000);
  shown = await bar(old);
  check('a browser without raw deflate does not follow, and asks the device for nothing',
    old.sockets.length === 0 && !shown.shown && shown.replica === 'none' && shown.page === 'shown',
    `${old.sockets.length} connections, ${JSON.stringify(shown)}`);
  await old.context.close();

  // A replica that reports failed (its replayer did not arrive), then a key
  // batch and more batches than a loading replica keeps.
  const failing = await troubleVisit((context) => context.route('**/.imprint/rrweb-replay.js',
    (route) => route.fulfill({status: 200, contentType: 'text/javascript', body: '/* not the replayer */'})));
  const failed = await waitFor('the replica to fail', async () => {
    const seen = await bar(failing);
    return seen.who === 'Alex is presenting' && onOwnCopy(seen) ? seen : null;
  }, 20000).catch(() => null);
  const connected = failing.sockets.length;
  await troubleKey();
  for (let i = 0; i < 520; i++) {
    await sendTrouble([{k: 'rr', e: {type: 3, timestamp: now(), data: {source: 1, positions: [{x: i % 500, y: 100, id: 1, timeOffset: 0}]}}}]);
    if (i % 50 === 49) await failing.page.waitForTimeout(20);
  }
  await failing.page.waitForTimeout(3000);
  shown = await bar(failing);
  check('a replica that cannot run leaves the visitor on their own copy, and no stream of batches asks again',
    failed !== null && onOwnCopy(shown) && failing.sockets.length === connected,
    `${failing.sockets.length - connected} new connections, ${JSON.stringify(failed ? shown : {failed, ...shown})}`);
  await failing.context.close();

  // A channel whose every key batch is lost asks a few times, then stops.
  keyless = true;
  const lossy = await troubleVisit();
  const stopped = await waitFor('the viewer to stop asking', async () => {
    const seen = await bar(lossy);
    return onOwnCopy(seen) && !/Catching up|Joining/.test(seen.who) ? seen : null;
  }, 30000).catch(() => null);
  const asked = trouble.snapshots;
  const connections = lossy.sockets.length;
  await lossy.page.waitForTimeout(5000);
  check('a channel lost at every key batch stops asking the device, and leaves the visitor on their own copy',
    stopped !== null && trouble.snapshots === asked && lossy.sockets.length === connections,
    `${lossy.sockets.length} connections, ${trouble.snapshots} key batches asked for since the link was presented, ` +
    `then ${trouble.snapshots - asked} more; ${JSON.stringify(stopped || await bar(lossy))}`);
  await lossy.context.close();
  keyless = false;

  // The relay sends end, then state false: the notice says why it ended,
  // though a batch of incompressible text, several pieces, is still being
  // opened when both arrive.
  const ending = await troubleVisit();
  await waitFor('the trouble link\'s presenter', async () => (await bar(ending)).who === 'Alex is presenting', 20000);
  await sendTrouble([{k: 'rr', e: {type: 5, timestamp: now(), data: {tag: 'filler', payload: randomBytes(2 << 20).toString('base64')}}}]);
  trouble.sink({type: 'stop', link: trouble.id, reason: 'presenter-gone'});
  shown = await waitFor('the end notice', async () => ((await bar(ending)).notice ? bar(ending) : null), 20000).catch(() => bar(ending));
  await ending.page.waitForTimeout(1000);
  shown = await bar(ending);
  check('the end keeps its reason and the person\'s name while a large batch is still being opened',
    shown.notice === 'Alex\'s device went offline, so the presentation ended. You\'re on your own copy of the page.' &&
    !shown.shown && shown.replica === 'none', JSON.stringify(shown));
  await ending.context.close();
  trouble.socket.close();
}
