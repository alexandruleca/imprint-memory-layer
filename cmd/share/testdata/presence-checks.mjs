// browser.mjs's presence checks (ADR 0425, docs/public-link-channels.md
// "Presence"): the stand-in device (present-device.mjs) presents its own link
// and acts as the hub, opening each visitor's sealed presence messages the
// relay forwards and sending everyone's back as presence, pointers, ping and
// follow events. Visitors in Chromium give their names, point and ping while
// following and on their own copy, hide their pointer, switch others' off, on
// a touch screen too, and see each other drawn in the viewer's own layer,
// never inside the page's frames. A second page of the Version shows the pin
// tool reporting presence there without taking Comments; a reconnect and a
// tab whose timers are held back show the viewer's own number and hellos.

import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

import {exactView, findNode, readReplica} from './present-checks.mjs';
import {Device} from './present-device.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const recording = JSON.parse(readFileSync(join(here, 'presentation.json'), 'utf8'));
const vectors = JSON.parse(readFileSync(join(here, 'channel-seal-vectors.json'), 'utf8'));
const secret = (label) => createHash('sha256').update(`imprint share browser test: ${label}`).digest();
const COLOURS = ['#e11d48', '#2563eb', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d'];
const ENVELOPE = '{"type":"presence","data":""}'.length;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const VERSION = 'v-demo0';
// A second page of the Version, whose title has the entry's title's path, so
// a Comment pinned on the entry's title would land on it too if drawn there.
const ABOUT = `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>About</title><link rel="stylesheet" href="../style.css"></head>
<body>
<header class="top"><h1>About the launch</h1></header>
<section id="team"><h2>Team</h2><p id="who">Three people run the launch, one week at a time.</p></section>
<div style="height: 1200px"></div>
</body>
</html>
`;

// What the viewer's layer draws: each pointer or ping, whose, how it was
// placed and where it is going, in the viewer's pixels.
function readLayer() {
  const layer = document.querySelector('.presence-layer');
  if (!layer) return [];
  const base = layer.getBoundingClientRect();
  return Array.from(layer.children, (node) => {
    const moved = /translate\(([-\d.e]+)px, ([-\d.e]+)px\)/.exec(node.style.transform) || [0, 0, 0];
    return {
      kind: node.classList.contains('ping') ? 'ping' : 'pointer', visitor: Number(node.dataset.visitor),
      by: node.dataset.by, edge: node.dataset.edge || null, name: node.querySelector('.tag').textContent,
      colour: node.style.getPropertyValue('--c'), x: base.left + Number(moved[1]), y: base.top + Number(moved[2]),
      badge: !!node.querySelector('.badge'),
    };
  });
}

export async function checkPresence({browser, port, host, check, waitFor, out, status}) {
  const files = {...recording.files, 'docs/about.html': {type: 'text/html', text: ABOUT}};
  const hub = new Device({linkKey: secret('presence key'), proof: secret('presence proof'), files,
    title: 'Presence', expiresAt: Math.floor(Date.now() / 1000) + 86400, version: VERSION});
  await hub.announce(`ws://127.0.0.1:${port}/_share`);
  await waitFor('the presence link', async () => (await status(`${hub.id}.${host}`, '/bundle')) === 200);
  const viewerURL = `http://${hub.id}.${host}/#${Buffer.from(secret('presence key')).toString('base64url')}`;
  const pageOrigin = `http://${hub.id}-p.${host}`;

  // The person shows where the recorded session ended: scrolled 260 pixels
  // down, their pointer over the year's total.
  const ended = recording.events.slice(recording.joined);
  const now = () => Date.now();
  const shifted = (event, delta) => ({...event, timestamp: event.timestamp + delta});
  const meta = {k: 'meta', name: 'Alex', version: 'v-demo0', base: recording.base, page: 'index.html'};
  const last = recording.events.slice(0, recording.joined).filter((e) => e.type === 3 && e.data.source === 1).pop()
    .data.positions.at(-1);
  const sendKey = async () => {
    const delta = now() - ended[0].timestamp;
    await hub.send([meta, ...ended.map((e) => ({k: 'rr', e: shifted(e, delta)}))], {key: true});
    const total = findNode(ended[1].data.node, 'total');
    await hub.send([{k: 'rr', e: {type: 3, data: {source: 1, positions: [{x: last.x, y: last.y, id: total.id, timeOffset: 0}]},
      timestamp: now() + 50}}]);
  };
  // holdKey holds back the key batches a joining visitor asks for; keysSent
  // counts those sent.
  let holdKey = 0;
  let keysSent = 0;
  hub.onSnapshot = () => {
    setTimeout(() => {
      keysSent += 1;
      sendKey().catch((error) => console.log('hub:', error));
    }, holdKey);
  };
  hub.present();
  await sendKey();

  const visitors = [];
  async function visit(label, viewport, {kept, touch, throttle} = {}) {
    const context = await browser.newContext({viewport, hasTouch: !!touch});
    // These checks follow in the replica (the Exact view); follow-checks.mjs follows in the visitor's copy.
    await exactView(context);
    // As a browser runs a long-hidden tab's timers about once a minute: the
    // viewer's 10-second hello timer never fires.
    if (throttle) {
      await context.addInitScript(() => {
        if (/-p\./.test(location.hostname)) return;
        const every = window.setInterval;
        window.setInterval = (fn, ms, ...rest) => (ms >= 10000 ? every(() => {}, 2 ** 31 - 1) : every(fn, ms, ...rest));
      });
    }
    // The Comment tool's store on the viewer's origin, as an earlier Comment left it.
    if (kept) {
      await context.addInitScript((kept) => {
        if (!/-p\./.test(location.hostname)) localStorage.setItem('imprint-comments', JSON.stringify(kept));
      }, kept);
    }
    // Everything posted into the frames of the page origin (the replica and
    // the visitor's own copy), to show no name goes there.
    await context.addInitScript(() => {
      if (!/-p\./.test(location.hostname)) return;
      self.__posted = [];
      addEventListener('message', (event) => {
        try {
          self.__posted.push(JSON.stringify(event.data));
        } catch {
          self.__posted.push('(unreadable)');
        }
      }, true);
    });
    const page = await context.newPage();
    const log = [];
    page.on('console', (message) => log.push(`${message.type()} ${message.text()}`));
    await page.goto(viewerURL);
    const replica = await waitFor(`${label}'s replica`, async () =>
      page.frames().find((f) => f.url() === `${pageOrigin}/.imprint/replica`), 30000);
    const visitor = {label, context, page, replica, log};
    visitors.push(visitor);
    await waitFor(`${label}'s replica to show`, async () => {
      const seen = await replica.evaluate(readReplica);
      return seen && seen.under === 'total';
    }, 30000).catch(async (error) => {
      throw new Error(`${error.message}; console:\n${log.join('\n')}`);
    });
    return visitor;
  }
  const own = (visitor) => visitor.page.frames().find((f) => f.url() === `${pageOrigin}/index.html`);
  const drawn = (visitor) => visitor.page.evaluate(readLayer);
  const near = (a, b, d = 4) => a && b && Math.abs(a.x - b.x) <= d && Math.abs(a.y - b.y) <= d;
  // The centre of an element of the replayed page, in the viewer's pixels and the person's.
  async function replicaPoint(visitor, id) {
    const inner = await visitor.replica.evaluate((id) => {
      const iframe = document.querySelector('.replayer-wrapper iframe');
      const frame = iframe.getBoundingClientRect();
      const scale = frame.width / Number(iframe.getAttribute('width'));
      const r = iframe.contentDocument.getElementById(id).getBoundingClientRect();
      const x = r.left + r.width / 2;
      const y = r.top + r.height / 2;
      return {x: frame.left + x * scale, y: frame.top + y * scale, view: {x, y}};
    }, id);
    const box = await (await visitor.page.$('iframe.replica')).boundingBox();
    return {x: box.x + inner.x, y: box.y + inner.y, view: inner.view};
  }
  async function ownPoint(visitor, selector) {
    const box = await (await own(visitor).$(selector)).boundingBox();
    return {x: box.x + box.width / 2, y: box.y + box.height / 2};
  }
  // The labels of the Comment pins the pin tool draws in a frame.
  const pinsIn = (frame) => frame.evaluate(() => {
    const host = document.querySelector('[data-imprint-pins]');
    return host ? [...host.shadowRoot.querySelectorAll('.pin')].map((pin) => pin.textContent) : [];
  });
  // The heading nearest the top of a frame's view, as the bridge finds the person's.
  const nearestHeading = (frame) => frame.evaluate(() => {
    let above = null;
    let below = null;
    for (const heading of document.querySelectorAll('h1, h2, h3, h4, h5, h6')) {
      const rect = heading.getBoundingClientRect();
      if (rect.top <= window.innerHeight / 3) above = heading;
      else if (!below) below = heading;
    }
    return (above || below).textContent.trim();
  });
  const heardFrom = (id, k) => hub.heard.filter((h) => h.from === id && h.message && (!k || h.message.k === k));
  const idOf = (shown) => [...hub.roster.entries()].find(([, who]) => who.shown === shown)?.[0];
  const listOf = (visitor) => visitor.page.$$eval('#present-list li', (items) => items.map((item) => ({
    visitor: Number(item.dataset.visitor), text: Array.from(item.children, (child) => child.textContent).join(' ').trim()})));

  try {
    // 1. Joining: the name is asked, offering the one kept for Comments;
    // the hello on joining makes the visitor Visitor 1 until they answer.
    // Ana has a Comment of her own pinned to the entry's title.
    const titlePin = {type: 'element', path: 'header:nth-of-type(1) > h1:nth-of-type(1)', x: 0.5, y: 0.5};
    const ana = await visit('Ana', {width: 1280, height: 800}, {kept: {name: 'Ana Quill', visitor: 'abcdefghij',
      comments: [{version: VERSION, text: 'A clearer title?', pin: titlePin, at: new Date().toISOString()}]}});
    const prompt = await waitFor('the name prompt', async () => ana.page.evaluate(() => {
      const input = document.getElementById('presence-name');
      return input && input.offsetParent !== null && !document.getElementById('presence').hidden
        ? {value: input.value, said: document.getElementById('presence-said').textContent} : null;
    }), 15000).catch(() => null);
    check('joining a Presentation asks a name, offering the Comment name, and says the name and pointer are shared',
      prompt && prompt.value === 'Ana Quill' && /name and pointer are visible to Alex and everyone watching/.test(prompt.said),
      JSON.stringify(prompt));
    const sealed = await ana.page.evaluate(async ({key, link, messages}) => {
      const P = window.ImprintPresent;
      const presence = await P.presenceKey(P.fromBase64url(key));
      return Promise.all(messages.map((m) => P.sealPresence(presence, link, m.plain, P.fromBase64url(m.sealed).slice(0, 12))));
    }, {key: vectors.link_key, link: vectors.link_id, messages: vectors.presence.messages});
    check('the viewer seals presence as the vectors say, in the browser', sealed.every((s, i) => s === vectors.presence.messages[i].sealed));
    let anaId = await waitFor('Ana\'s hello', async () => idOf('Visitor 1'), 15000).catch(() => null);
    const firstHello = anaId && heardFrom(anaId, 'hello')[0];
    check('a visitor\'s hello on joining reaches the device, which shows them as Visitor 1 until they answer',
      anaId !== null && firstHello && firstHello.message.name === '' && firstHello.message.following === true &&
      firstHello.message.hidden === false && firstHello.message.touch === false,
      anaId === null ? `no hello reached the device (does the relay forward presence?): ${JSON.stringify(hub.heard.slice(0, 3))}`
        : JSON.stringify(firstHello));
    if (anaId === null) return;
    await ana.page.click('#presence-join');
    await waitFor('Ana\'s name at the device and back', async () => hub.roster.get(anaId)?.shown === 'Ana Quill' &&
      /You appear as Ana Quill/.test(await ana.page.textContent('#presence-said')), 10000).catch(() => null);
    check('Join sends the name, which the device shows', hub.roster.get(anaId)?.shown === 'Ana Quill' &&
      await ana.page.isHidden('#presence-ask') && /You appear as Ana Quill/.test(await ana.page.textContent('#presence-said')),
      `${JSON.stringify(hub.roster.get(anaId))} ${await ana.page.textContent('#presence-said')}`);

    // A visitor who takes the person's own name, with no Comment name kept.
    const bob = await visit('Bob', {width: 1024, height: 700});
    await bob.page.waitForSelector('#presence-name', {state: 'visible', timeout: 15000});
    const offered = await bob.page.inputValue('#presence-name');
    await bob.page.fill('#presence-name', '  alex  ');
    await bob.page.press('#presence-name', 'Enter');
    const bobId = await waitFor('Bob\'s name at the device', async () => idOf('alex (visitor)'), 10000).catch(() => null);
    check('the person\'s name taken by a visitor is shown with "(visitor)"; nothing is offered without a Comment name',
      bobId !== null && offered === '', `${offered}; ${JSON.stringify([...hub.roster.values()])}`);
    await ana.page.click('#present-people');
    const anaList = await waitFor('Ana\'s list of people', async () => {
      const items = await listOf(ana);
      return items.some((i) => i.text.startsWith('alex (visitor)')) ? items : null;
    }, 10000).catch(async () => listOf(ana));
    // One line of people: nothing of the viewer's own page styles (its
    // .state error box) may stretch the list.
    const listBox = await ana.page.$eval('#present-list', (list) => ({
      list: Math.round(list.getBoundingClientRect().height),
      items: Array.from(list.children, (item) => Math.round(item.getBoundingClientRect().height))}));
    check('the People list shows everyone\'s name and that they follow, the visitor marked as themselves, on one line',
      anaList.some((i) => i.visitor === anaId && i.text === 'Ana Quill (you) following') &&
      anaList.some((i) => i.visitor === bobId && i.text === 'alex (visitor) following') &&
      (await ana.page.textContent('#present-people')) === 'People (2)' &&
      listBox.list <= 40 && listBox.items.every((h) => h <= 28), `${JSON.stringify(anaList)} ${JSON.stringify(listBox)}`);

    // 2. While following, a pointer goes as a spot of the replayed page and
    // the person's CSS pixels, and is drawn by the view for those who follow.
    const bobTotal = await replicaPoint(bob, 'total');
    await bob.page.mouse.move(bobTotal.x - 40, bobTotal.y - 20);
    await bob.page.mouse.move(bobTotal.x, bobTotal.y, {steps: 5});
    const pointerAt = await waitFor('Bob\'s pointer at the device', async () => {
      const at = heardFrom(bobId, 'pointer').at(-1)?.message.at;
      return at && /strong:nth-of-type\(1\)$/.test(at.spot.path) && near(at.view, bobTotal.view, 1) ? at : null;
    }, 10000).catch(() => heardFrom(bobId, 'pointer').at(-1)?.message.at);
    check('a following visitor\'s pointer reaches the device as a spot of the replayed page and the person\'s pixels',
      pointerAt && pointerAt.page === 'index.html' && pointerAt.spot.type === 'element' &&
      pointerAt.spot.path === 'section:nth-of-type(2) > div:nth-of-type(1) > p:nth-of-type(1) > strong:nth-of-type(1)' &&
      near(pointerAt.view, bobTotal.view, 1), `${JSON.stringify(pointerAt)}, want view ${JSON.stringify(bobTotal.view)}`);
    const anaTotal = await replicaPoint(ana, 'total');
    let seen = await waitFor('Bob\'s pointer on Ana\'s screen', async () =>
      (await drawn(ana)).find((d) => d.kind === 'pointer' && d.visitor === bobId && near(d, anaTotal, 3)), 10000)
      .catch(async () => drawn(ana));
    check('another follower\'s pointer is drawn by the person\'s view on the same spot, with their name and colour',
      seen && seen.by === 'view' && seen.name === 'alex (visitor)' && seen.colour === COLOURS[bobId % 8] && !seen.badge,
      `${JSON.stringify(seen)}; want ${JSON.stringify(anaTotal)}`);
    const anaReplica = await ana.replica.evaluate(readReplica);
    check('the person\'s label in the replica carries the presenting badge, and no visitor\'s pointer has one',
      anaReplica.who === 'Alex' && anaReplica.badge === 'presenting' &&
      (await ana.page.$$('.presence-layer .badge')).length === 0, JSON.stringify({who: anaReplica.who, badge: anaReplica.badge}));
    // Moves of less than a pixel's tenth, or none, send nothing more.
    const before = heardFrom(bobId, 'pointer').length;
    await bob.page.mouse.move(bobTotal.x, bobTotal.y);
    await wait(400);
    check('a pointer that did not move is not sent again', heardFrom(bobId, 'pointer').length === before,
      `${heardFrom(bobId, 'pointer').length - before} more`);

    // A visitor never draws their own pointer from the device's events.
    const anaCard = await replicaPoint(ana, 'card');
    await ana.page.mouse.move(anaCard.x, anaCard.y, {steps: 3});
    const anaPointer = await waitFor('Ana\'s pointer at the device', async () => hub.pointers.get(anaId), 10000).catch(() => null);
    await wait(600);
    const anaLayer = await drawn(ana);
    const bobSees = await waitFor('Ana\'s pointer on Bob\'s screen', async () =>
      (await drawn(bob)).find((d) => d.kind === 'pointer' && d.visitor === anaId), 10000).catch(() => null);
    check('a visitor sees others\' pointers but never draws their own',
      anaPointer && !anaLayer.some((d) => d.visitor === anaId) && bobSees && bobSees.name === 'Ana Quill',
      JSON.stringify({anaLayer, bobSees}));

    // 3. A click on the replica pings: a ripple for everyone, for 3 seconds;
    // a second click within 2 seconds sends nothing.
    const pingsBefore = heardFrom(bobId, 'ping').length;
    await bob.page.mouse.click(bobTotal.x, bobTotal.y);
    await bob.page.mouse.click(bobTotal.x, bobTotal.y);
    const ripple = await waitFor('Bob\'s ping on Ana\'s screen', async () =>
      (await drawn(ana)).find((d) => d.kind === 'ping' && d.visitor === bobId), 10000).catch(() => null);
    const bobLayer = await drawn(bob);
    await ana.page.screenshot({path: join(out, 'presence-follow.png')});
    check('a click while following pings: everyone sees a ripple on the spot, the pinger too',
      ripple && near(ripple, anaTotal, 3) && ripple.by === 'view' && bobLayer.some((d) => d.kind === 'ping'),
      JSON.stringify({ripple, bobLayer}));
    await wait(500);
    const pingMessages = heardFrom(bobId, 'ping').slice(pingsBefore);
    check('pings go at most one every 2 seconds', pingMessages.length === 1 && pingMessages[0].message.at.view,
      JSON.stringify(pingMessages.map((h) => h.message)));
    await wait(3000);
    check('a ripple shows for 3 seconds', !(await drawn(ana)).some((d) => d.kind === 'ping'));

    // 4. Follow off: the pointer comes from the pin tool in the visitor's
    // own copy, as a spot without a view, and where they are goes too.
    await bob.page.click('#present-follow');
    const bobWhere = await waitFor('Bob\'s where', async () => {
      const who = hub.roster.get(bobId);
      return who && !who.following && who.where ? who.where : null;
    }, 10000).catch(() => null);
    check('Follow off says so in a hello and sends where the visitor is in their own copy',
      bobWhere && bobWhere.page === 'index.html' && typeof bobWhere.heading === 'string' && bobWhere.heading.length > 0 &&
      await bob.page.isVisible('#present-ping'), JSON.stringify(bobWhere));
    const bobOwnTotal = await ownPoint(bob, '#total');
    const heardBefore = heardFrom(bobId, 'pointer').length;
    await bob.page.mouse.move(bobOwnTotal.x - 30, bobOwnTotal.y);
    await bob.page.mouse.move(bobOwnTotal.x, bobOwnTotal.y, {steps: 4});
    const ownAt = await waitFor('Bob\'s pointer from his own copy', async () => {
      const at = heardFrom(bobId, 'pointer').slice(heardBefore).at(-1)?.message.at;
      return at && /strong:nth-of-type\(1\)$/.test(at.spot.path) && Math.abs(at.spot.x - 0.5) < 0.05 ? at : null;
    }, 10000).catch(() => heardFrom(bobId, 'pointer').slice(heardBefore).at(-1)?.message.at);
    check('in their own copy the pointer goes as a spot of that page, without a view',
      ownAt && ownAt.page === 'index.html' && ownAt.view === undefined &&
      Math.abs(ownAt.spot.x - 0.5) < 0.05 && Math.abs(ownAt.spot.y - 0.5) < 0.1, JSON.stringify(ownAt));
    seen = await waitFor('Bob\'s spot on Ana\'s screen', async () =>
      (await drawn(ana)).find((d) => d.kind === 'pointer' && d.visitor === bobId && d.by === 'spot' && near(d, anaTotal, 3)), 10000)
      .catch(async () => drawn(ana));
    check('a pointer of someone who does not follow is drawn at its spot in the replica', seen && seen.by === 'spot' && !seen.edge,
      `${JSON.stringify(seen)}; want ${JSON.stringify(anaTotal)}`);
    const bobTitle = await ownPoint(bob, 'h1');
    await bob.page.mouse.move(bobTitle.x, bobTitle.y, {steps: 4});
    seen = await waitFor('Bob\'s spot out of Ana\'s view', async () =>
      (await drawn(ana)).find((d) => d.kind === 'pointer' && d.visitor === bobId && d.edge === 'top'), 10000)
      .catch(async () => drawn(ana));
    const anaBounds = await ana.page.evaluate(() => document.querySelector('iframe.replica').getBoundingClientRect().toJSON());
    check('a spot out of the shown view is a name tag at the edge nearest it', seen && seen.edge === 'top' &&
      seen.name === 'alex (visitor)' && seen.y >= anaBounds.top - 1, JSON.stringify(seen));
    await ana.page.screenshot({path: join(out, 'presence-edge.png')});
    // Others who follow are drawn at their spot in the visitor's own copy.
    const anaInBob = await waitFor('Ana\'s pointer in Bob\'s own copy', async () =>
      (await drawn(bob)).find((d) => d.kind === 'pointer' && d.visitor === anaId && d.by === 'spot'), 10000).catch(() => null);
    const overview = await (await own(bob).$('#card')).boundingBox();
    check('on their own copy a visitor sees a follower\'s pointer by its spot',
      anaInBob && anaInBob.x >= overview.x && anaInBob.x <= overview.x + overview.width &&
      anaInBob.y >= overview.y && anaInBob.y <= overview.y + overview.height,
      `${JSON.stringify(anaInBob)} in ${JSON.stringify(overview)}`);
    await bob.page.screenshot({path: join(out, 'presence-own-copy.png')});

    // Where they are follows their scroll, at most every 300 ms: the heading
    // nearest the top of their view, as the bridge finds the person's.
    await own(bob).evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const nearest = await nearestHeading(own(bob));
    const moved = await waitFor('Bob\'s new heading', async () => hub.roster.get(bobId)?.where?.heading === nearest, 10000)
      .catch(() => false);
    check('where the visitor is goes again when their heading changes', moved && nearest !== bobWhere.heading,
      `${nearest}: ${JSON.stringify(hub.roster.get(bobId)?.where)}`);

    // An Alt-click pings and does not reach the page; so does the Ping
    // button's next click. The viewer spaces accepted pings by 2250 ms
    // (PING_GAP in present.js). Wait through that interval on fast hosts too.
    const betweenPings = 2300;
    await wait(betweenPings);
    const next = await ownPoint(bob, '#next');
    const pingCount = heardFrom(bobId, 'ping').length;
    await bob.page.keyboard.down('Alt');
    await bob.page.mouse.click(next.x, next.y);
    await bob.page.keyboard.up('Alt');
    const altPing = await waitFor('the Alt-click ping', async () => heardFrom(bobId, 'ping')[pingCount], 10000).catch(() => null);
    await wait(betweenPings);
    await bob.page.click('#present-ping');
    const armed = await bob.page.getAttribute('#present-ping', 'aria-pressed');
    const catcher = await waitFor('the armed catcher', async () => own(bob).evaluate(() => {
      const host = document.querySelector('[data-imprint-pins]');
      return !!(host && host.shadowRoot.querySelector('.catch.ping'));
    }), 5000).catch(() => false);
    await bob.page.mouse.click(next.x, next.y);
    const buttonPing = await waitFor('the Ping button\'s ping', async () => heardFrom(bobId, 'ping')[pingCount + 1], 10000)
      .catch(() => null);
    const step = await own(bob).textContent('#step');
    check('in their own copy an Alt-click and the Ping button ping a spot, and the page gets neither click',
      altPing && /button:nth-of-type\(1\)$/.test(altPing.message.at.spot.path) && !altPing.message.at.view &&
      armed === 'true' && buttonPing && buttonPing.message.at.spot.path === altPing.message.at.spot.path &&
      step === 'Step 1 of 3' && (await bob.page.getAttribute('#present-ping', 'aria-pressed')) === 'false',
      JSON.stringify({alt: altPing?.message, armed, catcher, button: buttonPing?.message, step}));

    // 5. Others' pointers switched off: pings still show.
    await ana.page.click('#presence-others');
    await bob.page.mouse.move(bobOwnTotal.x, bobOwnTotal.y, {steps: 3});
    await wait(800);
    const hiddenOthers = await drawn(ana);
    await wait(1400);
    await bob.page.keyboard.down('Alt');
    await bob.page.mouse.click(bobOwnTotal.x, bobOwnTotal.y);
    await bob.page.keyboard.up('Alt');
    const pingShown = await waitFor('a ping with pointers off', async () =>
      (await drawn(ana)).find((d) => d.kind === 'ping' && d.visitor === bobId), 10000).catch(() => null);
    check('others\' pointers can be switched off, and pings still show',
      !hiddenOthers.some((d) => d.kind === 'pointer') && pingShown, JSON.stringify({hiddenOthers, pingShown}));
    await ana.page.click('#presence-others');

    // 6. Hide my pointer: hello hidden and pointer null, then no pointer.
    await bob.page.click('#presence-hide');
    const hidden = await waitFor('Bob hidden', async () => hub.roster.get(bobId)?.hidden === true, 10000).catch(() => false);
    const hiddenAt = heardFrom(bobId).length;
    await bob.page.mouse.move(bobTitle.x, bobTitle.y, {steps: 5});
    await bob.page.mouse.move(bobOwnTotal.x, bobOwnTotal.y, {steps: 5});
    await wait(800);
    const after = heardFrom(bobId).slice(hiddenAt).filter((h) => h.message.k === 'pointer' && h.message.at !== null);
    const lastPointer = heardFrom(bobId, 'pointer').at(-1);
    check('Hide my pointer says so and takes the pointer away, and no pointer goes while hidden',
      hidden && lastPointer.message.at === null && !after.length && !hub.pointers.has(bobId) &&
      !(await drawn(ana)).some((d) => d.visitor === bobId && d.kind === 'pointer') &&
      /your pointer is hidden/.test(await bob.page.textContent('#presence-said')),
      JSON.stringify({hidden, after, last: lastPointer?.message}));
    await bob.page.click('#presence-hide');

    // 7. The person asks everyone to follow: a banner, never Follow by itself.
    hub.follow();
    const asked = await waitFor('the follow banner', async () => (await bob.page.isVisible('#present-ask'))
      ? bob.page.textContent('#present-ask-text') : null, 10000).catch(() => null);
    await wait(700);
    await bob.page.screenshot({path: join(out, 'presence-ask-follow.png')});
    const stillOff = await bob.page.getAttribute('#present-follow', 'aria-pressed');
    check('a follow request shows those who do not follow a banner, and changes nothing by itself',
      asked === 'Alex asks everyone to follow.' && stillOff === 'false' && !(await ana.page.isVisible('#present-ask')),
      JSON.stringify({asked, stillOff}));
    await bob.page.click('#present-ask-follow');
    const followed = await waitFor('Bob following', async () => hub.roster.get(bobId)?.following === true, 10000).catch(() => false);
    check('its Follow button follows in one click', followed && (await bob.page.getAttribute('#present-follow', 'aria-pressed')) === 'true' &&
      !(await bob.page.isVisible('#present-ask')));

    // 8. A touch screen: no pointer, touch in the hello, a long press pings.
    const tara = await visit('Tara', {width: 800, height: 600}, {touch: true});
    await tara.page.waitForSelector('#presence-name', {state: 'visible', timeout: 15000});
    await tara.page.fill('#presence-name', 'Tara Touch');
    await tara.page.click('#presence-join');
    const taraId = await waitFor('Tara at the device', async () => idOf('Tara Touch'), 10000).catch(() => null);
    const taraTotal = await replicaPoint(tara, 'total');
    const cdp = await tara.context.newCDPSession(tara.page);
    await cdp.send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x: taraTotal.x, y: taraTotal.y}]});
    await wait(800);
    await cdp.send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    const longPress = await waitFor('Tara\'s long press', async () => heardFrom(taraId, 'ping')[0], 10000).catch(() => null);
    // A finger dragged over the page moves no pointer.
    await cdp.send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x: taraTotal.x - 60, y: taraTotal.y}]});
    for (let i = 1; i <= 6; i++) {
      await cdp.send('Input.dispatchTouchEvent', {type: 'touchMove', touchPoints: [{x: taraTotal.x - 60 + i * 15, y: taraTotal.y + i * 4}]});
      await wait(60);
    }
    await cdp.send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    await wait(600);
    const taraHeard = heardFrom(taraId).map((h) => h.message);
    const touched = taraHeard.findIndex((m) => m.k === 'hello' && m.touch === true);
    // The touch spot is the card's: Chromium moves a touch toward what can be tapped near it.
    check('on a touch screen a long press pings, the hello says touch, and no pointer goes',
      taraId !== null && longPress && /^section:nth-of-type\(2\) > div:nth-of-type\(1\)/.test(longPress.message.at.spot.path) &&
      touched !== -1 && taraHeard.slice(touched).every((m) => m.k !== 'pointer' || m.at === null) &&
      taraHeard.filter((m) => m.k === 'ping').length === 1,
      JSON.stringify({ping: longPress?.message, heard: taraHeard}));

    // 8b. Another page of the Version: with Follow off, the pin tool there
    // reports the pointer and where the visitor is, but takes no Comments:
    // the visitor's pin is not drawn there, and a Comment written there is
    // on the whole page.
    await ana.page.click('#present-follow');
    const anaOff = await waitFor('Ana not following', async () => {
      const who = hub.roster.get(anaId);
      return who && !who.following && who.where && who.where.page === 'index.html' ? who : null;
    }, 10000).catch(() => null);
    const entryPins = await waitFor('Ana\'s pin on the entry', async () => {
      const found = await pinsIn(own(ana));
      return found.length ? found : null;
    }, 10000).catch(() => []);
    await own(ana).evaluate(() => location.assign('/docs/about.html'));
    const about = await waitFor('Ana\'s second page', async () =>
      ana.page.frames().find((f) => f.url() === `${pageOrigin}/docs/about.html`), 15000);
    await about.waitForFunction(() => window.__imprintPin === true, null, {timeout: 15000}).catch(() => null);
    const aboutHeading = await nearestHeading(about);
    const anaAbout = await waitFor('where Ana is on the second page', async () => {
      const where = hub.roster.get(anaId)?.where;
      return where && where.page === 'docs/about.html' ? where : null;
    }, 10000).catch(() => hub.roster.get(anaId)?.where);
    const whoBox = await (await about.$('#who')).boundingBox();
    const aboutBefore = heardFrom(anaId, 'pointer').length;
    await ana.page.mouse.move(whoBox.x + 5, whoBox.y + whoBox.height / 2);
    await ana.page.mouse.move(whoBox.x + whoBox.width / 2, whoBox.y + whoBox.height / 2, {steps: 4});
    const aboutAt = await waitFor('Ana\'s pointer on the second page', async () => {
      const at = heardFrom(anaId, 'pointer').slice(aboutBefore).at(-1)?.message.at;
      return at && at.page === 'docs/about.html' && /p:nth-of-type\(1\)$/.test(at.spot.path) &&
        Math.abs(at.spot.x - 0.5) < 0.05 ? at : null;
    }, 10000).catch(() => heardFrom(anaId, 'pointer').slice(aboutBefore).at(-1)?.message.at);
    await wait(500);
    const bobSeesAna = (await drawn(bob)).filter((d) => d.visitor === anaId && d.kind === 'pointer');
    check('on another page of their copy a visitor who does not follow sends their pointer and where they are',
      anaOff && anaAbout && anaAbout.heading === aboutHeading && aboutAt && aboutAt.page === 'docs/about.html' &&
      aboutAt.spot.path === 'section:nth-of-type(1) > p:nth-of-type(1)' && aboutAt.view === undefined && !bobSeesAna.length,
      JSON.stringify({where: anaAbout, want: aboutHeading, at: aboutAt, bobSeesAna}));
    const aboutPins = await pinsIn(about);
    await ana.page.click('#ic-comment');
    const whole = await waitFor('a Comment on the second page', async () => (await ana.page.isVisible('#ic-text')) || null, 5000)
      .catch(() => false);
    const picking = await ana.page.isVisible('#ic-whole');
    const panel = await ana.page.textContent('#ic-panel');
    await ana.page.screenshot({path: join(out, 'presence-other-page.png')});
    check('there the visitor\'s Comment pin is not drawn, and a Comment written there is on the whole page',
      entryPins.join() === '1' && aboutPins.length === 0 && whole === true && !picking && /On the whole page\./.test(panel),
      JSON.stringify({entryPins, aboutPins, whole, picking}));
    await ana.page.click('#ic-panel .ic-close');

    // 9. Nothing of presence reaches the page's frames: no name was posted
    // into them, the spots to find came without whose they are, and no
    // layer or name is drawn there.
    const names = ['Ana Quill', '(visitor)', 'Tara Touch', 'Visitor 1', 'Visitor 2'];
    const leaks = [];
    const locates = [];
    for (const visitor of [ana, bob, tara]) {
      for (const frame of visitor.page.frames().filter((f) => f.url().startsWith(pageOrigin))) {
        const found = await frame.evaluate((names) => ({
          posted: self.__posted || [],
          drawn: names.filter((name) => document.documentElement.innerHTML.includes(name)),
          layer: !!document.querySelector('.presence-layer'),
        }), names).catch(() => ({posted: [], drawn: [], layer: false}));
        for (const text of found.posted) {
          if (names.some((name) => text.includes(name))) leaks.push(`${visitor.label} ${frame.url()}: ${text.slice(0, 200)}`);
          if (text.includes('"locate"')) locates.push(Object.keys(JSON.parse(text)).sort().join(','));
        }
        if (found.drawn.length || found.layer) leaks.push(`${visitor.label} ${frame.url()} shows ${found.drawn}`);
      }
    }
    check('no name goes into the replica or the visitor\'s own copy, and finding a spot sends the spots alone',
      !leaks.length && locates.length > 0 && locates.every((keys) => keys === 'seq,spots,type' || keys === 'imprint,seq,spots,type,v'),
      `${leaks.join('; ')} ${[...new Set(locates)].join(' | ')}`);
    const longest = Math.max(...hub.heard.map((h) => h.length));
    check('every presence frame fits the relay\'s 1 KiB, and every message opened',
      longest + ENVELOPE <= 1024 && hub.heard.every((h) => h.message), `longest ${longest + ENVELOPE}`);

    // 10. A visitor who leaves leaves everyone's list.
    await bob.context.close();
    visitors.splice(visitors.indexOf(bob), 1);
    const left = await waitFor('Bob gone from Ana\'s list', async () => {
      const items = await listOf(ana);
      return items.some((i) => i.visitor === bobId) ? null : items;
    }, 10000).catch(() => null);
    check('a visitor who leaves goes from everyone\'s list', left && left.some((i) => i.visitor === taraId), JSON.stringify(left));

    // 11. A reconnect: until its next key batch, what the visitor last heard
    // still lists their former number, with their own pointer under it, and
    // a device that has not yet heard that the old connection closed (as
    // over several relay instances) lists it in that key batch too. The
    // visitor never sees that former self, drawn or listed.
    await ana.page.click('#present-follow');
    await waitFor('Ana following again', async () => hub.roster.get(anaId)?.following === true, 10000).catch(() => null);
    const anaCardAgain = await replicaPoint(ana, 'card');
    await ana.page.mouse.move(anaCardAgain.x - 30, anaCardAgain.y, {steps: 2});
    await ana.page.mouse.move(anaCardAgain.x, anaCardAgain.y, {steps: 3});
    const echoed = await waitFor('Ana\'s pointer on the replica at the device', async () => {
      const at = hub.pointers.get(anaId);
      return at && at.view ? at : null;
    }, 10000).catch(() => null);
    await wait(500); // the device's pointers, hers among them, reach her
    holdKey = 4000;
    const keysBefore = keysSent;
    const gone = hub.gone;
    hub.gone = () => {};
    // A gap in the counters: every visitor drops the channel and reconnects.
    hub.sending = hub.sending.then(() => {
      hub.state.counter += 1;
    });
    await hub.send(hub.presenceEvents());
    const anaAgainId = await waitFor('Ana back under a new number', async () => [...hub.roster.entries()]
      .find(([id, who]) => who.shown === 'Ana Quill' && id !== anaId)?.[0], 15000).catch(() => null);
    await wait(400);
    const ghostLayer = await drawn(ana);
    const ghostList = await listOf(ana);
    const held = keysSent === keysBefore;
    holdKey = 0;
    check('after a reconnect, before the next key batch, a visitor never sees their former self drawn or listed',
      echoed && anaAgainId !== null && held && !ghostLayer.some((d) => d.visitor === anaId) &&
      !ghostList.some((i) => i.visitor === anaId), JSON.stringify({anaAgainId, held, ghostLayer, ghostList}));
    const back = await waitFor('Ana listed under her new number', async () => {
      const items = await listOf(ana);
      return items.some((i) => i.visitor === anaAgainId && i.text === 'Ana Quill (you) following') ? items : null;
    }, 15000).catch(async () => listOf(ana));
    // Once the replica shows the person's view again, pointers are drawn by it.
    await waitFor('Ana\'s replica back', async () => {
      const seen = await ana.replica.evaluate(readReplica);
      return seen && seen.under === 'total';
    }, 15000).catch(() => null);
    await wait(800);
    const backLayer = await drawn(ana);
    const stillListed = hub.roster.has(anaId) && hub.pointers.has(anaId);
    check('the next key batch, still listing the former number and its pointer, shows them once, as themselves',
      stillListed && back.some((i) => i.visitor === anaAgainId && i.text === 'Ana Quill (you) following') &&
      !back.some((i) => i.visitor === anaId) && !backLayer.some((d) => d.visitor === anaId || d.visitor === anaAgainId),
      JSON.stringify({stillListed, back, backLayer}));
    hub.gone = gone;
    hub.gone(anaId);
    hub.gone(taraId);

    // 12. A tab whose timers are held back, as a long-hidden tab's are, is
    // still listed: it says hello when the socket brings something 10
    // seconds after its last hello, and when it is shown again.
    const known = new Set(hub.roster.keys());
    const hal = await visit('Hal', {width: 1024, height: 700}, {throttle: true});
    await hal.page.waitForSelector('#presence-skip', {state: 'visible', timeout: 15000});
    await hal.page.click('#presence-skip');
    const halId = await waitFor('Hal at the device', async () => [...hub.roster.keys()].find((id) => !known.has(id)), 10000)
      .catch(() => null);
    await wait(1000);
    const hellos = () => heardFrom(halId, 'hello');
    const first = hellos().length;
    const lastAt = first ? hellos().at(-1).at : Date.now();
    await wait(Math.max(0, lastAt + 10500 - Date.now()));
    await hub.send(hub.presenceEvents());
    await waitFor('Hal\'s hello after a batch', async () => hellos().length > first || null, 5000).catch(() => null);
    const woke = hellos().slice(first);
    check('a tab whose timers are held back says hello when a batch comes 10 seconds after its last',
      halId !== null && woke.length >= 1 && woke[0].at >= lastAt + 10000,
      JSON.stringify({halId, lastAt, woke: woke.map((h) => h.at - lastAt)}));
    await wait(800);
    const beforeShown = hellos().length;
    await hal.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    const shown = await waitFor('Hal\'s hello on being shown', async () => hellos().length > beforeShown || null, 3000)
      .catch(() => false);
    check('and when it is shown again', shown === true, `${hellos().length - beforeShown} hellos`);
  } finally {
    for (const visitor of visitors) await visitor.context.close().catch(() => {});
    hub.stop();
    hub.socket.close();
  }
}
