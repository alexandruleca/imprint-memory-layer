/*
 * Istaryo's deck script (ADR 0457): shows a deck one slide at a time. Plain
 * JavaScript without dependencies, which the Artifact origin adds to a deck's
 * entry page as an inline script, as it adds the pin tool with `?pin`.
 *
 * Slides are the <section> elements directly under the body. Each is laid out
 * at 1280 x 720 CSS pixels whatever the frame's size, and scaled to fit it, so
 * a slide looks the same on a phone and on a projector. The others stay laid
 * out but unseen, so charts and pictures on them are ready; anything else
 * directly under the body is not shown.
 *
 * Arrow keys, Page Up and Down, Space, Home and End move between slides, and
 * so does a horizontal swipe. A key the page itself uses, as in a field, is
 * left to it.
 *
 * Every message is an object `{imprint: "deck", v: 1, type, ...}`. As with
 * the pin tool, the frame's origin is opaque: a parent checks `event.source`
 * and treats what it gets as data.
 *
 * From the parent:
 *   {type: "hello", seq}             answer "ready" with the same `seq`
 *   {type: "go", index} or {.., id}  show that slide
 * To the parent:
 *   {type: "ready", slides: [{id, title}], index, seq?}
 *   {type: "slide", index, id, title}  another slide is shown
 *   {type: "step", delta: -1 | 1}      a click, for the parent in full screen
 *   {type: "escape"}                   leave the parent's full screen
 *
 * With the pin tool, through events on the document: "imprint-reveal" on an
 * element shows the slide it is on, and "imprint-slide" says another slide is
 * shown, so the pins are drawn again.
 */
(function () {
  'use strict';
  var script = document.currentScript;
  if (script && script.parentNode) script.parentNode.removeChild(script);
  if (window.__imprintDeck) return;
  window.__imprintDeck = true;

  var WIDTH = 1280;
  var HEIGHT = 720;
  var TITLE_CHARS = 80;
  // A swipe: at least this far across, more across than down, within this time.
  var SWIPE_PX = 40;
  var SWIPE_MS = 800;
  var FIELDS = 'input, textarea, select, audio, video, [contenteditable]:not([contenteditable="false"])';
  var PRESSED = 'button, a[href], summary';

  var slides = [];
  var index = -1;
  var touch = null;

  // imprint/artifacts/deck.py names slides the same way.
  function titleOf(section) {
    var heading = section.querySelector('h1, h2, h3');
    var names = [section.getAttribute('data-title'), section.getAttribute('aria-label'), heading && heading.textContent, section.id];
    for (var i = 0; i < names.length; i++) {
      var name = (names[i] || '').replace(/\s+/g, ' ').trim();
      if (name) return name.slice(0, TITLE_CHARS);
    }
    return '';
  }

  function send(type, fields) {
    if (window.parent === window) return;
    var message = { imprint: 'deck', v: 1, type: type };
    for (var key in fields) message[key] = fields[key];
    window.parent.postMessage(message, '*');
  }

  function ready(seq) {
    var fields = { slides: slides.map(function (slide) { return { id: slide.id, title: slide.title }; }), index: index };
    if (seq) fields.seq = seq;
    send('ready', fields);
  }

  function show(wanted) {
    var next = Math.max(0, Math.min(slides.length - 1, wanted));
    if (next === index) return;
    index = next;
    slides.forEach(function (slide, at) { slide.section.setAttribute('data-imprint-slide', at === index ? 'on' : 'off'); });
    document.dispatchEvent(new CustomEvent('imprint-slide'));
    send('slide', { index: index, id: slides[index].id, title: slides[index].title });
  }

  function showWhere(matches) {
    for (var i = 0; i < slides.length; i++) {
      if (matches(slides[i])) { show(i); return; }
    }
  }

  function fit() {
    var scale = Math.min(window.innerWidth / WIDTH, window.innerHeight / HEIGHT);
    var left = (window.innerWidth - WIDTH * scale) / 2;
    var top = (window.innerHeight - HEIGHT * scale) / 2;
    document.documentElement.style.setProperty('--imprint-deck-fit', 'translate(' + left + 'px, ' + top + 'px) scale(' + scale + ')');
  }

  function addStyle() {
    var style = document.createElement('style');
    style.textContent = [
      'html, body {margin: 0 !important; padding: 0 !important; width: 100% !important; height: 100% !important; overflow: hidden !important}',
      'body > section {position: fixed !important; left: 0 !important; top: 0 !important; margin: 0 !important;',
      '  box-sizing: border-box !important; width: ' + WIDTH + 'px !important; height: ' + HEIGHT + 'px !important;',
      '  min-width: 0 !important; max-width: none !important; min-height: 0 !important; max-height: none !important;',
      // Clip where the browser can: a hidden overflow still scrolls when something in it takes focus.
      '  overflow: hidden !important; overflow: clip !important; transform-origin: 0 0 !important; transform: var(--imprint-deck-fit) !important;',
      '  touch-action: pan-y pinch-zoom}',
      // Opacity too: a child may set its own visibility.
      'body > section[data-imprint-slide="off"] {visibility: hidden !important; opacity: 0 !important; pointer-events: none !important}',
      // Not display: none, which would break the gradients and filters of an SVG kept there for the slides.
      'body > :not(section) {position: absolute !important; width: 0 !important; height: 0 !important; overflow: hidden !important;',
      '  visibility: hidden !important}',
    ].join('\n');
    document.head.appendChild(style);
  }

  function within(event, selector) {
    return event.target instanceof Element && !!event.target.closest(selector);
  }

  function onClick(event) {
    if (event.defaultPrevented || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (within(event, FIELDS) || within(event, PRESSED) || within(event, '[role="button"], [role="link"], [data-imprint-pins]')) return;
    if (window.getSelection() && !window.getSelection().isCollapsed) return;
    send('step', { delta: event.clientX < window.innerWidth / 3 ? -1 : 1 });
  }

  function onKey(event) {
    if (event.key === 'Escape' && !event.defaultPrevented && !event.isComposing) send('escape', {});
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || within(event, FIELDS)) return;
    var next;
    switch (event.key) {
      case ' ':
        if (within(event, PRESSED)) return;
        next = index + (event.shiftKey ? -1 : 1);
        break;
      case 'ArrowRight': case 'ArrowDown': case 'PageDown': next = index + 1; break;
      case 'ArrowLeft': case 'ArrowUp': case 'PageUp': next = index - 1; break;
      case 'Home': next = 0; break;
      case 'End': next = slides.length - 1; break;
      default: return;
    }
    event.preventDefault();
    show(next);
  }

  function onTouchStart(event) {
    var point = event.touches[0];
    touch = event.touches.length === 1 && !within(event, FIELDS) ? { x: point.clientX, y: point.clientY, at: Date.now() } : null;
  }

  function onTouchEnd(event) {
    var from = touch;
    touch = null;
    if (!from || Date.now() - from.at > SWIPE_MS) return;
    var across = event.changedTouches[0].clientX - from.x;
    var down = event.changedTouches[0].clientY - from.y;
    if (Math.abs(across) >= SWIPE_PX && Math.abs(across) > Math.abs(down)) show(index + (across < 0 ? 1 : -1));
  }

  function onMessage(event) {
    var data = event.data;
    if (event.source !== window.parent || event.source === window) return;
    if (!data || typeof data !== 'object' || data.imprint !== 'deck' || data.v !== 1) return;
    if (data.type === 'hello' && typeof data.seq === 'number' && data.seq > 0 && data.seq % 1 === 0) ready(data.seq);
    else if (data.type === 'go' && typeof data.index === 'number' && data.index % 1 === 0) show(data.index);
    else if (data.type === 'go' && typeof data.id === 'string') showWhere(function (slide) { return slide.id === data.id; });
  }

  // The origin adds this script after the last slide, so they are all here.
  slides = Array.prototype.filter.call(document.body.children, function (node) { return node.localName === 'section'; })
    .map(function (section) { return { section: section, id: section.id, title: titleOf(section) }; });
  if (!slides.length) return;  // the page's own scripts removed them
  addStyle();
  fit();
  show(0);
  window.addEventListener('resize', fit);
  window.addEventListener('keydown', onKey);
  window.addEventListener('click', onClick);
  window.addEventListener('touchstart', onTouchStart, { passive: true });
  window.addEventListener('touchend', onTouchEnd, { passive: true });
  window.addEventListener('touchcancel', function () { touch = null; }, { passive: true });
  window.addEventListener('message', onMessage);
  document.addEventListener('imprint-reveal', function (event) {
    showWhere(function (slide) { return slide.section.contains(event.target); });
  });
  ready(0);
})();
