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
      'Their devices show this page only while one of them is online. It opens here by itself when one is.'],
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

  // opening shows the first screen again, once a device has answered.
  function opening() {
    const box = document.createElement('div');
    box.className = 'state';
    box.setAttribute('role', 'status');
    const heading = document.createElement('h1');
    heading.textContent = 'Opening the shared page…';
    const body = document.createElement('p');
    body.textContent = 'It is decrypted here, in your browser.';
    box.append(heading, body);
    stage.replaceChildren(box);
    bar = null;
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
  // moved rather than copied, and later only that they were sent. opened is
  // called once the page first opens, with its frame. It returns the frame.
  function start(origin, entry, files, title, expires, kind, opened) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-scripts allow-same-origin');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    frame.title = title || 'Shared page';
    let waiting = files;
    let open = false;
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
        if (!open) opened(frame);
        open = true;
      } else if (message.type === 'failed' && !open) {
        // Before the page opens only the bootstrap runs there.
        show(message.reason === 'service-worker' ? 'browser' : 'frame');
      }
    });
    frame.src = origin + '/';
    stage.replaceChildren(frame);
    return frame;
  }

  // ── Presentations (ADR 0418, docs/public-link-channels.md) ──
  //
  // While the person presents the link, the relay fans their sealed view out
  // at /.imprint/present. The viewer opens it here, with the key no request
  // carries, and hands the events to a replica page on the link's page
  // origin, which replays them with the visitor's own copy of the files.
  // The visitor's copy stays live in its frame behind the replica: Follow
  // off shows it, with a chip saying where the person is.
  const ENDED = {
    stopped: (who) => `${who} stopped presenting.`,
    'link-ended': () => 'The presentation ended with the link.',
    'presenter-gone': (who) => `${who}'s device went offline, so the presentation ended.`,
  };
  // A relay that never opens the channel (one without Presentations) is
  // asked this many times, then left alone.
  const UNANSWERED = 6;
  // Batches kept for a replica still loading, after the key batch.
  const WAITING = 500;
  // Broken channels in a row, with no batch handled between them, after
  // which the visitor stays on their own copy: what breaks every time would
  // otherwise ask the device for a key batch every few seconds.
  const LOSSES = 3;

  // inflates says whether this browser opens raw deflate, as every batch
  // is: Chromium before 103 has DecompressionStream without 'deflate-raw'.
  function inflates() {
    try {
      new DecompressionStream('deflate-raw');
      return true;
    } catch {
      return false;
    }
  }

  function present(origin, linkId, linkKey, page) {
    const P = window.ImprintPresent;
    if (!P || typeof WebSocket !== 'function' || typeof DecompressionStream !== 'function' || !inflates()) return;
    const bar = document.getElementById('present');
    const whoText = document.getElementById('present-who');
    const chapterText = document.getElementById('present-chapter');
    const whereChip = document.getElementById('present-where');
    const followButton = document.getElementById('present-follow');
    const notice = document.getElementById('present-notice');
    const noticeText = document.getElementById('present-notice-text');
    const card = document.getElementById('present-comment');
    const cardBy = document.getElementById('present-comment-by');
    const cardText = document.getElementById('present-comment-text');

    let opener = null;
    let socket = null;
    let retry = null;
    let failures = 0;
    let losses = 0;
    let answered = false;
    let over = false;
    let chain = Promise.resolve();
    let presenting = false;
    let following = true;
    let catching = false;
    let name = '';
    let known = false;
    let chapter = '';
    let where = '';
    const comments = new Map();
    let replica = null;
    let ready = false;
    let waiting = [];
    let readyTimer = null;
    let reloaded = false;

    const someone = () => name || 'The person who shared this';

    function render() {
      const showReplica = presenting && following && replica !== null;
      if (replica) {
        replica.classList.toggle('behind', !showReplica);
        replica.inert = !showReplica;
      }
      page.classList.toggle('behind', showReplica);
      page.inert = showReplica;
      bar.hidden = !presenting;
      if (!presenting) return;
      // Without a replica the visitor is on their own copy, not joining.
      const joining = !known && replica !== null;
      whoText.textContent = catching ? `Catching up with ${someone()}…` : joining ? 'Joining the presentation…' : `${someone()} is presenting`;
      chapterText.textContent = chapter ? `Chapter: ${chapter}` : '';
      whereChip.hidden = following || !where;
      whereChip.textContent = where ? `${someone()} is at ${where}` : '';
      followButton.setAttribute('aria-pressed', String(following));
      followButton.textContent = following ? 'Following' : 'Follow';
    }

    function post(message) {
      if (replica && replica.contentWindow) replica.contentWindow.postMessage(message, origin);
    }

    function openReplica() {
      if (replica) return;
      replica = document.createElement('iframe');
      replica.className = 'replica';
      replica.setAttribute('sandbox', 'allow-scripts allow-same-origin');
      replica.setAttribute('referrerpolicy', 'no-referrer');
      replica.title = 'What the person presenting sees';
      ready = false;
      reloaded = false;
      losses = 0;
      replica.src = origin + '/.imprint/replica';
      stage.append(replica);
      // A visitor whose page origin still runs an older service worker gets
      // the replica once the new one has taken over: load it once more.
      clearTimeout(readyTimer);
      readyTimer = setTimeout(() => {
        if (replica && !ready && !reloaded) {
          reloaded = true;
          replica.src = origin + '/.imprint/replica';
        }
      }, 8000);
    }

    function closeReplica() {
      clearTimeout(readyTimer);
      if (replica) replica.remove();
      replica = null;
      ready = false;
      waiting = [];
    }

    // leave closes a replica that cannot follow here: the visitor keeps
    // their own copy, and Follow tries again.
    function leave() {
      closeReplica();
      following = false;
      catching = false;
      render();
    }

    // forward gives the replica what it draws: the page, the person's name
    // and the Annotations, and the Comments' pins without their text or
    // names, which the viewer shows when a pin is opened.
    function forward(batch) {
      // A replica that failed or was left takes nothing, and asks for nothing.
      if (!replica) return;
      const events = [];
      for (const event of batch.events) {
        if (event.k === 'meta' || event.k === 'rr' || event.k === 'annotation') events.push(event);
        else if (event.k === 'comment') {
          events.push(event.op === 'add'
            ? {k: 'comment', id: event.id, op: 'add', pin: event.pin, label: event.label, author: event.author}
            : {k: 'comment', id: event.id, op: 'hide'});
        }
      }
      const message = {type: 'batch', key: batch.key, events};
      if (ready) {
        post(message);
      } else if (batch.key) {
        waiting = [message];
      } else if (waiting.length && waiting.length < WAITING) {
        waiting.push(message);
      } else if (waiting.length) {
        waiting = [];
        reconnect();
      }
    }

    function handle(result) {
      if (!result) return;
      if (result.lost) {
        waiting = [];
        // Without a replica there is nothing to catch up with.
        if (!replica) return;
        losses += 1;
        if (losses >= LOSSES) {
          leave();
          return;
        }
        catching = true;
        post({type: 'drop', text: `Catching up with ${someone()}…`});
        render();
        reconnect();
        return;
      }
      if (!presenting) begin();
      failures = 0;
      losses = 0;
      catching = false;
      if (result.key) comments.clear();
      for (const event of result.events) {
        switch (event.k) {
          case 'meta':
            name = event.name;
            known = true;
            break;
          case 'where':
            where = event.heading;
            break;
          case 'chapter':
            chapter = event.title;
            break;
          case 'comment':
            if (event.op === 'add') comments.set(event.id, event);
            else comments.delete(event.id);
            break;
          case 'end':
            finish(event.reason);
            return;
          default:
            break;
        }
      }
      forward(result);
      render();
    }

    function begin() {
      if (presenting) return;
      presenting = true;
      following = true;
      catching = false;
      name = '';
      known = false;
      chapter = '';
      where = '';
      comments.clear();
      notice.hidden = true;
      card.hidden = true;
      openReplica();
      render();
    }

    function finish(reason) {
      opener.reset();
      // A link that ended has no next Presentation to wait for.
      if (reason === 'link-ended') {
        over = true;
        clearTimeout(retry);
        const ws = socket;
        socket = null;
        if (ws) ws.close(1000);
      }
      if (!presenting) return;
      presenting = false;
      closeReplica();
      comments.clear();
      card.hidden = true;
      const said = (ENDED[reason] || ENDED.stopped)(someone());
      noticeText.textContent = `${said} You're on your own copy of the page.`;
      notice.hidden = false;
      render();
    }

    function receive(text) {
      let message;
      try {
        message = JSON.parse(text);
      } catch {
        return;
      }
      if (!message || typeof message !== 'object') return;
      answered = true;
      if (message.type === 'state') {
        // In order with the frames and the end before it: the relay sends
        // end, then state false, while a batch may still be being opened.
        if (typeof message.presenting === 'boolean') {
          chain = chain.then(() => (message.presenting ? begin() : finish(null)));
        }
      } else if (message.type === 'frame') {
        chain = chain.then(() => opener.take(message)).then(handle, () => {});
      } else if (message.type === 'end') {
        chain = chain.then(() => finish(typeof message.reason === 'string' ? message.reason : 'stopped'));
      }
    }

    function connect() {
      retry = null;
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
      let ws;
      try {
        ws = new WebSocket(`${scheme}//${location.host}/.imprint/present`);
      } catch {
        later(false);
        return;
      }
      socket = ws;
      opener.reset();
      ws.addEventListener('message', (event) => {
        if (socket === ws && typeof event.data === 'string') receive(event.data);
      });
      ws.addEventListener('close', (event) => {
        if (socket !== ws) return;
        socket = null;
        opener.reset();
        // 1012: the relay restarts; 1013: this visitor fell a queue behind.
        // Both come back to a fresh key batch.
        later(event.code === 1012 || event.code === 1013);
      });
    }

    function later(soon) {
      clearTimeout(retry);
      if (over) return;
      failures += 1;
      if (!answered && failures >= UNANSWERED) return;
      const wait = soon ? 500 * Math.min(failures, 8) : Math.min(60000, 1000 * 2 ** Math.min(failures, 6));
      retry = setTimeout(connect, wait + Math.random() * wait);
    }

    // reconnect asks for a fresh key batch: the relay asks the device for
    // one when a visitor joins.
    function reconnect() {
      const ws = socket;
      socket = null;
      if (ws) ws.close(1000);
      later(true);
    }

    window.addEventListener('message', (event) => {
      if (!replica || event.origin !== origin || event.source !== replica.contentWindow) return;
      const message = event.data;
      if (!message || typeof message !== 'object') return;
      if (message.type === 'ready') {
        ready = true;
        clearTimeout(readyTimer);
        const queued = waiting;
        waiting = [];
        queued.forEach(post);
      } else if (message.type === 'failed') {
        // The replica cannot run here: the visitor keeps their own copy.
        leave();
      } else if (message.type === 'open' && typeof message.id === 'string') {
        const comment = comments.get(message.id);
        if (!comment) return;
        cardBy.textContent = `${comment.label} · ${comment.author === 'person' ? someone() : comment.name || 'A visitor'}`;
        cardText.textContent = comment.text;
        card.hidden = false;
      }
    });

    followButton.addEventListener('click', () => {
      following = !following;
      // A replica closed since needs a key batch to start from.
      if (following && !replica) {
        openReplica();
        reconnect();
      }
      render();
    });
    document.getElementById('present-notice-close').addEventListener('click', () => {
      notice.hidden = true;
    });
    document.getElementById('present-comment-close').addEventListener('click', () => {
      card.hidden = true;
    });

    P.presentKey(linkKey).then((key) => {
      opener = new P.Opener(key, linkId);
      connect();
    }, () => {});
  }

  // How long the offline screen waits between asks, about: tests set
  // self.__imprintShareRetry to a shorter one before the viewer runs.
  const OFFLINE_RETRY = 30000;
  const OFFLINE_LIMIT = 7 * 24 * 60 * 60 * 1000;

  async function fetchBundle() {
    try {
      return await fetch('/bundle', {cache: 'no-store', credentials: 'omit'});
    } catch {
      return null;
    }
  }

  // pause waits about the retry time, with jitter so visitors of a link do
  // not ask together, and while the tab is hidden, until it shows again.
  async function pause() {
    const base = Number(self.__imprintShareRetry) >= 200 ? Number(self.__imprintShareRetry) : OFFLINE_RETRY;
    await new Promise((done) => setTimeout(done, base * (0.75 + Math.random() * 0.5)));
    while (document.hidden) {
      await new Promise((done) => document.addEventListener('visibilitychange', done, {once: true}));
    }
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
    let response = await fetchBundle();
    if (!response) return show('failed');
    // While no device of the person is online, ask again now and then: a
    // device that comes back announces its links within seconds. A link
    // lives 7 days at most, so a visit waits no longer than that.
    const since = Date.now();
    let waited = false;
    while (response === null || response.status === 503) {
      if (response) {
        // Once: a screen reader reads a new alert out again.
        if (!waited) show('offline');
        waited = true;
        if (response.body) response.body.cancel().catch(() => {});
      }
      if (Date.now() - since > OFFLINE_LIMIT) return;
      await pause();
      response = await fetchBundle();
    }
    if (waited) opening();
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
      bundle.header.expires_at * 1000 - skew, bundle.header.kind, (opened) => present(origin, label, raw, opened));
    // The Comment tool (comment.js, ADR 0417) works over the frame, with the link's key.
    document.dispatchEvent(new CustomEvent('imprint-page', {
      detail: {frame, origin, link: label, key: raw, header: bundle.header},
    }));
  }

  main();
})();
