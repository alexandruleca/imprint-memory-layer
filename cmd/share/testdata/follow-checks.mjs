// browser.mjs's checks of following in the visitor's own copy (ADR 0426):
// the stand-in device (present-device.mjs) presents its own link, the person
// at 1280x800, and sends their place and pointer as spots of content. A phone
// visitor (390x800) follows in their own copy at their own full width: it is
// kept on the person's page and at their place, with the person's pointer,
// Annotations, Comment pins and pings drawn over it from the viewer's layer.
// The Exact view shows the scaled replica and keeps Follow on; a page the
// copy cannot show falls back to it with a note, until a page whose pin tool
// answers late answers; a visitor may look around until the person moves,
// though another visitor joins or they scroll in a way the pin tool cannot
// see; a page whose body scrolls, not its window, is followed too; a late
// visitor lands at the person's place; Follow off lets the page's layout
// change under the visitor; and no name goes into the copy's frame.

import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

import {readReplica} from './present-checks.mjs';
import {Device} from './present-device.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const recording = JSON.parse(readFileSync(join(here, 'presentation.json'), 'utf8'));
const secret = (label) => createHash('sha256').update(`imprint share browser test: ${label}`).digest();
const VERSION = 'v-follow0';
// A second page of the Version, long enough to scroll on any screen.
const ABOUT = `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>About</title><link rel="stylesheet" href="../style.css"></head>
<body>
<header class="top"><h1>About the launch</h1></header>
<section id="team"><h2>Team</h2><p id="who">Three people run the launch, one week at a time.</p></section>
<div id="space" style="height: 2400px"></div>
<p id="last">The end of the page.</p>
</body>
</html>
`;

// A page whose body scrolls rather than its window, as many pages make theirs.
const SCROLLER = `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Scroller</title><style>html, body {height: 100%; overflow-x: hidden} body {margin: 0}
section {height: 500px; border-top: 1px solid #ccc}</style></head>
<body>
${Array.from({length: 10}, (_, i) => `<section><h2>Part ${i + 1}</h2></section>`).join('\n')}
</body>
</html>
`;
// A page whose pin tool starts late, past the viewer's wait for it, as on a
// busy page: the page stops the pin tool added to it and adds it again 3 s on.
const LATE = `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Late</title></head>
<body>
<script>
window.__imprintPin = true;
setTimeout(() => {
  window.__imprintPin = false;
  const tool = document.createElement('script');
  tool.src = '/.imprint/pin.js';
  tool.dataset.kind = 'page';
  tool.dataset.comments = 'off';
  document.body.append(tool);
}, 3000);
</script>
<h1>A busy page</h1>
<div style="height: 1200px"></div>
<p id="far">Further down.</p>
<div style="height: 1200px"></div>
</body>
</html>
`;

// Spots on the recorded page and the second one, in the pin protocol's shape.
const PRICING = {type: 'element', path: 'section:nth-of-type(2)', x: 0.5, y: 0.05};
const TIMELINE = {type: 'element', path: 'section:nth-of-type(3)', x: 0.5, y: 0};
const OVERVIEW = {type: 'element', path: 'section:nth-of-type(1)', x: 0.5, y: 0.2};
const TOTAL = {type: 'element', path: 'section:nth-of-type(2) > div:nth-of-type(1) > p:nth-of-type(1) > strong:nth-of-type(1)',
  x: 0.5, y: 0.5};
const HEADING = {type: 'element', path: 'section:nth-of-type(2) > h2:nth-of-type(1)', x: 0.5, y: 0.5};
const BUTTON = {type: 'element', path: 'section:nth-of-type(2) > div:nth-of-type(1) > button:nth-of-type(1)', x: 0.5, y: 0.5};
const CARD = {type: 'element', path: 'section:nth-of-type(2) > div:nth-of-type(1)', x: 0.6, y: 0.25};
const PASSAGE = {type: 'passage', quote: '27,500 EUR', prefix: 'Total for the first year: ', suffix: ' Next step'};
const YEAR = {type: 'passage', quote: 'first year', prefix: 'Total for the ', suffix: ': 27,500 EUR'};
const TITLE = {type: 'element', path: 'header:nth-of-type(1) > h1:nth-of-type(1)', x: 0.2, y: 0.5};
const SPACE = {type: 'element', path: 'div:nth-of-type(1)', x: 0.5, y: 0.4};
const STEP = {type: 'element', path: 'section:nth-of-type(3) > p:nth-of-type(1)', x: 0.5, y: 0.5};
const PART = {type: 'element', path: 'section:nth-of-type(6)', x: 0.5, y: 0};
const FAR = {type: 'element', path: 'p:nth-of-type(1)', x: 0.5, y: 0};

// What the viewer draws over the visitor's own copy, in the viewer's pixels.
function readShown() {
  const layer = document.querySelector('.presence-layer');
  if (!layer) return null;
  const base = layer.getBoundingClientRect();
  const at = (node) => {
    const moved = /translate\(([-\d.e]+)px, ([-\d.e]+)px\)/.exec(node.style.transform);
    return moved ? {x: base.left + Number(moved[1]), y: base.top + Number(moved[2])} : null;
  };
  const person = layer.querySelector('[data-person]');
  const callout = layer.querySelector('.callout[data-annotation="a-callout"]');
  return {
    person: person && {...at(person), name: person.querySelector('.who').textContent,
      badge: person.querySelector('.badge').textContent, edge: person.dataset.edge || null},
    callout: callout && {...at(callout), text: callout.textContent},
    shades: Array.from(layer.querySelectorAll('.shade'), (shade) => shade.getBoundingClientRect().toJSON()),
    arrows: layer.querySelectorAll('svg.arrow line').length,
    pins: Array.from(layer.querySelectorAll('.note-pin'), (pin) => ({id: pin.dataset.comment, label: pin.textContent,
      ...at(pin)})),
    pings: Array.from(layer.querySelectorAll('.ping'), (ping) => ({...at(ping), visitor: Number(ping.dataset.visitor)})),
    hiddenFromReaders: Array.from(layer.children).filter((node) => node.getAttribute('aria-hidden') !== 'true')
      .map((node) => node.className.baseVal === undefined ? node.className : node.className.baseVal),
  };
}

export async function checkFollowing({browser, port, host, check, waitFor, out, status}) {
  const files = {...recording.files, 'docs/about.html': {type: 'text/html', text: ABOUT},
    'docs/scroller.html': {type: 'text/html', text: SCROLLER}, 'docs/late.html': {type: 'text/html', text: LATE}};
  const device = new Device({linkKey: secret('follow key'), proof: secret('follow proof'), files,
    title: 'Following', expiresAt: Math.floor(Date.now() / 1000) + 86400, version: VERSION});
  await device.announce(`ws://127.0.0.1:${port}/_share`);
  await waitFor('the follow link', async () => (await status(`${device.id}.${host}`, '/bundle')) === 200);
  const viewerURL = `http://${device.id}.${host}/#${Buffer.from(secret('follow key')).toString('base64url')}`;
  const pageOrigin = `http://${device.id}-p.${host}`;

  // The person's view, 1280x800: the recorded session where it ended.
  const ended = recording.events.slice(recording.joined);
  const now = () => Date.now();
  const shifted = (event, delta) => ({...event, timestamp: event.timestamp + delta});
  let page = 'index.html';
  let place = PRICING;
  let pointer = TOTAL;
  const marks = [
    {k: 'annotation', id: 'a-callout', op: 'add', shape: 'callout', pin: HEADING, text: 'Prices start here', t: now()},
    {k: 'annotation', id: 'a-highlight', op: 'add', shape: 'highlight', pin: PASSAGE, text: '', t: now()},
    {k: 'annotation', id: 'a-arrow', op: 'add', shape: 'arrow', pin: CARD, to: BUTTON, text: 'Then this', t: now()},
  ];
  const comments = [
    {k: 'comment', id: 'c1', op: 'add', pin: YEAR, label: '1', author: 'visitor', name: 'Eek', text: 'Is this date fixed?', t: now()},
    {k: 'comment', id: 'c2', op: 'add', pin: TITLE, label: '2', author: 'person', name: 'Alex', text: 'Welcome, all.', t: now()},
  ];
  // A key batch as the dashboard sends one: meta, the snapshot, what the person shows on the page, their place and pointer.
  const sendKey = async () => {
    const delta = now() - ended[0].timestamp;
    const shown = page === 'index.html' ? [...marks, ...comments] : [];
    await device.send([{k: 'meta', name: 'Alex', version: VERSION, base: recording.base, page},
      ...ended.map((e) => ({k: 'rr', e: shifted(e, delta)})), ...shown,
      {k: 'chapter', title: 'Pricing', t: now()}, {k: 'where', heading: 'Pricing', t: now()},
      {k: 'place', page, spot: place, t: now()}, ...(pointer ? [{k: 'pointer', at: {page, spot: pointer}, t: now()}] : [])],
    {key: true});
  };
  device.onSnapshot = () => {
    sendKey().catch((error) => console.log('follow device:', error));
  };
  // The person moves: place and pointer as the dashboard posts them, a few in a batch.
  const move = async ({to, at} = {}) => {
    const t = now();
    const events = [];
    if (to) {
      place = to;
      events.push({k: 'place', page, spot: to, t});
    }
    if (at !== undefined) {
      pointer = at;
      events.push({k: 'pointer', at: at && {page, spot: at}, t});
    }
    await device.send(events);
  };
  device.present();
  await sendKey();

  async function visit(label, viewport, init) {
    const context = await browser.newContext({viewport});
    // Everything posted into the frames of the page origin, to show no name goes there.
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
    if (init) await context.addInitScript(init);
    const tab = await context.newPage();
    const log = [];
    tab.on('console', (message) => log.push(`${message.type()} ${message.text()}`));
    await tab.goto(viewerURL);
    return {label, context, page: tab, log};
  }
  const own = (visitor, path = 'index.html') => visitor.page.frames().find((f) => f.url() === `${pageOrigin}/${path}` && !f.isDetached());
  const shown = (visitor) => visitor.page.evaluate(readShown);
  const bar = (visitor) => visitor.page.evaluate(() => ({
    who: document.getElementById('present-who').textContent,
    following: document.getElementById('present-follow').getAttribute('aria-pressed') === 'true',
    exact: document.getElementById('present-exact').hidden ? null : document.getElementById('present-exact').getAttribute('aria-pressed'),
    note: document.getElementById('present-exact-note').hidden ? null : document.getElementById('present-exact-note').textContent,
    ping: !document.getElementById('present-ping').hidden,
    replica: (() => {
      const frame = document.querySelector('iframe.replica');
      return frame ? (frame.classList.contains('behind') ? 'behind' : 'shown') : 'none';
    })(),
    copy: document.querySelector('iframe:not(.replica)').classList.contains('behind') ? 'behind' : 'shown',
    comment: document.getElementById('present-comment').hidden ? null
      : document.getElementById('present-comment').textContent.replace(/\s+/g, ' ').trim(),
  }));
  // Where a spot's point is in the copy's view (its top: 0), and how far the copy can scroll.
  const spotTop = (frame, spot) => frame.evaluate((spot) => {
    const element = spot.path ? document.body.querySelector(':scope > ' + spot.path) : document.body;
    const rect = element.getBoundingClientRect();
    return {top: rect.top + spot.y * rect.height, scrollY: window.scrollY,
      most: document.documentElement.scrollHeight - window.innerHeight, width: window.innerWidth};
  }, spot);
  // At the top of the view, or as near as the page scrolls.
  const atTop = (seen) => seen && (Math.abs(seen.top) <= 2 || (seen.top > 0 && Math.abs(seen.scrollY - seen.most) <= 2));
  const placed = (visitor, spot, path = 'index.html', ms = 15000) => waitFor(`${visitor.label} at the person's place`, async () => {
    const frame = own(visitor, path);
    const seen = frame && await spotTop(frame, spot).catch(() => null);
    return atTop(seen) ? seen : null;
  }, ms).catch(async () => {
    const frame = own(visitor, path);
    return {missed: true, seen: frame && await spotTop(frame, spot).catch(() => null), frames: visitor.page.frames().map((f) => f.url()),
      posted: frame && await frame.evaluate(() => (self.__posted || []).filter((t) => !t.includes('"locate"')).slice(-12)).catch(() => null)};
  });
  // The centre (or a point) of an element of the copy, in the viewer's pixels.
  async function copyPoint(visitor, selector, fx = 0.5, fy = 0.5, path = 'index.html') {
    const frame = own(visitor, path);
    const box = await (await visitor.page.$('iframe:not(.replica)')).boundingBox();
    const rect = await frame.$eval(selector, (element) => element.getBoundingClientRect().toJSON());
    return {x: box.x + rect.left + fx * rect.width, y: box.y + rect.top + fy * rect.height};
  }
  const near = (a, b, d = 3) => a && b && Math.abs(a.x - b.x) <= d && Math.abs(a.y - b.y) <= d;
  // The page's layout changes above the visitor's view (the header grows), with the browser's scroll anchoring off,
  // so only a held place would move the view back; and the change undone.
  const grow = (visitor, px) => own(visitor).evaluate((px) => {
    document.documentElement.style.overflowAnchor = 'none';
    document.querySelector('header').style.paddingTop = px ? `${px}px` : '';
  }, px);

  // 1. A phone visitor follows in their own copy, at their own full width,
  // at the person's place, the person's pointer and marks drawn over it.
  const phone = await visit('a phone visitor', {width: 390, height: 800});
  let state = await waitFor('the phone visitor following in their copy', async () => {
    const seen = await bar(phone);
    return seen.who === 'Alex is presenting' && seen.copy === 'shown' ? seen : null;
  }, 30000).catch(async (error) => {
    throw new Error(`${error.message}: ${JSON.stringify(await bar(phone))}; console:\n${phone.log.join('\n')}`);
  });
  check('a follower sees their own copy by default, the replica behind it, Follow and the Exact view offered',
    state.following && state.copy === 'shown' && state.replica === 'behind' && state.exact === 'false' && state.note === null &&
    state.ping, JSON.stringify(state));
  let top = await placed(phone, PRICING);
  const frameBox = await (await phone.page.$('iframe:not(.replica)')).boundingBox();
  check('the copy fills the phone\'s width, unscaled, nothing letterboxed',
    frameBox.x === 0 && frameBox.width === 390 && top.seen === undefined && top.width === 390,
    `${JSON.stringify(frameBox)} ${JSON.stringify(top)}`);
  check('the copy is scrolled to the person\'s place: the content at the top of their view is at the top of the visitor\'s',
    !top.missed && top.scrollY > 0, JSON.stringify(top));
  const total = await copyPoint(phone, '#total');
  let drawn = await waitFor('the person\'s pointer over the copy', async () => {
    const seen = await shown(phone);
    return seen && seen.person && near(seen.person, total) ? seen : null;
  }, 10000).catch(() => shown(phone));
  check('the person\'s pointer is drawn on its spot of content, named, with the presenting badge',
    drawn.person && near(drawn.person, total) && drawn.person.name === 'Alex' && drawn.person.badge === 'presenting' &&
    drawn.person.edge === null, `${JSON.stringify(drawn.person)}; want ${JSON.stringify(total)}`);
  const heading = await copyPoint(phone, '#pricing h2');
  // The highlighted passage is the year's total, on one line or more at the phone's width.
  const from = await copyPoint(phone, '#total', 0, 0);
  const to = await copyPoint(phone, '#total', 1, 1);
  const inside = (box) => box.x >= from.x - 2 && box.y >= from.y - 2 && box.x + box.width <= to.x + 2 && box.y + box.height <= to.y + 2;
  check('the Annotations are drawn at their spots in the copy: a callout, a highlight and an arrow',
    drawn.callout && near(drawn.callout, heading) && drawn.callout.text === 'Prices start here' &&
    drawn.shades.length >= 1 && drawn.shades.every(inside) && drawn.arrows === 1,
    `${JSON.stringify({callout: drawn.callout, shades: drawn.shades, arrows: drawn.arrows})}; heading ${JSON.stringify(heading)}, ` +
    `total ${JSON.stringify([from, to])}`);
  // The page draws the passage's text again (new text nodes, as a script that renders again makes): the pin tool reads
  // the text anew rather than its last reading, and the highlight stays on the passage.
  await own(phone).evaluate(() => {
    const line = document.querySelector('#card p');
    line.innerHTML = line.innerHTML;
  });
  await phone.page.waitForTimeout(800);
  const redrawn = await shown(phone);
  check('a highlighted passage is found again after the page replaces its text',
    redrawn.shades.length >= 1 && redrawn.shades.every(inside), JSON.stringify(redrawn.shades));
  check('the Comment pins are drawn over the copy without their text, and only they are for screen readers',
    drawn.pins.length === 2 && drawn.pins.every((pin) => pin.label === '1' || pin.label === '2') &&
    drawn.hiddenFromReaders.every((name) => /note-pin/.test(name)), JSON.stringify({pins: drawn.pins, readers: drawn.hiddenFromReaders}));
  await phone.page.click('.note-pin[data-comment="c1"]');
  state = await waitFor('the comment card', async () => ((await bar(phone)).comment ? bar(phone) : null)).catch(() => bar(phone));
  check('a pin over the copy opens its Comment in the viewer', /1 · Eek/.test(state.comment) && /Is this date fixed\?/.test(state.comment),
    state.comment);
  await phone.page.click('#present-comment-close');
  // A visitor's ping, from the device, at a spot of the copy.
  const button = await copyPoint(phone, '#next');
  await device.send([{k: 'ping', id: 4242, at: {page: 'index.html', spot: BUTTON}, t: now()}]);
  drawn = await waitFor('a ping over the copy', async () => {
    const seen = await shown(phone);
    return seen && seen.pings.some((ping) => near(ping, button)) ? seen : null;
  }, 10000).catch(() => shown(phone));
  check('a ping is drawn at its spot of the copy', drawn.pings.some((ping) => near(ping, button) && ping.visitor === 4242),
    `${JSON.stringify(drawn.pings)}; want ${JSON.stringify(button)}`);
  await phone.page.screenshot({path: join(out, 'follow-copy-390.png')});

  // 2. The person scrolls and points: the copy and the pointer follow.
  await move({to: TIMELINE, at: STEP});
  top = await placed(phone, TIMELINE);
  const step = await copyPoint(phone, '#step');
  drawn = await waitFor('the person\'s pointer moved', async () => {
    const seen = await shown(phone);
    return seen && seen.person && near(seen.person, step) ? seen : null;
  }, 10000).catch(() => shown(phone));
  check('the copy follows the person\'s scroll, and the pointer its spot', !top.missed && drawn.person && near(drawn.person, step) &&
    drawn.person.edge === null, `${JSON.stringify(top)} ${JSON.stringify(drawn.person)} want ${JSON.stringify(step)}`);
  // A spot out of the visitor's view: the person's tag at the edge nearest it.
  await move({at: TITLE});
  drawn = await waitFor('the person\'s pointer at the edge', async () => {
    const seen = await shown(phone);
    return seen && seen.person && seen.person.edge === 'top' ? seen : null;
  }, 10000).catch(() => shown(phone));
  check('the person\'s pointer on content out of the visitor\'s view is a tag at the edge nearest it',
    drawn.person && drawn.person.edge === 'top' && drawn.person.name === 'Alex', JSON.stringify(drawn.person));
  await move({at: null});
  drawn = await waitFor('the person\'s pointer gone', async () => ((await shown(phone)).person === null ? shown(phone) : null), 5000)
    .catch(() => shown(phone));
  check('a pointer that left the person\'s window is no longer drawn', drawn.person === null, JSON.stringify(drawn.person));
  await move({at: TOTAL});

  // 3. While following, the visitor may look around until the person moves.
  const copyBox = await (await phone.page.$('iframe:not(.replica)')).boundingBox();
  await phone.page.mouse.move(copyBox.x + 200, copyBox.y + 300);
  await phone.page.mouse.wheel(0, -400);
  await phone.page.waitForTimeout(800);
  const looked = await spotTop(own(phone), TIMELINE);
  await device.send([{k: 'chapter', title: 'Pricing', t: now()}, {k: 'pointer', at: {page, spot: TOTAL}, t: now()}]);
  await phone.page.waitForTimeout(800);
  const stayed = await spotTop(own(phone), TIMELINE);
  check('a follower who scrolls stays where they looked while the person does not move',
    looked.scrollY < top.scrollY - 100 && Math.abs(stayed.scrollY - looked.scrollY) <= 2, `${top.scrollY} ${looked.scrollY} ${stayed.scrollY}`);
  // Another visitor joins: the device sends everyone a key batch, the person's place in it unchanged.
  const other = await visit('another visitor', {width: 800, height: 700});
  await placed(other, TIMELINE, 'index.html', 30000);
  await phone.page.waitForTimeout(1500);
  const joinedThen = await spotTop(own(phone), TIMELINE);
  check('a follower who looks around stays there when another visitor joins and everyone gets a key batch',
    Math.abs(joinedThen.scrollY - looked.scrollY) <= 2, `looked ${looked.scrollY} after the join ${joinedThen.scrollY} place ${top.scrollY}`);
  await other.context.close();
  await move({to: OVERVIEW});
  top = await placed(phone, OVERVIEW);
  check('the person\'s next move brings the follower back to their place', !top.missed, JSON.stringify(top));
  // A scroll the pin tool did not make, as a scrollbar dragged in a browser that sends no pointerdown for it: the
  // view is the visitor's, and a later change of the page's layout does not take it back to the person's place.
  await move({to: TIMELINE});
  top = await placed(phone, TIMELINE);
  await own(phone).evaluate(() => window.scrollBy(0, -150));
  await phone.page.waitForTimeout(400);
  const dragged = await spotTop(own(phone), TIMELINE);
  await grow(phone, 100);
  await phone.page.waitForTimeout(600);
  const grown = await spotTop(own(phone), TIMELINE);
  check('a scroll of the copy the pin tool did not make ends its hold of the person\'s place',
    dragged.scrollY < top.scrollY - 100 && Math.abs(grown.scrollY - dragged.scrollY) <= 2 && Math.abs(grown.top - dragged.top - 100) <= 3,
    `place ${top.scrollY} dragged ${JSON.stringify(dragged)} grown ${JSON.stringify(grown)}`);
  await grow(phone, 0);
  await move({to: OVERVIEW});
  top = await placed(phone, OVERVIEW);

  // 4. The Exact view: the replica, scaled to the phone, Follow kept on.
  await phone.page.click('#present-exact');
  state = await waitFor('the Exact view', async () => ((await bar(phone)).replica === 'shown' ? bar(phone) : null)).catch(() => bar(phone));
  const replica = phone.page.frames().find((f) => f.url() === `${pageOrigin}/.imprint/replica`);
  const exact = await waitFor('the replica showing', async () => {
    const seen = await replica.evaluate(readReplica);
    return seen && seen.step ? seen : null;
  }, 15000).catch(() => null);
  check('the Exact view shows the replica, the person\'s whole window scaled to the phone, and Follow stays on',
    state.following && state.replica === 'shown' && state.copy === 'behind' && state.exact === 'true' &&
    exact && exact.width === 1280 && Math.abs(exact.scale - 390 / 1280) < 0.02, `${JSON.stringify(state)} ${JSON.stringify(exact && {
      width: exact.width, scale: exact.scale})}`);
  const kept = await phone.page.evaluate(() => JSON.parse(sessionStorage.getItem('imprint-presence') || 'null'));
  check('the choice is kept for the tab', kept && kept.exact === true, JSON.stringify(kept));
  await phone.page.screenshot({path: join(out, 'follow-exact-390.png')});
  await phone.page.click('#present-exact');
  state = await waitFor('the copy again', async () => ((await bar(phone)).copy === 'shown' ? bar(phone) : null)).catch(() => bar(phone));
  top = await placed(phone, OVERVIEW);
  check('leaving the Exact view goes back to the copy at the person\'s place, still following',
    state.following && state.replica === 'behind' && state.exact === 'false' && !top.missed, `${JSON.stringify(state)} ${JSON.stringify(top)}`);

  // 5. The person opens another page: the copy goes there, at their place.
  page = 'docs/about.html';
  place = SPACE;
  pointer = null;
  await sendKey();
  top = await placed(phone, SPACE, 'docs/about.html', 20000);
  check('the copy follows the person to another page of the Version, at their place there',
    !top.missed && own(phone, 'docs/about.html') !== undefined && top.scrollY > 400, JSON.stringify(top));
  drawn = await shown(phone);
  check('the first page\'s marks and pins are not drawn on the second', drawn.callout === null && drawn.pins.length === 0 &&
    drawn.arrows === 0, JSON.stringify(drawn));
  await phone.page.screenshot({path: join(out, 'follow-page-390.png')});
  // A page whose body scrolls, not the window: the body is brought to the person's place.
  page = 'docs/scroller.html';
  place = PART;
  await sendKey();
  const scrolled = await waitFor('the copy\'s body at the person\'s place', async () => {
    const frame = own(phone, 'docs/scroller.html');
    const seen = frame && await frame.evaluate((path) => ({top: document.body.querySelector(':scope > ' + path).getBoundingClientRect().top,
      body: document.body.scrollTop, window: window.scrollY}), PART.path);
    return seen && Math.abs(seen.top) <= 2 ? seen : null;
  }, 20000).catch(async () => {
    const frame = own(phone, 'docs/scroller.html');
    return {missed: true, seen: frame && await frame.evaluate(() => ({body: document.body.scrollTop, window: window.scrollY}))};
  });
  check('a page whose body scrolls rather than its window is followed: its body is scrolled to the person\'s place',
    !scrolled.missed && scrolled.body > 400 && scrolled.window === 0, JSON.stringify(scrolled));

  // A page whose pin tool answers after the viewer stopped waiting: the Exact view meanwhile, then the copy again.
  page = 'docs/late.html';
  place = FAR;
  await sendKey();
  state = await waitFor('the wait for a late pin tool', async () => ((await bar(phone)).note ? bar(phone) : null), 10000)
    .catch(() => bar(phone));
  check('a page whose pin tool has not answered is followed in the Exact view meanwhile', state.replica === 'shown' &&
    state.note === 'Exact view: your copy cannot show the page Alex shows.', JSON.stringify(state));
  top = await placed(phone, FAR, 'docs/late.html', 15000);
  state = await bar(phone);
  check('once its pin tool answers late, the copy shows the page at the person\'s place again', !top.missed &&
    state.copy === 'shown' && state.note === null && top.scrollY > 1000, `${JSON.stringify(state)} ${JSON.stringify(top)}`);

  // 6. A page the copy cannot show is followed in the Exact view, with a note.
  page = 'missing.html';
  await sendKey();
  state = await waitFor('the fallback', async () => ((await bar(phone)).note ? bar(phone) : null), 10000).catch(() => bar(phone));
  check('a page the copy lacks falls back to the Exact view with a note, Follow on',
    state.following && state.replica === 'shown' && state.copy === 'behind' && state.exact === null &&
    state.note === 'Exact view: your copy cannot show the page Alex shows.', JSON.stringify(state));
  await phone.page.screenshot({path: join(out, 'follow-fallback-390.png')});
  page = 'index.html';
  place = PRICING;
  pointer = TOTAL;
  await sendKey();
  top = await placed(phone, PRICING, 'index.html', 20000);
  state = await bar(phone);
  check('the person back on a page the copy has: the copy again, at their place', !top.missed && state.copy === 'shown' &&
    state.note === null && state.exact === 'false', `${JSON.stringify(state)} ${JSON.stringify(top)}`);

  // 7. A late visitor lands at the person's current place.
  await move({to: TIMELINE});
  await placed(phone, TIMELINE);
  const late = await visit('a late phone visitor', {width: 375, height: 700});
  top = await placed(late, TIMELINE, 'index.html', 30000);
  check('a late visitor lands at the person\'s current place in their own copy', !top.missed, JSON.stringify(top));

  // 8. Follow off: the copy stays where the visitor is; Follow on goes back.
  await late.page.click('#present-follow');
  const before = await spotTop(own(late), TIMELINE);
  await move({to: OVERVIEW});
  await late.page.waitForTimeout(1000);
  const after = await spotTop(own(late), TIMELINE);
  state = await bar(late);
  check('Follow off leaves the copy where the visitor is as the person moves', !state.following && state.exact === null &&
    Math.abs(after.scrollY - before.scrollY) <= 2, `${JSON.stringify(state)} ${before.scrollY} ${after.scrollY}`);
  // The pin tool no longer holds the person's place: the page's layout changes under the visitor as it would.
  await grow(late, 100);
  await late.page.waitForTimeout(600);
  const loose = await spotTop(own(late), TIMELINE);
  const released = await own(late).evaluate(() => (self.__posted || []).some((text) => {
    const message = JSON.parse(text);
    return message.type === 'top' && message.pin === null;
  }));
  check('Follow off ends the pin tool\'s hold of the person\'s place', released && Math.abs(loose.scrollY - after.scrollY) <= 2 &&
    Math.abs(loose.top - after.top - 100) <= 3, `${released} ${JSON.stringify(after)} ${JSON.stringify(loose)}`);
  await grow(late, 0);
  await late.page.click('#present-follow');
  top = await placed(late, OVERVIEW);
  check('Follow on goes back to the person\'s place', !top.missed, JSON.stringify(top));
  await late.page.screenshot({path: join(out, 'follow-late-375.png')});

  // 9. Nothing named goes into the page origin's frames.
  const names = ['Alex', 'Eek', 'Prices start here', 'Then this', 'Is this date fixed', 'presenting'];
  const leaks = [];
  const tops = [];
  for (const visitor of [phone, late]) {
    for (const frame of visitor.page.frames().filter((f) => f.url().startsWith(pageOrigin) && !f.url().endsWith('/.imprint/replica'))) {
      const found = await frame.evaluate((names) => ({posted: self.__posted || [],
        drawn: names.filter((name) => document.body && document.body.innerText.includes(name))}), names)
        .catch(() => ({posted: [], drawn: []}));
      for (const text of found.posted) {
        if (names.some((name) => text.includes(name))) leaks.push(`${visitor.label} ${frame.url()}: ${text.slice(0, 200)}`);
        if (text.includes('"top"')) tops.push(Object.keys(JSON.parse(text)).sort().join(','));
      }
      if (found.drawn.length) leaks.push(`${visitor.label} ${frame.url()} shows ${found.drawn}`);
    }
  }
  check('no name or mark goes into the visitor\'s copy; keeping the place sends a spot alone',
    !leaks.length && tops.length > 0 && tops.every((keys) => keys === 'imprint,pin,smooth,type,v'),
    `${leaks.join('; ')} ${[...new Set(tops)].join(' | ')}`);

  device.stop();
  await phone.context.close();
  await late.context.close();
  device.socket.close();
}
