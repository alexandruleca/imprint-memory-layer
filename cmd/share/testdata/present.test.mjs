// The Presentation opener and the replica's pure pieces (cmd/share/present.js)
// against cmd/share/testdata/channel-seal-vectors.json, under node's own
// WebCrypto and DecompressionStream, as the viewer runs them in a browser.
//
//   node --test cmd/share/testdata/present.test.mjs

import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {dirname, join} from 'node:path';
import {test} from 'node:test';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const P = createRequire(import.meta.url)(join(here, '..', 'present.js'));
const vectors = JSON.parse(readFileSync(join(here, 'channel-seal-vectors.json'), 'utf8'));
const linkKey = P.fromBase64url(vectors.link_key);
const present = vectors.present;

// The relay's frames for the vectors' batches: every piece of a batch but
// its last is sent with more, the first of a key batch with key.
function framesOf(batches) {
  return batches.flatMap((batch) => batch.pieces.map((data, i) => ({
    key: batch.key && i === 0, more: i < batch.pieces.length - 1, data})));
}

async function run(opener, frames) {
  const out = [];
  for (const frame of frames) {
    const result = await opener.take(frame);
    if (result) out.push(result);
  }
  return out;
}

async function opener() {
  return new P.Opener(await P.presentKey(linkKey), vectors.link_id);
}

test('the Presentation key is HKDF-SHA256 of the link key with the channel info', async () => {
  assert.equal(present.info, P.INFO);
  assert.deepEqual(await P.presentKeyBytes(linkKey), P.fromBase64url(present.key));
});

test('every piece opens to its session and counter, and joined they inflate to the deflated batch', async () => {
  const key = await P.presentKey(linkKey);
  let counter = present.first_counter;
  for (const batch of present.frames) {
    const parts = [];
    for (const piece of batch.pieces) {
      const opened = await P.openPiece(key, vectors.link_id, piece);
      assert.equal(opened.session, Buffer.from(P.fromBase64url(present.session)).toString('hex'));
      assert.equal(opened.counter, counter++);
      parts.push(...opened.plain);
    }
    assert.deepEqual(Uint8Array.from(parts), P.fromBase64url(batch.deflated));
  }
});

test('the opener gives every batch of the vectors, the first as a key batch', async () => {
  const batches = await run(await opener(), framesOf(present.frames));
  assert.equal(batches.length, present.frames.length);
  batches.forEach((batch, i) => {
    assert.equal(batch.key, present.frames[i].key);
    assert.deepEqual(batch.events, present.frames[i].batch.events);
  });
});

test('a piece sealed for another link does not open', async () => {
  const other = new P.Opener(await P.presentKey(linkKey), 'zzzzzzzzzzzzzzzzzzzzzzzz');
  assert.deepEqual(await run(other, framesOf(present.frames)), [{lost: 'open'}]);
});

test('before a key batch the opener takes nothing', async () => {
  const frames = framesOf(present.frames);
  const late = await opener();
  assert.deepEqual(await run(late, frames.slice(-1)), []);
  assert.equal(late.synced, false);
});

test('a gap in the counters drops the replica until the next key batch', async () => {
  const frames = framesOf(present.frames);
  const gap = await opener();
  // The key batch's second piece goes missing: the third is not the next.
  const got = await run(gap, [frames[0], frames[2], frames[3], frames[4]]);
  assert.deepEqual(got, [{lost: 'counter'}]);
  assert.equal(gap.synced, false);
  // The next key batch starts afresh.
  const again = await run(gap, frames.slice(0, 4));
  assert.equal(again.length, 1);
  assert.equal(again[0].key, true);
});

test('a key batch replayed within the same Presentation is refused', async () => {
  const frames = framesOf(present.frames);
  const replay = await opener();
  assert.equal((await run(replay, frames)).length, 2);
  assert.deepEqual(await run(replay, frames.slice(0, 1)), [{lost: 'counter'}]);
});

test('a piece that is not base64url, or altered, ends the batch', async () => {
  const frames = framesOf(present.frames);
  const bad = await opener();
  await bad.take(frames[0]);
  assert.deepEqual(await bad.take({...frames[1], data: frames[1].data.slice(0, -2) + 'AA'}), {lost: 'open'});
  const odd = await opener();
  await odd.take(frames[0]);
  assert.deepEqual(await odd.take({...frames[1], data: '%%%'}), {lost: 'open'});
});

test('the meta base and its paths become the visitor\'s copy, queries dropped and fragments kept', () => {
  const base = 'https://version.imprint.invalid/';
  const files = new Map([['img/logo.svg', 'blob:http://x-p.share.localhost/1'], ['style.css', 'blob:http://x-p.share.localhost/2']]);
  const rewrite = P.rewriter(base, files, 'http://x-p.share.localhost/');
  const event = {type: 2, data: {node: {attributes: {
    src: base + 'img/logo.svg?v=3',
    srcset: `${base}img/logo.svg 1x, ${base}img/logo@2x.svg 2x`,
    _cssText: `.a{background:url("${base}img/logo.svg#mark")} @import url(${base}style.css);`,
    href: 'https://cdn.jsdelivr.net/npm/x.css',
  }}}, timestamp: 1};
  const out = rewrite(event).data.node.attributes;
  assert.equal(out.src, 'blob:http://x-p.share.localhost/1');
  assert.equal(out.srcset, 'blob:http://x-p.share.localhost/1 1x, http://x-p.share.localhost/img/logo@2x.svg 2x');
  assert.equal(out._cssText, '.a{background:url("blob:http://x-p.share.localhost/1#mark")} @import url(blob:http://x-p.share.localhost/2);');
  assert.equal(out.href, 'https://cdn.jsdelivr.net/npm/x.css');
  assert.equal(event.data.node.attributes.src, base + 'img/logo.svg?v=3', 'the event given is left as it was');
  // A base without its slash names the same prefix; anything but http(s) is no base.
  assert.equal(P.rewriter('https://version.imprint.invalid', files, 'x/')({a: base + 'style.css'}).a, 'blob:http://x-p.share.localhost/2');
  const none = {a: 'javascript:alert(1)/style.css'};
  assert.equal(P.rewriter('javascript:alert(1)/', files, 'x/')(none), none);
});

test('the replica fits the person\'s window into the visitor\'s, whole and centred', () => {
  assert.deepEqual(P.fit({width: 1280, height: 800}, {width: 1280, height: 800}), {scale: 1, left: 0, top: 0});
  const phone = P.fit({width: 1280, height: 800}, {width: 375, height: 700});
  assert.ok(Math.abs(phone.scale - 375 / 1280) < 1e-9);
  assert.equal(phone.left, 0);
  assert.ok(Math.abs(phone.top - (700 - 800 * phone.scale) / 2) < 1e-9);
  const wide = P.fit({width: 800, height: 600}, {width: 2000, height: 600});
  assert.equal(wide.scale, 1);
  assert.equal(wide.left, 600);
});

test('events are kept only in the contract\'s shapes', () => {
  assert.equal(P.eventOf({k: 'meta', name: 'Alex', version: 'v', base: 'file:///etc/'}), null);
  assert.equal(P.eventOf({k: 'annotation', id: 'a', op: 'add', shape: 'arrow', pin: {type: 'point', x: 0.5, y: 0.5}}), null);
  assert.deepEqual(P.eventOf({k: 'comment', id: 'c1', op: 'hide', t: 5}), {k: 'comment', id: 'c1', op: 'hide'});
  assert.equal(P.eventOf({k: 'comment', id: 'c1', op: 'add', pin: {type: 'point', x: 2, y: 0}, label: '1', author: 'visitor', text: 'x'}), null);
  assert.equal(P.eventOf({k: 'later', anything: true}), null);
  const view = {screen: null, page: 'home', x: -250, y: 20, width: 390, height: 844};
  assert.deepEqual(P.eventOf({k: 'canvas', view: {...view, extra: true}}), {k: 'canvas', view});
  for (const bad of [{screen: '../escape'}, {page: ''}, {x: Infinity}, {height: -1}, {width: 0}]) {
    assert.equal(P.eventOf({k: 'canvas', view: {...view, ...bad}}), null);
  }
  assert.deepEqual(P.eventOf({k: 'where', heading: '  Pricing ', t: 3}), {k: 'where', heading: 'Pricing', t: 3});
});

// ── Presence (ADR 0425, docs/public-link-channels.md "Presence") ──

const presence = vectors.presence;
const device = await import('./present-device.mjs');
const nonceOf = (sealed) => P.fromBase64url(sealed).slice(0, 12);

test('the presence key is HKDF-SHA256 of the link key with its own info', async () => {
  assert.equal(presence.info, P.PRESENCE_INFO);
  assert.deepEqual(await P.presenceKeyBytes(linkKey), P.fromBase64url(presence.key));
  assert.notDeepEqual(await P.presenceKeyBytes(linkKey), await P.presentKeyBytes(linkKey));
});

test('the viewer seals every presence message of the vectors byte for byte', async () => {
  const key = await P.presenceKey(linkKey);
  for (const message of presence.messages) {
    assert.equal(await P.sealPresence(key, vectors.link_id, message.plain, nonceOf(message.sealed)), message.sealed,
      JSON.stringify(message.plain));
  }
});

test('a presence message gets a fresh random nonce, and opens only under its own link and key', async () => {
  const key = await P.presenceKey(linkKey);
  const hub = await device.presenceKey(linkKey);
  const plain = presence.messages[0].plain;
  const one = await P.sealPresence(key, vectors.link_id, plain);
  const two = await P.sealPresence(key, vectors.link_id, plain);
  assert.notEqual(one, two);
  assert.deepEqual(await device.openPresence(hub, vectors.link_id, one), plain);
  await assert.rejects(device.openPresence(hub, 'zzzzzzzzzzzzzzzzzzzzzzzz', one));
  // A presence message never opens as a Comment, under the Comment key.
  const {webcrypto: {subtle}} = await import('node:crypto');
  const base = await subtle.importKey('raw', linkKey, 'HKDF', false, ['deriveKey']);
  const comment = await subtle.deriveKey({name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0),
    info: Buffer.from('imprint-comment-v1')}, base, {name: 'AES-GCM', length: 256}, false, ['decrypt']);
  const sealed = P.fromBase64url(one);
  await assert.rejects(subtle.decrypt({name: 'AES-GCM', iv: sealed.slice(0, 12), additionalData: Buffer.from(vectors.link_id)},
    comment, sealed.slice(12)));
});

test('the stand-in device opens the vectors\' messages and seals the presence batch as the vector does', async () => {
  const hub = await device.presenceKey(linkKey);
  for (const message of presence.messages) {
    assert.deepEqual(await device.openPresence(hub, vectors.link_id, message.sealed), message.plain);
  }
  const frame = presence.frame;
  const state = {session: P.fromBase64url(frame.session), counter: frame.first_counter};
  const sealed = await device.sealBatch(await device.presentKey(linkKey), vectors.link_id, state,
    Buffer.from(P.fromBase64url(frame.deflated)), {key: frame.key, piece: frame.piece});
  assert.deepEqual(sealed.map((f) => f.data), frame.pieces);
  assert.deepEqual(sealed.map((f) => f.more), frame.pieces.map((_, i) => i < frame.pieces.length - 1));
});

test('the viewer opens the device\'s presence events from the vector\'s pieces', async () => {
  const frame = presence.frame;
  const key = await P.presentKey(linkKey);
  const parts = [];
  frame.pieces.forEach((piece, i) => assert.ok(P.fromBase64url(piece).length <= 12 + frame.piece + 16, `piece ${i}`));
  for (const [i, piece] of frame.pieces.entries()) {
    const opened = await P.openPiece(key, vectors.link_id, piece);
    assert.equal(opened.session, Buffer.from(P.fromBase64url(frame.session)).toString('hex'));
    assert.equal(opened.counter, frame.first_counter + i);
    parts.push(...opened.plain);
  }
  // Every event of the batch is kept, in its fields: none is a kind this viewer drops.
  const events = P.parseBatch(await P.inflate(Uint8Array.from(parts)));
  assert.deepEqual(events, frame.batch.events);
});

test('the sealed length of a presence message is what the relay\'s 1 KiB is counted against', async () => {
  for (const message of presence.messages) {
    const plain = Buffer.byteLength(JSON.stringify(message.plain));
    assert.equal(P.frameLength(plain), JSON.stringify({type: 'presence', data: message.sealed}).length);
  }
  assert.ok(P.frameLength(P.PLAIN_MAX) <= 1024 && P.frameLength(P.PLAIN_MAX + 1) > 1024, String(P.PLAIN_MAX));
});

test('an element spot too long for 1 KiB names the nearest ancestor whose path fits', async () => {
  const step = 'div:nth-of-type(12)';
  const deep = Array.from({length: 60}, () => step).join(' > ');
  const message = {k: 'pointer', at: {page: 'docs/' + 'a'.repeat(300) + '.html',
    spot: {type: 'element', path: deep, x: 0.1234, y: 0.5678}, view: {x: 99999.9, y: 12.5}}};
  const fitted = P.fitPresence(message);
  const plain = Buffer.byteLength(JSON.stringify(fitted));
  assert.ok(plain <= P.PLAIN_MAX, String(plain));
  assert.ok(deep.startsWith(fitted.at.spot.path + ' > '), 'an ancestor of the spot');
  // One step more would not fit: it is the nearest that does.
  const longer = deep.split(' > ').slice(0, fitted.at.spot.path.split(' > ').length + 1).join(' > ');
  assert.ok(Buffer.byteLength(JSON.stringify({...fitted, at: {...fitted.at, spot: {...fitted.at.spot, path: longer}}})) > P.PLAIN_MAX);
  const sealed = await P.sealPresence(await P.presenceKey(linkKey), vectors.link_id, fitted);
  assert.ok(JSON.stringify({type: 'presence', data: sealed}).length <= 1024);
  // What fits goes as it is; a point that cannot fit does not go.
  const small = presence.messages[1].plain;
  assert.equal(P.fitPresence(small), small);
  assert.equal(P.fitPresence({k: 'where', page: 'x'.repeat(800), heading: ''}), null);
  // The frames' limit for a path on a page: a spot within it always fits.
  for (const page of ['index.html', 'p'.repeat(512)]) {
    const limit = P.pathLimit(page);
    const path = 'b'.repeat(limit);
    const widest = {k: 'pointer', at: {page, spot: {type: 'element', path, x: 0.1234, y: 0.5678}, view: {x: 99999.9, y: 99999.9}}};
    assert.equal(P.fitPresence(widest), widest, page.slice(0, 10));
  }
});

test('presence events are kept only in the contract\'s shapes', () => {
  const at = {page: 'index.html', spot: {type: 'element', path: 'main:nth-of-type(1)', x: 0.5, y: 0.5}, view: {x: 10, y: 20}};
  assert.deepEqual(P.eventOf({k: 'ping', id: 7, at, t: 1, extra: true}), {k: 'ping', id: 7, at, t: 1});
  assert.equal(P.eventOf({k: 'ping', id: 0, at, t: 1}), null, 'an id from 1');
  assert.equal(P.eventOf({k: 'ping', id: 2147483648, at, t: 1}), null, 'an id to 2147483647');
  assert.equal(P.eventOf({k: 'ping', id: 7, at: {...at, spot: {type: 'passage', quote: 'x', prefix: '', suffix: ''}}}), null,
    'never a passage');
  assert.equal(P.eventOf({k: 'ping', id: 7, at: {...at, view: {x: 100001, y: 0}}}), null, 'a view to 100000');
  assert.equal(P.eventOf({k: 'ping', id: 7, at: {...at, page: 'p'.repeat(513)}}), null, 'a page to 512');
  assert.deepEqual(P.eventOf({k: 'pointers', p: [{id: 3, at: null}, {id: 'x', at: null}, {id: 4, at: {page: 1}}], t: 2}),
    {k: 'pointers', p: [{id: 3, at: null}], t: 2});
  assert.deepEqual(P.eventOf({k: 'presence', visitors: [{id: 5, name: 'Eek', following: true, hidden: false, touch: true},
    {id: 6, name: 'No state'}], t: 3}), {k: 'presence', visitors: [{id: 5, name: 'Eek', following: true, hidden: false}], t: 3});
  assert.equal(P.eventOf({k: 'presence', visitors: 'everyone'}), null);
  assert.deepEqual(P.eventOf({k: 'follow', t: 4, who: 'x'}), {k: 'follow', t: 4});
  assert.deepEqual(P.eventOf({k: 'meta', name: 'Alex', version: 'v', base: 'https://version.imprint.invalid/', page: 'docs/a.html'}),
    {k: 'meta', name: 'Alex', version: 'v', base: 'https://version.imprint.invalid/', page: 'docs/a.html'});
});

// The device's windows per visitor (imprint/artifacts/presence.py LIMITS):
// 10 pointers in any second, 1 ping in any 2 seconds, 1 where in any 300 ms,
// 2 hellos in any second. The viewer keeps a margin above each.
const GAPS = {pointer: 125, where: 350, ping: 2250, hello: 550};
const DEVICE = {pointer: [10, 1000], where: [1, 300], ping: [1, 2000], hello: [2, 1000]};

// keepsApart says whether the times of one kind keep its gap and fit the
// device's window.
function keepsApart(kind, times) {
  for (let i = 1; i < times.length; i++) {
    if (times[i] - times[i - 1] < GAPS[kind]) return `${kind} ${times[i - 1]} then ${times[i]}`;
  }
  const [count, window] = DEVICE[kind];
  for (const t of times) {
    if (times.filter((u) => u >= t && u < t + window).length > count) return `${kind}: more than ${count} in ${window} ms at ${t}`;
  }
  return '';
}

test('the Outbox paces each kind a margin above the device\'s windows, pointers only on movement', () => {
  let now = 0;
  const box = new P.Outbox(() => now);
  const sent = [];
  const when = [];
  const drain = () => {
    for (let step = box.next(); step && step.message; step = box.next()) {
      sent.push(step.message);
      when.push(now);
    }
  };
  const at = (x) => ({page: 'index.html', spot: {type: 'point', x, y: 0.5}});
  // 100 moves in a second go out at least 125 ms apart.
  for (let i = 0; i < 100; i++) {
    box.put({k: 'pointer', at: at(i / 100)});
    drain();
    now += 10;
  }
  drain();
  assert.equal(keepsApart('pointer', when), '');
  assert.ok(when.length >= 7, when.join(' '));
  now += 200;
  drain();
  assert.deepEqual(sent.at(-1), {k: 'pointer', at: at(0.99)}, 'the latest position is kept and sent');
  // A pointer that did not move is not sent again.
  now += 1000;
  assert.equal(box.put({k: 'pointer', at: at(0.99)}), false);
  // Pings: one every 2.25 seconds, the rest dropped.
  assert.equal(box.put({k: 'ping', at: at(0.1)}), true);
  assert.equal(box.put({k: 'ping', at: at(0.2)}), false);
  now += 2249;
  assert.equal(box.put({k: 'ping', at: at(0.3)}), false);
  now += 1;
  assert.equal(box.put({k: 'ping', at: at(0.4)}), true);
  // Never more than 15 frames in any second, whatever is asked, and each
  // kind apart by its gap.
  const times = [];
  const kinds = {hello: [], where: [], pointer: [], ping: []};
  const busy = new P.Outbox(() => now);
  for (let i = 0; i < 3000; i++) {
    busy.put({k: 'hello', name: String(i), following: true, hidden: false, touch: false});
    busy.put({k: 'where', page: 'index.html', heading: String(i)});
    busy.put({k: 'pointer', at: at((i % 1000) / 1000)});
    if (i % 7 === 0) busy.put({k: 'ping', at: at(0.5)});
    for (let step = busy.next(); step && step.message; step = busy.next()) {
      times.push(now);
      kinds[step.message.k].push(now);
    }
    now += 1;
  }
  for (let i = 0; i < times.length; i++) {
    assert.ok(times.filter((t) => t >= times[i] && t < times[i] + 1000).length <= 15, `at ${times[i]}`);
  }
  for (const [kind, list] of Object.entries(kinds)) {
    assert.equal(keepsApart(kind, list), '');
    assert.ok(list.length >= 1, kind);
  }
  assert.ok(times.length >= 40, String(times.length));
  // The latest of each kind still goes once its gap has passed: the device
  // ends with the visitor's final state.
  const last = new P.Outbox(() => now);
  const went = [];
  const flush = () => {
    for (let step = last.next(); step && step.message; step = last.next()) went.push({t: now, message: step.message});
  };
  const start = now;
  for (const heading of ['A', 'B', 'C']) {
    last.put({k: 'hello', name: heading, following: true, hidden: false, touch: false});
    last.put({k: 'where', page: 'index.html', heading});
    flush();
    now += 20;
  }
  for (let i = 0; i < 100; i++) {
    flush();
    now += 10;
  }
  const hellos = went.filter((w) => w.message.k === 'hello');
  const wheres = went.filter((w) => w.message.k === 'where');
  assert.deepEqual(hellos.map((w) => [w.t - start, w.message.name]), [[0, 'A'], [550, 'C']]);
  assert.deepEqual(wheres.map((w) => [w.t - start, w.message.heading]), [[0, 'A'], [350, 'C']]);
  // A new connection starts afresh: the same pointer goes again.
  box.clear();
  assert.equal(box.put({k: 'pointer', at: at(0.99)}), true);
});

test('while the socket is stalled the Outbox holds the pointer and where, keeping their latest; hellos, pings and a pointer\'s end go', () => {
  let now = 0;
  const box = new P.Outbox(() => now);
  const socket = {bufferedAmount: 0};
  const at = (x) => ({page: 'index.html', spot: {type: 'point', x, y: 0.5}});
  const drain = () => {
    const out = [];
    for (let step = box.next(socket); step && step.message; step = box.next(socket)) out.push(step.message);
    return out;
  };
  box.put({k: 'pointer', at: at(0.1)});
  assert.deepEqual(drain(), [{k: 'pointer', at: at(0.1)}]);
  // A small backlog is the network keeping up: nothing is held.
  socket.bufferedAmount = 2048;
  now += 200;
  box.put({k: 'pointer', at: at(0.2)});
  assert.deepEqual(drain(), [{k: 'pointer', at: at(0.2)}]);
  // Stalled: pointers and where wait, the latest of each kept, and the
  // Outbox says when to look again.
  socket.bufferedAmount = 2049;
  for (let i = 3; i <= 9; i++) {
    now += 200;
    box.put({k: 'pointer', at: at(i / 10)});
    box.put({k: 'where', page: 'index.html', heading: `H${i}`});
    assert.deepEqual(drain(), []);
  }
  const step = box.next(socket);
  assert.ok(step && step.message === undefined && step.wait > 0 && step.wait <= 100, JSON.stringify(step));
  // Hellos and pings still go.
  box.put({k: 'hello', name: 'Ana', following: true, hidden: false, touch: false});
  box.put({k: 'ping', at: at(0.5)});
  assert.deepEqual(drain().map((m) => m.k), ['hello', 'ping']);
  // Drained: the latest pointer and where go, once each.
  socket.bufferedAmount = 0;
  now += 10;
  assert.deepEqual(drain(), [{k: 'where', page: 'index.html', heading: 'H9'}, {k: 'pointer', at: at(0.9)}]);
  assert.equal(box.next(socket), null);
  // A pointer's end goes even while stalled, and replaces a held pointer.
  socket.bufferedAmount = 100000;
  now += 200;
  box.put({k: 'pointer', at: at(0.4)});
  assert.deepEqual(drain(), []);
  box.put({k: 'pointer', at: null});
  assert.deepEqual(drain(), [{k: 'pointer', at: null}]);
  // Without a socket nothing is held.
  now += 200;
  box.put({k: 'pointer', at: at(0.7)});
  assert.deepEqual(box.next().message, {k: 'pointer', at: at(0.7)});
});

test('a spot out of view is a tag at the edge nearest it, and colours follow the id', () => {
  const box = {left: 10, top: 20, width: 100, height: 50};
  assert.deepEqual(P.edgeOf({x: 50, y: 40}, box), {x: 50, y: 40, edge: null});
  assert.deepEqual(P.edgeOf({x: 50, y: -300}, box), {x: 50, y: 20, edge: 'top'});
  assert.deepEqual(P.edgeOf({x: 50, y: 900}, box), {x: 50, y: 70, edge: 'bottom'});
  assert.deepEqual(P.edgeOf({x: -5, y: 40}, box), {x: 10, y: 40, edge: 'left'});
  assert.deepEqual(P.edgeOf({x: 400, y: 0}, box), {x: 110, y: 20, edge: 'right'});
  assert.deepEqual(P.COLOURS, ['#e11d48', '#2563eb', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d']);
  assert.equal(P.colourOf(1804289383), P.COLOURS[1804289383 % 8]);
  assert.equal(P.colourOf(8), '#e11d48');
});

test('the person\'s place and pointer are kept only in the contract\'s shapes (ADR 0426)', () => {
  const spot = {type: 'element', path: 'main:nth-of-type(1) > p:nth-of-type(2)', x: 0.5, y: 0.25};
  assert.deepEqual(P.eventOf({k: 'place', page: 'index.html', spot: {...spot, extra: 1}, view: {x: 1, y: 2}, t: 5}),
    {k: 'place', page: 'index.html', spot, t: 5});
  assert.deepEqual(P.eventOf({k: 'place', page: 'index.html', spot: {type: 'point', x: 0.1, y: 0.9}, t: 5}),
    {k: 'place', page: 'index.html', spot: {type: 'point', x: 0.1, y: 0.9}, t: 5});
  assert.equal(P.eventOf({k: 'place', page: 'index.html', spot: {type: 'passage', quote: 'x', prefix: '', suffix: ''}}), null,
    'never a passage');
  assert.equal(P.eventOf({k: 'place', page: 'index.html', spot: {...spot, x: 2}}), null, 'fractions from 0 to 1');
  assert.equal(P.eventOf({k: 'place', page: 'p'.repeat(513), spot}), null, 'a page to 512');
  assert.equal(P.eventOf({k: 'place', spot}), null, 'a page');
  assert.deepEqual(P.eventOf({k: 'pointer', at: {page: 'docs/a.html', spot, view: {x: 3, y: 4}}, t: 6}),
    {k: 'pointer', at: {page: 'docs/a.html', spot}, t: 6});
  assert.deepEqual(P.eventOf({k: 'pointer', at: null, t: 7}), {k: 'pointer', at: null, t: 7});
  assert.equal(P.eventOf({k: 'pointer', t: 7}), null, 'at is a spot or null');
  assert.equal(P.eventOf({k: 'pointer', at: {page: 'a.html', spot: {...spot, path: 'p'.repeat(2049)}}}), null, 'a path to 2048');
});

test('the copy follows the person on the page that shows theirs, and on no other Version', () => {
  const site = {entry: 'index.html', version: 'v1', pages: new Set(['index.html', 'docs/about.html']),
    files: new Set(['index.html', 'docs/about.html', 'style.css'])};
  assert.equal(P.copyPage('docs/about.html', 'v1', site), 'docs/about.html');
  assert.equal(P.copyPage('index.html', null, site), 'index.html', 'a meta without a Version is taken as this one');
  assert.equal(P.copyPage('docs/about.html', 'v2', site), null, 'another Version');
  assert.equal(P.copyPage('missing.html', 'v1', site), null, 'a page the copy lacks');
  assert.equal(P.copyPage('style.css', 'v1', site), null, 'a file that is no page, without a view');
  assert.equal(P.copyPage('index.html', 'v1', null), null, 'a Demo has no copy to follow in');
  // A document's link carries its view in place of the entry (bundle.py VIEW_NAME); the person shows the entry.
  const doc = {entry: 'notes/' + P.VIEW_NAME, version: 'v3', pages: new Set(['notes/' + P.VIEW_NAME]),
    files: new Set(['notes/' + P.VIEW_NAME, 'notes/README.md', 'other/x.md'])};
  assert.equal(P.copyPage('notes/README.md', 'v3', doc), 'notes/' + P.VIEW_NAME);
  assert.equal(P.copyPage('other/x.md', 'v3', doc), null, 'only a file beside the view');
  assert.equal(P.copyPage('notes/gone.md', 'v3', doc), null, 'only a file of the Version');
  assert.equal(P.copyPage('README.md', 'v', {entry: P.VIEW_NAME, version: 'v', pages: new Set([P.VIEW_NAME]),
    files: new Set([P.VIEW_NAME, 'README.md'])}), P.VIEW_NAME);
});

test('a batch\'s moves show at the pace they were made, a batch behind', () => {
  assert.deepEqual(P.paced([1000, 1100, 1250]), [0, 100, 250]);
  assert.deepEqual(P.paced([1000, 1240], 250), [10, 250]);
  assert.deepEqual(P.paced([0, 5000]), [0, 250], 'none before the batch came');
  assert.deepEqual(P.paced([null, 30]), [250, 250], 'a move without a time with the newest');
  assert.deepEqual(P.paced([undefined]), [250]);
  assert.deepEqual(P.paced([]), []);
});
