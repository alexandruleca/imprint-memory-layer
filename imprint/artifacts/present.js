/*
 * Imprint's Presentation bridge (ADR 0418): the script that runs inside the
 * presented Version's frame while the person presents a Public link. It
 * starts rrweb's recorder (rrweb 2.4.0's @rrweb/record, vendored in
 * vendor/), hands its events to the dashboard, takes a full snapshot when
 * the dashboard asks, tells it the heading nearest the top of the view and
 * the person's place and pointer as spots of content, and draws the person's
 * Annotations. Plain JavaScript without a build step: the
 * Artifact origin adds it to every HTML page of a Version it serves under the
 * presented folder `<version>/.present-<key>/` the dashboard opens while the
 * person presents, in one inline script after the recorder, inside a
 * function where `vendor.rrwebRecord` is the recorder, so nothing of it is a
 * global of the page (imprint/artifacts/origin.py, `with_present_tool`).
 * Each page the person opens there runs its own bridge, which says which
 * page it is.
 *
 * The frame runs at an opaque origin, so its messages arrive with the origin
 * "null": the dashboard takes a message only when `event.source` is the
 * frame's window, and rebuilds it field by field. This script takes
 * messages only from its parent window. The page's own scripts share this
 * window and can send the same messages, so the dashboard treats what
 * arrives as the page's, never as its own.
 *
 * Nothing Imprint adds to the page is recorded: the pin tool's layer
 * (`[data-imprint-pins]`) and this script's (`[data-imprint-present]`) are
 * rrweb's blocked elements, which it records as empty boxes without their
 * attributes or contents, and both scripts remove their own elements before
 * the recorder starts. rrweb still watches the shadow roots inside those
 * layers, so `scrub` drops what it reports there and gives the page's body as
 * the target of a pointer over them. Password fields are masked, and
 * canvases are sampled twice a second.
 *
 * Every message is an object `{imprint: "present", v: 1, type, ...}`; those
 * to the parent also carry `key`, the presented folder's key from this
 * page's address, which a site outside the Version opened in the frame does
 * not know.
 *
 * From the parent:
 *   {type: "hello", seq}
 *     Answer with "ready" and the same `seq`, a positive integer: the
 *     dashboard asks after each load of the frame, and before it sends the
 *     page anything, whether the page there is still one it presents.
 *   {type: "snapshot"}
 *     Take a full snapshot now; it comes as a "snapshot" message. Before the
 *     recorder has started its first snapshot is on its way, and serves.
 *   {type: "annotations", annotations: [{id, shape, pin, to, text}]}
 *     Draw these, replacing those drawn: `id` a string of at most 16
 *     characters, `shape` "callout", "highlight" or "arrow", `pin` a spot in
 *     the pin tool's shapes (pin.js), `to` the arrow's other end (a spot) or
 *     null, `text` at most 500 characters.
 *   {type: "stop"}
 *     Stop recording.
 *   {type: "locate", key, seq, spots: [{id, page, pin}]}
 *     Where are these spots of visitors' pointers and pings (ADR 0425)?
 *     `seq` a positive integer, each spot's `id` the dashboard's own number
 *     for it in this ask (an integer from 0 to 499), `page` the page of the
 *     Version it is on, `pin` an "element" or "point" spot (pin.js). Answer
 *     with "located" and the same `seq`, then again whenever the view
 *     scrolls or the page's layout changes, until the next "locate"; an
 *     empty list stops that. Spots of another page than this one are left
 *     out of every answer.
 *   {type: "goto", key, page, pin}
 *     Scroll that spot of this page into view, in the middle of the view
 *     where the page allows; a spot of another page is ignored.
 *
 * "locate" and "goto" are taken only with this page's `key`, and carry spots
 * and numbers alone: never whose they are. Nothing is drawn in the page for
 * them; the dashboard draws visitors in its own layer above the frame.
 *
 * To the parent:
 *   {type: "ready", page, version, seq}     the bridge runs, in the page at
 *                                           `page`, its path inside the
 *                                           Version ("" when its address
 *                                           has none), of the Version at
 *                                           `version`, its folder on the
 *                                           origin (`<workspace>/<artifact>/
 *                                           <version>`); `seq` only when it
 *                                           answers a "hello"
 *   {type: "events", events: [event]}       rrweb events, in the order the
 *                                           recorder emitted them
 *   {type: "snapshot", events: [meta, full]}
 *                                           a full snapshot: rrweb's Meta and
 *                                           FullSnapshot events; events
 *                                           emitted before it came first
 *   {type: "where", heading}                the heading nearest the top of
 *                                           the view changed ("" for none)
 *   {type: "located", seq, at: [{id, x, y, where}]}
 *                                           the spots of the "locate"
 *                                           numbered `seq` found on this
 *                                           page, by their `id`: `x` and `y`
 *                                           in CSS pixels from the view's top
 *                                           left corner, `where` "in" inside
 *                                           the view, else "above", "below",
 *                                           "left" or "right" of it
 *   {type: "place", spot}                   the person's place (ADR 0426): the
 *                                           element spot (pin.js) of the
 *                                           content at the top of the view,
 *                                           in the middle across, past any
 *                                           fixed or sticky box; when it
 *                                           changes, at most every 100 ms
 *   {type: "pointer", spot}                 the element spot under the
 *                                           person's mouse or pen, or null
 *                                           once it left the window; when it
 *                                           changes, at most every 100 ms
 *
 * Both spots name an element by its path from the body, cut to the pin
 * protocol's 64 steps and 2048 characters (the nearest ancestor that fits),
 * and the point as fractions of its box, to 4 places. They let a visitor's
 * own copy, laid out at the visitor's size, show the same content at the top
 * and the person's pointer on it (docs/public-link-channels.md).
 */
(function () {
  'use strict';
  var script = document.currentScript;
  if (script && script.parentNode) script.parentNode.removeChild(script);
  // Only in the dashboard's frame: not in a page opened alone, nor in a frame a Version's page holds.
  if (window.__imprintPresent || window.parent === window || window.parent !== window.top) return;
  window.__imprintPresent = true;

  var recorder = typeof vendor !== 'undefined' && vendor.rrwebRecord && vendor.rrwebRecord.record;
  var BLOCKED = '[data-imprint-pins], [data-imprint-present]';
  var FULL_SNAPSHOT = 2;
  var INCREMENTAL = 3;
  var META = 4;
  var MUTATION = 0;
  // rrweb's incremental sources that carry the pointer: MouseMove, MouseInteraction, TouchMove, Drag.
  var POINTER = { 1: 1, 2: 1, 6: 1, 12: 1 };
  var FLUSH_MS = 50;
  var WHERE_MS = 300;
  var HEADING_CHARS = 200;
  var TEXT_CHARS = 500;
  var MAX_ANNOTATIONS = 200;
  var SHAPES = { callout: 1, highlight: 1, arrow: 1 };
  var QUOTE_CHARS = 500;
  var MAX_STEPS = 64;
  var STEP = /^[A-Za-z][A-Za-z0-9-]{0,63}:nth-of-type\([1-9][0-9]{0,4}\)$/;
  var MAX_SPOTS = 500;
  var SPOT_MS = 100;
  var SPACE = /[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]/;
  var UNREAD = { script: 1, style: 1, noscript: 1, template: 1 };
  // From this page's address (`/<token>/<workspace>/<artifact>/<version>/.present-<key>/<path>`): the
  // Version's folder on the origin, the presented folder's key and this page's path inside the Version.
  var PRESENTED = /^\/[^/]+\/([^/]+\/[^/]+\/[^/]+)\/\.present-([A-Za-z0-9_-]{16,64})\/([^?#]*)$/.exec(location.pathname) ||
    ['', '', '', ''];
  var VERSION = PRESENTED[1];
  var KEY = PRESENTED[2];
  var PAGE = (function () {
    try { return decodeURIComponent(PRESENTED[3]); } catch (error) { return ''; }
  })();

  function send(type, fields) {
    var message = { imprint: 'present', v: 1, type: type, key: KEY };
    for (var key in fields) message[key] = fields[key];
    window.parent.postMessage(message, '*');
  }

  // -- Recording --

  var queue = [];
  var snapshot = null;
  var flushing = null;
  var stopRecording = null;

  function flush() {
    if (flushing !== null) { clearTimeout(flushing); flushing = null; }
    if (queue.length) send('events', { events: queue.splice(0) });
  }

  // rrweb blocks the hosts of Imprint's layers, but still watches what changes in their shadow
  // roots and names their nodes as the pointer's targets: none of that is the page's. rrweb's
  // ids are never reused, so the ids of nodes seen in those layers are remembered, for events
  // that name one after it left the page.
  var oursSeen = {};
  function ours(node) {
    for (var at = node; at; at = at.parentNode || at.host) {
      if (at.nodeType === 1 && (at.hasAttribute('data-imprint-pins') || at.hasAttribute('data-imprint-present'))) return true;
    }
    return false;
  }

  function oursId(id) {
    if (typeof id !== 'number') return false;
    if (oursSeen[id]) return true;
    var node = recorder.mirror.getNode(id);
    if (!node || !ours(node)) return false;
    oursSeen[id] = true;
    return true;
  }

  /** Whether `id` names a node of the page now: the pointer's targets are only those. */
  function pageNode(id) {
    return typeof id === 'number' && !oursId(id) && !!recorder.mirror.getNode(id);
  }

  function remember(node) {
    if (!node || typeof node !== 'object') return;
    if (typeof node.id === 'number') oursSeen[node.id] = true;
    if (Array.isArray(node.childNodes)) node.childNodes.forEach(remember);
  }

  function pageId() {
    return recorder.mirror.getId(document.body || document.documentElement);
  }

  // The pin tool's Comment mode sets the cursor of <html>, which is not the page's own.
  function withoutCursor(style) {
    if (typeof style === 'string') {
      return style.split(';').filter(function (part) { return !/^\s*cursor\s*:/i.test(part); }).join(';');
    }
    if (style && typeof style === 'object') delete style.cursor;
    return style;
  }

  /** The event without anything of Imprint's layers; false when nothing of it is the page's. */
  function scrub(event) {
    var data = event.data;
    if (!data || typeof data !== 'object') return true;
    if (event.type === FULL_SNAPSHOT && data.node && data.node.childNodes) {
      data.node.childNodes.forEach(function (node) {
        if (node.tagName === 'html' && node.attributes && typeof node.attributes.style === 'string') {
          node.attributes.style = withoutCursor(node.attributes.style);
        }
      });
      return true;
    }
    if (event.type !== INCREMENTAL) return true;
    if (data.source === MUTATION) {
      var html = recorder.mirror.getId(document.documentElement);
      var list = function (name, keep) { data[name] = Array.isArray(data[name]) ? data[name].filter(keep) : []; return data[name].length; };
      var changed = list('adds', function (add) {
        if (!oursId(add.parentId) && !(add.node && oursId(add.node.id))) return true;
        remember(add.node);
        return false;
      }) +
        list('removes', function (remove) { return !oursId(remove.parentId) && !oursId(remove.id); }) +
        list('texts', function (text) { return !oursId(text.id); }) +
        list('attributes', function (change) { return !oursId(change.id); });
      data.attributes.forEach(function (change) {
        if (change.id === html && change.attributes && 'style' in change.attributes) {
          change.attributes.style = withoutCursor(change.attributes.style);
        }
      });
      return changed > 0;
    }
    // The pointer over a pin or the Comment mode's cover is still the pointer over the page, and so
    // is the pointer over a node that left the page before rrweb sent the sample.
    if (Array.isArray(data.positions)) {
      data.positions.forEach(function (position) { if (!pageNode(position.id)) position.id = pageId(); });
    }
    if (Array.isArray(data.ranges) && data.ranges.some(function (range) { return oursId(range.start) || oursId(range.end); })) return false;
    if (typeof data.id === 'number' && POINTER[data.source] && !pageNode(data.id)) {
      data.id = pageId();
    } else if (typeof data.id === 'number' && oursId(data.id)) {
      return false;
    }
    return true;
  }

  function emit(event) {
    if (recorder && !scrub(event)) return;
    if (event.type === META) {
      // A snapshot starts: what came before it goes first.
      flush();
      snapshot = [event];
      return;
    }
    if (snapshot && event.type === FULL_SNAPSHOT) {
      snapshot.push(event);
      send('snapshot', { events: snapshot });
      snapshot = null;
      return;
    }
    queue.push(event);
    if (flushing === null) flushing = setTimeout(flush, FLUSH_MS);
  }

  function start() {
    if (!recorder || stopRecording) return;
    var options = {
      emit: emit,
      maskInputOptions: { password: true },
      recordCanvas: true,
      sampling: { canvas: 2 },
      dataURLOptions: { type: 'image/webp', quality: 0.7 },
      blockSelector: BLOCKED,
      recordAfter: 'DOMContentLoaded',
    };
    // rrweb catches its own errors and then records nothing: a browser that refuses the canvas
    // sampler's worker here gets the page recorded without its canvases rather than not at all.
    stopRecording = recorder(options) || null;
    if (!stopRecording) {
      options.recordCanvas = false;
      delete options.sampling;
      stopRecording = recorder(options) || null;
    }
  }

  function takeSnapshot() {
    if (!recorder || !stopRecording) return;
    try { recorder.takeFullSnapshot(true); } catch (e) { /* not recording yet: its first snapshot is on its way */ }
  }

  function stop() {
    if (stopRecording) stopRecording();
    stopRecording = null;
    recorder = null;
    flush();
  }

  // -- Where the person is --

  var heading = null;
  var whereTimer = null;

  function headingText(element) {
    var text = (element.textContent || '').split(SPACE).filter(Boolean).join(' ');
    return text.length > HEADING_CHARS ? text.slice(0, HEADING_CHARS) : text;
  }

  /** The last heading whose top is in the upper third of the view or above it, else the first below. */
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
    if (!recorder) return;
    var now = nearestHeading();
    if (now === heading) return;
    heading = now;
    send('where', { heading: now });
  }

  function whereSoon() {
    if (whereTimer === null) whereTimer = setTimeout(reportWhere, WHERE_MS);
  }

  // -- The person's place and pointer (ADR 0426): spots of content, for visitors who follow in their own copy --

  var placeSent = null;
  var pointerSent = null;
  var pointerAt = null;
  var spotsTimer = null;
  var spotsLast = 0;
  var TAG = /^[A-Za-z][A-Za-z0-9-]{0,63}$/;
  // A spot's path may name at most this many characters, as the pin protocol takes it (pin.js).
  var PATH_CHARS = 2048;
  // How far below the top of the view the place is looked for when only the body is there (a margin, a gap).
  var PROBES = [0, 4, 12, 24, 48];

  function round4(value) { return Math.round(value * 10000) / 10000; }

  function fraction(value, low, size) {
    return size > 0 ? round4(Math.min(1, Math.max(0, (value - low) / size))) : 0.5;
  }

  /** As pin.js pathOf, as steps: the element's path from the body, its first MAX_STEPS steps; null outside it. */
  function stepsOf(element) {
    var steps = [];
    var node = element;
    while (node && node !== document.body && node.parentElement) {
      var tag = node.localName;
      if (!TAG.test(tag)) { steps = []; node = node.parentElement; continue; }
      var at = 1;
      for (var sibling = node.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
        if (sibling.localName === tag) at++;
      }
      steps.unshift(tag + ':nth-of-type(' + at + ')');
      node = node.parentElement;
    }
    return node === document.body ? steps.slice(0, MAX_STEPS) : null;
  }

  /** The element spot of `element` at the point (x, y) of the view: its path from the body, or its nearest
   * ancestor's whose path fits the pin protocol's limit, and the point as fractions of that element's box. */
  function elementSpot(element, x, y) {
    var steps = stepsOf(element) || [];
    while (steps.length && steps.join(' > ').length > PATH_CHARS) steps.pop();
    var path = steps.join(' > ');
    var rect = (elementAt(path) || document.body).getBoundingClientRect();
    return { type: 'element', path: path, x: fraction(x, rect.left, rect.width), y: fraction(y, rect.top, rect.height) };
  }

  /** Whether the element, or a box holding it, stays put as the page scrolls: a fixed or sticky header is
   * no place in the content. */
  function floating(element) {
    for (var node = element; node && node !== document.body; node = node.parentElement) {
      var position = getComputedStyle(node).position;
      if (position === 'fixed' || position === 'sticky') return true;
    }
    return false;
  }

  /** The elements of the page at the point (x, y) of the view, topmost first: none of Imprint's layers, which
   * hang from <html> outside the body. */
  function pageElements(x, y) {
    if (!document.body || !document.elementsFromPoint) return [];
    return document.elementsFromPoint(x, y).filter(function (element) {
      return element !== document.body && document.body.contains(element);
    });
  }

  /** The person's place: the spot of content at the top of the view, in the middle across. */
  function placeSpot() {
    if (!document.body) return null;
    var x = window.innerWidth / 2;
    for (var i = 0; i < PROBES.length && PROBES[i] < window.innerHeight; i++) {
      var found = pageElements(x, PROBES[i]).filter(function (element) { return !floating(element); })[0];
      if (found) return elementSpot(found, x, 0);
    }
    return elementSpot(document.body, x, 0);
  }

  function pointerSpot(x, y) {
    if (!document.body) return null;
    return elementSpot(pageElements(x, y)[0] || document.body, x, y);
  }

  /** Sends the place and the pointer when they changed, at most every SPOT_MS, the latest of each. */
  function reportSpots() {
    spotsTimer = null;
    spotsLast = Date.now();
    if (!recorder) return;
    var now = placeSpot();
    if (now && JSON.stringify(now) !== JSON.stringify(placeSent)) {
      placeSent = now;
      send('place', { spot: now });
    }
    var at = pointerAt ? pointerSpot(pointerAt.x, pointerAt.y) : null;
    if (JSON.stringify(at) !== JSON.stringify(pointerSent)) {
      pointerSent = at;
      send('pointer', { spot: at });
    }
  }

  function spotsSoon() {
    if (spotsTimer === null) spotsTimer = setTimeout(reportSpots, Math.max(0, spotsLast + SPOT_MS - Date.now()));
  }

  // -- Spots, as the pin tool reads them (pin.js) --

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

  function elementAt(path) {
    if (path === '') return document.body;
    var steps = path.split(' > ');
    if (steps.length > MAX_STEPS || !steps.every(function (step) { return STEP.test(step); })) return null;
    try { return document.body.querySelector(':scope > ' + path); } catch (e) { return null; }
  }

  function picture() {
    return document.querySelector('body img, body svg');
  }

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

  /** A spot's point and the boxes it covers, in the document's coordinates; null when it is not on the page. */
  function geometry(pin, map) {
    var scrollX = window.scrollX;
    var scrollY = window.scrollY;
    var box = function (r) { return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; };
    if (pin.type === 'point') {
      var image = picture();
      if (!image) return null;
      var frame = image.getBoundingClientRect();
      return { x: frame.left + pin.x * frame.width + scrollX, y: frame.top + pin.y * frame.height + scrollY, boxes: [] };
    }
    if (pin.type === 'element') {
      var element = elementAt(pin.path);
      if (!element) return null;
      var rect = element.getBoundingClientRect();
      if (!rect.width && !rect.height) return null;
      return { x: rect.left + pin.x * rect.width + scrollX, y: rect.top + pin.y * rect.height + scrollY, boxes: [box(rect)] };
    }
    var start = findPassage(map.text, pin.quote, pin.prefix, pin.suffix);
    var range = start < 0 ? null : rangeOf(map, start, start + pin.quote.length);
    if (!range) return null;
    var rects = Array.prototype.slice.call(range.getClientRects()).filter(function (r) { return r.width || r.height; });
    if (!rects.length) return null;
    var last = rects[rects.length - 1];
    return { x: last.right + scrollX, y: last.top + scrollY, boxes: rects.map(box) };
  }

  // -- Visitors' spots (ADR 0425): found and scrolled to, never drawn here --

  var locating = null;
  var locateQueued = false;

  function readSpots(list) {
    if (!Array.isArray(list) || list.length > MAX_SPOTS) return null;
    var spots = [];
    for (var i = 0; i < list.length; i++) {
      var spot = list[i];
      if (!spot || typeof spot.id !== 'number' || spot.id % 1 !== 0 || spot.id < 0 || spot.id >= MAX_SPOTS) return null;
      if (typeof spot.page !== 'string' || !validPin(spot.pin) || spot.pin.type === 'passage') return null;
      var pin = spot.pin.type === 'element' ? { type: 'element', path: spot.pin.path, x: spot.pin.x, y: spot.pin.y }
        : { type: 'point', x: spot.pin.x, y: spot.pin.y };
      if (spot.page === PAGE) spots.push({ id: spot.id, pin: pin });
    }
    return spots;
  }

  /** Where each spot asked for is in the view now, those on this page. */
  function locate() {
    if (!locating || !recorder) return;
    var width = window.innerWidth;
    var height = window.innerHeight;
    var at = [];
    locating.spots.forEach(function (spot) {
      var place = geometry(spot.pin, null);
      if (!place) return;
      var x = Math.round((place.x - window.scrollX) * 10) / 10;
      var y = Math.round((place.y - window.scrollY) * 10) / 10;
      var where = y < 0 ? 'above' : y > height ? 'below' : x < 0 ? 'left' : x > width ? 'right' : 'in';
      at.push({ id: spot.id, x: x, y: y, where: where });
    });
    send('located', { seq: locating.seq, at: at });
  }

  function locateSoon() {
    if (!locating || locateQueued) return;
    locateQueued = true;
    var run = function () { locateQueued = false; locate(); };
    if (window.requestAnimationFrame) window.requestAnimationFrame(run);
    else setTimeout(run, 16);
  }

  /** Brings a spot into view, in nested scrolling boxes too, with the point itself in the middle where it can. */
  function goTo(pin) {
    if (!recorder) return;
    var element = pin.type === 'element' ? elementAt(pin.path) : picture();
    if (element && element.scrollIntoView) element.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    var place = geometry(pin, null);
    if (place) window.scrollTo(place.x - window.innerWidth / 2, place.y - window.innerHeight / 2);
  }

  // -- Annotations --

  var shown = [];
  var host = null;
  var root = null;
  var SVG = 'http://www.w3.org/2000/svg';

  function ensureLayer() {
    if (host) return;
    host = document.createElement('div');
    var style = 'position:absolute;left:0;top:0;width:0;height:0;margin:0;padding:0;border:0;overflow:visible;' +
      'z-index:2147483646;pointer-events:none;display:block;transform:none;filter:none';
    host.setAttribute('style', style.replace(/;/g, ' !important;'));
    host.setAttribute('data-imprint-present', '');
    root = host.attachShadow({ mode: 'open' });
    var sheet = document.createElement('style');
    sheet.textContent = [
      ':host{all:initial}',
      '.highlight{position:absolute;box-sizing:border-box;background:rgba(250,204,21,.28);border:2px solid rgba(202,138,4,.9);',
      'border-radius:3px;pointer-events:none}',
      '.dot{position:absolute;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:50%;border:3px solid #ca8a04;',
      'background:rgba(250,204,21,.35);box-sizing:border-box;pointer-events:none}',
      '.callout{position:absolute;max-width:280px;margin:10px 0 0 10px;padding:6px 10px;border-radius:2px 10px 10px 10px;',
      'background:#0f766e;color:#fff;font:500 13px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif;white-space:pre-wrap;',
      'overflow-wrap:anywhere;box-shadow:0 2px 8px rgba(0,0,0,.3);pointer-events:none}',
      '.callout-dot{position:absolute;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;background:#0f766e;',
      'border:2px solid #fff;box-sizing:border-box;pointer-events:none}',
      '.label{position:absolute;margin:4px 0 0 4px;padding:2px 6px;border-radius:6px;background:#dc2626;color:#fff;',
      'font:600 12px/1.3 system-ui,-apple-system,"Segoe UI",sans-serif;white-space:pre-wrap;max-width:240px;pointer-events:none}',
      '.highlight-label{background:#ca8a04}',
      'svg{position:absolute;left:0;top:0;overflow:visible;pointer-events:none}',
    ].join('');
    root.appendChild(sheet);
    document.documentElement.appendChild(host);
  }

  function place(node, className, x, y, w, h) {
    node.className = className;
    node.style.left = x + 'px';
    node.style.top = y + 'px';
    if (w !== undefined) { node.style.width = w + 'px'; node.style.height = h + 'px'; }
    root.appendChild(node);
    return node;
  }

  function arrow(from, to) {
    var svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('width', '1');
    svg.setAttribute('height', '1');
    var angle = Math.atan2(to.y - from.y, to.x - from.x);
    var head = 14;
    var line = document.createElementNS(SVG, 'line');
    line.setAttribute('x1', from.x);
    line.setAttribute('y1', from.y);
    line.setAttribute('x2', to.x - Math.cos(angle) * head * 0.6);
    line.setAttribute('y2', to.y - Math.sin(angle) * head * 0.6);
    line.setAttribute('stroke', '#dc2626');
    line.setAttribute('stroke-width', '4');
    line.setAttribute('stroke-linecap', 'round');
    var tip = document.createElementNS(SVG, 'polygon');
    var left = (to.x - Math.cos(angle - 0.45) * head) + ',' + (to.y - Math.sin(angle - 0.45) * head);
    var right = (to.x - Math.cos(angle + 0.45) * head) + ',' + (to.y - Math.sin(angle + 0.45) * head);
    tip.setAttribute('points', to.x + ',' + to.y + ' ' + left + ' ' + right);
    tip.setAttribute('fill', '#dc2626');
    svg.appendChild(line);
    svg.appendChild(tip);
    root.appendChild(svg);
  }

  function draw() {
    if (!shown.length && !host) return;
    ensureLayer();
    Array.prototype.slice.call(root.children).forEach(function (node) { if (node.localName !== 'style') node.remove(); });
    var map = shown.some(function (item) {
      return item.pin.type === 'passage' || (item.to && item.to.type === 'passage');
    }) ? readText() : null;
    shown.forEach(function (item) {
      var at = geometry(item.pin, map);
      if (!at) return;
      var node = function () { var div = document.createElement('div'); div.setAttribute('data-annotation', item.id); return div; };
      if (item.shape === 'highlight') {
        if (at.boxes.length) at.boxes.forEach(function (b) { place(node(), 'highlight', b.x - 2, b.y - 2, b.w + 4, b.h + 4); });
        else place(node(), 'dot', at.x, at.y);
        if (item.text) place(node(), 'label highlight-label', at.x, at.y).textContent = item.text;
      } else if (item.shape === 'callout') {
        place(node(), 'callout-dot', at.x, at.y);
        place(node(), 'callout', at.x, at.y).textContent = item.text;
      } else if (item.shape === 'arrow' && item.to) {
        var end = geometry(item.to, map);
        if (!end) return;
        arrow(at, end);
        if (item.text) place(node(), 'label', at.x, at.y).textContent = item.text;
      }
    });
  }

  var queued = false;
  function redraw() {
    if (queued) return;
    queued = true;
    setTimeout(function () { queued = false; draw(); }, 150);
  }

  function readAnnotations(list) {
    if (!Array.isArray(list) || list.length > MAX_ANNOTATIONS) return null;
    return list.filter(function (item) {
      return item && typeof item.id === 'string' && item.id.length > 0 && item.id.length <= 16 && SHAPES[item.shape] === 1 &&
        validPin(item.pin) && (item.to === null || item.to === undefined || validPin(item.to)) &&
        (item.text === undefined || (typeof item.text === 'string' && item.text.length <= TEXT_CHARS));
    }).map(function (item) {
      return { id: item.id, shape: item.shape, pin: item.pin, to: item.to || null, text: item.text || '' };
    });
  }

  window.addEventListener('message', function (event) {
    if (event.source !== window.parent || event.source === window) return;
    var data = event.data;
    if (!data || typeof data !== 'object' || data.imprint !== 'present' || data.v !== 1) return;
    if (data.type === 'hello' && typeof data.seq === 'number' && data.seq > 0 && data.seq % 1 === 0) {
      send('ready', { page: PAGE, version: VERSION, seq: data.seq });
    } else if (data.type === 'snapshot') takeSnapshot();
    else if (data.type === 'stop') stop();
    else if (data.type === 'annotations') {
      var list = readAnnotations(data.annotations);
      if (list) { shown = list; draw(); }
    } else if (data.key !== KEY || !KEY) {
      // Visitors' spots come only with this page's key.
    } else if (data.type === 'locate' && typeof data.seq === 'number' && data.seq > 0 && data.seq % 1 === 0) {
      var spots = readSpots(data.spots);
      if (spots) {
        locating = spots.length ? { seq: data.seq, spots: spots } : null;
        if (spots.length) locate();
        else send('located', { seq: data.seq, at: [] });
      }
    } else if (data.type === 'goto' && data.page === PAGE && validPin(data.pin) && data.pin.type !== 'passage') {
      goTo(data.pin);
    }
  });

  window.addEventListener('resize', function () { redraw(); whereSoon(); locateSoon(); spotsSoon(); });
  document.addEventListener('scroll', function () { redraw(); whereSoon(); locateSoon(); spotsSoon(); }, { capture: true, passive: true });
  window.addEventListener('load', function () { redraw(); whereSoon(); locateSoon(); spotsSoon(); });
  if (window.ResizeObserver) new ResizeObserver(function () { redraw(); locateSoon(); spotsSoon(); }).observe(document.documentElement);
  // Scripts that draw the page late (a Mermaid diagram, a chart) move the spots, and may change
  // the headings. The layer hangs from <html>, outside the body, so its own drawing is not seen here.
  if (window.MutationObserver && document.body) {
    new MutationObserver(function () { if (shown.length) redraw(); whereSoon(); locateSoon(); spotsSoon(); })
      .observe(document.body, { childList: true, subtree: true, characterData: true });
  }
  // The person's pointer: a mouse or pen over the page, gone when it leaves the window. A finger is no pointer.
  document.addEventListener('pointermove', function (event) {
    if (event.pointerType === 'touch') return;
    pointerAt = { x: event.clientX, y: event.clientY };
    spotsSoon();
  }, { capture: true, passive: true });
  document.addEventListener('pointerout', function (event) {
    if (event.relatedTarget || event.pointerType === 'touch') return;
    pointerAt = null;
    spotsSoon();
  }, true);

  send('ready', { page: PAGE, version: VERSION });
  start();
  whereSoon();
  spotsSoon();
})();
