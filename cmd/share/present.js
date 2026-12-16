'use strict';
// Presentations on a Public link (ADR 0418, docs/public-link-channels.md):
// the pieces the viewer and the replica page share, kept free of the pages
// themselves so they can be checked on their own.
//
// The viewer, which holds the link's key, opens the sealed pieces into
// batches of events (Opener). The replica page on the link's page origin
// replays the rrweb events with the visitor's own copy of the files
// (rewriter), scales the person's window to the visitor's (fit) and finds
// the pin protocol's spots in the replica (place), as imprint/artifacts/pin.js
// finds them in the person's frame.
//
// Presence (ADR 0425): the viewer seals what the visitor shares (their name,
// pointer, pings and where they are) under the presence key (sealPresence),
// paced by an Outbox to the relay's limits, and draws what the device sends
// back (presence, pointers, ping and follow events) in its own layer; the
// replica finds the visitor's pointer as a spot of the replayed page (spotAt).
//
// Following in the visitor's own copy (ADR 0426): the device's place and
// pointer events name spots of content, which the viewer keeps at the top of
// the copy and draws over it; copyPage says which page of the copy shows the
// person's, and paced spreads a batch's moves over the time they took.
//
// Loaded as a classic script it sets self.ImprintPresent; under node it is a
// CommonJS module, for the checks in cmd/share/testdata.
(function (root) {
  const INFO = 'imprint-present-v1';
  const PRESENCE_INFO = 'imprint-presence-v1';
  const NONCE = 12;
  const SESSION = 8;
  const TAG = 16;
  // A piece seals at most 512 KiB of the compressed batch.
  const PIECE = 512 * 1024;
  // Bounds for one batch, far above what a page's snapshot takes: past them
  // the batch is refused and the replica waits for the next key batch.
  const BATCH_SEALED = 64 * 1024 * 1024;
  const BATCH_PLAIN = 256 * 1024 * 1024;
  const KINDS = new Set(['meta', 'rr', 'where', 'annotation', 'chapter', 'comment', 'end',
    'presence', 'pointers', 'ping', 'follow', 'place', 'pointer', 'canvas']);

  const utf8 = new TextEncoder();

  function fromBase64url(text) {
    if (typeof text !== 'string' || !/^[A-Za-z0-9_-]*$/.test(text) || text.length % 4 === 1) {
      throw new Error('not base64url');
    }
    const padded = text.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((text.length + 3) % 4);
    const binary = atob(padded);
    return Uint8Array.from(binary, (c) => c.charCodeAt(0));
  }

  function hex(bytes) {
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  }

  function toBase64url(bytes) {
    let binary = '';
    for (const byte of bytes) binary += String.fromCharCode(byte);
    return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  // A channel's key from the link's 32-byte key: HKDF-SHA256, an empty salt
  // and the channel's info string.
  async function channelKeyBytes(linkKey, info) {
    const base = await crypto.subtle.importKey('raw', linkKey, 'HKDF', false, ['deriveBits']);
    const bits = await crypto.subtle.deriveBits(
      {name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: utf8.encode(info)}, base, 256);
    return new Uint8Array(bits);
  }

  const presentKeyBytes = (linkKey) => channelKeyBytes(linkKey, INFO);
  const presenceKeyBytes = (linkKey) => channelKeyBytes(linkKey, PRESENCE_INFO);

  async function presentKey(linkKey) {
    return crypto.subtle.importKey('raw', await presentKeyBytes(linkKey), 'AES-GCM', false, ['decrypt']);
  }

  // presenceKey is the key a visitor seals presence messages under; it
  // only seals: the device alone opens them.
  async function presenceKey(linkKey) {
    return crypto.subtle.importKey('raw', await presenceKeyBytes(linkKey), 'AES-GCM', false, ['encrypt']);
  }

  // sealPresence seals one presence message as a visitor Comment is sealed:
  // 12 random bytes of nonce (nonce is for tests), the ciphertext and tag,
  // the link's id as associated data, in base64url without padding.
  async function sealPresence(key, linkId, message, nonce) {
    const iv = nonce || crypto.getRandomValues(new Uint8Array(NONCE));
    const sealed = new Uint8Array(await crypto.subtle.encrypt(
      {name: 'AES-GCM', iv, additionalData: utf8.encode(linkId), tagLength: 128}, key,
      utf8.encode(JSON.stringify(message))));
    const out = new Uint8Array(iv.length + sealed.length);
    out.set(iv);
    out.set(sealed, iv.length);
    return toBase64url(out);
  }

  // openPiece opens one sealed piece: its nonce is the Presentation's
  // 8-byte session and a 4-byte big-endian counter, its associated data the
  // link's id. It throws when the piece does not open.
  async function openPiece(key, linkId, text) {
    const sealed = fromBase64url(text);
    if (sealed.length < NONCE + TAG || sealed.length > NONCE + PIECE + TAG) throw new Error('not a piece');
    const nonce = sealed.subarray(0, NONCE);
    const plain = await crypto.subtle.decrypt(
      {name: 'AES-GCM', iv: nonce, additionalData: utf8.encode(linkId), tagLength: 128}, key, sealed.subarray(NONCE));
    return {
      session: hex(nonce.subarray(0, SESSION)),
      counter: new DataView(nonce.buffer, nonce.byteOffset, NONCE).getUint32(SESSION),
      plain: new Uint8Array(plain),
    };
  }

  async function inflate(bytes, limit = BATCH_PLAIN) {
    const reader = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
    const parts = [];
    let length = 0;
    for (;;) {
      const step = await reader.read();
      if (step.done) break;
      length += step.value.length;
      if (length > limit) {
        await reader.cancel();
        throw new Error('batch too large');
      }
      parts.push(step.value);
    }
    const out = new Uint8Array(length);
    let at = 0;
    for (const part of parts) {
      out.set(part, at);
      at += part.length;
    }
    return out;
  }

  function text(value, limit) {
    return typeof value === 'string' && value.length <= limit ? value : null;
  }

  function time(value) {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  }

  function inside(value) {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1;
  }

  // validPin is the pin protocol's spot check (imprint/artifacts/pin.js).
  function validPin(pin) {
    if (!pin || typeof pin !== 'object') return false;
    if (pin.type === 'element') return typeof pin.path === 'string' && pin.path.length <= 2048 && inside(pin.x) && inside(pin.y);
    if (pin.type === 'point') return inside(pin.x) && inside(pin.y);
    if (pin.type === 'passage') {
      return typeof pin.quote === 'string' && pin.quote.length > 0 && pin.quote.length <= 500 &&
        typeof pin.prefix === 'string' && pin.prefix.length <= 64 && typeof pin.suffix === 'string' && pin.suffix.length <= 64;
    }
    return false;
  }

  function pinOf(pin) {
    if (!validPin(pin)) return null;
    if (pin.type === 'element') return {type: 'element', path: pin.path, x: pin.x, y: pin.y};
    if (pin.type === 'point') return {type: 'point', x: pin.x, y: pin.y};
    return {type: 'passage', quote: pin.quote, prefix: pin.prefix, suffix: pin.suffix};
  }

  // ── Presence's shapes (docs/public-link-channels.md, "Presence") ──

  const PAGE_CHARS = 512;
  const NAME_CHARS = 200;
  const VIEW_MAX = 100000;
  const ID_MAX = 2147483647;
  const ROSTER = 1000;

  function visitorOf(value) {
    return Number.isInteger(value) && value >= 1 && value <= ID_MAX ? value : null;
  }

  function viewOf(view) {
    const within = (value) => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= VIEW_MAX;
    return view && typeof view === 'object' && within(view.x) && within(view.y) ? {x: view.x, y: view.y} : null;
  }

  // atOf checks where a pointer or ping is: the page, a spot that is an
  // element or a point, never a passage, and the person's view when given.
  function atOf(at) {
    if (!at || typeof at !== 'object') return null;
    const page = text(at.page, PAGE_CHARS);
    if (page === null || !at.spot || (at.spot.type !== 'element' && at.spot.type !== 'point')) return null;
    const spot = pinOf(at.spot);
    if (!spot) return null;
    const out = {page, spot};
    if (at.view !== undefined && at.view !== null) {
      const view = viewOf(at.view);
      if (!view) return null;
      out.view = view;
    }
    return out;
  }

  function presenceOf(event) {
    if (!Array.isArray(event.visitors) || event.visitors.length > ROSTER) return null;
    const visitors = [];
    for (const item of event.visitors) {
      const id = item && visitorOf(item.id);
      const name = item && text(item.name, NAME_CHARS);
      if (id === null || name === null || typeof item.following !== 'boolean' || typeof item.hidden !== 'boolean') continue;
      visitors.push({id, name, following: item.following, hidden: item.hidden});
    }
    return {k: 'presence', visitors, t: time(event.t)};
  }

  function pointersOf(event) {
    if (!Array.isArray(event.p) || event.p.length > ROSTER) return null;
    const p = [];
    for (const item of event.p) {
      const id = item && visitorOf(item.id);
      if (id === null) continue;
      if (item.at === null) {
        p.push({id, at: null});
        continue;
      }
      const at = atOf(item.at);
      if (at) p.push({id, at});
    }
    return {k: 'pointers', p, t: time(event.t)};
  }

  function baseOf(value) {
    if (typeof value !== 'string' || value.length > 2048) return null;
    let url;
    try {
      url = new URL(value);
    } catch {
      return null;
    }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
    return value.endsWith('/') ? value : value + '/';
  }

  // eventOf checks one event of a batch and keeps only its known fields;
  // null for one malformed, or of a kind this viewer does not know.
  function eventOf(event) {
    if (!event || typeof event !== 'object' || !KINDS.has(event.k)) return null;
    switch (event.k) {
      case 'meta': {
        const base = baseOf(event.base);
        const name = text(event.name, 200);
        const version = text(event.version, 200);
        if (!base || name === null || version === null) return null;
        const meta = {k: 'meta', name: name.trim(), version, base};
        // The page the person shows, which visitors' pointers name.
        const page = text(event.page, PAGE_CHARS);
        if (page !== null) meta.page = page;
        return meta;
      }
      case 'canvas': {
        const view = event.view;
        const id = value => typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(value);
        if (!view || !id(view.page) || (view.screen !== null && !id(view.screen))) return null;
        const {page, screen, x, y, width, height} = view;
        if (![x, y, width, height].every(v => Number.isFinite(v) && Math.abs(v) <= 100000000)) return null;
        if (!screen && (width <= 0 || height <= 0)) return null;
        return {k: 'canvas', view: {page, screen, x, y, width, height}};
      }
      case 'rr': {
        const e = event.e;
        return e && typeof e === 'object' && Number.isInteger(e.type) && time(e.timestamp) !== null ? {k: 'rr', e} : null;
      }
      case 'where': {
        const heading = text(event.heading, 500);
        return heading !== null ? {k: 'where', heading: heading.trim(), t: time(event.t)} : null;
      }
      case 'chapter': {
        const title = text(event.title, 500);
        if (title === null) return null;
        const chapter = {k: 'chapter', title: title.trim(), t: time(event.t)};
        if (typeof event.slide === 'string' && /^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(event.slide)) chapter.slide = event.slide;
        return chapter;
      }
      case 'annotation': {
        const id = text(event.id, 64);
        if (!id || (event.op !== 'add' && event.op !== 'remove')) return null;
        if (event.op === 'remove') return {k: 'annotation', id, op: 'remove'};
        if (!['callout', 'highlight', 'arrow'].includes(event.shape)) return null;
        const pin = pinOf(event.pin);
        const to = event.shape === 'arrow' ? pinOf(event.to) : null;
        if (!pin || (event.shape === 'arrow' && !to)) return null;
        const words = event.text === undefined || event.text === null ? '' : text(event.text, 2000);
        if (words === null) return null;
        return {k: 'annotation', id, op: 'add', shape: event.shape, pin, to, text: words, t: time(event.t)};
      }
      case 'comment': {
        const id = text(event.id, 64);
        if (!id || (event.op !== 'add' && event.op !== 'hide')) return null;
        if (event.op === 'hide') return {k: 'comment', id, op: 'hide'};
        const pin = pinOf(event.pin);
        const label = text(event.label, 4);
        // The replica is given pins without their text, which the viewer shows.
        const words = event.text === undefined ? '' : text(event.text, 10000);
        const name = event.name === undefined || event.name === null ? '' : text(event.name, 200);
        if (!pin || !label || words === null || name === null || !['person', 'visitor'].includes(event.author)) return null;
        return {k: 'comment', id, op: 'add', pin, label, author: event.author, name, text: words, t: time(event.t)};
      }
      case 'end':
        return {k: 'end', reason: text(event.reason, 100) || 'stopped'};
      case 'presence':
        return presenceOf(event);
      case 'pointers':
        return pointersOf(event);
      case 'ping': {
        const id = visitorOf(event.id);
        const at = atOf(event.at);
        return id !== null && at ? {k: 'ping', id, at, t: time(event.t)} : null;
      }
      case 'follow':
        return {k: 'follow', t: time(event.t)};
      case 'place': {
        const at = atOf({page: event.page, spot: event.spot});
        return at ? {k: 'place', page: at.page, spot: at.spot, t: time(event.t)} : null;
      }
      case 'pointer': {
        if (event.at === null) return {k: 'pointer', at: null, t: time(event.t)};
        const at = event.at && typeof event.at === 'object' ? atOf({page: event.at.page, spot: event.at.spot}) : null;
        return at ? {k: 'pointer', at, t: time(event.t)} : null;
      }
      default:
        return null;
    }
  }

  function parseBatch(bytes) {
    const batch = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
    if (!batch || typeof batch !== 'object' || !Array.isArray(batch.events)) throw new Error('not a batch');
    return batch.events.map(eventOf).filter(Boolean);
  }

  // An Opener turns the relay's frames into batches of events, in the order
  // the device sealed them. Pieces arrive in counter order: one that is not
  // the next of its Presentation, or that does not open, ends the replica
  // until the next key batch, which needs nothing earlier. Frames must be
  // given one at a time: take() resolves before the next is given.
  class Opener {
    constructor(key, linkId) {
      this.key = key;
      this.linkId = linkId;
      this.reset();
    }

    reset() {
      this.session = null;
      this.next = null;
      this.synced = false;
      this.parts = [];
      this.length = 0;
      this.keyed = false;
    }

    lose(reason) {
      this.reset();
      return {lost: reason};
    }

    // take returns {events, key} when the frame ends a batch, {lost} when
    // the channel broke, and null otherwise.
    async take(frame) {
      if (!frame || typeof frame.data !== 'string') return this.synced ? this.lose('frame') : null;
      const starts = frame.key === true;
      if (!this.synced && !starts) return null;
      let piece;
      try {
        piece = await openPiece(this.key, this.linkId, frame.data);
      } catch {
        return this.lose('open');
      }
      if (starts) {
        // A key batch starts afresh, but never earlier in the same
        // Presentation: that would be a replay of an older view.
        if (this.synced && piece.session === this.session && piece.counter < this.next) return this.lose('counter');
        this.parts = [];
        this.length = 0;
        this.keyed = true;
        this.synced = true;
        this.session = piece.session;
      } else if (piece.session !== this.session || piece.counter !== this.next) {
        return this.lose('counter');
      }
      this.next = piece.counter + 1;
      this.length += piece.plain.length;
      if (this.length > BATCH_SEALED) return this.lose('size');
      this.parts.push(piece.plain);
      if (frame.more === true) return null;
      const joined = new Uint8Array(this.length);
      let at = 0;
      for (const part of this.parts) {
        joined.set(part, at);
        at += part.length;
      }
      const key = this.keyed;
      this.parts = [];
      this.length = 0;
      this.keyed = false;
      let events;
      try {
        events = parseBatch(await inflate(joined));
      } catch {
        return this.lose('batch');
      }
      // A key batch opens with meta; the replica waits for rrweb's full
      // snapshot in it before it shows anything.
      if (key && (!events.length || events[0].k !== 'meta')) return this.lose('key');
      return {events, key};
    }
  }

  // rewriter replaces the person's frame's addresses of the Version's files
  // (meta.base and a path) in an rrweb event with the visitor's own copy:
  // files maps a path to the address to use; a path the copy lacks goes to
  // fallback (the page origin's address of it). A query is dropped, since the
  // copy keeps one file per path; a fragment stays.
  function rewriter(base, files, fallback) {
    const start = baseOf(base);
    if (!start || JSON.stringify(start) !== '"' + start + '"') return (event) => event;
    const pattern = new RegExp(start.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') +
      '([A-Za-z0-9._/-]*)(\\?[^\\s"\'()#,\\\\]*)?', 'g');
    const swap = (match, path) => (files.get(path) || fallback + path);
    return (event) => {
      const json = JSON.stringify(event);
      return json.includes(start) ? JSON.parse(json.replace(pattern, swap)) : event;
    };
  }

  // fit scales a window of the person's size into the visitor's box, whole
  // and centred.
  function fit(person, box) {
    if (!(person.width > 0 && person.height > 0 && box.width > 0 && box.height > 0)) {
      return {scale: 1, left: 0, top: 0};
    }
    const scale = Math.min(box.width / person.width, box.height / person.height);
    return {
      scale,
      left: Math.max(0, (box.width - person.width * scale) / 2),
      top: Math.max(0, (box.height - person.height * scale) / 2),
    };
  }

  // ── Spots, as imprint/artifacts/pin.js reads them ──

  const SPACE = /[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]/;
  const UNREAD = {script: 1, style: 1, noscript: 1, template: 1};
  const STEP = /^[A-Za-z][A-Za-z0-9-]{0,63}:nth-of-type\([1-9][0-9]{0,4}\)$/;
  const MAX_STEPS = 64;

  function readText(doc) {
    const nodes = [];
    const offsets = [];
    let out = '';
    let space = false;
    if (!doc.body) return {text: '', nodes, offsets};
    const walker = doc.createTreeWalker(doc.body, 4, {
      acceptNode(node) {
        for (let up = node.parentNode; up && up !== doc.body; up = up.parentNode) {
          if (UNREAD[(up.localName || '').toLowerCase()]) return 2;
        }
        return 1;
      },
    });
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const value = node.nodeValue;
      for (let i = 0; i < value.length; i++) {
        const blank = SPACE.test(value[i]);
        if (blank && space) continue;
        space = blank;
        out += blank ? ' ' : value[i];
        nodes.push(node);
        offsets.push(i);
      }
    }
    return {text: out, nodes, offsets};
  }

  function commonEnd(a, b) {
    let n = 0;
    while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n++;
    return n;
  }

  function commonStart(a, b) {
    let n = 0;
    while (n < a.length && n < b.length && a[n] === b[n]) n++;
    return n;
  }

  // findPassage is pin.js findPassage: the quote's one place, else the one
  // whose text around it is most like prefix and suffix; -1 when absent.
  function findPassage(haystack, quote, prefix, suffix) {
    if (!quote) return -1;
    let best = -1;
    let score = -1;
    for (let start = haystack.indexOf(quote); start !== -1; start = haystack.indexOf(quote, start + 1)) {
      const end = start + quote.length;
      const found = commonEnd(haystack.slice(Math.max(0, start - prefix.length), start), prefix) +
        commonStart(haystack.slice(end, end + suffix.length), suffix);
      if (found > score) {
        best = start;
        score = found;
      }
    }
    return best;
  }

  function elementAt(doc, path) {
    if (!doc.body) return null;
    if (path === '') return doc.body;
    const steps = path.split(' > ');
    if (steps.length > MAX_STEPS || !steps.every((step) => STEP.test(step))) return null;
    try {
      return doc.body.querySelector(':scope > ' + path);
    } catch {
      return null;
    }
  }

  function box(rect) {
    return {x: rect.left, y: rect.top, w: rect.width, h: rect.height};
  }

  // place finds a spot in a document: the point it names and the boxes it
  // covers, in the document's viewport (CSS pixels); null when the spot is
  // not on this page.
  function place(doc, pin, map) {
    if (!validPin(pin) || !doc.body) return null;
    if (pin.type === 'point') {
      const picture = doc.querySelector('body img, body svg');
      if (!picture) return null;
      const rect = picture.getBoundingClientRect();
      return {x: rect.left + pin.x * rect.width, y: rect.top + pin.y * rect.height, boxes: [box(rect)]};
    }
    if (pin.type === 'element') {
      const element = elementAt(doc, pin.path);
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      if (!rect.width && !rect.height) return null;
      return {x: rect.left + pin.x * rect.width, y: rect.top + pin.y * rect.height, boxes: [box(rect)]};
    }
    const read = map || readText(doc);
    const start = findPassage(read.text, pin.quote, pin.prefix, pin.suffix);
    const end = start + pin.quote.length;
    if (start < 0 || end > read.text.length) return null;
    const range = doc.createRange();
    range.setStart(read.nodes[start], read.offsets[start]);
    range.setEnd(read.nodes[end - 1], read.offsets[end - 1] + 1);
    const rects = Array.from(range.getClientRects()).filter((r) => r.width || r.height);
    if (!rects.length) return null;
    const last = rects[rects.length - 1];
    return {x: last.right, y: last.top, boxes: rects.map(box)};
  }

  // ── The visitor's pointer as a spot (ADR 0425), as pin.js pointerSpot ──

  const TAG_NAME = /^[A-Za-z][A-Za-z0-9-]{0,63}$/;
  const PICTURES = {image: 1, svg: 1};

  // pathOf is pin.js pathOf, as steps: the element's path from the body,
  // or null for an element outside it.
  function pathOf(doc, element) {
    let steps = [];
    let node = element;
    while (node && node !== doc.body && node.parentElement) {
      const tag = node.localName;
      if (!TAG_NAME.test(tag)) {
        steps = [];
        node = node.parentElement;
        continue;
      }
      let place = 1;
      for (let sibling = node.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
        if (sibling.localName === tag) place++;
      }
      steps.unshift(tag + ':nth-of-type(' + place + ')');
      node = node.parentElement;
    }
    return node === doc.body ? steps.slice(0, MAX_STEPS) : null;
  }

  const round = (value, places) => Math.round(value * 10 ** places) / 10 ** places;

  function fraction(value, low, size) {
    return size > 0 ? round(Math.min(1, Math.max(0, (value - low) / size)), 4) : 0.5;
  }

  // spotAt is the spot under the point (x, y) of doc's viewport: a point of
  // the picture for the Kinds image and svg, else the element there, or its
  // nearest ancestor whose path has at most limit characters. Never a
  // passage: a pointer names an element or a point.
  function spotAt(doc, x, y, {kind = 'page', limit = 2048} = {}) {
    if (!doc.body) return null;
    if (PICTURES[kind]) {
      const picture = doc.querySelector('body img, body svg');
      const rect = picture && picture.getBoundingClientRect();
      if (rect && x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom) {
        return {type: 'point', x: fraction(x, rect.left, rect.width), y: fraction(y, rect.top, rect.height)};
      }
    }
    const found = doc.elementFromPoint(x, y);
    const steps = (found && pathOf(doc, found)) || [];
    while (steps.length && steps.join(' > ').length > limit) steps.pop();
    const path = steps.join(' > ');
    const target = elementAt(doc, path) || doc.body;
    const rect = target.getBoundingClientRect();
    return {type: 'element', path, x: fraction(x, rect.left, rect.width), y: fraction(y, rect.top, rect.height)};
  }

  // ── Fitting the relay's 1 KiB ──

  // The relay closes a visitor's socket for a text frame over 1024 bytes.
  const PRESENCE_FRAME = 1024;
  const ENVELOPE = '{"type":"presence","data":""}'.length;

  // frameLength is the length of the frame that carries a presence message
  // of plain bytes: its envelope around the sealed message in base64url.
  function frameLength(plain) {
    return ENVELOPE + Math.ceil((NONCE + plain + TAG) * 4 / 3);
  }

  const plainLength = (message) => utf8.encode(JSON.stringify(message)).length;

  // The most plain bytes a message may have.
  let largest = 0;
  while (frameLength(largest + 1) <= PRESENCE_FRAME) largest++;
  const PLAIN_MAX = largest;

  // pathLimit is how long an element spot's path may be in a pointer or a
  // ping on page, with its fractions to 4 places and its view to one.
  function pathLimit(page) {
    const widest = {k: 'pointer', at: {page, spot: {type: 'element', path: '', x: 0.1234, y: 0.1234},
      view: {x: 99999.9, y: 99999.9}}};
    return Math.max(0, PLAIN_MAX - plainLength(widest));
  }

  // fitPresence is the message as it may go out: one whose element spot is
  // too long names the nearest ancestor whose path fits instead (the middle
  // of it, as the frame that found the spot was not asked); null for a
  // message that cannot fit.
  function fitPresence(message) {
    if (plainLength(message) <= PLAIN_MAX) return message;
    const spot = message.at && message.at.spot;
    if (!spot || spot.type !== 'element') return null;
    const steps = spot.path ? spot.path.split(' > ') : [];
    while (steps.length) {
      steps.pop();
      const shorter = {...message, at: {...message.at, spot: {type: 'element', path: steps.join(' > '), x: 0.5, y: 0.5}}};
      if (plainLength(shorter) <= PLAIN_MAX) return shorter;
    }
    return null;
  }

  // ── Following in the visitor's own copy (ADR 0426) ──

  // The view a Public link carries in place of a Version that is not a page
  // (imprint/artifacts/bundle.py VIEW_NAME), beside its entry.
  const VIEW_NAME = '.imprint-view.html';
  const folderOf = (path) => path.slice(0, path.lastIndexOf('/') + 1);

  // copyPage is the page of the visitor's own copy that shows the person's
  // page: the same file when it is one of the copy's HTML pages; the copy's
  // view when the bundle carries one beside the Version's entry and the
  // person shows a file of its folder that is no page (the entry, which the
  // dashboard shows by its view too); null when the copy cannot show it, or
  // holds another Version than the one presented. copy is {entry, version,
  // pages: Set of the HTML pages' paths, files: Set of every path}; version
  // is the presented Version's id, from meta.
  function copyPage(page, version, copy) {
    if (typeof page !== 'string' || !copy) return null;
    if (typeof version === 'string' && typeof copy.version === 'string' && version !== copy.version) return null;
    if (copy.pages.has(page)) return page;
    const viewed = copy.entry === VIEW_NAME || copy.entry.endsWith('/' + VIEW_NAME);
    return viewed && copy.files.has(page) && folderOf(page) === folderOf(copy.entry) ? copy.entry : null;
  }

  // paced is how long after a batch arrives each of its moves shows, given
  // their times on the person's clock: the newest after spread ms, each
  // other as much sooner as it was made, none before the batch came. The
  // dashboard posts every 250 ms, so the person's place and pointer move at
  // the pace they did, a batch's time behind. A move without a time shows
  // with the newest.
  function paced(times, spread = 250) {
    const known = times.filter((t) => typeof t === 'number' && Number.isFinite(t));
    if (!known.length) return times.map(() => spread);
    const newest = Math.max(...known);
    return times.map((t) => (typeof t === 'number' && Number.isFinite(t) ? Math.max(0, spread - Math.min(spread, newest - t)) : spread));
  }

  // ── Showing presence ──

  // A visitor's colour, the same for the person and every visitor.
  const COLOURS = ['#e11d48', '#2563eb', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d'];
  const colourOf = (id) => COLOURS[id % COLOURS.length];

  // edgeOf keeps a point inside box ({left, top, width, height}): a point
  // outside it moves to the edge nearest it, which `edge` names (top,
  // bottom, left or right); null when it was inside.
  function edgeOf(point, box) {
    const right = box.left + box.width;
    const bottom = box.top + box.height;
    const over = {
      top: box.top - point.y, bottom: point.y - bottom, left: box.left - point.x, right: point.x - right,
    };
    let edge = null;
    let most = 0;
    for (const side of ['top', 'bottom', 'left', 'right']) {
      if (over[side] > most) {
        edge = side;
        most = over[side];
      }
    }
    return {
      x: Math.min(right, Math.max(box.left, point.x)),
      y: Math.min(bottom, Math.max(box.top, point.y)),
      edge,
    };
  }

  // ── Pacing what a visitor sends ──

  // The relay closes a socket past 20 frames in a second: a visitor sends at
  // most BUDGET in any WINDOW. Each kind keeps only its latest message
  // waiting, which goes out once GAP ms have passed since the last of its
  // kind, so the final state always arrives. The device keeps per visitor 10
  // pointers in any second, 1 ping in any 2 seconds, 1 where in any 300 ms
  // and 2 hellos in any second, dropping what comes faster: the gaps stay a
  // margin above those, so jitter on the way does not bunch messages sent at
  // the limit into a drop. Pings too soon are dropped here, not delayed.
  //
  // The relay also counts frames as they arrive, so frames bunched behind a
  // stalled network count together: while more than HELD bytes wait in the
  // socket, the pointer and where are held back (their latest kept) and
  // checked again every RECHECK ms. Hellos, pings and a pointer's end (at
  // null) still go.
  const BUDGET = 15;
  const WINDOW = 1000;
  const PING_GAP = 2250;
  const GAP = {hello: 550, ping: PING_GAP, where: 350, pointer: 125};
  const ORDER = ['hello', 'ping', 'where', 'pointer'];
  const HELD = 2048;
  const RECHECK = 100;
  const holds = (message) => message.k === 'where' || (message.k === 'pointer' && message.at !== null);

  class Outbox {
    constructor(now = () => Date.now()) {
      this.now = now;
      this.pending = new Map();
      this.last = new Map();
      this.sent = [];
      this.pinged = -Infinity;
      this.pointer = undefined;
    }

    // put queues a message, replacing one of its kind still waiting; false
    // when it is dropped: a ping too soon, or a pointer that did not move.
    put(message) {
      if (!message || !ORDER.includes(message.k)) return false;
      if (message.k === 'ping') {
        const t = this.now();
        if (t - this.pinged < PING_GAP) return false;
        this.pinged = t;
      }
      if (message.k === 'pointer') {
        const shown = JSON.stringify(message.at);
        if (shown === this.pointer) return false;
        this.pointer = shown;
      }
      this.pending.set(message.k, message);
      return true;
    }

    // next is {message} to send now, {wait} ms until one may go, or null
    // when nothing waits. socket, when given, is the WebSocket it goes on:
    // its bufferedAmount says whether the network keeps up.
    next(socket) {
      if (!this.pending.size) return null;
      const t = this.now();
      this.sent = this.sent.filter((at) => t - at < WINDOW);
      if (this.sent.length >= BUDGET) return {wait: WINDOW - (t - this.sent[0])};
      const stalled = !!socket && socket.bufferedAmount > HELD;
      let wait = Infinity;
      for (const kind of ORDER) {
        const message = this.pending.get(kind);
        if (!message) continue;
        if (stalled && holds(message)) {
          wait = Math.min(wait, RECHECK);
          continue;
        }
        const due = (this.last.has(kind) ? this.last.get(kind) : -Infinity) + GAP[kind];
        if (due <= t) {
          this.pending.delete(kind);
          this.last.set(kind, t);
          this.sent.push(t);
          return {message};
        }
        wait = Math.min(wait, due - t);
      }
      return {wait};
    }

    // clear forgets what waits and the pointer last sent: a new connection
    // starts afresh.
    clear() {
      this.pending.clear();
      this.pointer = undefined;
    }
  }

  const api = {
    INFO, PRESENCE_INFO, fromBase64url, toBase64url, presentKeyBytes, presentKey, presenceKeyBytes, presenceKey,
    sealPresence, openPiece, inflate, parseBatch, eventOf, validPin, Opener, rewriter, fit, readText, findPassage,
    elementAt, place, pathOf, spotAt, frameLength, PLAIN_MAX, pathLimit, fitPresence, COLOURS, colourOf, edgeOf,
    Outbox, VIEW_NAME, copyPage, paced,
  };
  root.ImprintPresent = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof self !== 'undefined' ? self : globalThis);
