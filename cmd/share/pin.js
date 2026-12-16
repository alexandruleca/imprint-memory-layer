/*
 * Imprint's pin tool (ADR 0417): the script that runs inside an Artifact's
 * frame so the person can pin a Comment to a spot of a Version, and that
 * draws the Comments' pins there. Plain JavaScript without dependencies: the
 * Artifact origin adds it to a Version's entry page when the dashboard asks
 * (`?pin`), and a Public link's viewer can add the same file to its frame.
 * A Public link adds it to every HTML page of the visitor's copy, the pages
 * other than the entry with `data-comments="off"` on its script element:
 * there it only reports presence (below), since Comments are pinned on the
 * entry alone. It ignores "mode", "pins" and "focus" and answers "ready"
 * with `comments: false`, so a Comment written there is on the whole page.
 *
 * The frame runs at an opaque origin, so its messages arrive with the origin
 * "null": the page that holds the frame (the parent) must take a message only
 * when `event.source` is the frame's window, and check its shape. This script
 * takes messages only from its parent window. The page's own scripts share
 * this window and can send the same messages, so a parent treats a spot as a
 * suggestion: the person writes and saves the Comment outside the frame. The
 * frame is never given a Comment's text.
 *
 * Every message is an object `{imprint: "pin", v: 1, type, ...}`.
 *
 * From the parent:
 *   {type: "hello", seq}
 *     Answer with "ready" and the same `seq`, a positive integer: the
 *     parent asks before it sends pins or the mode, so they go only to a
 *     page that runs this script.
 *   {type: "mode", on: boolean}
 *     Comment mode: the next click (or, in a document or code, a selection)
 *     takes a spot instead of reaching the page.
 *   {type: "pins", pins: [{id, label, pin, state, visitor}]}
 *     Draw these pins, replacing those drawn: `id` a string of at most 16
 *     characters, `label` what the pin shows (at most 4 characters), `pin`
 *     a spot as below, `state` "open", "resolved" or "new" (the spot being
 *     written about), `visitor` true for a visitor's Comment.
 *   {type: "focus", id}
 *     Scroll that pin into view and mark it.
 *   {type: "locate", seq, spots: [spot]}
 *     Answer "located" with where each spot (as below) is, the same `seq`.
 *   {type: "track", on: boolean, limit}
 *     Presence (ADR 0425), which a Public link's viewer asks for while its
 *     visitor sees their own copy during a Presentation, with Follow off or
 *     following there (ADR 0426): while on, the script reports
 *     the pointer ("pointer"), pings ("ping"), a touch screen ("touch") and
 *     where on the page the visitor is ("where"). An Alt-click pings instead
 *     of reaching the page, and so does a long press on a touch screen.
 *     `limit`, a whole number, is the longest path an element spot may
 *     name: past it the spot is the nearest ancestor's whose path fits.
 *   {type: "arm", on: boolean}
 *     While tracking: the next click or tap pings instead of reaching the
 *     page (the viewer's Ping button).
 *   {type: "top", pin, smooth: boolean}
 *     Following (ADR 0426), which a Public link's viewer asks for while its
 *     visitor follows a Presentation in their own copy: scroll so the spot
 *     `pin` (an element or a point) is at the top of the view, through every
 *     box that scrolls around it; `smooth` glides there when it is less than
 *     a view and a half away. The body counts as such a box when it scrolls
 *     itself instead of the window (`html, body {height: 100%; overflow-x:
 *     hidden}`). The spot is kept there as the page's layout changes (late
 *     pictures, fonts, a resize) until the next "top", one with `pin` null,
 *     the visitor's own wheel, touch, key or click, or a scroll of the view
 *     this script did not make that takes the spot from the top (a
 *     scrollbar dragged, the page's own script). A spot not on this page
 *     leaves the view as it is.
 *
 * To the parent:
 *   {type: "ready", kind, seq, comments}
 *                                    the script runs; `kind` is the Version's Kind,
 *                                    `seq` only when it answers a "hello",
 *                                    `comments` false only where it takes no
 *                                    Comments (`data-comments="off"`)
 *   {type: "spot", pin, at: {x, y}}  the person took a spot; `at` is where, in
 *                                    the frame's viewport (CSS pixels)
 *   {type: "placed", placed: [id], missing: [id]}
 *                                    which pins were drawn and which spots
 *                                    are not on this page
 *   {type: "open", id}               the person clicked a pin
 *   {type: "escape"}                 the person pressed Escape in Comment mode
 *   {type: "located", seq, at: [{x, y, boxes} | null]}
 *                                    where each spot of a "locate" is, in the
 *                                    frame's viewport (CSS pixels), and the
 *                                    boxes it covers ([{x, y, w, h}]: an
 *                                    element's, a passage's lines, none for a
 *                                    point); null for one not on this page
 *   While tracking:
 *   {type: "pointer", pin}           the mouse or pen pointer is over the spot
 *                                    `pin` (an element or a point, never a
 *                                    passage, its fractions to 4 places), or
 *                                    null once it left the page; at most every
 *                                    100 ms, never for a touch
 *   {type: "ping", pin}              an Alt-click, a click while armed, or a
 *                                    long press, at the spot `pin` (as above)
 *   {type: "touch"}                  a touch screen was touched
 *   {type: "where", path, heading}   when tracking starts and whenever either
 *                                    changes, at most every 300 ms: the page's
 *                                    path on its origin (location.pathname)
 *                                    and the heading nearest the top of the
 *                                    view, as the Presentation bridge finds it
 *                                    (imprint/artifacts/present.js), "" for none
 *
 * A spot (`pin`) is one of:
 *   {type: "element", path, x, y}    an element by its path from the body,
 *       each step `tag:nth-of-type(n)` joined by " > " ("" is the body), and
 *       the spot inside it as fractions of its box;
 *   {type: "point", x, y}            a point of the picture (Kinds image and
 *       svg), as fractions of it;
 *   {type: "passage", quote, prefix, suffix}
 *       a passage of the text, with up to 32 characters before and after
 *       it; all three with every run of whitespace one space.
 * imprint/artifacts/anchors.py reads the same spots on the server.
 */
(function () {
  'use strict';
  var script = document.currentScript;
  var KIND = (script && script.getAttribute('data-kind')) || 'page';
  // Off on a Public link's pages other than the entry: presence alone.
  var COMMENTS = !(script && script.getAttribute('data-comments') === 'off');
  if (script && script.parentNode) script.parentNode.removeChild(script);
  // Only in the dashboard's frame: not in a page opened alone, nor in a frame a Version's page holds.
  if (window.__imprintPin || window.parent === window || window.parent !== window.top) return;
  window.__imprintPin = true;

  var CONTEXT = 32;
  var QUOTE_CHARS = 500;
  var MAX_STEPS = 64;
  var TAG = /^[A-Za-z][A-Za-z0-9-]{0,63}$/;
  var STEP = /^[A-Za-z][A-Za-z0-9-]{0,63}:nth-of-type\([1-9][0-9]{0,4}\)$/;
  var SPACE = /[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]/;
  var WORD = /[\p{L}\p{N}_]/u;
  var UNREAD = { script: 1, style: 1, noscript: 1, template: 1 };
  var TEXT_KINDS = { document: 1, code: 1 };
  var PICTURES = { image: 1, svg: 1 };

  var mode = false;
  var shown = [];
  var reported = '';
  var host = null;
  var root = null;
  var catcher = null;

  function send(type, fields) {
    var message = { imprint: 'pin', v: 1, type: type };
    for (var key in fields) message[key] = fields[key];
    window.parent.postMessage(message, '*');
  }

  function ready(seq) {
    var fields = { kind: KIND };
    if (seq) fields.seq = seq;
    if (!COMMENTS) fields.comments = false;
    send('ready', fields);
  }

  // -- The text of the body, whitespace collapsed, with where each character came from --

  // The last text read, until the body changes (the MutationObserver below drops it): locating a passage ten times
  // a second reads the whole text once, and finds the passage once.
  var textRead = null;
  var watched = null;

  function textMap() {
    if (!watched || watched !== document.body) return readText();
    if (!textRead) {
      textRead = readText();
      textRead.found = {};
    }
    return textRead;
  }

  function readText() {
    var nodes = [];
    var offsets = [];
    var text = '';
    var space = false;
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        for (var up = node.parentNode; up && up !== document.body; up = up.parentNode) {
          if (UNREAD[(up.localName || '').toLowerCase()]) return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    for (var node = walker.nextNode(); node; node = walker.nextNode()) {
      var value = node.nodeValue;
      for (var i = 0; i < value.length; i++) {
        var blank = SPACE.test(value[i]);
        if (blank && space) continue;
        space = blank;
        text += blank ? ' ' : value[i];
        nodes.push(node);
        offsets.push(i);
      }
    }
    return { text: text, nodes: nodes, offsets: offsets };
  }

  function commonEnd(a, b) {
    var n = 0;
    while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n++;
    return n;
  }

  function commonStart(a, b) {
    var n = 0;
    while (n < a.length && n < b.length && a[n] === b[n]) n++;
    return n;
  }

  /** Where `quote` is in `text`: its one place, else the one whose text around it is most like
   * `prefix` and `suffix`, the first of equals; -1 when it is not there (as anchors.find_passage). */
  function findPassage(text, quote, prefix, suffix) {
    if (!quote) return -1;
    var best = -1;
    var score = -1;
    for (var start = text.indexOf(quote); start !== -1; start = text.indexOf(quote, start + 1)) {
      var end = start + quote.length;
      var found = commonEnd(text.slice(Math.max(0, start - prefix.length), start), prefix) +
        commonStart(text.slice(end, end + suffix.length), suffix);
      if (found > score) { best = start; score = found; }
    }
    return best;
  }

  function rangeOf(map, start, end) {
    if (start < 0 || end <= start || end > map.text.length) return null;
    var range = document.createRange();
    range.setStart(map.nodes[start], map.offsets[start]);
    range.setEnd(map.nodes[end - 1], map.offsets[end - 1] + 1);
    return range;
  }

  /** Where an edge of `range` falls in the text: for 'start' the first character that begins
   * at or after it, for 'end' the first character that ends after it (so a selection ending
   * inside a text node stops at its last selected character). Characters are in document
   * order, so a binary search finds it. */
  function indexAt(map, range, edge) {
    var low = 0;
    var high = map.nodes.length;
    while (low < high) {
      var middle = (low + high) >> 1;
      var where = range.comparePoint(map.nodes[middle], map.offsets[middle] + (edge === 'start' ? 0 : 1));
      if (where < 0 || (edge !== 'start' && where === 0)) low = middle + 1;
      else high = middle;
    }
    return low;
  }

  function passage(map, start, end) {
    while (start < end && map.text[start] === ' ') start++;
    while (end > start && map.text[end - 1] === ' ') end--;
    if (end <= start) return null;
    if (end - start > QUOTE_CHARS) end = start + QUOTE_CHARS;
    return {
      type: 'passage', quote: map.text.slice(start, end),
      prefix: map.text.slice(Math.max(0, start - CONTEXT), start), suffix: map.text.slice(end, end + CONTEXT),
    };
  }

  function selected() {
    var selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
    var range = selection.getRangeAt(0);
    if (!document.body.contains(range.commonAncestorContainer)) return null;
    var map = textMap();
    return passage(map, indexAt(map, range, 'start'), indexAt(map, range, 'end'));
  }

  function caretAt(x, y) {
    if (document.caretPositionFromPoint) {
      var position = document.caretPositionFromPoint(x, y);
      return position && { node: position.offsetNode, offset: position.offset };
    }
    if (document.caretRangeFromPoint) {
      var range = document.caretRangeFromPoint(x, y);
      return range && { node: range.startContainer, offset: range.startOffset };
    }
    return null;
  }

  /** The word under a click in a document or code, as a passage. */
  function wordAt(x, y) {
    var caret = caretAt(x, y);
    if (!caret || !caret.node || caret.node.nodeType !== 3) return null;
    var map = textMap();
    var range = document.createRange();
    range.setStart(caret.node, Math.min(caret.offset, caret.node.nodeValue.length));
    var at = indexAt(map, range, 'start');
    if (at >= map.text.length || !WORD.test(map.text[at])) {
      if (at > 0 && WORD.test(map.text[at - 1])) at -= 1;
      else return null;
    }
    var start = at;
    var end = at + 1;
    while (start > 0 && WORD.test(map.text[start - 1])) start--;
    while (end < map.text.length && WORD.test(map.text[end])) end++;
    return passage(map, start, end);
  }

  // -- Elements and pictures --

  function pathOf(element) {
    var steps = [];
    var node = element;
    while (node && node !== document.body && node.parentElement) {
      var tag = node.localName;
      if (!TAG.test(tag)) { steps = []; node = node.parentElement; continue; }
      var place = 1;
      for (var sibling = node.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
        if (sibling.localName === tag) place++;
      }
      steps.unshift(tag + ':nth-of-type(' + place + ')');
      node = node.parentElement;
    }
    if (node !== document.body) return null;
    return steps.slice(0, MAX_STEPS).join(' > ');
  }

  function elementAt(path) {
    if (path === '') return document.body;
    var steps = path.split(' > ');
    if (steps.length > MAX_STEPS || !steps.every(function (step) { return STEP.test(step); })) return null;
    try { return document.body.querySelector(':scope > ' + path); } catch (e) { return null; }
  }

  function fraction(value, low, size) {
    return size > 0 ? Math.min(1, Math.max(0, (value - low) / size)) : 0.5;
  }

  function picture() {
    return document.querySelector('body img, body svg');
  }

  function under(x, y) {
    var found = document.elementsFromPoint(x, y);
    for (var i = 0; i < found.length; i++) {
      if (found[i] !== host && document.body.contains(found[i])) return found[i];
    }
    return document.body;
  }

  function spotAt(x, y) {
    if (PICTURES[KIND]) {
      var image = picture();
      if (!image) return null;
      var box = image.getBoundingClientRect();
      if (x < box.left || x > box.right || y < box.top || y > box.bottom) return null;
      return { type: 'point', x: fraction(x, box.left, box.width), y: fraction(y, box.top, box.height) };
    }
    if (TEXT_KINDS[KIND]) {
      var word = wordAt(x, y);
      if (word) return word;
    }
    var element = under(x, y);
    var path = pathOf(element);
    if (path === null) return null;
    var target = elementAt(path) || document.body;
    var rect = target.getBoundingClientRect();
    return { type: 'element', path: path, x: fraction(x, rect.left, rect.width), y: fraction(y, rect.top, rect.height) };
  }

  function take(spot, x, y) {
    if (spot) send('spot', { pin: spot, at: { x: Math.round(x), y: Math.round(y) } });
  }

  // -- Comment mode --

  function ensureLayer() {
    if (host) return;
    host = document.createElement('div');
    var style = 'position:absolute;left:0;top:0;width:0;height:0;margin:0;padding:0;border:0;overflow:visible;' +
      'z-index:2147483647;pointer-events:none;display:block;transform:none;filter:none';
    host.setAttribute('style', style.replace(/;/g, ' !important;'));
    host.setAttribute('data-imprint-pins', '');
    root = host.attachShadow({ mode: 'open' });
    var sheet = document.createElement('style');
    sheet.textContent = [
      ':host{all:initial}',
      '.pin{position:absolute;box-sizing:border-box;min-width:22px;height:22px;margin:-22px 0 0 -2px;padding:0 6px;',
      'border-radius:11px 11px 11px 2px;border:2px solid #fff;background:#d97706;color:#fff;cursor:pointer;',
      'font:600 12px/18px system-ui,-apple-system,"Segoe UI",sans-serif;text-align:center;pointer-events:auto;',
      'box-shadow:0 1px 4px rgba(0,0,0,.35)}',
      '.pin.visitor{background:#7c3aed}.pin.resolved{background:#6b7280;opacity:.75}.pin.new{background:#2563eb}',
      '.pin.focus{outline:3px solid #2563eb;outline-offset:2px}',
      '.mark{position:absolute;background:rgba(217,119,6,.22);border-bottom:2px solid rgba(217,119,6,.8);pointer-events:none}',
      '.mark.new{background:rgba(37,99,235,.2);border-color:rgba(37,99,235,.8)}',
      '.mark.resolved{background:rgba(107,114,128,.15);border-color:rgba(107,114,128,.5)}',
      '.catch{position:fixed;inset:0;cursor:crosshair;pointer-events:auto;background:transparent}',
    ].join('');
    root.appendChild(sheet);
    document.documentElement.appendChild(host);
  }

  function setMode(on) {
    mode = !!on;
    ensureLayer();
    if (mode && !TEXT_KINDS[KIND] && !catcher) {
      catcher = document.createElement('div');
      catcher.className = 'catch';
      catcher.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
        take(spotAt(event.clientX, event.clientY), event.clientX, event.clientY);
      });
      root.appendChild(catcher);
    } else if (!mode && catcher) {
      catcher.remove();
      catcher = null;
    }
    document.documentElement.style.cursor = mode && TEXT_KINDS[KIND] ? 'text' : '';
  }

  // In a document or code the person selects a passage, or clicks a word; links do not open meanwhile.
  var tookSelection = false;
  function ours(event) {
    return !mode || !TEXT_KINDS[KIND] || (host && event.composedPath().indexOf(host) !== -1);
  }
  document.addEventListener('mouseup', function (event) {
    if (ours(event)) return;
    var spot = selected();
    if (!spot) return;
    tookSelection = true;
    setTimeout(function () { tookSelection = false; }, 0);
    take(spot, event.clientX, event.clientY);
  }, true);
  document.addEventListener('click', function (event) {
    if (ours(event)) return;
    event.preventDefault();
    event.stopPropagation();
    if (!tookSelection) take(spotAt(event.clientX, event.clientY), event.clientX, event.clientY);
  }, true);

  document.addEventListener('keydown', function (event) {
    if (mode && event.key === 'Escape') send('escape', {});
  }, true);

  // -- Drawing pins --

  function validPin(pin) {
    if (!pin || typeof pin !== 'object') return false;
    var inside = function (value) { return typeof value === 'number' && isFinite(value) && value >= 0 && value <= 1; };
    if (pin.type === 'element') return typeof pin.path === 'string' && pin.path.length <= 2048 && inside(pin.x) && inside(pin.y);
    if (pin.type === 'point') return inside(pin.x) && inside(pin.y);
    if (pin.type === 'passage') {
      return typeof pin.quote === 'string' && pin.quote.length > 0 && pin.quote.length <= QUOTE_CHARS &&
        typeof pin.prefix === 'string' && pin.prefix.length <= 64 && typeof pin.suffix === 'string' && pin.suffix.length <= 64;
    }
    return false;
  }

  function where(item, map) {
    var pin = item.pin;
    var scrollX = window.scrollX;
    var scrollY = window.scrollY;
    if (pin.type === 'point') {
      var image = picture();
      if (!image) return null;
      var box = image.getBoundingClientRect();
      return { x: box.left + pin.x * box.width + scrollX, y: box.top + pin.y * box.height + scrollY, marks: [] };
    }
    if (pin.type === 'element') {
      var element = elementAt(pin.path);
      if (!element) return null;
      var rect = element.getBoundingClientRect();
      if (!rect.width && !rect.height) return null;
      return { x: rect.left + pin.x * rect.width + scrollX, y: rect.top + pin.y * rect.height + scrollY, marks: [] };
    }
    var key = JSON.stringify([pin.quote, pin.prefix, pin.suffix]);
    var start = map.found && key in map.found ? map.found[key] : findPassage(map.text, pin.quote, pin.prefix, pin.suffix);
    if (map.found) map.found[key] = start;
    var range = start < 0 ? null : rangeOf(map, start, start + pin.quote.length);
    if (!range) return null;
    var rects = Array.prototype.slice.call(range.getClientRects()).filter(function (r) { return r.width || r.height; });
    if (!rects.length) return null;
    var last = rects[rects.length - 1];
    return {
      x: last.right + scrollX, y: last.top + scrollY, range: range,
      marks: rects.map(function (r) { return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; }),
    };
  }

  function elementOf(pin, spot) {
    return pin.type === 'element' ? elementAt(pin.path) : pin.type === 'point' ? picture() : spot.range.startContainer.parentElement;
  }

  // A deck (ADR 0454) lays its slides over each other and shows one: the pins of the others are placed, not drawn.
  var UNSEEN_SLIDE = 'body > section[data-imprint-slide="off"]';

  var focused = null;

  function draw() {
    if (!shown.length && !host) return;
    ensureLayer();
    Array.prototype.slice.call(root.querySelectorAll('.pin, .mark')).forEach(function (node) { node.remove(); });
    var map = shown.some(function (item) { return item.pin.type === 'passage'; }) ? textMap() : null;
    var placed = [];
    var missing = [];
    shown.forEach(function (item) {
      var spot = where(item, map);
      if (!spot) { missing.push(item.id); return; }
      placed.push(item.id);
      if (KIND === 'deck' && elementOf(item.pin, spot).closest(UNSEEN_SLIDE)) return;
      var state = item.state === 'new' ? 'new' : item.state === 'resolved' ? 'resolved' : '';
      spot.marks.forEach(function (box) {
        var mark = document.createElement('div');
        mark.className = 'mark ' + state;
        mark.style.cssText = 'left:' + box.x + 'px;top:' + box.y + 'px;width:' + box.w + 'px;height:' + box.h + 'px';
        root.appendChild(mark);
      });
      var pin = document.createElement('button');
      pin.type = 'button';
      pin.className = ['pin', state, item.visitor ? 'visitor' : '', focused === item.id ? 'focus' : ''].join(' ');
      pin.textContent = item.label;
      pin.setAttribute('aria-label', 'Comment ' + item.label);
      pin.style.left = spot.x + 'px';
      pin.style.top = spot.y + 'px';
      pin.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
        send('open', { id: item.id });
      });
      root.appendChild(pin);
    });
    var report = JSON.stringify([placed, missing]);
    if (report !== reported) {
      reported = report;
      send('placed', { placed: placed, missing: missing });
    }
  }

  var queued = false;
  function redraw() {
    if (queued) return;
    queued = true;
    setTimeout(function () { queued = false; draw(); }, 150);
  }

  function focus(id) {
    focused = id;
    var item = shown.filter(function (entry) { return entry.id === id; })[0];
    var find = function () { return item && where(item, item.pin.type === 'passage' ? textMap() : null); };
    var spot = find();
    if (spot) {
      var element = elementOf(item.pin, spot);
      if (element && KIND === 'deck') element.dispatchEvent(new CustomEvent('imprint-reveal', { bubbles: true }));
      if (element) scrollAround(element, find, 0.5, false);
      var across = find();
      if (across && !bodyScroller()) window.scrollTo({ left: Math.max(0, across.x - window.innerWidth / 2), top: window.scrollY });
    }
    draw();
  }

  // -- Presence (ADR 0425): the visitor's pointer, pings and where they are, while tracking --

  var tracking = null;
  var armed = null;
  var press = null;
  var pressed = 0;
  var pointerTimer = null;
  var pointerLast = 0;
  var pointerNext = undefined;
  var whereTimer = null;
  var whereSent = null;
  var HEADING_CHARS = 200;

  function round4(value) { return Math.round(value * 10000) / 10000; }

  /** The spot under a pointer: a point of the picture, else the element there or its nearest
   * ancestor whose path fits the limit; never a passage. */
  function pointerSpot(x, y) {
    if (PICTURES[KIND]) {
      var image = picture();
      var box = image && image.getBoundingClientRect();
      if (box && x >= box.left && x <= box.right && y >= box.top && y <= box.bottom) {
        return { type: 'point', x: round4(fraction(x, box.left, box.width)), y: round4(fraction(y, box.top, box.height)) };
      }
    }
    var path = pathOf(under(x, y));
    var steps = path ? path.split(' > ') : [];
    while (steps.length && steps.join(' > ').length > tracking.limit) steps.pop();
    path = steps.join(' > ');
    var rect = (elementAt(path) || document.body).getBoundingClientRect();
    return { type: 'element', path: path, x: round4(fraction(x, rect.left, rect.width)), y: round4(fraction(y, rect.top, rect.height)) };
  }

  function sendPointer(pin) {
    pointerNext = pin;
    if (pointerTimer !== null) return;
    pointerTimer = setTimeout(function () {
      pointerTimer = null;
      pointerLast = Date.now();
      if (tracking) send('pointer', { pin: pointerNext });
    }, Math.max(0, pointerLast + 100 - Date.now()));
  }

  function ping(x, y) {
    send('ping', { pin: pointerSpot(x, y) });
  }

  function headingText(element) {
    var text = (element.textContent || '').split(SPACE).filter(Boolean).join(' ');
    return text.length > HEADING_CHARS ? text.slice(0, HEADING_CHARS) : text;
  }

  /** As the bridge: the last heading whose top is in the upper third of the view or above it, else the first below. */
  function nearestHeading() {
    var line = window.innerHeight / 3;
    var above = null;
    var below = null;
    var all = document.querySelectorAll('h1, h2, h3, h4, h5, h6');
    for (var i = 0; i < all.length; i++) {
      var rect = all[i].getBoundingClientRect();
      if (!rect.width && !rect.height) continue;
      if (rect.top <= line) above = all[i];
      else if (!below) below = all[i];
    }
    var found = above || below;
    return found ? headingText(found) : '';
  }

  function reportWhere() {
    whereTimer = null;
    if (!tracking) return;
    var now = { path: location.pathname, heading: nearestHeading() };
    if (whereSent && whereSent.path === now.path && whereSent.heading === now.heading) return;
    whereSent = now;
    send('where', now);
  }

  function whereSoon() {
    if (tracking && whereTimer === null) whereTimer = setTimeout(reportWhere, 300);
  }

  function setArmed(on) {
    if (on && tracking && !armed) {
      ensureLayer();
      armed = document.createElement('div');
      armed.className = 'catch ping';
      armed.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
        setArmed(false);
        ping(event.clientX, event.clientY);
      });
      root.appendChild(armed);
    } else if (!on && armed) {
      armed.remove();
      armed = null;
    }
  }

  function setTracking(on, limit) {
    var started = on && !tracking;
    tracking = on ? { limit: limit } : null;
    if (!tracking) {
      setArmed(false);
      cancelPress();
      return;
    }
    if (started) {
      whereSent = null;
      reportWhere();
    }
  }

  function cancelPress() {
    if (press) clearTimeout(press.timer);
    press = null;
  }

  document.addEventListener('pointermove', function (event) {
    if (!tracking) return;
    if (event.pointerType === 'touch') {
      if (press && Math.abs(event.clientX - press.x) + Math.abs(event.clientY - press.y) > 10) cancelPress();
      return;
    }
    sendPointer(pointerSpot(event.clientX, event.clientY));
  }, { capture: true, passive: true });
  document.addEventListener('pointerout', function (event) {
    if (tracking && !event.relatedTarget && event.pointerType !== 'touch') sendPointer(null);
  }, true);
  document.addEventListener('pointerdown', function (event) {
    if (!tracking || event.pointerType !== 'touch' || mode) return;
    send('touch', {});
    cancelPress();
    var x = event.clientX;
    var y = event.clientY;
    press = { x: x, y: y, timer: setTimeout(function () {
      press = null;
      pressed = Date.now();
      if (tracking) ping(x, y);
    }, 500) };
  }, { capture: true, passive: true });
  document.addEventListener('pointerup', cancelPress, true);
  document.addEventListener('pointercancel', cancelPress, true);
  // An Alt-click pings and does not reach the page; nor does what follows a long press.
  document.addEventListener('click', function (event) {
    if (!tracking || mode) return;
    if (Date.now() - pressed < 1000) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (!event.altKey || (host && event.composedPath().indexOf(host) !== -1)) return;
    event.preventDefault();
    event.stopPropagation();
    ping(event.clientX, event.clientY);
  }, true);
  document.addEventListener('contextmenu', function (event) {
    if (tracking && Date.now() - pressed < 1000) event.preventDefault();
  }, true);
  window.addEventListener('scroll', whereSoon, { capture: true, passive: true });
  window.addEventListener('resize', whereSoon);

  /** Where a spot is in the frame's viewport, with the boxes it covers, or null. */
  function locate(spots) {
    var map = spots.some(function (spot) { return validPin(spot) && spot.type === 'passage'; }) ? textMap() : null;
    var round1 = function (value) { return Math.round(value * 10) / 10; };
    return spots.map(function (spot) {
      if (!validPin(spot)) return null;
      var found = where({ pin: spot }, map);
      if (!found) return null;
      // An element's own box; a passage's lines, as its marks are drawn.
      var rect = spot.type === 'element' ? elementAt(spot.path).getBoundingClientRect() : null;
      var boxes = rect ? [{ x: round1(rect.left), y: round1(rect.top), w: round1(rect.width), h: round1(rect.height) }]
        : found.marks.map(function (box) {
          return { x: round1(box.x - window.scrollX), y: round1(box.y - window.scrollY), w: round1(box.w), h: round1(box.h) };
        });
      return { x: round1(found.x - window.scrollX), y: round1(found.y - window.scrollY), boxes: boxes };
    });
  }

  // -- Following (ADR 0426): the person's place kept at the top of the view --

  var keeping = null;
  var keepQueued = false;

  function scrolls(box) {
    var style = getComputedStyle(box);
    return /(auto|scroll|overlay)/.test(style.overflowY) && box.scrollHeight > box.clientHeight + 1;
  }

  /** The body when it scrolls itself rather than the window: the root's overflow is not visible, so the body's is
   * its own (`html, body {height: 100%; overflow-x: hidden}`), and its content overflows it. Null otherwise. */
  function bodyScroller() {
    var body = document.body;
    if (!body || body === document.scrollingElement) return null;
    var root = getComputedStyle(document.documentElement);
    if (root.overflowX === 'visible' && root.overflowY === 'visible') return null;
    return scrolls(body) ? body : null;
  }

  // The view's scroller: the body that scrolls itself, else the window (null).
  function scrollTopOf(box) { return box ? box.scrollTop : window.scrollY; }

  function scrollView(box, top, smooth) {
    var target = box || window;
    try {
      target.scrollTo({ left: box ? box.scrollLeft : window.scrollX, top: top, behavior: smooth ? 'smooth' : 'instant' });
    } catch (error) {
      if (box) box.scrollTop = top;
      else window.scrollTo(window.scrollX, top);
    }
  }

  /** Scrolls every box around `element` that scrolls, the innermost first, then the view (the body that scrolls
   * itself, else the window), so the point `find()` gives is `ahead` of the way down each (0: at the top, 0.5: in
   * the middle). Gives the view's scroll it made, {box, from, to}, or null. */
  function scrollAround(element, find, ahead, smooth) {
    var inner = false;
    for (var box = element.parentElement; box && box !== document.body && box !== document.documentElement; box = box.parentElement) {
      if (!scrolls(box)) continue;
      var at = find();
      if (!at) return null;
      box.scrollTop += at.y - window.scrollY - (box.getBoundingClientRect().top + box.clientTop) - box.clientHeight * ahead;
      inner = true;
    }
    var spot = find();
    if (!spot) return null;
    var view = bodyScroller();
    var from = scrollTopOf(view);
    var height = view ? view.clientHeight : window.innerHeight;
    var offset = view ? view.getBoundingClientRect().top + view.clientTop : 0;
    var most = view ? view.scrollHeight - view.clientHeight : document.documentElement.scrollHeight - window.innerHeight;
    var top = Math.min(Math.max(0, most), Math.max(0, from + spot.y - window.scrollY - offset - height * ahead));
    if (Math.abs(top - from) < 1) return { box: view, from: from, to: from };
    var glide = smooth && !inner && Math.abs(top - from) <= height * 1.5;
    scrollView(view, top, glide);
    return { box: view, from: from, to: glide ? top : scrollTopOf(view) };
  }

  // The view's last scroll this script made to keep the spot, to tell the visitor's own scrolls from it.
  var kept = null;

  /** Brings the spot to the top of the view, through every box that scrolls around it, the innermost first. */
  function toTop(pin, smooth) {
    var element = pin.type === 'element' ? elementAt(pin.path) : picture();
    if (!element || !where({ pin: pin }, null)) return;
    kept = scrollAround(element, function () { return where({ pin: pin }, null); }, 0, smooth);
    if (kept) kept.since = Date.now();
  }

  /** The kept spot is at the top of the view, or below it with the view scrolled as far as it goes. */
  function stillOnTop(view) {
    var spot = where({ pin: keeping }, null);
    if (!spot) return false;
    var off = spot.y - window.scrollY - (view ? view.getBoundingClientRect().top + view.clientTop : 0);
    var most = view ? view.scrollHeight - view.clientHeight : document.documentElement.scrollHeight - window.innerHeight;
    return Math.abs(off) <= 4 || (off > 0 && scrollTopOf(view) >= most - 2);
  }

  // A scroll of the view this script did not make (a scrollbar dragged, which may come without a pointerdown, or
  // the page's own script) ends the hold once it takes the spot from the top; one on the way to where this script
  // scrolls, or the browser keeping the content in place as the page above it changes, does not.
  document.addEventListener('scroll', function (event) {
    if (!keeping || !kept) return;
    var view = event.target === document ? null : event.target;
    if (view !== kept.box) return;
    var now = scrollTopOf(view);
    if (Math.abs(now - kept.to) <= 2) {
      kept.from = kept.to;
      return;
    }
    var gliding = Date.now() - kept.since < 1500;
    if (gliding && now >= Math.min(kept.from, kept.to) - 2 && now <= Math.max(kept.from, kept.to) + 2) return;
    if (stillOnTop(view)) kept = { box: view, from: now, to: now, since: 0 };
    else keeping = null;
  }, { capture: true, passive: true });

  function keepSoon() {
    if (!keeping || keepQueued) return;
    keepQueued = true;
    var run = function () { keepQueued = false; if (keeping) toTop(keeping, false); };
    if (window.requestAnimationFrame) window.requestAnimationFrame(run);
    else setTimeout(run, 16);
  }

  // The visitor's own wheel, touch, key or click: the view is theirs until the next "top".
  ['wheel', 'touchstart', 'keydown', 'pointerdown'].forEach(function (type) {
    document.addEventListener(type, function (event) { if (event.isTrusted) keeping = null; }, { capture: true, passive: true });
  });

  window.addEventListener('message', function (event) {
    if (event.source !== window.parent || event.source === window) return;
    var data = event.data;
    if (!data || typeof data !== 'object' || data.imprint !== 'pin' || data.v !== 1) return;
    if (data.type === 'hello' && typeof data.seq === 'number' && data.seq > 0 && data.seq % 1 === 0) ready(data.seq);
    else if (data.type === 'mode' && typeof data.on === 'boolean') {
      if (COMMENTS) setMode(data.on);
    }
    else if (data.type === 'track' && typeof data.on === 'boolean') {
      setTracking(data.on, typeof data.limit === 'number' && data.limit >= 0 && data.limit % 1 === 0 ? data.limit : 0);
    } else if (data.type === 'arm' && typeof data.on === 'boolean') setArmed(data.on);
    else if (data.type === 'top' && (data.pin === null || (validPin(data.pin) && data.pin.type !== 'passage'))) {
      keeping = data.pin && (data.pin.type === 'element' ? { type: 'element', path: data.pin.path, x: data.pin.x, y: data.pin.y }
        : { type: 'point', x: data.pin.x, y: data.pin.y });
      kept = null;
      if (keeping) toTop(keeping, data.smooth === true);
    }
    else if (data.type === 'locate' && typeof data.seq === 'number' && data.seq % 1 === 0 && Array.isArray(data.spots) &&
      data.spots.length <= 500) send('located', { seq: data.seq, at: locate(data.spots) });
    else if (data.type === 'pins' && Array.isArray(data.pins) && data.pins.length <= 500 && COMMENTS) {
      shown = data.pins.filter(function (item) {
        return item && typeof item.id === 'string' && item.id.length <= 16 && typeof item.label === 'string' &&
          item.label.length <= 4 && validPin(item.pin);
      }).map(function (item) {
        return { id: item.id, label: item.label, pin: item.pin, state: item.state, visitor: item.visitor === true };
      });
      reported = '';
      draw();
    } else if (data.type === 'focus' && typeof data.id === 'string' && COMMENTS) focus(data.id);
  });

  window.addEventListener('resize', function () { redraw(); keepSoon(); });
  document.addEventListener('scroll', redraw, true);
  if (KIND === 'deck') document.addEventListener('imprint-slide', draw);
  window.addEventListener('load', function () { redraw(); keepSoon(); });
  if (window.ResizeObserver) new ResizeObserver(function () { redraw(); keepSoon(); }).observe(document.documentElement);
  // Scripts that draw the page late (a Mermaid diagram, a chart) move the spots.
  if (window.MutationObserver) {
    new MutationObserver(function () { textRead = null; if (shown.length) redraw(); keepSoon(); })
      .observe(document.body, { childList: true, subtree: true, characterData: true });
    watched = document.body;
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { redraw(); keepSoon(); });

  // Exposed for tests of the matching only; the page reaches nothing else of the tool.
  window.__imprintPinMatch = findPassage;
  ready(0);
})();
