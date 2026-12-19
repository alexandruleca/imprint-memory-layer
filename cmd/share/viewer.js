'use strict';
// The viewer of a Public link (ADR 0412). It fetches the link's bundle from
// the relay, decrypts it here with the key in the address's fragment, which
// no request carries, checks every file against the bundle's header, and
// hands the files to the link's page origin, https://<id>-p.<share host>/,
// in a sandboxed frame. That origin is not this one, so the page cannot reach
// this page, its banner or its key.
(() => {
  // The standalone build supplies ExternalViewer from address.mjs.
  const external = typeof ExternalViewer !== 'undefined';
  const pagePath = external ? ExternalViewer.path + 'bootstrap.html' : '/';
  const replicaPath = external ? ExternalViewer.path + 'replica' : '/.imprint/replica';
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
    format: ['This page needs a newer viewer', 'It was shared by a newer release of Istaryo than this relay serves.'],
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
      document.title = header.title.slice(0, 200) + ' · shared with Istaryo';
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
    frame.src = origin + pagePath;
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
          // kind: the bootstrap adds the pin tool to the entry for it (ADR 0417),
          // and to the other HTML pages for presence (ADR 0425).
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
    frame.src = origin + pagePath;
    stage.replaceChildren(frame);
    return frame;
  }

  // The deck script runs on the page origin. Only slide identifiers and
  // positions cross the frame boundary. The viewer owns its controls.
  function slideControls(origin, page) {
    const nav = document.getElementById('slides');
    const prev = document.getElementById('slide-prev');
    const next = document.getElementById('slide-next');
    const count = document.getElementById('slide-count');
    let ids = [];
    let index = 0;
    let following = null;
    let covered = false;
    const send = (message) => page.contentWindow?.postMessage({imprint: 'deck', v: 1, ...message}, origin);

    function show() {
      nav.hidden = covered || !ids.length;
      if (nav.hidden) return;
      const target = following && ids.includes(following);
      if (target && ids[index] !== following) send({type: 'go', id: following});
      prev.disabled = !!target || index === 0;
      next.disabled = !!target || index === ids.length - 1;
      const text = (index + 1) + ' / ' + ids.length;
      if (count.textContent !== text) count.textContent = text;
    }

    function step(delta) {
      if (!(delta < 0 ? prev : next).disabled) send({type: 'go', index: index + delta});
    }
    prev.addEventListener('click', () => step(-1));
    next.addEventListener('click', () => step(1));
    window.addEventListener('message', (event) => {
      if (event.source !== page.contentWindow || event.origin !== origin) return;
      const data = event.data;
      if (!data || data.imprint !== 'deck' || data.v !== 1) return;
      if (data.type === 'step' && (data.delta === -1 || data.delta === 1)) return step(data.delta);
      if (!Number.isInteger(data.index) || data.index < 0) return;
      if (data.type === 'ready') {
        if (!Array.isArray(data.slides) || !data.slides[data.index]) return;
        const list = data.slides.map((s) => s?.id);
        if (!list.every((id) => typeof id === 'string' && /^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(id))) return;
        ids = list;
      } else if (data.type !== 'slide' || !data.id || ids[data.index] !== data.id) return;
      index = data.index;
      show();
    });
    page.addEventListener('load', () => {
      ids = [];
      show();
      send({type: 'hello', seq: 1});
    });
    send({type: 'hello', seq: 1});
    return (slide, replica) => {
      if (following === slide && covered === replica) return;
      following = slide;
      covered = replica;
      show();
    };
  }

  // ── Presentations (ADR 0418, docs/public-link-channels.md) ──
  //
  // While the person presents the link, the relay fans their sealed view out
  // at /.imprint/present. The viewer opens it here, with the key no request
  // carries. A visitor who follows sees their own live copy of the page at
  // their own size, kept on the person's page and at the person's place,
  // with the person's pointer, Annotations and Comment pins drawn over it in
  // this page's layer (ADR 0426). The events also go to a replica page on
  // the link's page origin, which replays the person's window exactly with
  // the visitor's own copy of the files: the Exact view, shown on the
  // visitor's choice or when their copy cannot show the person's page. Follow
  // off shows the copy alone, with a chip saying where the person is.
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

  // ── Presence (ADR 0425, docs/public-link-channels.md "Presence") ──
  //
  // During a Presentation the visitor shares their name, pointer and pings
  // with the person and every other visitor: sealed under the presence key
  // on the same socket, to the person's device, which sends everyone's back
  // inside its sealed pieces. Their pointer comes from the replica while
  // following, else from the pin tool in their own copy; others' pointers,
  // names and pings are drawn in this page's own layer above both frames,
  // which share the Artifact's origin: what goes into those frames to find
  // where a spot is carries no name.

  // The Comment tool's store (comment.js), read for the name it keeps.
  const COMMENTS = 'imprint-comments';
  // This tab's choices for Presentations: name, asked, hidden, others, and
  // exact, the Exact view (ADR 0426).
  const CHOICES = 'imprint-presence';
  const NAME_CHARS = 60;
  const HELLO_EVERY = 10000;
  const PING_SHOWN = 3000;
  // How long a page of the visitor's own copy has to answer the pin tool's hello.
  const PIN_WAIT = 1500;
  // The person's place and pointer show at the pace they were made, this
  // long behind (present.js paced): the dashboard posts every 250 ms.
  const SPREAD = 250;

  function commentName() {
    try {
      const kept = JSON.parse(localStorage.getItem(COMMENTS) || 'null');
      return kept && typeof kept.name === 'string' ? kept.name.slice(0, NAME_CHARS) : '';
    } catch {
      return '';
    }
  }

  function loadChoices() {
    try {
      const found = JSON.parse(sessionStorage.getItem(CHOICES) || 'null');
      if (found && typeof found === 'object') {
        return {name: typeof found.name === 'string' ? found.name.slice(0, NAME_CHARS) : '', asked: found.asked === true,
          hidden: found.hidden === true, others: found.others !== false, exact: found.exact === true};
      }
    } catch {
      // storage off: this visit keeps them in memory
    }
    return {name: '', asked: false, hidden: false, others: true, exact: false};
  }

  function cleanName(text) {
    return String(text).replace(/\s+/g, ' ').replace(/[\u0000-\u001f\u007f-\u009f]/g, '').trim().slice(0, NAME_CHARS);
  }

  // A spot a frame reports, rebuilt: an element or a point, never a passage.
  function spotOf(P, value) {
    if (!value || (value.type !== 'element' && value.type !== 'point') || !P.validPin(value)) return null;
    return value.type === 'element' ? {type: 'element', path: value.path, x: value.x, y: value.y}
      : {type: 'point', x: value.x, y: value.y};
  }

  function viewOf(value) {
    const ok = (n) => typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 100000;
    return value && ok(value.x) && ok(value.y) ? {x: value.x, y: value.y} : null;
  }

  // copy is what the visitor's own copy holds (present.js copyPage): its
  // entry, its Version's id, its HTML pages and every path; null for a Demo,
  // whose pages carry no pin tool.
  function present(origin, linkId, linkKey, page, kind, copy, endpoint) {
    const canvas = copy?.canvas;
    let canvasView = null;
    const deck = kind === 'deck' ? slideControls(origin, page) : null;
    const P = window.ImprintPresent;
    if (!P || typeof WebSocket !== 'function' || typeof DecompressionStream !== 'function' || !inflates()) return;
    const bar = document.getElementById('present');
    const whoText = document.getElementById('present-who');
    const chapterText = document.getElementById('present-chapter');
    const whereChip = document.getElementById('present-where');
    const followButton = document.getElementById('present-follow');
    const exactButton = document.getElementById('present-exact');
    const exactNote = document.getElementById('present-exact-note');
    const notice = document.getElementById('present-notice');
    const noticeText = document.getElementById('present-notice-text');
    const card = document.getElementById('present-comment');
    const cardBy = document.getElementById('present-comment-by');
    const cardText = document.getElementById('present-comment-text');
    const pingButton = document.getElementById('present-ping');
    const peopleButton = document.getElementById('present-people');
    const strip = document.getElementById('presence');
    const ask = document.getElementById('presence-ask');
    const nameInput = document.getElementById('presence-name');
    const said = document.getElementById('presence-said');
    const renameButton = document.getElementById('presence-rename');
    const hideBox = document.getElementById('presence-hide');
    const othersBox = document.getElementById('presence-others');
    const list = document.getElementById('present-list');
    const askFollow = document.getElementById('present-ask');
    const askText = document.getElementById('present-ask-text');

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
    let personSlide = null;
    let where = '';
    const comments = new Map();
    let replica = null;
    let ready = false;
    let waiting = [];
    let readyTimer = null;
    let reloaded = false;

    // Presence: this visitor's number on the current socket (the relay's
    // welcome), what they share, and everyone the device says is here.
    const files = copy ? copy.files : new Set();
    const choices = loadChoices();
    const outbox = new P.Outbox();
    let sealKey = null;
    let me = null;
    // This tab's earlier numbers, from sockets since closed: the device may
    // list them, and echo their pointer, until its next key batch, and they
    // are never drawn or listed as someone else.
    const former = new Set();
    let pumpTimer = null;
    let sealing = Promise.resolve();
    let helloTimer = null;
    let touch = false;
    let personPage = null;
    // The presented Version's id, from meta, and where the person is and
    // points on their page, as spots of content, and their Annotations
    // there (ADR 0426).
    let personVersion = null;
    let personPlace = null;
    let personPointer = null;
    const marks = new Map();
    // Moves made stale by a key batch or a new Presentation are not shown.
    let epoch = 0;
    // The page of the visitor's own copy shown now (its path), as the pin
    // tool there says it; the page of the copy being opened to follow the
    // person; and the pages that answered no pin tool, which cannot follow.
    let ownFile = null;
    let navigating = null;
    const noTool = new Set();
    // A page of the copy is opening, whose pin tool has yet to answer: the
    // entry, at first. And the person's place, to put at the top once the
    // pin tool there answers.
    let pinWaiting = true;
    let placePending = false;
    // The page put in noTool when its pin tool did not answer in time, until
    // it answers late or another page opens.
    let gaveUp = null;
    // The person's place last put at the top of the copy (its key), and
    // whether the pin tool holds a place there now: a key batch, which comes
    // whenever anyone joins, moves the copy only when the person moved, or
    // on the first since the Presentation began or this visitor asked for
    // one (fresh).
    let applied = '';
    let holding = false;
    let fresh = true;
    let ownHeading = '';
    let pinReady = false;
    let pinSeq = 0;
    let pinTimer = null;
    let armed = false;
    let layout = null;
    let pingCount = 0;
    const roster = new Map();
    const pointers = new Map();
    const pings = new Map();

    const someone = () => name || 'The person who shared this';

    // forgetMe ends this tab's number with its socket: from now on it is a
    // former self, neither drawn nor listed.
    function forgetMe() {
      if (me === null) return;
      former.add(me);
      pointers.delete(me);
      me = null;
      render();
      redraw();
    }

    // ── The visitor's view (ADR 0426) ──

    // own is the page of the Version the visitor's own copy shows: the
    // person's page when the copy shows it by the view it carries in its
    // place (copyPage), so both name it alike; null when unknown.
    function own() {
      if (ownFile === null) return null;
      return personPage !== null && ownFile !== personPage && P.copyPage(personPage, personVersion, copy) === ownFile
        ? personPage : ownFile;
    }

    // target is the page of the copy that shows the person's, or null.
    const target = () => (personPage === null ? null : P.copyPage(personPage, personVersion, copy));

    // unfollowable: the copy cannot show the person's page (another
    // Version, a page it lacks, a page where no pin tool answered, a meta
    // that names no page). Until the first meta the visitor joins on their
    // copy.
    function unfollowable() {
      if (canvas) return false;
      if (personPage === null) return known;
      const found = target();
      return found === null || noTool.has(found);
    }

    // view is the frame a visitor sees: the replica while they follow in
    // the Exact view, chosen or because their copy cannot follow; their own
    // copy otherwise.
    function view() {
      return presenting && following && replica !== null && (choices.exact || unfollowable()) ? 'replica' : 'copy';
    }

    // keepUp keeps the visitor's own copy, while they follow in it, on the
    // person's page, opening that page when the copy shows another, and asks
    // the pin tool there to put the person's place at the top of the view.
    function keepUp(smooth) {
      if (canvas) return;
      if (!presenting || !following || view() !== 'copy' || unfollowable()) return;
      const found = target();
      if (found === null) return;
      if (ownFile !== found) {
        // Which page the copy shows is not known yet: its pin tool says so soon, and the page is kept if it is the person's.
        if (ownFile === null && (pinWaiting || pinReady)) return;
        if (navigating !== found) navigate(found);
        return;
      }
      if (!personPlace || personPlace.page !== personPage) return;
      applied = placeKey(personPlace);
      placePending = !pinReady;
      if (!pinReady) return;
      holding = true;
      tellPin({type: 'top', pin: personPlace.spot, smooth});
    }

    const placeKey = (at) => (at ? JSON.stringify([at.page, at.spot.type, at.spot.path, at.spot.x, at.spot.y]) : '');

    // placeMoved: the person's place is not the one last put at the top of
    // the copy, so the person moved since.
    const placeMoved = () => !!personPlace && placeKey(personPlace) !== applied;

    // letGo ends the pin tool's hold of the person's place once the copy no
    // longer follows (Follow off, the Exact view, the end), so a page that
    // changes its layout later does not move the visitor's view.
    function letGo() {
      if (!holding) return;
      holding = false;
      tellPin({type: 'top', pin: null, smooth: false});
    }

    function navigate(path) {
      navigating = path;
      try {
        page.contentWindow.location.replace(origin + '/' + path.split('/').map(encodeURIComponent).join('/'));
      } catch {
        navigating = null;
      }
    }

    function render() {
      const showReplica = view() === 'replica';
      if (canvas) canvas.follow(presenting && following && personVersion === copy.version ? canvasView : null);
      if (deck) deck(presenting && following && target() === copy.entry ? personSlide : null, showReplica);
      if (replica) {
        replica.classList.toggle('behind', !showReplica);
        replica.inert = !showReplica;
      }
      page.classList.toggle('behind', showReplica);
      page.inert = showReplica;
      bar.hidden = !presenting;
      strip.hidden = !presenting;
      if (!presenting) {
        list.hidden = true;
        askFollow.hidden = true;
        return;
      }
      // Without a replica, and not following, the visitor is on their own copy, not joining.
      const joining = !known && (replica !== null || following);
      whoText.textContent = catching ? `Catching up with ${someone()}…` : joining ? 'Joining the presentation…' : `${someone()} is presenting`;
      chapterText.textContent = chapter ? `Chapter: ${chapter}` : '';
      whereChip.hidden = following || !where;
      whereChip.textContent = where ? `${someone()} is at ${where}` : '';
      followButton.setAttribute('aria-pressed', String(following));
      followButton.textContent = following ? 'Following' : 'Follow';
      if (following) askFollow.hidden = true;
      // The Exact view is a choice while following; a page the copy cannot show is followed in it, with a note.
      const forced = following && unfollowable();
      exactButton.hidden = !!canvas || !following || forced;
      exactButton.setAttribute('aria-pressed', String(showReplica));
      exactNote.hidden = !forced;
      exactNote.textContent = forced ? `Exact view: your copy cannot show the page ${someone()} shows.` : '';
      pingButton.hidden = view() !== 'copy' || !pinReady;
      pingButton.setAttribute('aria-pressed', String(armed));
      renderPresence();
    }

    // ── What the visitor shares ──

    function saveChoices() {
      try {
        sessionStorage.setItem(CHOICES, JSON.stringify(choices));
      } catch {
        // as loadChoices
      }
    }

    function renderPresence() {
      // As the device names this visitor (Visitor N without a name), once it has.
      const listed = me !== null && roster.get(me);
      const appear = listed ? listed.name : choices.name;
      const shown = appear ? `You appear as ${appear}.` : '';
      const seen = choices.hidden ? `Your name is visible to ${someone()} and everyone watching; your pointer is hidden.`
        : `Your name and pointer are visible to ${someone()} and everyone watching.`;
      said.textContent = shown ? `${shown} ${seen}` : seen;
      ask.hidden = choices.asked;
      renameButton.hidden = !choices.asked;
      hideBox.checked = choices.hidden;
      othersBox.checked = choices.others;
      const count = inRoster().length;
      peopleButton.textContent = count ? `People (${count})` : 'People';
      renderList();
    }

    // inRoster is who the device lists, without this tab's former numbers.
    function inRoster() {
      return [...roster.entries()].filter(([id]) => !former.has(id));
    }

    function renderList() {
      const items = inRoster().map(([id, who]) => {
        const item = document.createElement('li');
        item.dataset.visitor = String(id);
        item.style.setProperty('--c', P.colourOf(id));
        const dot = document.createElement('span');
        dot.className = 'dot';
        const label = document.createElement('span');
        label.className = 'name';
        label.textContent = who.name + (id === me ? ' (you)' : '');
        const state = document.createElement('span');
        state.className = 'doing';
        state.textContent = who.following ? 'following' : 'looking around';
        item.append(dot, label, state);
        return item;
      });
      list.replaceChildren(...items);
      if (!items.length) {
        const none = document.createElement('li');
        none.textContent = 'No one else has joined yet.';
        list.append(none);
      }
    }

    function canSend() {
      return presenting && sealKey !== null && me !== null && socket !== null && socket.readyState === WebSocket.OPEN;
    }

    // share queues a message for the device, cut to fit the relay's 1 KiB;
    // false when it does not go (a ping too soon, a pointer that did not move).
    function share(message) {
      const fitted = P.fitPresence(message);
      if (!fitted || !canSend() || !outbox.put(fitted)) return false;
      pump();
      return true;
    }

    function pump() {
      clearTimeout(pumpTimer);
      pumpTimer = null;
      for (;;) {
        if (!canSend()) return;
        const step = outbox.next(socket);
        if (!step) return;
        if (step.message === undefined) {
          pumpTimer = setTimeout(pump, Math.max(10, step.wait));
          return;
        }
        const ws = socket;
        const message = step.message;
        sealing = sealing.then(() => P.sealPresence(sealKey, linkId, message)).then((data) => {
          if (socket === ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type: 'presence', data}));
        }).catch(() => {});
      }
    }

    let helloAt = 0;
    function hello() {
      if (share({k: 'hello', name: choices.name, following, hidden: choices.hidden, touch})) helloAt = Date.now();
    }

    // A tab hidden for minutes gets its timers run about once a minute,
    // which would miss the device's 30 seconds: what the socket brings
    // still wakes it, and so does being shown again.
    function helloIfDue() {
      if (helloTimer !== null && Date.now() - helloAt >= HELLO_EVERY) hello();
    }
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && helloTimer !== null) hello();
    });

    // sayWhere tells where the visitor is in their own copy, when it changed.
    let whereShared = '';
    function sayWhere() {
      if (following || own() === null) return;
      const message = {k: 'where', page: own(), heading: ownHeading};
      const now = JSON.stringify(message);
      if (now !== whereShared && share(message)) whereShared = now;
    }

    function leftPage() {
      share({k: 'pointer', at: null});
    }

    // joined starts sharing on a socket the relay welcomed, while presenting.
    function joined() {
      outbox.clear();
      whereShared = '';
      clearInterval(helloTimer);
      helloTimer = null;
      redraw();
      if (!canSend()) return;
      hello();
      sayWhere();
      helloTimer = setInterval(hello, HELLO_EVERY);
    }

    function setTouch(on) {
      if (touch === on) return;
      touch = on;
      if (on) leftPage();
      hello();
    }

    // tell gives the pin tool in the visitor's own copy a message.
    function tellPin(message) {
      if (page.contentWindow) page.contentWindow.postMessage({imprint: 'pin', v: 1, ...message}, origin);
    }

    // track asks the frame the visitor sees for their pointer, and the other
    // to stop: the replica in the Exact view, their own copy otherwise.
    function track() {
      const replicaOn = view() === 'replica' && ready;
      post({type: 'track', on: replicaOn, kind: kind || 'page', limit: P.pathLimit(personPage || '')});
      const ownOn = presenting && view() === 'copy' && pinReady;
      tellPin({type: 'track', on: ownOn, limit: P.pathLimit(own() || '')});
      if (!ownOn && armed) setArmed(false);
      if (!presenting || !following || view() !== 'copy') letGo();
    }

    function setArmed(on) {
      armed = on && view() === 'copy' && pinReady;
      tellPin({type: 'arm', on: armed});
      pingButton.setAttribute('aria-pressed', String(armed));
    }

    // pageOf is the Version's path of an address's path in the visitor's
    // own copy, or null for none of its files.
    function pageOf(path) {
      if (typeof path !== 'string' || !path.startsWith('/') || path.length > 2048) return null;
      let decoded;
      try {
        decoded = decodeURIComponent(path.slice(1));
      } catch {
        return null;
      }
      return files.has(decoded) && decoded.length <= 512 ? decoded : null;
    }

    // From the replica, which shares the page's origin: the visitor's
    // pointer on the replayed page, rebuilt field by field.
    function fromReplica(message) {
      if (message.type === 'layout') {
        const value = message.layout;
        const ok = (n) => typeof n === 'number' && Number.isFinite(n);
        layout = value && ok(value.left) && ok(value.top) && ok(value.width) && ok(value.height) && ok(value.scale) &&
          value.width > 0 && value.height > 0 && value.scale > 0
          ? {left: value.left, top: value.top, width: value.width, height: value.height, scale: value.scale} : null;
        redraw();
      } else if (message.type === 'touch') {
        setTouch(true);
      } else if (message.type === 'pointer' || message.type === 'ping') {
        if (view() !== 'replica' || personPage === null) return;
        let at = null;
        if (message.type === 'ping' || message.at !== null) {
          const spot = message.at && spotOf(P, message.at.spot);
          const seen = message.at && viewOf(message.at.view);
          if (!spot || !seen) return;
          at = {page: personPage, spot, view: seen};
        }
        pointed(message.type, at);
      } else if (message.type === 'located') {
        located('replica', message);
      }
    }

    // From the pin tool in the visitor's own copy (imprint/artifacts/pin.js).
    function fromPin(message) {
      if (message.type === 'ready') {
        pinReady = true;
        pinWaiting = false;
        clearTimeout(pinTimer);
        // The page given up on answers after all (no other page opened since): it can be followed.
        if (gaveUp !== null) {
          noTool.delete(gaveUp);
          gaveUp = null;
        }
        track();
        render();
        redraw();
        if (placePending) keepUp(false);
      } else if (message.type === 'where') {
        const found = pageOf(message.path);
        const heading = typeof message.heading === 'string' ? message.heading.slice(0, 200) : '';
        if (found === null) return;
        const was = ownFile;
        const moved = found !== ownFile;
        // A page whose pin tool answers was given up on too soon.
        const freed = noTool.delete(found);
        if (gaveUp === found) gaveUp = null;
        ownFile = found;
        ownHeading = heading;
        if (moved || freed) track();
        sayWhere();
        // The page opened to follow the person, or the first known: the person's place goes to its top. A page
        // the visitor opened themselves stays theirs until the person moves.
        if (moved && (navigating === found || was === null)) {
          if (navigating === found) navigating = null;
          keepUp(false);
        }
        render();
        redraw();
      } else if (message.type === 'touch') {
        setTouch(true);
      } else if (message.type === 'pointer' || message.type === 'ping') {
        if (view() !== 'copy' || own() === null) return;
        let at = null;
        if (message.type === 'ping' || message.pin !== null) {
          const spot = spotOf(P, message.pin);
          if (!spot) return;
          at = {page: own(), spot};
        }
        if (message.type === 'ping') setArmed(false);
        pointed(message.type, at);
      } else if (message.type === 'located') {
        located('page', message);
      }
    }

    // pointed shares the visitor's pointer (at null: it left the page), or
    // a ping, which shows here at once as the others see it.
    function pointed(type, at) {
      if (type === 'ping') {
        if (share({k: 'ping', at})) showPing(me, at);
        return;
      }
      // A pointer that moves is no touch screen's.
      if (at !== null) setTouch(false);
      if (!choices.hidden && !touch) share({k: 'pointer', at});
    }

    // ── What the others share: drawn in this page's layer ──

    const layer = document.createElement('div');
    layer.className = 'presence-layer';
    stage.append(layer);
    const nodes = new Map();
    // Where spots are in a frame, from its last "located": key → {frame, spot, at}.
    const spots = new Map();
    let locating = null;
    let locateSeq = 0;
    let locateTimer = null;
    let lastLocated = 0;
    let drawQueued = false;

    function showPing(id, at) {
      if (id === null) return;
      pingCount += 1;
      pings.set('g' + pingCount, {id, at, until: performance.now() + PING_SHOWN});
      setTimeout(redraw, PING_SHOWN + 20);
      redraw();
    }

    function redraw() {
      if (drawQueued) return;
      drawQueued = true;
      requestAnimationFrame(() => {
        drawQueued = false;
        draw();
      });
    }

    const followsOf = (id) => (id === me ? following : !!(roster.get(id) || {}).following);
    const nameOf = (id) => (id === me ? 'You' : (roster.get(id) || {name: ''}).name || 'A visitor');

    // What is drawn now: others' pointers (unless switched off) and every
    // ping still showing, each placed by the person's view or by its spot.
    function wanted() {
      const now = performance.now();
      const items = [];
      if (choices.others) {
        for (const [id, at] of pointers) {
          if (id !== me && !former.has(id) && at) items.push({key: 'p' + id, id, at, ping: false});
        }
      }
      for (const [key, item] of pings) {
        if (item.until <= now) pings.delete(key);
        else items.push({key, id: item.id, at: item.at, ping: true});
      }
      return items;
    }

    function draw() {
      if (!presenting) {
        nodes.forEach((node) => node.remove());
        nodes.clear();
        return;
      }
      // The frame the visitor sees: the replica in the Exact view, their own copy otherwise.
      const onReplica = view() === 'replica';
      const frame = onReplica ? replica : page;
      const seen = onReplica ? personPage : own();
      const base = layer.getBoundingClientRect();
      const box = frame.getBoundingClientRect();
      const dx = box.left - base.left;
      const dy = box.top - base.top;
      // The person's window in the replica, or the visitor's own frame.
      const bounds = onReplica
        ? layout && {left: dx + layout.left, top: dy + layout.top, width: layout.width, height: layout.height}
        : {left: dx, top: dy, width: box.width, height: box.height};
      const which = onReplica ? 'replica' : 'page';
      const queries = [];
      const keep = new Set();
      for (const item of wanted()) {
        let point = null;
        let by = 'spot';
        if (onReplica && layout && item.at.view && item.at.page === personPage && followsOf(item.id)) {
          by = 'view';
          point = {x: bounds.left + item.at.view.x * layout.scale, y: bounds.top + item.at.view.y * layout.scale};
        } else if (seen !== null && item.at.page === seen) {
          // Where the frame last found it, until it finds the new spot: a
          // pointer that moved glides there rather than blinks.
          const known = spots.get(item.key);
          if (known && known.frame === which && known.at) point = {x: dx + known.at.x, y: dy + known.at.y};
          queries.push({key: item.key, spot: item.at.spot});
        }
        if (!point || !bounds) continue;
        const placed = P.edgeOf(point, bounds);
        keep.add(item.key);
        place(item, placed, by);
      }
      // What the person shows, while the visitor follows in their own copy on the person's page (ADR 0426).
      if (!onReplica && following && personPage !== null && seen === personPage && bounds) {
        drawShown({dx, dy, bounds, which, queries, keep});
      }
      for (const [key, node] of nodes) {
        if (!keep.has(key)) {
          node.remove();
          nodes.delete(key);
        }
      }
      for (const key of [...spots.keys()]) {
        if (!queries.some((item) => item.key === key)) spots.delete(key);
      }
      locate(which, queries);
    }

    function place(item, placed, by) {
      let node = nodes.get(item.key);
      if (!node) {
        node = document.createElement('div');
        node.className = item.ping ? 'ping' : 'pointer';
        // Only the Comments' pins drawn here are for screen readers too.
        node.setAttribute('aria-hidden', 'true');
        if (item.ping) {
          const ring = document.createElement('span');
          ring.className = 'ring';
          node.append(ring);
        } else {
          const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
          svg.setAttribute('viewBox', '0 0 18 18');
          const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
          path.setAttribute('d', 'M2 1.5 L2 15 L5.6 11.6 L8.2 17 L10.6 15.9 L8.1 10.7 L13 10.7 Z');
          svg.append(path);
          node.append(svg);
        }
        const tag = document.createElement('span');
        tag.className = 'tag';
        node.append(tag);
        node.style.transform = `translate(${placed.x}px, ${placed.y}px)`;
        nodes.set(item.key, node);
        layer.append(node);
      }
      node.dataset.visitor = String(item.id);
      node.dataset.by = by;
      node.dataset.edge = placed.edge || '';
      node.classList.toggle('edge', !!placed.edge);
      node.style.setProperty('--c', P.colourOf(item.id));
      node.style.transform = `translate(${placed.x}px, ${placed.y}px)`;
      node.querySelector('.tag').textContent = nameOf(item.id);
    }

    // ── What the person shows, over the visitor's own copy (ADR 0426) ──
    //
    // The person's pointer, with their name and the presenting badge, their
    // Annotations and the Comments' pins, each where its spot is in the copy
    // shown, as its pin tool finds it: drawn in this page's layer, never in
    // the page, whose scripts could read them.

    function drawShown({dx, dy, bounds, which, queries, keep}) {
      // Where the copy last found a spot, asking again for it.
      const found = (key, spot) => {
        queries.push({key, spot});
        const known = spots.get(key);
        return known && known.frame === which && known.at ? known.at : null;
      };
      const shift = (point) => ({x: dx + point.x, y: dy + point.y});
      if (personPointer && personPointer.page === personPage) {
        const point = found('m:person', personPointer.spot);
        if (point) {
          keep.add('m:person');
          placePerson(P.edgeOf(shift(point), bounds));
        }
      }
      for (const mark of marks.values()) {
        const key = 'm:a:' + mark.id;
        const from = found(key, mark.pin);
        const to = mark.shape === 'arrow' ? found(key + ':to', mark.to) : null;
        if (!from || (mark.shape === 'arrow' && !to)) continue;
        keep.add(key);
        if (mark.shape === 'arrow') keep.add(key + ':text');
        placeMark(key, mark, from, to, dx, dy);
      }
      for (const comment of comments.values()) {
        const key = 'm:c:' + comment.id;
        const point = found(key, comment.pin);
        if (!point) continue;
        keep.add(key);
        placePin(key, comment, shift(point));
      }
    }

    function made(key, tag, className) {
      let node = nodes.get(key);
      if (!node) {
        node = tag === 'svg' ? document.createElementNS('http://www.w3.org/2000/svg', 'svg') : document.createElement(tag);
        node.setAttribute('class', className);
        if (tag !== 'button') node.setAttribute('aria-hidden', 'true');
        nodes.set(key, node);
        layer.append(node);
      }
      return node;
    }

    function arrowHead(svg) {
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'M2 1.5 L2 15 L5.6 11.6 L8.2 17 L10.6 15.9 L8.1 10.7 L13 10.7 Z');
      svg.setAttribute('viewBox', '0 0 18 18');
      svg.append(path);
      return svg;
    }

    function placePerson(placed) {
      const fresh = !nodes.has('m:person');
      const node = made('m:person', 'div', 'pointer person');
      if (fresh) {
        node.dataset.person = '';
        const tag = document.createElement('span');
        tag.className = 'tag';
        const who = document.createElement('span');
        who.className = 'who';
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.textContent = 'presenting';
        tag.append(who, badge);
        node.append(arrowHead(document.createElementNS('http://www.w3.org/2000/svg', 'svg')), tag);
        node.style.transform = `translate(${placed.x}px, ${placed.y}px)`;
      }
      node.dataset.edge = placed.edge || '';
      node.classList.toggle('edge', !!placed.edge);
      node.style.transform = `translate(${placed.x}px, ${placed.y}px)`;
      node.querySelector('.who').textContent = someone();
    }

    function bubble(words) {
      const box = document.createElement('span');
      box.className = 'bubble';
      box.textContent = words;
      return box;
    }

    // placeMark draws an Annotation: a callout's dot and words, a
    // highlight's boxes, an arrow from its spot to the other.
    function placeMark(key, mark, from, to, dx, dy) {
      if (mark.shape === 'arrow') {
        const svg = made(key, 'svg', 'mark arrow');
        svg.dataset.annotation = mark.id;
        const a = {x: dx + from.x, y: dy + from.y};
        const b = {x: dx + to.x, y: dy + to.y};
        const angle = Math.atan2(b.y - a.y, b.x - a.x);
        const side = (turn) => `${b.x - 12 * Math.cos(angle + turn)},${b.y - 12 * Math.sin(angle + turn)}`;
        const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
        line.setAttribute('x1', String(a.x));
        line.setAttribute('y1', String(a.y));
        line.setAttribute('x2', String(b.x - Math.cos(angle) * 9.6));
        line.setAttribute('y2', String(b.y - Math.sin(angle) * 9.6));
        const tip = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        tip.setAttribute('d', `M${b.x},${b.y} L${side(0.45)} L${side(-0.45)} Z`);
        svg.replaceChildren(line, tip);
        const label = made(key + ':text', 'div', 'mark callout');
        label.dataset.annotation = mark.id;
        label.hidden = !mark.text;
        label.style.transform = `translate(${a.x}px, ${a.y}px)`;
        label.replaceChildren(bubble(mark.text));
        return;
      }
      const node = made(key, 'div', mark.shape === 'highlight' ? 'mark highlight' : 'mark callout');
      node.dataset.annotation = mark.id;
      if (mark.shape === 'highlight') {
        const boxes = (from.boxes && from.boxes.length ? from.boxes : [{x: from.x - 9, y: from.y - 9, w: 18, h: 18}]).map((box) => {
          const shade = document.createElement('span');
          shade.className = 'shade';
          shade.style.cssText = `left:${dx + box.x}px;top:${dy + box.y}px;width:${box.w}px;height:${box.h}px`;
          return shade;
        });
        const last = from.boxes && from.boxes.length ? from.boxes[from.boxes.length - 1] : {x: from.x, y: from.y, w: 0, h: 0};
        const words = mark.text ? [bubble(mark.text)] : [];
        words.forEach((word) => { word.style.cssText = `left:${dx + last.x + last.w}px;top:${dy + last.y + last.h}px`; });
        node.replaceChildren(...boxes, ...words);
        return;
      }
      node.style.transform = `translate(${dx + from.x}px, ${dy + from.y}px)`;
      const dot = document.createElement('span');
      dot.className = 'dot';
      node.replaceChildren(dot, ...(mark.text ? [bubble(mark.text)] : []));
    }

    // placePin draws a Comment's pin without its text, which opens in the viewer's card.
    function placePin(key, comment, point) {
      const fresh = !nodes.has(key);
      const node = made(key, 'button', comment.author === 'visitor' ? 'note-pin visitor' : 'note-pin');
      if (fresh) {
        node.type = 'button';
        node.dataset.comment = comment.id;
        node.addEventListener('click', () => openComment(comment.id));
      }
      node.textContent = comment.label;
      node.setAttribute('aria-label', 'Comment ' + comment.label);
      node.style.transform = `translate(${point.x}px, ${point.y}px)`;
    }

    function openComment(id) {
      const comment = comments.get(id);
      if (!comment) return;
      cardBy.textContent = `${comment.label} · ${comment.author === 'person' ? someone() : comment.name || 'A visitor'}`;
      cardText.textContent = comment.text;
      card.hidden = false;
    }

    // locate asks the frame shown where the spots are; it is given the
    // spots alone, never whose they are. Asked again every 100 ms while
    // spots are shown, so they follow the page as it scrolls.
    function locate(which, queries) {
      if (!queries.length) {
        locating = null;
        return;
      }
      const now = performance.now();
      if (locating && locating.which === which && now - locating.since < 1000) return;
      if (now - lastLocated < 100) {
        if (locateTimer === null) {
          locateTimer = setTimeout(() => {
            locateTimer = null;
            redraw();
          }, 100 - (now - lastLocated));
        }
        return;
      }
      locateSeq += 1;
      locating = {which, seq: locateSeq, since: performance.now(), queries};
      const message = {type: 'locate', seq: locateSeq, spots: queries.map((item) => item.spot)};
      if (which === 'replica') post(message);
      else tellPin(message);
    }

    function located(which, message) {
      if (!locating || locating.which !== which || message.seq !== locating.seq || !Array.isArray(message.at)) return;
      const queries = locating.queries;
      locating = null;
      lastLocated = performance.now();
      const number = (n) => typeof n === 'number' && Number.isFinite(n);
      queries.forEach((item, i) => {
        const at = message.at[i];
        const ok = at && number(at.x) && number(at.y);
        // The boxes a spot covers, which the pin tool gives for a highlight (ADR 0426).
        const boxes = ok && Array.isArray(at.boxes) ? at.boxes.slice(0, 100)
          .filter((box) => box && number(box.x) && number(box.y) && number(box.w) && number(box.h))
          .map((box) => ({x: box.x, y: box.y, w: box.w, h: box.h})) : [];
        spots.set(item.key, {frame: which, at: ok ? {x: at.x, y: at.y, boxes} : null});
      });
      redraw();
    }

    // ── The device's presence events ──

    function presenceEvent(event, key) {
      switch (event.k) {
        case 'presence':
          roster.clear();
          for (const visitor of event.visitors) roster.set(visitor.id, visitor);
          for (const id of [...pointers.keys()]) {
            if (!roster.has(id)) pointers.delete(id);
          }
          break;
        case 'pointers':
          for (const item of event.p) {
            if (item.at) pointers.set(item.id, item.at);
            else pointers.delete(item.id);
          }
          break;
        case 'ping':
          if (event.id !== me && !former.has(event.id)) showPing(event.id, event.at);
          break;
        case 'follow':
          // Never followed by itself: the visitor chooses.
          if (!following && !key) {
            askText.textContent = `${someone()} asks everyone to follow.`;
            askFollow.hidden = false;
          }
          break;
        default:
          break;
      }
    }

    // ── The replica ──

    function post(message) {
      if (replica && replica.contentWindow) replica.contentWindow.postMessage(message, origin);
    }

    function openReplica() {
      if (replica || canvas) return;
      replica = document.createElement('iframe');
      replica.className = 'replica';
      replica.setAttribute('sandbox', 'allow-scripts allow-same-origin');
      replica.setAttribute('referrerpolicy', 'no-referrer');
      replica.title = 'What the person presenting sees';
      ready = false;
      reloaded = false;
      losses = 0;
      layout = null;
      replica.src = origin + replicaPath;
      stage.append(replica);
      // A visitor whose page origin still runs an older service worker gets
      // the replica once the new one has taken over: load it once more.
      clearTimeout(readyTimer);
      readyTimer = setTimeout(() => {
        if (replica && !ready && !reloaded) {
          reloaded = true;
          replica.src = origin + replicaPath;
        }
      }, 8000);
    }

    function closeReplica() {
      clearTimeout(readyTimer);
      if (replica) replica.remove();
      replica = null;
      ready = false;
      waiting = [];
      layout = null;
    }

    // leave closes a replica that cannot follow here: the visitor keeps
    // their own copy, and Follow tries again.
    function leave() {
      closeReplica();
      catching = false;
      setFollowing(false);
      render();
    }

    // forward gives the replica what it draws: the page, the person's name
    // and the Annotations, and the Comments' pins without their text or
    // names, which the viewer shows when a pin is opened. Presence events
    // never go there.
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
        // Without a replica, or the person's place to follow in the visitor's copy, there is nothing to catch up with.
        if (!replica && !(presenting && following)) return;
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
      if (result.key) {
        comments.clear();
        // A key batch carries everyone present and every pointer shown,
        // and the person's place, pointer and Annotations.
        roster.clear();
        pointers.clear();
        marks.clear();
        personPlace = null;
        personPointer = null;
        epoch += 1;
      }
      const moves = [];
      let turned = false;
      for (const event of result.events) {
        switch (event.k) {
          case 'meta':
            name = event.name;
            known = true;
            personVersion = event.version;
            if (event.page !== undefined && event.page !== personPage) {
              personPage = event.page;
              personSlide = null;
              // Their place and pointer were on the page before.
              personPlace = null;
              personPointer = null;
              turned = true;
              track();
            }
            break;
          case 'annotation':
            if (event.op === 'add') marks.set(event.id, event);
            else marks.delete(event.id);
            break;
          case 'place':
          case 'pointer':
            moves.push(event);
            break;
          case 'where':
            where = event.heading;
            break;
          case 'canvas':
            canvasView = event.view;
            break;
          case 'chapter':
            chapter = event.title;
            personSlide = event.slide || null;
            break;
          case 'comment':
            if (event.op === 'add') comments.set(event.id, event);
            else comments.delete(event.id);
            break;
          case 'end':
            finish(event.reason);
            return;
          default:
            presenceEvent(event, result.key);
            break;
        }
      }
      forward(result);
      // The Exact view, chosen or needed now, starts from the next key batch.
      if (presenting && following && !replica && (choices.exact || unfollowable())) {
        openReplica();
        reconnect();
      }
      paceMoves(moves, result.key);
      render();
      redraw();
      // A new page, a fresh start or a place the person moved to: the copy goes there. A key batch made because
      // someone else joined leaves a visitor who looks around where they are, until the person moves.
      if (turned || (result.key && (fresh || placeMoved()))) keepUp(false);
      if (result.key) fresh = false;
    }

    // paceMoves shows the person's place and pointer as they moved: a key
    // batch's at once, a batch's moves over the time they took, none after
    // a later key batch (ADR 0426).
    function paceMoves(moves, key) {
      if (!moves.length) return;
      const at = epoch;
      const delays = key ? moves.map(() => 0) : P.paced(moves.map((event) => event.t), SPREAD);
      moves.forEach((event, i) => {
        const apply = () => {
          if (at !== epoch || !presenting) return;
          if (event.k === 'place') {
            personPlace = {page: event.page, spot: event.spot};
            // A key batch's place is followed, or not, once the whole batch is in (handle).
            if (!key && placeMoved()) keepUp(true);
          } else {
            personPointer = event.at && {page: event.at.page, spot: event.at.spot};
            redraw();
          }
        };
        if (delays[i] > 0) setTimeout(apply, delays[i]);
        else apply();
      });
    }

    function begin() {
      if (presenting) return;
      presenting = true;
      following = true;
      catching = false;
      name = '';
      known = false;
      chapter = '';
      personSlide = null;
      canvasView = null;
      where = '';
      personPage = null;
      personVersion = null;
      personPlace = null;
      personPointer = null;
      marks.clear();
      epoch += 1;
      navigating = null;
      noTool.clear();
      gaveUp = null;
      applied = '';
      fresh = true;
      comments.clear();
      roster.clear();
      pointers.clear();
      pings.clear();
      former.clear();
      notice.hidden = true;
      card.hidden = true;
      askFollow.hidden = true;
      // On joining, the name kept for Comments is offered, until answered in this tab.
      if (!choices.asked) nameInput.value = choices.name || commentName();
      openReplica();
      joined();
      track();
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
        forgetMe();
        if (ws) ws.close(1000);
      }
      if (!presenting) return;
      presenting = false;
      closeReplica();
      comments.clear();
      marks.clear();
      personPlace = null;
      personPointer = null;
      epoch += 1;
      navigating = null;
      applied = '';
      roster.clear();
      pointers.clear();
      pings.clear();
      clearInterval(helloTimer);
      helloTimer = null;
      outbox.clear();
      card.hidden = true;
      track();
      const said = (Object.hasOwn(ENDED, reason) ? ENDED[reason] : ENDED.stopped)(someone());
      noticeText.textContent = `${said} You're on your own copy of the page.`;
      notice.hidden = false;
      render();
      redraw();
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
      if (message.type === 'welcome') {
        // The relay's number for this connection, by which the device's
        // events name this visitor. Only a relay with presence sends it.
        if (Number.isInteger(message.id) && message.id >= 1 && message.id <= 2147483647) {
          me = message.id;
          former.delete(me);
          joined();
          render();
        }
      } else if (message.type === 'state') {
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
        ws = new WebSocket(endpoint || `${scheme}//${location.host}/.imprint/present`);
      } catch {
        later(false);
        return;
      }
      socket = ws;
      forgetMe();
      opener.reset();
      ws.addEventListener('message', (event) => {
        if (socket !== ws) return;
        if (typeof event.data !== 'string' || event.data.length > (1 << 20) + 1024) {
          ws.close(1000);
          return;
        }
        receive(event.data);
        helloIfDue();
      });
      ws.addEventListener('close', (event) => {
        if (socket !== ws) return;
        socket = null;
        forgetMe();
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
      fresh = true;
      const ws = socket;
      socket = null;
      forgetMe();
      if (ws) ws.close(1000);
      later(true);
    }

    function setFollowing(on) {
      if (following === on) return;
      following = on;
      catching = false;
      // The pointer was on the other frame: it left that page.
      leftPage();
      if (on) {
        askFollow.hidden = true;
        whereShared = '';
      }
      track();
      hello();
      sayWhere();
      render();
      redraw();
      // Back to the person's place, in the visitor's own copy.
      if (on) keepUp(false);
    }

    window.addEventListener('message', (event) => {
      if (event.origin !== origin) return;
      const message = event.data;
      if (!message || typeof message !== 'object') return;
      if (event.source === page.contentWindow) {
        if (message.imprint === 'pin' && message.v === 1) fromPin(message);
        return;
      }
      if (!replica || event.source !== replica.contentWindow) return;
      if (message.type === 'ready') {
        ready = true;
        clearTimeout(readyTimer);
        const queued = waiting;
        waiting = [];
        queued.forEach(post);
        track();
      } else if (message.type === 'failed') {
        // The replica cannot run here: in the Exact view the visitor keeps
        // their own copy and stops following; otherwise they go on following
        // in it.
        if (view() === 'replica') {
          leave();
        } else {
          closeReplica();
          render();
          track();
        }
      } else if (message.type === 'open' && typeof message.id === 'string') {
        openComment(message.id);
      } else {
        fromReplica(message);
      }
    });

    // Each page the visitor's own copy opens is asked whether the pin tool
    // runs there: only then are their pointer and place known on it.
    page.addEventListener('load', () => {
      pinReady = false;
      pinWaiting = true;
      holding = false;
      gaveUp = null;
      pinSeq += 1;
      tellPin({type: 'hello', seq: pinSeq});
      clearTimeout(pinTimer);
      pinTimer = setTimeout(() => {
        if (pinReady) return;
        pinWaiting = false;
        ownFile = null;
        // A page opened to follow the person where no pin tool answers is followed in the Exact view.
        if (navigating !== null) {
          noTool.add(navigating);
          gaveUp = navigating;
          navigating = null;
          if (presenting && following && !replica) {
            openReplica();
            reconnect();
          }
          track();
        }
        if (view() === 'copy') leftPage();
        render();
        redraw();
      }, PIN_WAIT);
    });

    followButton.addEventListener('click', () => {
      // A replica closed since needs a key batch to start from, and so does a channel left behind.
      if (!following && !replica) {
        openReplica();
        reconnect();
      }
      setFollowing(!following);
    });
    // The Exact view, or the visitor's own copy: either way they go on following.
    exactButton.addEventListener('click', () => {
      choices.exact = !choices.exact;
      saveChoices();
      if (choices.exact && !replica) {
        openReplica();
        reconnect();
      }
      // The pointer was on the other frame: it left that page.
      leftPage();
      track();
      render();
      redraw();
      keepUp(false);
    });
    document.getElementById('present-notice-close').addEventListener('click', () => {
      notice.hidden = true;
    });
    document.getElementById('present-comment-close').addEventListener('click', () => {
      card.hidden = true;
    });
    document.getElementById('present-ask-follow').addEventListener('click', () => {
      askFollow.hidden = true;
      if (!following) followButton.click();
    });
    document.getElementById('present-ask-close').addEventListener('click', () => {
      askFollow.hidden = true;
    });
    pingButton.addEventListener('click', () => setArmed(!armed));
    peopleButton.addEventListener('click', () => {
      list.hidden = !list.hidden;
      peopleButton.setAttribute('aria-expanded', String(!list.hidden));
    });

    const answer = (chosen) => {
      choices.name = cleanName(chosen);
      choices.asked = true;
      saveChoices();
      hello();
      render();
    };
    document.getElementById('presence-join').addEventListener('click', () => answer(nameInput.value));
    nameInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') answer(nameInput.value);
    });
    document.getElementById('presence-skip').addEventListener('click', () => answer(''));
    renameButton.addEventListener('click', () => {
      choices.asked = false;
      nameInput.value = choices.name || commentName();
      render();
      nameInput.focus();
    });
    hideBox.addEventListener('change', () => {
      choices.hidden = hideBox.checked;
      saveChoices();
      // Hidden: the pointer leaves, and none is sent until shown again.
      if (choices.hidden) leftPage();
      hello();
      render();
    });
    othersBox.addEventListener('change', () => {
      choices.others = othersBox.checked;
      saveChoices();
      redraw();
    });
    window.addEventListener('resize', redraw);

    Promise.all([P.presentKey(linkKey), P.presenceKey(linkKey)]).then(([key, presence]) => {
      opener = new P.Opener(key, linkId);
      sealKey = presence;
      connect();
    }, () => {});
  }

  // How long the offline screen waits between asks, about: tests set
  // self.__imprintShareRetry to a shorter one before the viewer runs.
  const OFFLINE_RETRY = 30000;
  const OFFLINE_LIMIT = 7 * 24 * 60 * 60 * 1000;

  async function fetchBundle(endpoint) {
    try {
      const response = await fetch(endpoint || '/bundle', {cache: 'no-store', credentials: 'omit', redirect: 'error'});
      if (external && (response.status === 200
        ? response.headers.get('Content-Type')?.split(';')[0] !== 'application/octet-stream'
        : ![403, 404, 410, 429, 502, 503, 504].includes(response.status))) {
        await response.body?.cancel();
        return null;
      }
      return response;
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
    if (!supported()) return show('browser');
    let label, origin, raw, api;
    if (external) {
      try {
        api = await ExternalViewer.openLink(new URL(location.href), document.querySelector('meta[name=viewer-host]').content);
        ({id: label, page: origin, raw} = api);
      } catch {
        return show('address');
      }
    } else {
      const host = location.hostname;
      label = host.split('.')[0];
      if (!/^[a-z2-7]{24}$/.test(label)) return show('address');
      origin = location.protocol + '//' + label + '-p' + host.slice(label.length) +
        (location.port ? ':' + location.port : '');
      raw = readKey(location.hash);
      if (!raw) return show('key');
    }
    let key;
    try {
      key = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
    } catch {
      return show('browser');
    }
    let response = await fetchBundle(api?.bundle);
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
      response = await fetchBundle(api?.bundle);
    }
    if (waited) opening();
    // Only 410 says the link is over: a 404 comes from one device that lacks
    // the page, and the visitor's other tabs of the link may be showing it.
    if (response.status === 410) forget(origin);
    if (response.status === 410 && response.headers.get('Imprint-Share-Ended') === 'taken-down') {
      return show('takendown');
    }
    if (!response.ok) return show(BY_STATUS[response.status] || 'failed');
    const skew = external ? 0 : skewOf(response);
    let bundle;
    try {
      bundle = await unpack(await readBundle(response, key));
    } catch (error) {
      return show(error instanceof Failure ? error.state : 'decrypt');
    }
    if (typeof bundle.header.expires_at !== 'number' || !Number.isFinite(bundle.header.expires_at)) {
      return show('decrypt');
    }
    if (external && bundle.header.expires_at * 1000 <= Date.now()) {
      forget(origin);
      return show('gone');
    }
    showHeader(bundle.header);
    // The Version's paths, for the pages of the visitor's own copy (presence).
    const paths = bundle.files.map((file) => file.path);
    // What the copy holds, to follow the person in it (ADR 0426): a Demo's pages carry no pin tool.
    const copy = bundle.header.kind === 'demo' ? null : {
      entry: bundle.header.entry,
      version: typeof bundle.header.version === 'string' ? bundle.header.version : null,
      // The HTML pages, each with the pin tool (bootstrap.js withPinTool).
      pages: new Set(bundle.files.filter((file) => file.type === 'text/html').map((file) => file.path)),
      files: new Set(paths),
    };
    // Read the board before transferring its buffer to the isolated page origin.
    if (bundle.header.kind === 'canvas') copy.canvas = window.ImprintCanvas?.(origin, bundle.files);
    const frame = start(origin, bundle.header.entry, bundle.files, bundle.header.title,
      bundle.header.expires_at * 1000 - skew, bundle.header.kind,
      (opened) => {
        copy?.canvas?.mount(stage, opened);
        present(origin, label, raw, opened, bundle.header.kind, copy, api?.present);
      });
    // The Comment tool (comment.js, ADR 0417) works over the frame, with the link's key.
    document.dispatchEvent(new CustomEvent('imprint-page', {
      detail: {frame, origin, link: label, key: raw, header: bundle.header, endpoint: api?.comment},
    }));
  }

  main();
})();
