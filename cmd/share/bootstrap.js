'use strict';
// The bootstrap of a Public link's page origin (ADR 0412). The viewer frames
// it at https://<id>-p.<share host>/ and sends it the decrypted files; it
// keeps them in this origin's Cache Storage with the link's expiry, registers
// the service worker that answers the page's requests for them, and opens the
// entry. When the link answers that it is gone, the viewer frames it to
// remove them. It takes messages from the viewer's origin alone, and never
// sees the key.
(() => {
  const CACHE = 'imprint-share';
  const MANIFEST = '/.imprint/manifest';
  const SEGMENT = /^[A-Za-z0-9_.][A-Za-z0-9._-]{0,99}$/;
  const MEDIA = /^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}\/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$/;
  const CONTROL_WAIT = 15000;

  const status = document.getElementById('status');
  const say = (text) => {
    status.textContent = text;
  };

  const host = location.hostname;
  const label = host.split('.')[0];
  let viewer;
  if (typeof ExternalViewer !== 'undefined') {
    viewer = ExternalViewer.pairedViewer(location);
  } else {
    if (!/^[a-z2-7]{24}-p$/.test(label)) {
      say('This is not the page of a Public link.');
      return;
    }
    viewer = location.protocol + '//' + label.slice(0, -2) + host.slice(label.length) +
      (location.port ? ':' + location.port : '');
  }
  if (window.parent === window) {
    say('This page opens only inside its Public link.');
    return;
  }
  const tell = (message) => window.parent.postMessage(message, viewer);

  class Refusal extends Error {
    constructor(reason) {
      super(reason);
      this.reason = reason;
    }
  }

  function validPath(path) {
    if (typeof path !== 'string' || !path || path.length > 1024) return false;
    const parts = path.split('/');
    if (parts[0] === '.imprint') return false;
    return parts.every((part) => SEGMENT.test(part) && part !== '.' && part !== '..');
  }

  function mediaOf(type) {
    const media = String(type || '').split(';')[0].trim().toLowerCase();
    return MEDIA.test(media) ? media : 'application/octet-stream';
  }

  // control registers the service worker and waits until it controls this
  // page, so the entry's navigation goes through it. A browser that keeps
  // service workers from running never gets there: it is told so.
  function control() {
    const ready = (async () => {
      await navigator.serviceWorker.register('/sw.js', {scope: '/', updateViaCache: 'none'});
      await navigator.serviceWorker.ready;
      if (navigator.serviceWorker.controller) return;
      await new Promise((resolve) => {
        navigator.serviceWorker.addEventListener('controllerchange', resolve, {once: true});
      });
    })();
    const late = new Promise((resolve, reject) => {
      setTimeout(() => reject(new Refusal('service-worker')), CONTROL_WAIT);
    });
    return Promise.race([ready, late]);
  }

  function open(entry) {
    tell({type: 'opened'});
    location.replace('/' + entry);
  }

  // The pin tool (ADR 0417): the entry page carries it, as the Artifact
  // origin adds it on the dashboard, so the viewer's Comment tool can take
  // spots on the page; the other HTML pages carry it for presence alone
  // (ADR 0425). It loads from the relay, under the reserved /.imprint/.
  const KINDS = ['page', 'document', 'diagram', 'svg', 'image', 'code', 'deck'];
  const BODY_END = Array.from('</body', (c) => c.charCodeAt(0));

  // lastBodyEnd is where the page's last "</body" starts, in any case, or -1.
  function lastBodyEnd(page) {
    for (let i = page.length - BODY_END.length; i >= 0; i--) {
      // Letters match in either case: 0x20 lowercases an ASCII capital.
      if (BODY_END.every((code, j) => (j < 2 ? page[i + j] : page[i + j] | 0x20) === code)) return i;
    }
    return -1;
  }

  // withPinTool is an HTML page with the pin tool's script before its last
  // </body>, or at its end; a page in UTF-16 is left as it is. The entry
  // takes Comments; every other page is a page that reports presence alone
  // (ADR 0425), since Comments are pinned on the entry.
  function withPinTool(file, kind, entry) {
    const page = new Uint8Array(file.data);
    if (file.type !== 'text/html' || (page[0] === 0xff && page[1] === 0xfe) || (page[0] === 0xfe && page[1] === 0xff)) {
      return file;
    }
    const deck = kind === 'deck' ? '<script src="/.imprint/deck.js"></script>' : '';
    const tag = new TextEncoder().encode(entry
      ? deck + `<script src="/.imprint/pin.js" data-kind="${KINDS.includes(kind) ? kind : 'page'}"></script>`
      : kind === 'canvas' ? '<script src="/.imprint/canvas.js"></script>'
      : '<script src="/.imprint/pin.js" data-kind="page" data-comments="off"></script>');
    const found = lastBodyEnd(page);
    const at = found === -1 ? page.length : found;
    const out = new Uint8Array(page.length + tag.length);
    out.set(page.subarray(0, at));
    out.set(tag, at);
    out.set(page.subarray(at), at + tag.length);
    return {path: file.path, type: file.type, data: out.buffer};
  }

  async function install(entry, files, expires, kind) {
    if (!validPath(entry) || !Array.isArray(files) || !Number.isFinite(expires)) throw new Refusal('files');
    const items = files.map((file) => {
      if (!file || !validPath(file.path) || !(file.data instanceof ArrayBuffer)) throw new Refusal('files');
      const item = {path: file.path, type: mediaOf(file.type), data: file.data};
      // A Demo's entry is Imprint's player (ADR 0419): Comments on it are on
      // the whole Demo, and the presented pages it holds are not shown as pages.
      return kind !== 'demo' ? withPinTool(item, kind, item.path === entry) : item;
    });
    if (!items.some((file) => file.path === entry)) throw new Refusal('files');
    await caches.delete(CACHE);
    const cache = await caches.open(CACHE);
    for (const file of items) {
      await cache.put(new Request('/' + file.path),
        new Response(file.data, {headers: {'Content-Type': file.type}}));
    }
    // The service worker serves nothing past this time, then removes it all.
    await cache.put(new Request(MANIFEST),
      new Response(JSON.stringify({entry, expires}), {headers: {'Content-Type': 'application/json'}}));
    await control();
    open(entry);
  }

  // reopen serves the page again when it navigated its frame back here: the
  // viewer sent the files once, and they are still in the cache.
  async function reopen() {
    const found = await (await caches.open(CACHE)).match(MANIFEST);
    const entry = found ? (await found.json()).entry : null;
    if (!validPath(entry)) throw new Refusal('files');
    await control();
    open(entry);
  }

  // forget removes what an earlier visit left: the files and the worker.
  async function forget() {
    await caches.delete(CACHE);
    for (const registration of await navigator.serviceWorker.getRegistrations()) {
      await registration.unregister();
    }
    tell({type: 'cleared'});
  }

  if (!('serviceWorker' in navigator) || typeof caches === 'undefined') {
    say('This browser cannot show shared pages here.');
    tell({type: 'failed', reason: 'service-worker'});
    return;
  }

  let busy = false;
  window.addEventListener('message', (event) => {
    if (busy || event.origin !== viewer || event.source !== window.parent) return;
    const message = event.data;
    if (!message || typeof message !== 'object') return;
    let work;
    if (message.type === 'files') {
      work = install(message.entry, message.files, message.expires, message.kind);
    } else if (message.type === 'again') {
      work = reopen();
    } else if (message.type === 'clear') {
      work = forget();
    } else {
      return;
    }
    busy = true;
    work.catch((error) => {
      const reason = error instanceof Refusal && error.reason === 'files' ? 'files' : 'service-worker';
      say(reason === 'files' ? 'The page could not start. Reload to open it again.'
        : 'This browser cannot show shared pages here.');
      tell({type: 'failed', reason});
    });
  });
  tell({type: 'ready'});
})();
