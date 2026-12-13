// A stand-in for the person's device in browser.mjs's Presentation checks
// (ADR 0418, docs/public-link-channels.md): it seals a Version as a Public
// link's bundle (ADR 0412), announces the link on the relay's /_share and
// answers its gets, and presents it, sealing batches of events into pieces
// as the device does. sealBatch is checked against the seal vectors in
// present.test.mjs, so what it sends is what a device sends.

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
// bundle.
export async function sealBundle(key, title, files, expiresAt) {
  const paths = Object.keys(files);
  const bodies = paths.map((path) => Buffer.from(files[path].text));
  const header = Buffer.from(JSON.stringify({
    format: 1, title, kind: 'page', number: 1, entry: 'index.html', expires_at: expiresAt,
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

export async function presentKey(linkKey) {
  const base = await subtle.importKey('raw', linkKey, 'HKDF', false, ['deriveKey']);
  return subtle.deriveKey({name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: Buffer.from('imprint-present-v1')},
    base, {name: 'AES-GCM', length: 256}, false, ['encrypt']);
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
  constructor({linkKey, proof, files, title, expiresAt}) {
    this.linkKey = linkKey;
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
  }

  async announce(url) {
    this.bundle = await sealBundle(this.linkKey, this.title, this.files, this.expiresAt);
    this.key = await presentKey(this.linkKey);
    const socket = new WebSocket(url);
    socket.binaryType = 'arraybuffer';
    await new Promise((done, fail) => {
      socket.addEventListener('open', done, {once: true});
      socket.addEventListener('error', fail, {once: true});
    });
    this.socket = socket;
    this.sink = (message) => socket.send(JSON.stringify(message));
    socket.addEventListener('message', (event) => {
      if (typeof event.data !== 'string') return;
      const message = JSON.parse(event.data);
      if (message.type === 'get') this.answer(message.req);
      else if (message.type === 'snapshot' && message.link === this.id) this.snapshot();
      else if (message.type === 'visitors' && message.link === this.id) this.visitors = message.count;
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

  // present starts a Presentation with a new session.
  present() {
    this.state = {session: webcrypto.getRandomValues(new Uint8Array(8)), counter: 0};
    this.sink({type: 'present', link: this.id});
  }

  async send(events, {key = false, piece} = {}) {
    const frames = await sealBatch(this.key, this.id, this.state, deflate({events}), {key, piece});
    for (const frame of frames) this.sink({type: 'frame', link: this.id, ...frame});
    return frames;
  }

  stop() {
    this.sink({type: 'stop', link: this.id});
  }
}
