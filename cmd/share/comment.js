'use strict';
// The Comment tool of a Public link's viewer (ADR 0417). Once the viewer
// frames the page (its 'imprint-page' event), a Comment button in the banner
// lets the visitor pin a Comment to a spot of the page, or to the whole page,
// and send it to the person who shared it. The pin tool (pin.js, which the
// bootstrap adds to the page's entry) takes the spot in the frame and draws
// the pins. The other HTML pages carry it for presence only, and say so
// (`comments: false`): a Comment written there is on the whole page, and no
// pin is drawn there. This script runs on the viewer's origin, holds the
// link's key, and takes the pin tool's messages from the page's frame alone.
// The frame is never given a Comment's text.
//
// A Comment is sealed here under HKDF-SHA256(link key, info
// 'imprint-comment-v1') with AES-256-GCM, a 12-byte random nonce and the
// link's id as associated data, and posted to /.imprint/comment on this
// origin; the relay passes it to one of the person's devices, which keeps it
// or says why not (docs/public-link-channels.md). The visitor's name, a
// random visitor id and their own Comments stay in this browser's storage
// for this origin, which is this link's alone.
(() => {
  const INFO = 'imprint-comment-v1';
  const TEXT_CHARS = 2000;
  const NAME_CHARS = 60;
  const SEALED_TEXT = 16 * 1024; // what the relay takes
  const KEPT = 100; // own Comments listed
  // The viewer reads `name` here too, to offer it as a Presentation name
  // (viewer.js commentName): keep it a string of at most NAME_CHARS.
  const STORE = 'imprint-comments';
  const SPOTS = new Set(['element', 'point', 'passage']);

  // ── The seal ──

  function b64url(bytes) {
    let text = '';
    for (const byte of bytes) text += String.fromCharCode(byte);
    return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  async function commentKey(raw) {
    const base = await crypto.subtle.importKey('raw', raw, 'HKDF', false, ['deriveKey']);
    return crypto.subtle.deriveKey(
      {name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: new TextEncoder().encode(INFO)},
      base, {name: 'AES-GCM', length: 256}, false, ['encrypt']);
  }

  // seal is a Comment's JSON sealed for link under the link's key raw, in
  // base64url without padding. nonce is for tests.
  async function seal(raw, link, plain, nonce) {
    const iv = nonce || crypto.getRandomValues(new Uint8Array(12));
    const data = new TextEncoder().encode(JSON.stringify(plain));
    const sealed = new Uint8Array(await crypto.subtle.encrypt(
      {name: 'AES-GCM', iv, additionalData: new TextEncoder().encode(link), tagLength: 128},
      await commentKey(raw), data));
    const out = new Uint8Array(iv.length + sealed.length);
    out.set(iv);
    out.set(sealed, iv.length);
    return b64url(out);
  }
  // For the browser test's check against the shared vector only.
  window.__imprintCommentSeal = seal;

  // ── What this browser keeps ──

  function load() {
    try {
      const found = JSON.parse(localStorage.getItem(STORE) || 'null');
      if (found && typeof found === 'object') return found;
    } catch {
      // storage off or unreadable: this visit keeps it in memory
    }
    return {};
  }

  const kept = load();

  function save() {
    try {
      localStorage.setItem(STORE, JSON.stringify(kept));
    } catch {
      // as above
    }
  }

  function visitorId() {
    if (typeof kept.visitor !== 'string' || !/^[A-Za-z0-9_-]{8,64}$/.test(kept.visitor)) {
      kept.visitor = b64url(crypto.getRandomValues(new Uint8Array(16)));
    }
    return kept.visitor;
  }

  // ── Building the panel ──

  const STYLE = `
.ic-actions { margin-left: auto; display: flex; gap: 0.5rem; }
.ic-button { font: inherit; font-size: 0.8125rem; padding: 0.2rem 0.7rem; border-radius: 999px; cursor: pointer;
  border: 1px solid var(--warn-line); background: var(--surface); color: var(--ink); }
.ic-button[aria-pressed="true"], .ic-primary { background: var(--ink); color: var(--surface); border-color: var(--ink); }
.ic-button:disabled { opacity: 0.6; cursor: default; }
.ic-button[hidden] { display: none; }
.ic-panel { position: fixed; right: 1rem; bottom: 1rem; z-index: 10; width: min(23rem, calc(100% - 2rem));
  max-height: calc(100% - 6rem); overflow: auto; padding: 1rem; border-radius: 0.75rem;
  background: var(--surface); color: var(--ink); border: 1px solid var(--border);
  box-shadow: 0 8px 30px rgba(0, 0, 0, 0.18); font-size: 0.875rem; }
.ic-panel[hidden] { display: none; }
.ic-panel h2 { font-size: 0.9375rem; margin: 0 0 0.5rem; padding-right: 1.5rem; }
.ic-panel p { margin: 0 0 0.5rem; color: var(--muted); }
.ic-close { position: absolute; top: 0.5rem; right: 0.5rem; border: 0; background: none; color: var(--muted);
  font-size: 1.25rem; line-height: 1; cursor: pointer; padding: 0.25rem; }
.ic-panel input, .ic-panel textarea { width: 100%; font: inherit; padding: 0.45rem 0.55rem; border-radius: 0.4rem;
  border: 1px solid var(--border); background: var(--bg); color: var(--ink); }
.ic-panel textarea { min-height: 6.5rem; resize: vertical; }
.ic-row { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin-top: 0.6rem; }
.ic-spacer { flex: 1; }
.ic-count { color: var(--muted); font-size: 0.75rem; }
.ic-status { margin-top: 0.6rem; }
.ic-status:empty { display: none; }
.ic-status[data-kind="error"] { color: var(--warn-ink); background: var(--warn-bg); border: 1px solid var(--warn-line);
  border-radius: 0.4rem; padding: 0.4rem 0.55rem; }
.ic-link { border: 0; background: none; padding: 0; font: inherit; color: inherit; text-decoration: underline; cursor: pointer; }
.ic-list { list-style: none; margin: 0.25rem 0 0; padding: 0; }
.ic-item { border-top: 1px solid var(--border); padding: 0.5rem 0.25rem; }
.ic-item.ic-focus { background: var(--bg); }
.ic-label { display: inline-block; min-width: 1.4rem; margin-right: 0.35rem; padding: 0 0.35rem; border-radius: 0.6rem;
  background: #7c3aed; color: #fff; font-size: 0.75rem; text-align: center; }
.ic-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.ic-meta { color: var(--muted); font-size: 0.75rem; margin-top: 0.2rem; }
`;

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs || {})) {
      if (name === 'text') node.textContent = value;
      else if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
      else node.setAttribute(name, value);
    }
    node.append(...children);
    return node;
  }

  function validSpot(spot) {
    if (!spot || typeof spot !== 'object' || !SPOTS.has(spot.type)) return false;
    try {
      return JSON.stringify(spot).length <= 4096;
    } catch {
      return false;
    }
  }

  // What the visitor reads when a Comment did not reach the person.
  const UNDELIVERED = {
    503: 'none of the devices sharing this page is online',
    504: 'the device sharing this page did not answer in time',
    502: 'the device sharing this page went offline before it answered',
  };

  // post sends a sealed Comment; {} when the device took it, else {error}
  // with what to tell the visitor.
  async function post(sealed, endpoint) {
    const response = await fetch(endpoint || '/.imprint/comment', {
      method: 'POST', body: sealed, cache: 'no-store', credentials: 'omit',
      redirect: 'error', headers: {'Content-Type': endpoint ? 'application/octet-stream' : 'text/plain;charset=UTF-8'},
    });
    if (endpoint && (response.status === 200 || response.status === 422)) {
      if (response.headers.get('Content-Type')?.split(';')[0] !== 'application/json') throw Error('reply');
      const reader = response.body.getReader();
      let text = '';
      const decoder = new TextDecoder('utf-8', {fatal: true});
      for (;;) {
        const {done, value} = await reader.read();
        if (done) break;
        if (text.length + value.length > 4096) {
          await reader.cancel();
          throw Error('reply');
        }
        text += decoder.decode(value, {stream: true});
      }
      const ack = JSON.parse(text + decoder.decode());
      if (response.status === 200 && ack?.status === 'accepted') return {};
      if (response.status === 422 && ack?.status === 'refused') return {error: "The person's device did not take this Comment."};
      throw Error('reply');
    }
    if (!endpoint && response.ok) return {};
    if (response.status === 422) {
      let reason = '';
      try {
        reason = String((await response.json()).reason || '');
      } catch {
        // no reason given
      }
      return {error: `The person's device did not take this Comment${reason ? ': ' + reason : '.'}`};
    }
    if (response.status === 410) return {error: 'This link has ended, so it takes no more Comments.'};
    if (response.status === 429) {
      return {error: 'Too many Comments were sent from your network just now. ' +
        'Your text is kept here; try again in a minute.'};
    }
    if (response.status === 413) return {error: 'This Comment is too long to send. Shorten it and try again.'};
    const why = UNDELIVERED[response.status] || 'something went wrong on the way';
    return {error: `Your Comment could not be delivered: ${why}. It is kept here; try again later.`};
  }

  // ── The tool ──

  function start({frame, origin, link, key, header, endpoint}) {
    // A bundle that names no Version comes from a device without Comments.
    if (!frame || !header || typeof header.version !== 'string' || !header.version) return;
    const version = header.version;
    const how = {image: 'Click a spot on the picture', svg: 'Click a spot on the picture',
      document: 'Select a passage, or click a word,', code: 'Select a passage, or click a word,'}[header.kind] ||
      'Click a spot on the page';
    let pinReady = false;
    let picking = false;
    let sending = false;
    let draftPin = null;
    let focused = null;

    const mine = () => (Array.isArray(kept.comments) ? kept.comments : [])
      .filter((item) => item && item.version === version && typeof item.text === 'string');

    function tell(message) {
      if (frame.contentWindow) frame.contentWindow.postMessage({imprint: 'pin', v: 1, ...message}, origin);
    }

    function drawPins() {
      const pins = [];
      mine().forEach((item, index) => {
        if (validSpot(item.pin)) {
          pins.push({id: 'c' + index, label: String(index + 1).slice(-4), pin: item.pin, state: 'open', visitor: true});
        }
      });
      if (draftPin) pins.push({id: 'new', label: '+', pin: draftPin, state: 'new', visitor: true});
      tell({type: 'pins', pins: pins.slice(-500)});
    }

    const commentButton = el('button', {type: 'button', class: 'ic-button', id: 'ic-comment', 'aria-pressed': 'false',
      text: 'Comment', onclick: () => (picking ? closePanel() : begin())});
    const listButton = el('button', {type: 'button', class: 'ic-button', id: 'ic-mine', onclick: () => showList()});
    const panel = el('section', {class: 'ic-panel', id: 'ic-panel', role: 'dialog', 'aria-label': 'Comments', hidden: ''});
    const status = el('div', {class: 'ic-status', id: 'ic-status', role: 'status', 'aria-live': 'polite'});
    document.head.append(el('style', {text: STYLE}));
    (document.querySelector('.banner') || document.body).append(el('span', {class: 'ic-actions'}, commentButton, listButton));
    document.body.append(panel);

    function countMine() {
      const n = mine().length;
      listButton.textContent = `Your Comments (${n})`;
      listButton.hidden = n === 0;
    }

    function say(text, kind) {
      status.textContent = text || '';
      if (kind) status.dataset.kind = kind;
      else delete status.dataset.kind;
    }

    function show(title, ...body) {
      const close = el('button', {type: 'button', class: 'ic-close', 'aria-label': 'Close', text: '×', onclick: closePanel});
      panel.replaceChildren(close, el('h2', {text: title}), ...body, status);
      panel.hidden = false;
    }

    // keepDraft remembers the text being written, in this browser, until it
    // is sent or the visitor cancels it.
    function keepDraft(text, pin) {
      kept.draft = text ? {text, pin: pin || null} : undefined;
      save();
    }

    function rememberText() {
      const text = panel.querySelector('#ic-text');
      if (text && text.value.trim()) keepDraft(text.value, draftPin);
    }

    function closePanel() {
      rememberText();
      if (picking) stopPicking();
      if (!sending) {
        draftPin = null;
        drawPins();
      }
      panel.hidden = true;
    }

    function cancel() {
      keepDraft('', null);
      if (picking) stopPicking();
      draftPin = null;
      drawPins();
      panel.hidden = true;
    }

    // begin starts a Comment: the name first, once, then the spot.
    function begin() {
      rememberText();
      if (typeof kept.name !== 'string' || !kept.name.trim()) return askName(begin);
      if (!pinReady) return write(null); // no pin tool for Comments in this page: the whole page
      return pick();
    }

    function askName(then) {
      const input = el('input', {id: 'ic-name', type: 'text', maxlength: String(NAME_CHARS), autocomplete: 'nickname',
        'aria-label': 'Your name'});
      input.value = typeof kept.name === 'string' ? kept.name : '';
      const go = () => {
        const name = input.value.replace(/\s+/g, ' ').trim();
        if (!name) {
          say('Give a name to comment with.', 'error');
          input.focus();
          return;
        }
        kept.name = name.slice(0, NAME_CHARS);
        visitorId();
        save();
        then();
      };
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') go();
      });
      say('');
      show('Your name',
        el('p', {text: 'The person who shared this page sees it with your Comments. ' +
          'It is not checked: anyone can give any name.'}),
        input,
        el('div', {class: 'ic-row'}, el('span', {class: 'ic-spacer'}),
          el('button', {type: 'button', class: 'ic-button ic-primary', id: 'ic-name-save', text: 'Continue', onclick: go})));
      input.focus();
    }

    function pick() {
      picking = true;
      commentButton.setAttribute('aria-pressed', 'true');
      tell({type: 'mode', on: true});
      say('');
      show('New Comment',
        el('p', {text: `${how} to pin your Comment there. Press Escape to stop.`}),
        el('div', {class: 'ic-row'},
          el('button', {type: 'button', class: 'ic-button', id: 'ic-whole', text: 'On the whole page',
            onclick: () => { stopPicking(); write(null); }}),
          el('span', {class: 'ic-spacer'}),
          el('button', {type: 'button', class: 'ic-button', text: 'Cancel', onclick: closePanel})));
    }

    function stopPicking() {
      picking = false;
      commentButton.setAttribute('aria-pressed', 'false');
      tell({type: 'mode', on: false});
    }

    function write(pin) {
      draftPin = pin;
      drawPins();
      const text = el('textarea', {id: 'ic-text', maxlength: String(TEXT_CHARS), 'aria-label': 'Your Comment'});
      text.value = kept.draft && typeof kept.draft.text === 'string' ? kept.draft.text : '';
      const count = el('span', {class: 'ic-count'});
      const counted = () => {
        count.textContent = `${text.value.length} / ${TEXT_CHARS}`;
      };
      text.addEventListener('input', counted);
      counted();
      const send = el('button', {type: 'button', class: 'ic-button ic-primary', id: 'ic-send', text: 'Send',
        onclick: () => submit(text, send, pin)});
      say('');
      show('New Comment',
        el('p', {}, `${pin ? 'Pinned to the spot you picked.' : 'On the whole page.'} As ${kept.name} · `,
          el('button', {type: 'button', class: 'ic-link', id: 'ic-rename', text: 'change name',
            onclick: () => { keepDraft(text.value, pin); askName(() => write(pin)); }})),
        text,
        el('div', {class: 'ic-row'}, count, el('span', {class: 'ic-spacer'}),
          el('button', {type: 'button', class: 'ic-button', id: 'ic-cancel', text: 'Cancel', onclick: cancel}), send));
      text.focus();
    }

    async function submit(textarea, button, pin) {
      const text = textarea.value.trim();
      if (!text) {
        say('Write something first.', 'error');
        return;
      }
      if (text.length > TEXT_CHARS) {
        say(`A Comment has at most ${TEXT_CHARS} characters.`, 'error');
        return;
      }
      keepDraft(textarea.value, pin);
      sending = true;
      button.disabled = true;
      say('Sending…');
      let outcome;
      try {
        const sealed = await seal(key, link, {text, name: kept.name, visitor: visitorId(), version, pin: pin || null});
        outcome = sealed.length > SEALED_TEXT ? {error: 'This Comment is too long to send. Shorten it and try again.'}
          : await post(sealed, endpoint);
      } catch {
        outcome = {error: 'Your Comment could not be delivered: the connection failed. ' +
          'It is kept here; try again in a moment.'};
      }
      sending = false;
      button.disabled = false;
      if (outcome.error) {
        say(outcome.error, 'error');
        return;
      }
      if (!Array.isArray(kept.comments)) kept.comments = [];
      kept.comments.push({text, pin: pin || null, version, at: Date.now()});
      kept.comments = kept.comments.slice(-KEPT);
      kept.draft = undefined;
      save();
      draftPin = null;
      drawPins();
      countMine();
      showList('Sent. The person who shared this page sees it with your name.');
    }

    function showList(message) {
      rememberText();
      if (picking) stopPicking();
      draftPin = null;
      drawPins();
      const items = mine().map((item, index) => {
        const id = 'c' + index;
        const when = new Date(item.at);
        const meta = el('div', {class: 'ic-meta'},
          `${item.pin ? 'Pinned' : 'On the whole page'}${Number.isFinite(when.getTime()) ? ' · ' + when.toLocaleString() : ''}`);
        if (validSpot(item.pin)) {
          meta.append(' · ', el('button', {type: 'button', class: 'ic-link', text: 'Show',
            onclick: () => { focused = id; tell({type: 'focus', id}); showList(); }}));
        }
        return el('li', {class: 'ic-item' + (focused === id ? ' ic-focus' : ''), 'data-id': id},
          el('div', {}, el('span', {class: 'ic-label', text: String(index + 1)}), el('span', {class: 'ic-text', text: item.text})),
          meta);
      });
      say(message || '');
      show('Your Comments',
        el('p', {text: 'Kept in this browser only. The person who shared this page has them too.'}),
        items.length ? el('ul', {class: 'ic-list', id: 'ic-list'}, ...items.reverse()) : el('p', {text: 'None yet.'}));
    }

    // The pin tool's messages, from the page's frame alone.
    window.addEventListener('message', (event) => {
      if (event.origin !== origin || event.source !== frame.contentWindow) return;
      const data = event.data;
      if (!data || typeof data !== 'object' || data.imprint !== 'pin' || data.v !== 1) return;
      if (data.type === 'ready') {
        // Each time the entry loads, it starts without pins or Comment mode.
        // Another page takes no Comments: one written there is on the whole page.
        pinReady = header.kind !== 'canvas' && data.comments !== false;
        if (!pinReady) return;
        if (picking) tell({type: 'mode', on: true});
        drawPins();
      } else if (data.type === 'spot' && picking && validSpot(data.pin)) {
        stopPicking();
        write(data.pin);
      } else if (data.type === 'escape' && picking) {
        closePanel();
      } else if (data.type === 'open' && typeof data.id === 'string' && /^c\d+$/.test(data.id)) {
        focused = data.id;
        showList();
      }
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && picking) closePanel();
    });

    countMine();
    // A Comment that did not go out last time is still there.
    if (kept.draft && typeof kept.draft.text === 'string' && kept.draft.text.trim() && kept.name) {
      write(validSpot(kept.draft.pin) ? kept.draft.pin : null);
      say('Your Comment from before was not sent yet: send it again when you are ready.');
    }
  }

  document.addEventListener('imprint-page', (event) => {
    try {
      start(event.detail || {});
    } catch (error) {
      console.error('The Comment tool could not start', error);
    }
  });
})();
