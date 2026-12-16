// A stand-in for the person's device in browser.mjs's Presentation checks
// (ADR 0418, docs/public-link-channels.md): it seals a Version as a Public
// link's bundle (ADR 0412), announces the link on the relay's /_share and
// answers its gets, and presents it, sealing batches of events into pieces
// as the device does. sealBatch is checked against the seal vectors in
// present.test.mjs, so what it sends is what a device sends.
//
// It is also the hub of presence (ADR 0425): it opens the sealed presence
// messages the relay forwards with each visitor's connection number, keeps
// the Presentation's roster and the pointers, and sends presence, pointers,
// ping and follow events back in batches of their own, at most 10 a second,
// with the current roster and pointers in every key batch, as the
// contract's device does (docs/public-link-channels.md "The device").

import {createHash, webcrypto} from 'node:crypto';
import {deflateRawSync} from 'node:zlib';

const {subtle} = webcrypto;
const MAGIC = Buffer.from('imprint-share-1\n');
const CHUNK = 65536;
const FRAME = 64 * 1024;
const PIECE = 512 * 1024;

export const b64url = (bytes) => Buffer.from(bytes).toString('base64url');

export function linkIdOf(proof) {
  const sum = createHash('sha256').update(Buffer.concat([Buffer.from('imprint-share-v1\0'), proof])).digest().subarray(0, 15);
  const alphabet = 'abcdefghijklmnopqrstuvwxyz234567';
  let bits = 0;
  let value = 0;
  let out = '';
  for (const byte of sum) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      out += alphabet[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  return out;
}

// sealBundle packs and seals files ({path: {type, text}}) as ADR 0412's
// bundle; a version turns the viewer's Comment tool on.
export async function sealBundle(key, title, files, expiresAt, version, kind = 'page') {
  const paths = Object.keys(files);
  const bodies = paths.map((path) => Buffer.from(files[path].text));
  const header = Buffer.from(JSON.stringify({
    format: 1, title, kind, number: 1, entry: 'index.html', expires_at: expiresAt, ...(version ? {version} : {}),
    files: paths.map((path, i) => ({path, type: files[path].type, size: bodies[i].length,
      sha256: createHash('sha256').update(bodies[i]).digest('hex')})),
  }));
  const length = Buffer.alloc(4);
  length.writeUInt32BE(header.length);
  const packed = Buffer.concat([length, header, ...bodies]);
  const aes = await subtle.importKey('raw', key, 'AES-GCM', false, ['encrypt']);
  const prefix = webcrypto.getRandomValues(new Uint8Array(8));
  const out = [MAGIC, Buffer.from(prefix)];
  const count = Math.max(1, Math.ceil(packed.length / CHUNK));
  for (let i = 0; i < count; i++) {
    const nonce = Buffer.alloc(12);
    nonce.set(prefix);
    nonce.writeUInt32BE(i, 8);
    const last = i === count - 1;
    out.push(Buffer.from(await subtle.encrypt({name: 'AES-GCM', iv: nonce, additionalData: Uint8Array.of(last ? 1 : 0)},
      aes, packed.subarray(i * CHUNK, (i + 1) * CHUNK))));
  }
  return Buffer.concat(out);
}

async function channelKey(linkKey, info, use) {
  const base = await subtle.importKey('raw', linkKey, 'HKDF', false, ['deriveKey']);
  return subtle.deriveKey({name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: Buffer.from(info)},
    base, {name: 'AES-GCM', length: 256}, false, [use]);
}

export const presentKey = (linkKey) => channelKey(linkKey, 'imprint-present-v1', 'encrypt');
export const presenceKey = (linkKey) => channelKey(linkKey, 'imprint-presence-v1', 'decrypt');

// openPresence opens a visitor's sealed presence message: its 12-byte nonce,
// then the ciphertext and tag, the link's id as associated data. It throws
// for one that does not open or is no JSON object.
export async function openPresence(key, linkId, sealed) {
  const bytes = Buffer.from(sealed, 'base64url');
  const plain = await subtle.decrypt({name: 'AES-GCM', iv: bytes.subarray(0, 12), additionalData: Buffer.from(linkId)}, key,
    bytes.subarray(12));
  const message = JSON.parse(Buffer.from(plain).toString('utf8'));
  if (!message || typeof message !== 'object' || Array.isArray(message)) throw new Error('not a message');
  return message;
}

// sealBatch seals one batch as the relay's frames: deflated, cut into
// pieces of at most 512 KiB (or `piece` bytes), each sealed under the
// session and the next counter.
export async function sealBatch(key, linkId, state, deflated, {key: keyed = false, piece = PIECE} = {}) {
  const frames = [];
  const count = Math.max(1, Math.ceil(deflated.length / piece));
  for (let i = 0; i < count; i++) {
    const nonce = Buffer.alloc(12);
    nonce.set(state.session);
    nonce.writeUInt32BE(state.counter++, 8);
    const sealed = await subtle.encrypt({name: 'AES-GCM', iv: nonce, additionalData: Buffer.from(linkId)}, key,
      deflated.subarray(i * piece, (i + 1) * piece));
    frames.push({key: keyed && i === 0, more: i < count - 1, data: b64url(Buffer.concat([nonce, Buffer.from(sealed)]))});
  }
  return frames;
}

export const deflate = (batch) => deflateRawSync(Buffer.from(JSON.stringify(batch)));

// A Device holds one presentation link. sink sends a frame object as the
// device's /_share connection does; announce() connects it to a relay.
export class Device {
  constructor({linkKey, proof, files, title, expiresAt, version, kind}) {
    this.kind = kind;
    this.linkKey = linkKey;
    this.version = version;
    this.proof = proof;
    this.id = linkIdOf(proof);
    this.files = files;
    this.title = title;
    this.expiresAt = expiresAt;
    this.socket = null;
    this.sink = null;
    this.snapshots = 0;
    this.visitors = 0;
    this.onSnapshot = null;
    // Batches go out one at a time, so pieces reach the relay in counter order.
    this.sending = Promise.resolve();
    // Presence: the person's display name, the roster of this Presentation
    // by connection number, the pointers shown, what each visitor sent.
    this.person = 'Alex';
    this.roster = new Map();
    this.pointers = new Map();
    this.heard = [];
    this.order = 0;
    this.queued = [];
    this.moved = new Map();
    this.flushing = null;
    this.presenting = false;
  }

  async announce(url) {
    this.bundle = await sealBundle(this.linkKey, this.title, this.files, this.expiresAt, this.version, this.kind);
    this.key = await presentKey(this.linkKey);
    const socket = new WebSocket(url);
    socket.binaryType = 'arraybuffer';
    await new Promise((done, fail) => {
      socket.addEventListener('open', done, {once: true});
      socket.addEventListener('error', fail, {once: true});
    });
    this.presence = await presenceKey(this.linkKey);
    this.socket = socket;
    this.sink = (message) => socket.send(JSON.stringify(message));
    socket.addEventListener('message', (event) => {
      if (typeof event.data !== 'string') return;
      const message = JSON.parse(event.data);
      if (message.type === 'get') this.answer(message.req);
      else if (message.type === 'snapshot' && message.link === this.id) this.snapshot();
      else if (message.type === 'visitors' && message.link === this.id) this.visitors = message.count;
      else if (message.type === 'presence' && message.link === this.id) this.hear(message.from, message.data);
      else if (message.type === 'gone' && message.link === this.id) this.gone(message.from);
    });
    this.sink({type: 'announce', proofs: [b64url(this.proof)]});
  }

  answer(req) {
    this.sink({type: 'head', req, status: 200, size: this.bundle.length});
    for (let at = 0; at < this.bundle.length; at += FRAME) {
      const frame = Buffer.alloc(4);
      frame.writeUInt32BE(req);
      this.socket.send(Buffer.concat([frame, this.bundle.subarray(at, at + FRAME)]));
    }
    this.sink({type: 'end', req});
  }

  snapshot() {
    this.snapshots += 1;
    if (this.onSnapshot) this.onSnapshot();
  }

  // present starts a Presentation with a new session and an empty roster.
  present() {
    this.state = {session: webcrypto.getRandomValues(new Uint8Array(8)), counter: 0};
    this.presenting = true;
    this.forget();
    this.sink({type: 'present', link: this.id});
  }

  // send seals a batch; a key batch ends with everyone present and every
  // pointer shown.
  send(events, {key = false, piece} = {}) {
    const sent = this.sending.then(async () => {
      const all = key ? [...events, ...this.presenceEvents()] : events;
      const frames = await sealBatch(this.key, this.id, this.state, deflate({events: all}), {key, piece});
      for (const frame of frames) this.sink({type: 'frame', link: this.id, ...frame});
      return frames;
    });
    this.sending = sent.catch(() => {});
    return sent;
  }

  stop() {
    this.presenting = false;
    this.forget();
    this.sink({type: 'stop', link: this.id});
  }

  // ── Presence ──

  forget() {
    this.roster.clear();
    this.pointers.clear();
    this.order = 0;
    this.queued = [];
    this.moved.clear();
  }

  visitorsNow() {
    return [...this.roster.entries()].map(([id, who]) => ({id, name: who.shown, following: who.following, hidden: who.hidden}));
  }

  presenceEvents() {
    const t = Date.now();
    return [{k: 'presence', visitors: this.visitorsNow(), t},
      {k: 'pointers', p: [...this.pointers.entries()].map(([id, at]) => ({id, at})), t}];
  }

  // shown is how a visitor's chosen name is shown: trimmed, without control
  // characters, at most 60; Visitor N without one; the person's own name
  // with " (visitor)" after it.
  shown(name, order) {
    const clean = String(name).replace(/[\u0000-\u001f\u007f-\u009f]/g, '').trim().slice(0, 60);
    if (!clean) return `Visitor ${order}`;
    return clean.toLowerCase() === this.person.toLowerCase() ? `${clean} (visitor)` : clean;
  }

  async hear(from, data) {
    let message;
    try {
      message = await openPresence(this.presence, this.id, data);
    } catch (error) {
      this.heard.push({from, error: String(error), length: String(data).length});
      return;
    }
    this.heard.push({from, message, length: String(data).length, at: Date.now()});
    if (!this.presenting) return;
    const who = this.roster.get(from);
    if (message.k === 'hello') {
      const order = who ? who.order : ++this.order;
      const next = {order, shown: this.shown(message.name, order), following: message.following === true,
        hidden: message.hidden === true, touch: message.touch === true, where: who ? who.where : null};
      this.roster.set(from, next);
      if (next.hidden || next.touch) this.move(from, null);
      this.queue({k: 'presence', visitors: this.visitorsNow()});
    } else if (!who) {
      // Nothing counts before a visitor's hello.
    } else if (message.k === 'pointer') {
      if (!who.hidden && !who.touch) this.move(from, message.at);
    } else if (message.k === 'ping') {
      this.queue({k: 'ping', id: from, at: message.at});
    } else if (message.k === 'where') {
      who.where = {page: message.page, heading: message.heading};
    }
  }

  gone(from) {
    if (!this.roster.delete(from)) return;
    this.move(from, null);
    this.queue({k: 'presence', visitors: this.visitorsNow()});
  }

  move(from, at) {
    if (at) this.pointers.set(from, at);
    else if (!this.pointers.delete(from)) return;
    this.moved.set(from, at || null);
    this.queue(null);
  }

  // follow asks everyone who does not follow to follow.
  follow() {
    this.queue({k: 'follow'});
  }

  // queue sends the presence events in batches of their own, at most 10 a
  // second: the latest roster, the pointers that moved, every ping.
  queue(event) {
    if (event) this.queued.push(event);
    if (this.flushing) return;
    this.flushing = setTimeout(() => {
      this.flushing = null;
      if (!this.presenting) return;
      const t = Date.now();
      const roster = this.queued.filter((e) => e.k === 'presence').pop();
      const events = [];
      if (roster) events.push({...roster, visitors: this.visitorsNow(), t});
      if (this.moved.size) events.push({k: 'pointers', p: [...this.moved.entries()].map(([id, at]) => ({id, at})), t});
      for (const e of this.queued) if (e.k !== 'presence') events.push({...e, t});
      this.queued = [];
      this.moved.clear();
      if (events.length) this.send(events).catch((error) => console.log('device presence:', error));
    }, 100);
  }
}
