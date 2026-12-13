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
// Loaded as a classic script it sets self.ImprintPresent; under node it is a
// CommonJS module, for the checks in cmd/share/testdata.
(function (root) {
  const INFO = 'imprint-present-v1';
  const NONCE = 12;
  const SESSION = 8;
  const TAG = 16;
  // A piece seals at most 512 KiB of the compressed batch.
  const PIECE = 512 * 1024;
  // Bounds for one batch, far above what a page's snapshot takes: past them
  // the batch is refused and the replica waits for the next key batch.
  const BATCH_SEALED = 64 * 1024 * 1024;
  const BATCH_PLAIN = 256 * 1024 * 1024;
  const KINDS = new Set(['meta', 'rr', 'where', 'annotation', 'chapter', 'comment', 'end']);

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

  // presentKeyBytes derives the Presentation key from the link's 32-byte
  // key: HKDF-SHA256, an empty salt and the channel's info string.
  async function presentKeyBytes(linkKey) {
    const base = await crypto.subtle.importKey('raw', linkKey, 'HKDF', false, ['deriveBits']);
    const bits = await crypto.subtle.deriveBits(
      {name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: utf8.encode(INFO)}, base, 256);
    return new Uint8Array(bits);
  }

  async function presentKey(linkKey) {
    return crypto.subtle.importKey('raw', await presentKeyBytes(linkKey), 'AES-GCM', false, ['decrypt']);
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
        return base && name !== null && version !== null ? {k: 'meta', name: name.trim(), version, base} : null;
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
        return title !== null ? {k: 'chapter', title: title.trim(), t: time(event.t)} : null;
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

  const api = {
    INFO, fromBase64url, presentKeyBytes, presentKey, openPiece, inflate, parseBatch, eventOf, validPin,
    Opener, rewriter, fit, readText, findPassage, elementAt, place,
  };
  root.ImprintPresent = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof self !== 'undefined' ? self : globalThis);
