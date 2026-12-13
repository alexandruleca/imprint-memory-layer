'use strict';
// The replica of a Presentation (ADR 0418) on a Public link's page origin,
// https://<id>-p.<share host>/.imprint/replica. The viewer frames it while
// the person presents and sends it the events it opened from the sealed
// channel; it never sees the key. It replays them with rrweb's replayer,
// scales the person's window into this one with their pointer labelled with
// their name, and draws the Annotations and the Comments' pins at their spots.
//
// rrweb rebuilds the page into an about:blank frame sandboxed without
// scripts, so nothing of the page runs here. Chromium does not route such a
// frame's requests through this origin's service worker, so the files the
// events name are given by blob: addresses of the visitor's own copy, read
// from the Cache Storage the bootstrap filled (docs/public-link-channels.md).
//
// The Artifact's own page runs on this origin too, in its frame beside this
// one, and can reach this document. It is given nothing the visitor is not
// shown anyway: the replayed page, the person's name and the Comments' pins
// without their text, which the viewer shows. It may draw over the replica,
// as it may draw anything in its own page, but not over the viewer.
(() => {
  const P = self.ImprintPresent;
  const CACHE = 'imprint-share';
  const MANIFEST = '/.imprint/manifest';
  // How far the replica runs behind the newest event of the batch it
  // started from, so the events of later batches play at their pace.
  const BUFFER = 400;
  // rrweb's IncrementalSource numbers.
  const POINTER = new Set([1, 2, 6]); // mouse move, mouse interaction, touch move
  const MOVES = new Set([0, 3, 4, 5, 8, 10, 13, 15]); // what can move a spot
  const CANVAS = 9;

  const status = document.getElementById('status');
  const stage = document.getElementById('stage');
  const say = (text) => {
    status.textContent = text;
    status.hidden = !text;
  };

  const host = location.hostname;
  const label = host.split('.')[0];
  if (!/^[a-z2-7]{24}-p$/.test(label)) {
    say('This is not the page of a Public link.');
    return;
  }
  const viewer = location.protocol + '//' + label.slice(0, -2) + host.slice(label.length) +
    (location.port ? ':' + location.port : '');
  if (window.parent === window) {
    say('This page opens only inside its Public link.');
    return;
  }
  const tell = (message) => window.parent.postMessage(message, viewer);
  if (!P || !self.rrwebReplay) {
    tell({type: 'failed', reason: 'replayer'});
    return;
  }

  // The visitor's own copy, path → blob: address.
  const files = new Map();
  async function loadFiles() {
    const cache = await caches.open(CACHE);
    const found = await cache.match(MANIFEST);
    const manifest = found ? await found.json() : null;
    if (!manifest || !Number.isFinite(manifest.expires) || Date.now() >= manifest.expires) throw new Error('files');
    for (const request of await cache.keys()) {
      const url = new URL(request.url);
      if (url.origin !== location.origin || url.pathname.startsWith('/.imprint/')) continue;
      const response = await cache.match(request);
      if (response) files.set(url.pathname.slice(1), URL.createObjectURL(await response.blob()));
    }
  }

  let replayer = null;
  let layer = null;
  let who = null;
  let person = {width: 0, height: 0};
  let scale = 1;
  let rewrite = (event) => event;
  // The person's clock at the replayer's start, and when that was here.
  let baseline = 0;
  let started = 0;
  let textDirty = true;
  let text = null;
  const marks = new Map();
  const pins = new Map();
  const painting = new Map();

  function drop() {
    if (replayer) {
      try {
        replayer.destroy();
      } catch {
        // already gone
      }
    }
    replayer = null;
    layer = null;
    who = null;
    marks.clear();
    pins.clear();
    painting.clear();
    text = null;
  }

  function create(newest) {
    drop();
    replayer = new self.rrwebReplay.Replayer([], {
      root: stage,
      liveMode: true,
      mouseTail: false,
      showWarning: false,
      // Focusing the replica's inputs would take the visitor's keyboard.
      triggerFocus: false,
    });
    replayer.on('resize', (size) => {
      person = {width: Number(size.width) || 0, height: Number(size.height) || 0};
      layout();
    });
    replayer.on('fullsnapshot-rebuilded', () => {
      textDirty = true;
      say('');
      schedule();
    });
    replayer.on('event-cast', cast);
    layer = document.createElement('div');
    layer.className = 'marks';
    replayer.wrapper.append(layer);
    who = document.createElement('span');
    who.className = 'who';
    const mouse = replayer.wrapper.querySelector('.replayer-mouse');
    if (mouse) mouse.append(who);
    baseline = newest - BUFFER;
    started = performance.now();
    replayer.startLive(baseline);
  }

  function layout() {
    if (!replayer || !person.width || !person.height) return;
    const fit = P.fit(person, {width: window.innerWidth, height: window.innerHeight});
    scale = fit.scale;
    const wrapper = replayer.wrapper;
    wrapper.style.transform = `translate(${fit.left}px, ${fit.top}px) scale(${scale})`;
    wrapper.style.setProperty('--unscale', String(1 / scale));
    layer.style.width = person.width + 'px';
    layer.style.height = person.height + 'px';
    schedule();
  }
  window.addEventListener('resize', layout);

  function cast(event) {
    if (event.type === 2) textDirty = true;
    if (event.type !== 3 || !event.data) {
      schedule();
      return;
    }
    const source = event.data.source;
    if (POINTER.has(source)) replayer.wrapper.classList.add('pointing');
    if (source === CANVAS) paint(event.data);
    if (source === 0) textDirty = true;
    if (MOVES.has(source)) schedule();
  }

  // paint draws a canvas the person's page sampled, about twice a second:
  // rrweb records it as a picture to draw whole, and its replayer draws
  // canvases only with scripts allowed in the replica, which stays without.
  function paint(data) {
    const canvas = replayer.getMirror().getNode(data.id);
    if (!canvas || canvas.nodeName !== 'CANVAS' || typeof canvas.getContext !== 'function') return;
    const commands = Array.isArray(data.commands) ? data.commands : [];
    const draw = commands.find((command) => command && command.property === 'drawImage');
    const bitmap = draw && Array.isArray(draw.args) ? draw.args[0] : null;
    const blob = bitmap && bitmap.rr_type === 'ImageBitmap' && Array.isArray(bitmap.args) ? bitmap.args[0] : null;
    const buffer = blob && blob.rr_type === 'Blob' && Array.isArray(blob.data) ? blob.data[0] : null;
    if (!buffer || buffer.rr_type !== 'ArrayBuffer' || typeof buffer.base64 !== 'string' ||
        typeof blob.type !== 'string' || !blob.type.startsWith('image/')) return;
    const prior = painting.get(data.id) || Promise.resolve();
    painting.set(data.id, prior.then(async () => {
      const bytes = Uint8Array.from(atob(buffer.base64), (c) => c.charCodeAt(0));
      const image = await createImageBitmap(new Blob([bytes], {type: blob.type}));
      const context = canvas.getContext('2d');
      if (context) {
        context.clearRect(0, 0, canvas.width, canvas.height);
        context.drawImage(image, 0, 0);
      }
      image.close();
    }).catch(() => {}));
  }

  // at runs fn when the replica reaches the person's time t, so an
  // Annotation shows as the page it marks does.
  function at(t, fn) {
    const wait = typeof t === 'number' && replayer ? t - (baseline + performance.now() - started) : 0;
    if (wait > 0) setTimeout(fn, Math.min(wait, 10000));
    else fn();
  }

  function take(key, events) {
    if (key) {
      const meta = events[0];
      if (!meta || meta.k !== 'meta') return;
      const rr = events.filter((event) => event.k === 'rr');
      if (!replayer) {
        if (!rr.length) return;
        create(Math.max(...rr.map((event) => event.e.timestamp)));
      }
      rewrite = P.rewriter(meta.base, files, location.origin + '/');
      if (who) who.textContent = meta.name;
      // A key batch carries every Annotation and Comment still shown.
      marks.clear();
      pins.clear();
    } else if (!replayer) {
      return;
    }
    const current = replayer;
    for (const event of events) {
      if (event.k === 'rr') {
        replayer.addEvent(rewrite(event.e));
      } else if (event.k === 'annotation') {
        at(event.t, () => {
          if (replayer !== current) return;
          if (event.op === 'add') marks.set(event.id, event);
          else marks.delete(event.id);
          schedule();
        });
      } else if (event.k === 'comment') {
        if (event.op === 'add') pins.set(event.id, event);
        else pins.delete(event.id);
      }
    }
    schedule();
  }

  // ── Annotations and pins, in the person's CSS pixels: the layer is
  // scaled with the replica, and their labels keep their size ──

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      draw();
    });
  }

  function node(tag, className) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    return element;
  }

  function position(element, x, y, w, h) {
    element.style.left = x + 'px';
    element.style.top = y + 'px';
    if (w !== undefined) {
      element.style.width = w + 'px';
      element.style.height = h + 'px';
    }
  }

  function bubble(parent, words) {
    if (!words) return;
    const box = node('div', 'bubble');
    box.textContent = words;
    parent.append(box);
  }

  function arrow(from, to, words) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'arrow');
    svg.setAttribute('width', String(person.width));
    svg.setAttribute('height', String(person.height));
    const width = 3 / scale;
    const head = 12 / scale;
    const angle = Math.atan2(to.y - from.y, to.x - from.x);
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('x1', String(from.x));
    line.setAttribute('y1', String(from.y));
    line.setAttribute('x2', String(to.x - Math.cos(angle) * head * 0.8));
    line.setAttribute('y2', String(to.y - Math.sin(angle) * head * 0.8));
    line.setAttribute('stroke-width', String(width));
    const tip = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    const side = (turn) => `${to.x - head * Math.cos(angle + turn)},${to.y - head * Math.sin(angle + turn)}`;
    tip.setAttribute('d', `M${to.x},${to.y} L${side(0.45)} L${side(-0.45)} Z`);
    svg.append(line, tip);
    layer.append(svg);
    if (words) {
      const anchor = node('div', 'callout');
      position(anchor, from.x, from.y);
      bubble(anchor, words);
      layer.append(anchor);
    }
  }

  function draw() {
    if (!layer) return;
    layer.replaceChildren();
    const doc = replayer.iframe.contentDocument;
    if (!doc || !doc.body) return;
    const items = [...marks.values(), ...pins.values()];
    if (!items.length) return;
    if (textDirty || !text) {
      text = items.some((item) => item.pin.type === 'passage' || (item.to && item.to.type === 'passage')) ? P.readText(doc) : null;
      textDirty = !text;
    }
    for (const mark of marks.values()) {
      const spot = P.place(doc, mark.pin, text);
      if (!spot) continue;
      if (mark.shape === 'highlight') {
        for (const box of spot.boxes) {
          const shade = node('div', 'highlight');
          position(shade, box.x, box.y, box.w, box.h);
          layer.append(shade);
        }
        const last = spot.boxes[spot.boxes.length - 1];
        if (mark.text) {
          const anchor = node('div', 'callout');
          position(anchor, last.x + last.w, last.y + last.h);
          bubble(anchor, mark.text);
          layer.append(anchor);
        }
      } else if (mark.shape === 'arrow') {
        const end = P.place(doc, mark.to, text);
        if (end) arrow(spot, end, mark.text);
      } else {
        const anchor = node('div', 'callout');
        anchor.dataset.annotation = mark.id;
        position(anchor, spot.x, spot.y);
        bubble(anchor, mark.text);
        layer.append(anchor);
      }
    }
    for (const pin of pins.values()) {
      const spot = P.place(doc, pin.pin, text);
      if (!spot) continue;
      if (pin.pin.type === 'passage') {
        for (const box of spot.boxes) {
          const shade = node('div', 'mark');
          position(shade, box.x, box.y, box.w, box.h);
          layer.append(shade);
        }
      }
      const button = node('button', pin.author === 'visitor' ? 'pin visitor' : 'pin');
      button.type = 'button';
      button.textContent = pin.label;
      button.dataset.comment = pin.id;
      button.setAttribute('aria-label', 'Comment ' + pin.label);
      position(button, spot.x, spot.y);
      button.addEventListener('click', () => tell({type: 'open', id: pin.id}));
      layer.append(button);
    }
  }

  window.addEventListener('message', (event) => {
    if (event.origin !== viewer || event.source !== window.parent) return;
    const message = event.data;
    if (!message || typeof message !== 'object') return;
    if (message.type === 'batch' && Array.isArray(message.events)) {
      take(message.key === true, message.events.map(P.eventOf).filter(Boolean));
    } else if (message.type === 'drop') {
      drop();
      say(typeof message.text === 'string' ? message.text.slice(0, 300) : '');
    }
  });

  loadFiles().then(() => tell({type: 'ready'}), () => {
    say('The presentation cannot be shown here.');
    tell({type: 'failed', reason: 'files'});
  });
})();
