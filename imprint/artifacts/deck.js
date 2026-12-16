/*
 * Imprint's deck script (ADR 0448): fits each top-level <section> into a
 * 16:9 frame, shows one slide at a time, and tells the dashboard which one
 * is shown. The Artifact origin adds it to a deck's entry when the page is
 * opened as a document or frame, as it adds the pin tool with `?pin`.
 *
 * Every message is an object `{imprint: "deck", v: 1, type, ...}`.
 *
 * From the parent:
 *   {type: "hello", seq}
 *     Answer with "ready" and the same `seq`.
 *   {type: "go", index} or {type: "go", id}
 *     Show that slide (0-based index, or its id).
 *
 * To the parent:
 *   {type: "ready", slides: [{id, title}], index, seq?}
 *   {type: "slide", index, id, title}
 *
 * It also listens for the pin tool's "pins" and "focus" from the parent so
 * opening a Comment shows the slide that Comment is on.
 */
(function () {
  'use strict';
  if (window.__imprintDeck) return;
  window.__imprintDeck = true;

  var RATIO = 16 / 9;
  var sections = [];
  var index = 0;
  var pins = {};
  var touch = null;

  function slides() {
    var body = document.body;
    if (!body) return [];
    var found = [];
    for (var i = 0; i < body.children.length; i++) {
      var node = body.children[i];
      if ((node.localName || '').toLowerCase() !== 'section') continue;
      var id = node.id || '';
      var title = (node.getAttribute('data-title') || node.getAttribute('aria-label')
        || (node.querySelector('h1,h2,h3') && node.querySelector('h1,h2,h3').textContent) || id).replace(/\s+/g, ' ').trim();
      found.push({ node: node, id: id, title: title || id });
    }
    return found;
  }

  function send(type, fields) {
    if (window.parent === window) return;
    var message = { imprint: 'deck', v: 1, type: type };
    for (var key in fields) message[key] = fields[key];
    window.parent.postMessage(message, '*');
  }

  function list() {
    return sections.map(function (slide) { return { id: slide.id, title: slide.title }; });
  }

  function ready(seq) {
    var fields = { slides: list(), index: index };
    if (seq) fields.seq = seq;
    send('ready', fields);
  }

  function announce() {
    var slide = sections[index];
    if (!slide) return;
    send('slide', { index: index, id: slide.id, title: slide.title });
  }

  function show(next) {
    if (!sections.length) return;
    var at = Math.max(0, Math.min(sections.length - 1, next | 0));
    if (at === index && sections[at].node.style.visibility === 'visible') {
      fit();
      return;
    }
    index = at;
    for (var i = 0; i < sections.length; i++) {
      var node = sections[i].node;
      var on = i === index;
      node.style.visibility = on ? 'visible' : 'hidden';
      node.style.pointerEvents = on ? 'auto' : 'none';
      node.setAttribute('aria-hidden', on ? 'false' : 'true');
    }
    fit();
    announce();
  }

  function goId(id) {
    for (var i = 0; i < sections.length; i++) {
      if (sections[i].id === id) { show(i); return; }
    }
  }

  function fit() {
    var slide = sections[index];
    if (!slide) return;
    var node = slide.node;
    var vw = window.innerWidth;
    var vh = window.innerHeight;
    var width = vw;
    var height = width / RATIO;
    if (height > vh) {
      height = vh;
      width = height * RATIO;
    }
    node.style.width = width + 'px';
    node.style.height = height + 'px';
    node.style.left = Math.max(0, (vw - width) / 2) + 'px';
    node.style.top = Math.max(0, (vh - height) / 2) + 'px';
  }

  function styleHost() {
    var style = document.createElement('style');
    style.setAttribute('data-imprint-deck', '');
    style.textContent = [
      'html, body { margin: 0; height: 100%; overflow: hidden; background: #0b0d10; }',
      'body > section { position: absolute; box-sizing: border-box; overflow: hidden; margin: 0; }',
      'body > :not(section) { display: none !important; }'
    ].join('\n');
    document.documentElement.appendChild(style);
  }

  function onKey(event) {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
    var key = event.key;
    if (key === 'ArrowRight' || key === 'ArrowDown' || key === ' ' || key === 'PageDown') {
      event.preventDefault();
      show(index + 1);
    } else if (key === 'ArrowLeft' || key === 'ArrowUp' || key === 'PageUp') {
      event.preventDefault();
      show(index - 1);
    } else if (key === 'Home') {
      event.preventDefault();
      show(0);
    } else if (key === 'End') {
      event.preventDefault();
      show(sections.length - 1);
    }
  }

  function onTouchStart(event) {
    if (event.touches.length !== 1) { touch = null; return; }
    touch = { x: event.touches[0].clientX, y: event.touches[0].clientY, at: Date.now() };
  }

  function onTouchEnd(event) {
    if (!touch || event.changedTouches.length !== 1) { touch = null; return; }
    var end = event.changedTouches[0];
    var dx = end.clientX - touch.x;
    var dy = end.clientY - touch.y;
    var dt = Date.now() - touch.at;
    touch = null;
    if (dt > 800) return;
    if (Math.abs(dx) < 40 || Math.abs(dx) < Math.abs(dy)) return;
    if (dx < 0) show(index + 1);
    else show(index - 1);
  }

  function sectionOf(element) {
    for (var node = element; node && node !== document.body; node = node.parentElement) {
      if ((node.localName || '').toLowerCase() === 'section' && node.parentElement === document.body) {
        for (var i = 0; i < sections.length; i++) {
          if (sections[i].node === node) return i;
        }
      }
    }
    return -1;
  }

  function elementAt(path) {
    if (!path) return document.body;
    var steps = path.split(' > ');
    var node = document.body;
    for (var i = 0; i < steps.length; i++) {
      var match = /^([A-Za-z][A-Za-z0-9-]{0,63}):nth-of-type\(([1-9][0-9]{0,4})\)$/.exec(steps[i]);
      if (!match || !node) return null;
      var tag = match[1].toLowerCase();
      var nth = parseInt(match[2], 10);
      var count = 0;
      var next = null;
      for (var c = 0; c < node.children.length; c++) {
        var child = node.children[c];
        if ((child.localName || '').toLowerCase() === tag) {
          count += 1;
          if (count === nth) { next = child; break; }
        }
      }
      node = next;
    }
    return node;
  }

  function onMessage(event) {
    if (event.source !== window.parent || !event.data || typeof event.data !== 'object') return;
    var data = event.data;
    if (data.imprint === 'deck' && data.v === 1) {
      if (data.type === 'hello') ready(data.seq);
      else if (data.type === 'go') {
        if (typeof data.index === 'number') show(data.index);
        else if (typeof data.id === 'string') goId(data.id);
      }
      return;
    }
    if (data.imprint !== 'pin' || data.v !== 1) return;
    if (data.type === 'pins' && Array.isArray(data.pins)) {
      pins = {};
      for (var i = 0; i < data.pins.length; i++) {
        var item = data.pins[i];
        if (item && typeof item.id === 'string') pins[item.id] = item;
      }
    } else if (data.type === 'focus' && typeof data.id === 'string') {
      var pin = pins[data.id];
      if (!pin || !pin.pin || pin.pin.type !== 'element') return;
      var el = elementAt(pin.pin.path);
      var at = sectionOf(el);
      if (at >= 0) show(at);
    }
  }

  function start() {
    sections = slides();
    if (!sections.length) return;
    styleHost();
    for (var i = 0; i < sections.length; i++) {
      var node = sections[i].node;
      node.style.visibility = 'hidden';
      node.style.pointerEvents = 'none';
      node.setAttribute('aria-hidden', 'true');
    }
    show(0);
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', fit);
    window.addEventListener('orientationchange', fit);
    window.addEventListener('touchstart', onTouchStart, { passive: true });
    window.addEventListener('touchend', onTouchEnd, { passive: true });
    window.addEventListener('message', onMessage);
    ready();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
