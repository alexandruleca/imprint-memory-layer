'use strict';
// The viewer of a Public link (ADR 0412). It fetches the link's bundle from
// the relay, decrypts it here with the key in the address's fragment, which
// no request carries, checks every file against the bundle's header, and
// hands the files to the link's page origin, https://<id>-p.<share host>/,
// in a sandboxed frame. That origin is not this one, so the page cannot reach
// this page, its banner or its key.
(() => {
  const MAGIC = 'imprint-share-1\n';
  const START = 24; // the magic and the 8-byte nonce prefix
  const CHUNK = 65536;
  const TAG = 16;
  const SEALED = CHUNK + TAG;
  const LIMIT = 64 * 1024 * 1024; // counted sealed, the start included
  const SEGMENT = /^[A-Za-z0-9_.][A-Za-z0-9._-]{0,99}$/;
  const MEDIA = /^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}\/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$/;
  const SHA256 = /^[0-9a-f]{64}$/;

  const STATES = {
    address: ['This address is not a Public link', 'Check that you opened the whole link you were given.'],
    key: ['This link is missing its key',
      'Open the whole link you were given, including the part after the # sign.'],
    browser: ['This browser cannot show shared pages',
      'It needs service workers and the Web Crypto API, which some private windows turn off. ' +
      'Try a regular window or another browser.'],
    offline: ['The person who shared this is offline',
      'Their devices show this page only while one of them is online. Try again later.'],
    gone: ['This link has expired or was revoked', 'Ask the person who shared it for a new link.'],
    takendown: ['This link was taken down by the relay\'s operator',
      'The people who run the service that carries Public links removed it, usually after a report.'],
    missing: ['This link shows nothing',
      'The device that answered does not hold this page. Ask the person who shared it for a new link.'],
    busy: ['This link has many visitors right now', 'Try again in a moment.'],
    failed: ['The page did not arrive',
      'The device sharing it stopped answering, or the connection broke. Try again.'],
    decrypt: ['This page could not be decrypted',
      'The link may be incomplete or mistyped, or what arrived was altered on the way. Nothing of it was shown.'],
    format: ['This page needs a newer viewer', 'It was shared by a newer release of Imprint than this relay serves.'],
    frame: ['The page could not start',
      'Your browser refused to run it in its own sandbox. Try a regular window or another browser.'],
  };
  const BY_STATUS = {404: 'missing', 410: 'gone', 429: 'busy', 503: 'offline'};

  const stage = document.getElementById('stage');
  const expiry = document.getElementById('expiry');
  let bar = null;

  class Failure extends Error {
    constructor(state) {
      super(state);
      this.state = state;
    }
  }

  function show(state) {
    const [title, text] = STATES[state] || STATES.failed;
    const box = document.createElement('div');
    box.className = 'state';
    box.setAttribute('role', 'alert');
    box.dataset.state = state;
    const heading = document.createElement('h1');
    heading.textContent = title;
    const body = document.createElement('p');
    body.textContent = text;
    box.append(heading, body);
    stage.replaceChildren(box);
  }

  function progress(received, total) {
    if (!total) return;
    if (!bar) {
      bar = document.createElement('progress');
      const box = stage.querySelector('.state');
      if (box) box.append(bar);
    }
    bar.max = total;
    bar.value = received;
  }

  // The key: 32 bytes in base64url without padding, the whole fragment.
  function readKey(hash) {
    const text = hash.replace(/^#/, '');
    if (!/^[A-Za-z0-9_-]{43}$/.test(text)) return null;
    let binary;
    try {
      binary = atob(text.replace(/-/g, '+').replace(/_/g, '/') + '=');
    } catch {
      return null;
    }
    return binary.length === 32 ? Uint8Array.from(binary, (c) => c.charCodeAt(0)) : null;
  }

  function supported() {
    return 'serviceWorker' in navigator && !!(window.crypto && crypto.subtle) && typeof ReadableStream === 'function';
  }

  function join(parts, length) {
    const out = new Uint8Array(length);
    let at = 0;
    for (const part of parts) {
      out.set(part, at);
      at += part.length;
    }
    return out;
  }

  // readBundle decrypts the response as it arrives. The body is a byte
  // stream: sealed chunks are cut at 65,552-byte boundaries after the start,
  // whatever pieces the network delivers. The chunk that ends the stream is
  // the last, sealed with 0x01, even when it is a full one; a bundle cut at a
  // boundary, reordered or extended fails to open.
  async function readBundle(response, key) {
    const total = Number(response.headers.get('Content-Length')) || 0;
    if (total > LIMIT) throw new Failure('decrypt');
    const reader = response.body.getReader();
    const expected = new TextEncoder().encode(MAGIC);
    let pending = new Uint8Array(0);
    let prefix = null;
    let index = 0;
    let received = 0;
    let plainLength = 0;
    const plain = [];

    const open = async (sealed, last) => {
      const nonce = new Uint8Array(12);
      nonce.set(prefix);
      new DataView(nonce.buffer).setUint32(8, index);
      index += 1;
      try {
        const data = await crypto.subtle.decrypt(
          {name: 'AES-GCM', iv: nonce, additionalData: Uint8Array.of(last ? 1 : 0), tagLength: 128}, key, sealed);
        plain.push(new Uint8Array(data));
        plainLength += data.byteLength;
      } catch {
        throw new Failure('decrypt');
      }
    };

    for (;;) {
      let step;
      try {
        step = await reader.read();
      } catch {
        throw new Failure('failed');
      }
      if (step.done) break;
      received += step.value.length;
      if (received > LIMIT) throw new Failure('decrypt');
      progress(received, total);
      const grown = new Uint8Array(pending.length + step.value.length);
      grown.set(pending);
      grown.set(step.value, pending.length);
      pending = grown;
      if (prefix === null) {
        if (pending.length < START) continue;
        if (!expected.every((byte, i) => pending[i] === byte)) throw new Failure('decrypt');
        prefix = pending.slice(expected.length, START);
        pending = pending.slice(START);
      }
      while (pending.length > SEALED) {
        await open(pending.subarray(0, SEALED), false);
        pending = pending.slice(SEALED);
      }
    }
    if (total && received !== total) throw new Failure('failed');
    if (prefix === null || pending.length < TAG) throw new Failure('decrypt');
    await open(pending, true);
    return join(plain, plainLength);
  }

  function validPath(path) {
    if (typeof path !== 'string' || !path || path.length > 1024) return false;
    const parts = path.split('/');
    // /.imprint/ holds the bootstrap's own files on the page's origin.
    if (parts[0] === '.imprint') return false;
    return parts.every((part) => SEGMENT.test(part) && part !== '.' && part !== '..');
  }

  function mediaOf(type) {
    const media = String(type).split(';')[0].trim().toLowerCase();
    return MEDIA.test(media) ? media : 'application/octet-stream';
  }

  function hex(buffer) {
    return Array.from(new Uint8Array(buffer), (b) => b.toString(16).padStart(2, '0')).join('');
  }

  // unpack reads the header and the files after it, each checked against
  // its size and SHA-256.
  async function unpack(packed) {
    if (packed.length < 4) throw new Failure('decrypt');
    const length = new DataView(packed.buffer, packed.byteOffset, packed.byteLength).getUint32(0);
    if (4 + length > packed.length) throw new Failure('decrypt');
    let header;
    try {
      header = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(packed.subarray(4, 4 + length)));
    } catch {
      throw new Failure('decrypt');
    }
    if (!header || typeof header !== 'object' || !Number.isInteger(header.format)) throw new Failure('decrypt');
    if (header.format !== 1) throw new Failure('format');
    if (!Array.isArray(header.files) || !header.files.length) throw new Failure('decrypt');
    const files = [];
    const seen = new Set();
    let at = 4 + length;
    for (const item of header.files) {
      if (!item || typeof item !== 'object' || !validPath(item.path) || seen.has(item.path) ||
          typeof item.type !== 'string' || !Number.isSafeInteger(item.size) || item.size < 0 ||
          typeof item.sha256 !== 'string' || !SHA256.test(item.sha256) || at + item.size > packed.length) {
        throw new Failure('decrypt');
      }
      seen.add(item.path);
      const data = packed.slice(at, at + item.size).buffer;
      at += item.size;
      if (hex(await crypto.subtle.digest('SHA-256', data)) !== item.sha256) throw new Failure('decrypt');
      files.push({path: item.path, type: mediaOf(item.type), data});
    }
    if (at !== packed.length || !seen.has(header.entry)) throw new Failure('decrypt');
    return {header, files};
  }

  function showHeader(header) {
    if (typeof header.title === 'string' && header.title) {
      document.title = header.title.slice(0, 200) + ' · shared with Imprint';
    }
    if (typeof header.expires_at === 'number' && Number.isFinite(header.expires_at)) {
      const when = new Date(header.expires_at * 1000);
      expiry.textContent = '· Available until ' +
        when.toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'});
    }
  }

  // forget frames the page origin's bootstrap out of sight to remove what an
  // earlier visit left there: the link is gone, so its files must not stay.
  function forget(origin) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    frame.setAttribute('aria-hidden', 'true');
    frame.tabIndex = -1;
    frame.hidden = true;
    const done = () => {
      window.removeEventListener('message', listen);
      frame.remove();
    };
    const listen = (event) => {
      if (event.origin !== origin || event.source !== frame.contentWindow) return;
      const message = event.data;
      if (!message || typeof message !== 'object') return;
      if (message.type === 'ready') {
        frame.contentWindow.postMessage({type: 'clear'}, origin);
      } else if (message.type === 'cleared' || message.type === 'failed') {
        done();
      }
    };
    window.addEventListener('message', listen);
    setTimeout(done, 15000);
    frame.src = origin + '/';
    document.body.append(frame);
  }

  // skewOf is how far the relay's clock, which the response's Date gives, is
  // ahead of this browser's, so the link expires on time here too.
  function skewOf(response) {
    const date = Date.parse(response.headers.get('Date') || '');
    return Number.isFinite(date) ? date - Date.now() : 0;
  }

  // start frames the page origin and answers its bootstrap: the files once,
  // moved rather than copied, and later only that they were sent. It returns
  // the frame.
  function start(origin, entry, files, title, expires, kind) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    frame.title = title || 'Shared page';
    let waiting = files;
    let opened = false;
    window.addEventListener('message', (event) => {
      if (event.origin !== origin || event.source !== frame.contentWindow) return;
      const message = event.data;
      // The pin tool's messages (imprint: 'pin') are the Comment tool's (comment.js).
      if (!message || typeof message !== 'object' || message.imprint) return;
      if (message.type === 'ready') {
        if (waiting) {
          const transfer = waiting.map((file) => file.data);
          // kind: the bootstrap adds the pin tool to the entry for it (ADR 0417).
          frame.contentWindow.postMessage({type: 'files', entry, files: waiting, expires, kind}, origin, transfer);
          waiting = null;
        } else {
          frame.contentWindow.postMessage({type: 'again'}, origin);
        }
      } else if (message.type === 'opened') {
        opened = true;
      } else if (message.type === 'failed' && !opened) {
        // Before the page opens only the bootstrap runs there.
        show(message.reason === 'service-worker' ? 'browser' : 'frame');
      }
    });
    frame.src = origin + '/';
    stage.replaceChildren(frame);
    return frame;
  }

  async function main() {
    const host = location.hostname;
    const label = host.split('.')[0];
    if (!/^[a-z2-7]{24}$/.test(label)) return show('address');
    const origin = location.protocol + '//' + label + '-p' + host.slice(label.length) +
      (location.port ? ':' + location.port : '');
    const raw = readKey(location.hash);
    if (!raw) return show('key');
    if (!supported()) return show('browser');
    let key;
    try {
      key = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
    } catch {
      return show('browser');
    }
    let response;
    try {
      response = await fetch('/bundle', {cache: 'no-store', credentials: 'omit'});
    } catch {
      return show('failed');
    }
    // Only 410 says the link is over: a 404 comes from one device that lacks
    // the page, and the visitor's other tabs of the link may be showing it.
    if (response.status === 410) forget(origin);
    if (response.status === 410 && response.headers.get('Imprint-Share-Ended') === 'taken-down') {
      return show('takendown');
    }
    if (!response.ok) return show(BY_STATUS[response.status] || 'failed');
    const skew = skewOf(response);
    let bundle;
    try {
      bundle = await unpack(await readBundle(response, key));
    } catch (error) {
      return show(error instanceof Failure ? error.state : 'decrypt');
    }
    if (typeof bundle.header.expires_at !== 'number' || !Number.isFinite(bundle.header.expires_at)) {
      return show('decrypt');
    }
    showHeader(bundle.header);
    const frame = start(origin, bundle.header.entry, bundle.files, bundle.header.title,
      bundle.header.expires_at * 1000 - skew, bundle.header.kind);
    // The Comment tool (comment.js, ADR 0417) works over the frame, with the link's key.
    document.dispatchEvent(new CustomEvent('imprint-page', {
      detail: {frame, origin, link: label, key: raw, header: bundle.header},
    }));
  }

  main();
})();
