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
  assert.deepEqual(P.eventOf({k: 'where', heading: '  Pricing ', t: 3}), {k: 'where', heading: 'Pricing', t: 3});
});
