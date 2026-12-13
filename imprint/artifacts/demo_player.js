/*
 * Imprint's Demo player (ADR 0419): the page a Demo is shown through, on the
 * dashboard and in a Public link's bundle alike. Plain JavaScript without a
 * build step: imprint/artifacts/render.py puts it in the Demo's viewer page,
 * inline, after rrweb's replayer (@rrweb/replay 2.4.0, vendored in vendor/),
 * inside one function where `vendor.rrwebReplay` is the replayer.
 *
 * It reads `demo.json` beside the page (its script's `data-entry`) and the
 * files of events it names, one Presentation event per line
 * (docs/public-link-channels.md, "Presentation events"). rrweb's events
 * replay the page; the player draws the rest over the replay at their
 * moments: the person's Annotations (a callout, a highlight, an arrow), the
 * Comments shown during the Presentation, and the person's name on their
 * cursor. Play, pause, the timeline and the Chapters move through it.
 *
 * The events stand for the presented Version's files by a `meta` event's
 * `base` (`https://version.imprint.invalid/`) on every page the person
 * showed; the player replaces it with `presented/` beside its own page (its
 * script's `data-presented`), where the Demo Version carries those files.
 * In a Public link's bundle a service worker answers this page's requests
 * from the visitor's copy, but Chromium does not send the replay frame's
 * (an about:blank document) through it; there the replay is given copies
 * the player reads itself (ownCopies).
 *
 * Each `meta` starts a key batch: the page shown from then on, whose own
 * Annotations and Comments the batch carries again. The marks shown before
 * it end there, and those it carries count from its full snapshot on.
 *
 * The replay runs in rrweb's frame, sandboxed with `allow-same-origin` alone,
 * so nothing recorded runs as a script. The player reaches into it to place
 * the marks, which needs the page to be of its own origin: the Artifact
 * origin serves this page alone with `allow-same-origin` (origin.py).
 *
 * With `?still` (thumbnails) the player shows the first frame without its
 * controls and marks the document `data-ready` once it is drawn.
 */
(function () {
  'use strict';
  var script = document.currentScript;
  var ENTRY = (script && script.getAttribute('data-entry')) || 'demo.json';
  var PRESENTED = (script && script.getAttribute('data-presented')) || 'presented/';
  if (script && script.parentNode) script.parentNode.removeChild(script);
  var STAND_IN = 'https://version.imprint.invalid/';
  // A presented file's path after the base, and a query, dropped with a copy
  // (cmd/share/present.js rewriter reads them alike).
  var ADDRESS = '([A-Za-z0-9._~%/-]*)(\\?[^\\s"\'()#,\\\\]*)?';
  // The most files ownCopies reads: a Version holds at most 200.
  var MAX_COPIES = 256;
  var FONT_TYPE = /^(font\/|application\/(x-)?font)/i;
  var FONT_FILE = /\.(woff2?|ttf|otf|eot)$/i;
  var EVENT_FILE = /^events(-[1-9][0-9]{0,3})?\.jsonl$/;
  var STEP = /^[A-Za-z][A-Za-z0-9-]{0,63}:nth-of-type\([1-9][0-9]{0,4}\)$/;
  var SPACE = /[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]/;
  var UNREAD = { script: 1, style: 1, noscript: 1, template: 1 };
  var PROPERTY = /^[A-Za-z][A-Za-z0-9]{0,63}$/;
  var SEEK_STEP = 5000;
  var CUSTOM = 5;
  var INCREMENTAL = 3;
  var META = 4;
  var CANVAS_MUTATION = 9;
  var Replayer = typeof vendor !== 'undefined' && vendor.rrwebReplay && vendor.rrwebReplay.Replayer;
  var STILL = /(?:^|&)still(?:[=&]|$)/.test(location.search.replace(/^\?/, ''));

  // -- The page --

  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  var root = element('div', 'demo');
  var stage = element('div', 'demo-stage');
  var screen = element('div', 'demo-screen');
  var marks = element('div', 'demo-marks');
  var message = element('p', 'demo-message');
  message.setAttribute('role', 'status');
  stage.append(screen, marks, message);
  var controls = element('div', 'demo-controls');
  var bar = element('div', 'demo-bar');
  var button = element('button', 'demo-play');
  button.type = 'button';
  var time = element('span', 'demo-time', '0:00 / 0:00');
  var track = element('div', 'demo-track');
  var timeline = element('input', 'demo-timeline');
  timeline.type = 'range';
  timeline.min = '0';
  timeline.max = '0';
  timeline.step = '100';
  timeline.value = '0';
  timeline.setAttribute('aria-label', 'Timeline');
  var ticks = element('div', 'demo-ticks');
  track.append(timeline, ticks);
  bar.append(button, time, track);
  var nav = element('nav', 'demo-chapters');
  nav.setAttribute('aria-label', 'Chapters');
  var chapterList = element('ol');
  nav.append(chapterList);
  controls.append(bar, nav);
  root.append(stage, controls);
  if (STILL) document.documentElement.classList.add('demo-still');
  document.body.append(root);
  setButton(false);
  button.disabled = true;
  timeline.disabled = true;

  function say(text) {
    message.textContent = text;
    message.hidden = !text;
  }

  function clock(ms) {
    var seconds = Math.max(0, Math.floor(ms / 1000));
    var hours = Math.floor(seconds / 3600);
    var minutes = Math.floor(seconds / 60) % 60;
    var rest = ('0' + (seconds % 60)).slice(-2);
    return hours ? hours + ':' + ('0' + minutes).slice(-2) + ':' + rest : minutes + ':' + rest;
  }

  function setButton(playing) {
    button.setAttribute('aria-label', playing ? 'Pause' : 'Play');
    button.setAttribute('data-playing', playing ? 'true' : 'false');
    button.textContent = playing ? '\u275a\u275a' : '\u25b6';
  }

  // -- Reading the Demo --

  function fetchText(path) {
    return fetch(path, { credentials: 'omit' }).then(function (response) {
      if (!response.ok) throw new Error(path + ' answered ' + response.status);
      return response.text();
    });
  }

  function jsonText(value) {
    return JSON.stringify(value).slice(1, -1);
  }

  function addresses(start) {
    return new RegExp(start.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ADDRESS, 'g');
  }

  /** The Demo's events: rrweb's for the replayer, the person's marks with
   * their times, and the name on the cursor. A mark counts from its time,
   * or from its key batch's full snapshot when it came again in one. */
  function read(manifest, texts) {
    var here = jsonText(new URL(PRESENTED, location.href).href);
    var base = STAND_IN;
    var pattern = null;
    var paths = {};
    var swap = function (match, path, query) {
      paths[path] = true;
      return here + path + (query || '');
    };
    var rr = [];
    var found = [];
    var name = typeof manifest.presenter === 'string' ? manifest.presenter : '';
    var order = 0;
    var keyed = false;
    var keyAt = -Infinity;
    texts.forEach(function (text) {
      text.split('\n').forEach(function (line) {
        if (!line) return;
        var event;
        try { event = JSON.parse(line); } catch (e) { return; }
        if (!event || typeof event !== 'object') return;
        if (event.k === 'meta') {
          if (typeof event.base === 'string' && /^https?:\/\/[^\s"\\]+$/.test(event.base) && event.base !== base) {
            base = event.base;
            pattern = null;
          }
          if (typeof event.name === 'string' && event.name) name = event.name;
          keyed = true;
          return;
        }
        if (event.k === 'rr') {
          var from = jsonText(base);
          if (line.indexOf(from) !== -1) {
            pattern = pattern || addresses(from);
            try { event = JSON.parse(line.replace(pattern, swap)); } catch (e) { return; }
          }
          var inner = event.e;
          if (inner && typeof inner.type === 'number' && typeof inner.timestamp === 'number' && isFinite(inner.timestamp)) {
            rr.push(inner);
            if (keyed) {
              // A key batch's page: the marks shown so far end here.
              keyed = false;
              keyAt = inner.timestamp;
              found.push({ k: 'key', t: keyAt, order: order++ });
            }
          }
          return;
        }
        if (typeof event.t === 'number' && isFinite(event.t)) {
          if (event.t < keyAt) event.t = keyAt;
          event.order = order++;
          found.push(event);
        }
      });
    });
    rr.sort(function (a, b) { return a.timestamp - b.timestamp; });
    found.sort(function (a, b) { return a.t - b.t || a.order - b.order; });
    return { rr: rr, marks: found, name: name.slice(0, 80), here: here, paths: Object.keys(paths) };
  }

  function readCopy(path) {
    return fetch(PRESENTED + path, { credentials: 'omit' }).then(function (response) {
      if (!response.ok) return null;
      return response.blob().then(function (blob) {
        if (!FONT_TYPE.test(blob.type) && !FONT_FILE.test(path)) return URL.createObjectURL(blob);
        return new Promise(function (done) {
          var reader = new FileReader();
          reader.onload = function () { done(typeof reader.result === 'string' ? reader.result : null); };
          reader.onerror = function () { done(null); };
          reader.readAsDataURL(blob);
        });
      });
    }).catch(function () { return null; });
  }

  /** Under a service worker (a Public link's bundle, ADR 0412) the replay is
   * given the presented files by addresses of copies read here, as the
   * replica of a Presentation is: blob: ones, and data: ones for fonts, which
   * the Artifact policy's font-src allows rather than blob:. Styles need
   * none, as rrweb keeps a page's own stylesheets in its events. A file that
   * cannot be read keeps its address. */
  function ownCopies(demo) {
    var controlled = navigator.serviceWorker && navigator.serviceWorker.controller;
    var paths = demo.paths.filter(function (path) { return path && path.slice(-1) !== '/'; }).slice(0, MAX_COPIES);
    if (!controlled || !paths.length) return Promise.resolve(demo);
    return Promise.all(paths.map(readCopy)).then(function (found) {
      var copies = {};
      paths.forEach(function (path, i) { if (found[i]) copies[path] = jsonText(found[i]); });
      var pattern = addresses(demo.here);
      var swap = function (match, path) { return copies[path] || match; };
      demo.rr = demo.rr.map(function (event) {
        var json = JSON.stringify(event);
        return json.indexOf(demo.here) === -1 ? event : JSON.parse(json.replace(pattern, swap));
      });
      return demo;
    });
  }

  // -- Where a spot is in the replay (pin.js's spots) --

  function elementAt(doc, path) {
    if (!doc.body) return null;
    if (path === '') return doc.body;
    var steps = path.split(' > ');
    if (steps.length > 64 || !steps.every(function (step) { return STEP.test(step); })) return null;
    try { return doc.body.querySelector(':scope > ' + path); } catch (e) { return null; }
  }

  function readText(doc) {
    var nodes = [];
    var offsets = [];
    var text = '';
    var space = false;
    var walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        for (var up = node.parentNode; up && up !== doc.body; up = up.parentNode) {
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

  function common(a, b, fromEnd) {
    var n = 0;
    while (n < a.length && n < b.length &&
      (fromEnd ? a[a.length - 1 - n] === b[b.length - 1 - n] : a[n] === b[n])) n++;
    return n;
  }

  function passageRect(doc, pin) {
    if (!doc.body || typeof pin.quote !== 'string' || !pin.quote) return null;
    var map = readText(doc);
    var best = -1;
    var score = -1;
    var prefix = String(pin.prefix || '');
    var suffix = String(pin.suffix || '');
    for (var at = map.text.indexOf(pin.quote); at !== -1; at = map.text.indexOf(pin.quote, at + 1)) {
      var end = at + pin.quote.length;
      var found = common(map.text.slice(Math.max(0, at - prefix.length), at), prefix, true) +
        common(map.text.slice(end, end + suffix.length), suffix, false);
      if (found > score) { best = at; score = found; }
    }
    if (best < 0) return null;
    var last = best + pin.quote.length - 1;
    var range = doc.createRange();
    range.setStart(map.nodes[best], map.offsets[best]);
    range.setEnd(map.nodes[last], map.offsets[last] + 1);
    return range.getBoundingClientRect();
  }

  function fraction(value) {
    return typeof value === 'number' && isFinite(value) ? Math.min(1, Math.max(0, value)) : 0.5;
  }

  /** A spot's place in the replay's viewport: {x, y, box}, or null. */
  function locate(doc, pin) {
    if (!doc || !pin || typeof pin !== 'object') return null;
    var box = null;
    var x = 0.5;
    var y = 0.5;
    if (pin.type === 'element' && typeof pin.path === 'string') {
      var found = elementAt(doc, pin.path);
      if (!found) return null;
      box = found.getBoundingClientRect();
      x = fraction(pin.x);
      y = fraction(pin.y);
    } else if (pin.type === 'point') {
      var picture = doc.querySelector('body img, body svg');
      if (!picture) return null;
      box = picture.getBoundingClientRect();
      x = fraction(pin.x);
      y = fraction(pin.y);
    } else if (pin.type === 'passage') {
      box = passageRect(doc, pin);
      if (!box) return null;
      x = 0;
      y = 0;
    } else {
      return null;
    }
    return { x: box.left + x * box.width, y: box.top + y * box.height, box: box };
  }

  // -- Canvases: rrweb records them sampled, as a picture of the whole
  // canvas each time. Its replayer draws them only in a frame that runs
  // scripts, and a canvas in a frame that runs none shows its fallback
  // content instead of its picture. So the player draws each picture into
  // the canvas from outside the frame and shows it as the canvas's
  // background, at the canvas's size. --

  function bytesOf(text) {
    var binary = atob(text);
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes.buffer;
  }

  function decode(arg) {
    if (!arg || typeof arg !== 'object') return Promise.resolve(arg);
    if (arg.rr_type === 'ArrayBuffer' && typeof arg.base64 === 'string') return Promise.resolve(bytesOf(arg.base64));
    if (arg.rr_type === 'Blob' && Array.isArray(arg.data)) {
      return Promise.all(arg.data.map(decode)).then(function (parts) {
        return new Blob(parts, { type: typeof arg.type === 'string' ? arg.type : '' });
      });
    }
    if (arg.rr_type === 'ImageBitmap' && Array.isArray(arg.args)) {
      return Promise.all(arg.args.map(decode)).then(function (args) { return createImageBitmap.apply(null, args); });
    }
    return Promise.reject(new Error('A canvas argument the player does not draw'));
  }

  /** Show a replayed canvas's picture (`url`, or none yet) at its size. */
  function paint(canvas, url) {
    var style = canvas.style;
    var view = canvas.ownerDocument && canvas.ownerDocument.defaultView;
    if (view && view.getComputedStyle(canvas).display === 'inline') style.display = 'inline-block';
    var width = Number(canvas.getAttribute('width')) || 300;
    var height = Number(canvas.getAttribute('height')) || 150;
    if (!style.aspectRatio) style.aspectRatio = width + ' / ' + height;
    if (!canvas.getBoundingClientRect().width) style.width = width + 'px';
    if (!url) return;
    style.backgroundImage = 'url("' + url + '")';
    style.backgroundSize = '100% 100%';
    style.backgroundRepeat = 'no-repeat';
  }

  function canvases() {
    var waiting = {};
    var queued = false;
    var drawing = {};

    /** Each canvas of a full snapshot just rebuilt, with the picture it held then. */
    function rebuilt(replayer, event) {
      var mirror = replayer.getMirror();
      (function walk(node) {
        if (!node || typeof node !== 'object') return;
        if (node.tagName === 'canvas') {
          var canvas = mirror.getNode(node.id);
          var url = node.attributes && node.attributes.rr_dataURL;
          if (canvas && canvas.style) paint(canvas, typeof url === 'string' && /^data:image\//.test(url) ? url : null);
        }
        if (Array.isArray(node.childNodes)) node.childNodes.forEach(walk);
      })(event && event.data && event.data.node);
    }

    function draw(replayer, data) {
      var target = replayer.getMirror().getNode(data.id);
      if (!target || typeof target.getContext !== 'function') return;
      drawing[data.id] = (drawing[data.id] || Promise.resolve()).then(function () {
        return Promise.all(data.commands.map(function (command) {
          if (!command || !PROPERTY.test(String(command.property))) return Promise.reject(new Error('No command'));
          return Promise.all((Array.isArray(command.args) ? command.args : []).map(decode)).then(function (args) {
            return { property: command.property, args: args, setter: command.setter === true };
          });
        }));
      }).then(function (commands) {
        var context = target.getContext('2d');
        if (!context) return;
        commands.forEach(function (command) {
          if (command.setter) context[command.property] = command.args[0];
          else if (typeof context[command.property] === 'function') context[command.property].apply(context, command.args);
        });
        paint(target, target.toDataURL());
      }).catch(function () {});
    }

    return {
      rebuilt: rebuilt,
      handler: function (event, isSync, context) {
        var data = event && event.data;
        if (!event || event.type !== INCREMENTAL || !data || data.source !== CANVAS_MUTATION || data.type !== 0 ||
          !Array.isArray(data.commands)) return;
        if (!isSync) { draw(context.replayer, data); return; }
        // Moving through the timeline casts every frame up to the spot: the last one of each canvas is enough.
        waiting[data.id] = data;
        if (queued) return;
        queued = true;
        setTimeout(function () {
          queued = false;
          var due = waiting;
          waiting = {};
          for (var id in due) draw(context.replayer, due[id]);
        }, 0);
      },
    };
  }

  // -- The player --

  function start(demo, manifest) {
    var rr = demo.rr;
    var begin = rr[0].timestamp;
    var length = Math.max(0, Number(manifest.length) || 0);
    rr.forEach(function (event) { length = Math.max(length, event.timestamp - begin); });
    demo.marks.forEach(function (mark) { length = Math.max(length, mark.t - begin); });
    length = Math.round(length);
    if (rr[rr.length - 1].timestamp - begin < length || rr.length < 2) {
      // The replayer's clock runs to its last event: one at the end lets the marks after the page's last change show.
      rr.push({ type: CUSTOM, data: { tag: 'imprint-demo-end', payload: null }, timestamp: begin + length });
    }
    var size = { width: 1280, height: 800 };
    var first = rr.filter(function (event) { return event.type === META && event.data; })[0];
    if (first && first.data.width > 0 && first.data.height > 0) size = { width: first.data.width, height: first.data.height };

    var drawer = canvases();
    var replayer = new Replayer(rr, {
      root: screen, speed: 1, skipInactive: false, showWarning: false, showDebug: false, mouseTail: false,
      triggerFocus: false, pauseAnimation: true, UNSAFE_replayCanvas: false, plugins: [drawer],
    });
    replayer.on('fullsnapshot-rebuilded', function (event) { drawer.rebuilt(replayer, event); });
    var playing = false;
    var dragging = false;
    var shownAt = -1;

    var cursor = screen.querySelector('.replayer-mouse');
    if (cursor && demo.name) {
      var label = element('span', 'demo-cursor-name', demo.name);
      cursor.append(label);
    }

    function fit() {
      var wrapper = screen.querySelector('.replayer-wrapper');
      if (!wrapper) return;
      var width = stage.clientWidth;
      var height = stage.clientHeight;
      var scale = Math.min(width / size.width, height / size.height);
      if (!isFinite(scale) || scale <= 0) scale = 1;
      wrapper.style.transform = 'scale(' + scale + ')';
      wrapper.style.left = Math.max(0, (width - size.width * scale) / 2) + 'px';
      wrapper.style.top = Math.max(0, (height - size.height * scale) / 2) + 'px';
      screen.style.setProperty('--demo-scale', String(scale));
      place(now());
    }
    replayer.on('resize', function (dimension) {
      if (dimension && dimension.width > 0 && dimension.height > 0) size = { width: dimension.width, height: dimension.height };
      fit();
    });
    window.addEventListener('resize', fit);
    if (typeof ResizeObserver === 'function') new ResizeObserver(fit).observe(stage);

    // The Chapters, on the timeline and as a list.
    var chapters = (Array.isArray(manifest.chapters) ? manifest.chapters : []).filter(function (chapter) {
      return chapter && typeof chapter.title === 'string' && typeof chapter.at === 'number' && isFinite(chapter.at);
    }).map(function (chapter) { return { title: chapter.title, at: Math.max(0, Math.min(length, chapter.at)) }; });
    chapters.sort(function (a, b) { return a.at - b.at; });
    var chapterButtons = chapters.map(function (chapter) {
      var item = element('li');
      var jump = element('button', 'demo-chapter');
      jump.type = 'button';
      jump.append(element('span', 'demo-chapter-at', clock(chapter.at)), element('span', 'demo-chapter-title', chapter.title));
      jump.addEventListener('click', function () { seek(chapter.at); });
      item.append(jump);
      chapterList.append(item);
      var tick = element('span', 'demo-tick');
      tick.style.left = (length ? (chapter.at / length) * 100 : 0) + '%';
      tick.title = chapter.title;
      ticks.append(tick);
      return jump;
    });
    nav.hidden = !chapters.length;

    function now() {
      return Math.max(0, Math.min(length, replayer.getCurrentTime()));
    }

    // -- Marks: what the person showed over the page, at a moment --

    function stateAt(at) {
      var annotations = {};
      var comments = {};
      var annotationOrder = [];
      var commentOrder = [];
      for (var i = 0; i < demo.marks.length; i++) {
        var mark = demo.marks[i];
        if (mark.t - begin > at) break;
        var id = typeof mark.id === 'string' ? mark.id : '';
        if (mark.k === 'key') {
          annotations = {};
          comments = {};
          annotationOrder = [];
          commentOrder = [];
        } else if (mark.k === 'annotation' && id) {
          if (mark.op === 'add') { if (annotationOrder.indexOf(id) < 0) annotationOrder.push(id); annotations[id] = mark; }
          else if (mark.op === 'remove') delete annotations[id];
        } else if (mark.k === 'comment' && id) {
          if (mark.op === 'add') { if (commentOrder.indexOf(id) < 0) commentOrder.push(id); comments[id] = mark; }
          else if (mark.op === 'hide') delete comments[id];
        }
      }
      return {
        annotations: annotationOrder.filter(function (id) { return annotations[id]; }).map(function (id) { return annotations[id]; }),
        comments: commentOrder.filter(function (id) { return comments[id]; }).map(function (id) { return comments[id]; }),
      };
    }

    function frameGeometry() {
      var frame = replayer.iframe;
      if (!frame || !frame.contentDocument) return null;
      var rect = frame.getBoundingClientRect();
      var own = marks.getBoundingClientRect();
      var scale = frame.offsetWidth ? rect.width / frame.offsetWidth : 1;
      return { doc: frame.contentDocument, left: rect.left - own.left, top: rect.top - own.top, scale: scale,
        width: rect.width, height: rect.height };
    }

    function toStage(geometry, spot) {
      var x = geometry.left + spot.x * geometry.scale;
      var y = geometry.top + spot.y * geometry.scale;
      var inside = x >= geometry.left - 1 && y >= geometry.top - 1 && x <= geometry.left + geometry.width + 1 &&
        y <= geometry.top + geometry.height + 1;
      return { x: x, y: y, inside: inside, box: {
        left: geometry.left + spot.box.left * geometry.scale, top: geometry.top + spot.box.top * geometry.scale,
        width: spot.box.width * geometry.scale, height: spot.box.height * geometry.scale,
      } };
    }

    function at(node, x, y) {
      node.style.left = Math.round(x) + 'px';
      node.style.top = Math.round(y) + 'px';
      return node;
    }

    function drawAnnotation(geometry, mark) {
      var spot = locate(geometry.doc, mark.pin);
      if (!spot) return null;
      var place = toStage(geometry, spot);
      if (!place.inside) return null;
      var text = typeof mark.text === 'string' ? mark.text.slice(0, 500) : '';
      var node;
      if (mark.shape === 'highlight') {
        node = at(element('div', 'demo-highlight'), place.box.left, place.box.top);
        node.style.width = Math.round(place.box.width) + 'px';
        node.style.height = Math.round(place.box.height) + 'px';
        if (text) node.append(element('span', 'demo-highlight-text', text));
      } else if (mark.shape === 'arrow') {
        var end = locate(geometry.doc, mark.to);
        if (!end) return null;
        var to = toStage(geometry, end);
        node = element('div', 'demo-arrow');
        var dx = to.x - place.x;
        var dy = to.y - place.y;
        var line = at(element('span', 'demo-arrow-line'), place.x, place.y);
        line.style.width = Math.round(Math.sqrt(dx * dx + dy * dy)) + 'px';
        line.style.transform = 'rotate(' + Math.atan2(dy, dx) + 'rad)';
        node.append(line);
        if (text) node.append(at(element('span', 'demo-arrow-text', text), place.x, place.y));
      } else {
        node = at(element('div', 'demo-callout'), place.x, place.y);
        node.append(element('span', 'demo-dot'));
        if (text) node.append(element('p', 'demo-callout-text', text));
      }
      node.setAttribute('data-annotation', mark.id);
      node.setAttribute('data-shape', mark.shape === 'highlight' || mark.shape === 'arrow' ? mark.shape : 'callout');
      return node;
    }

    function drawComment(geometry, mark, number) {
      var spot = mark.pin ? locate(geometry.doc, mark.pin) : null;
      var place = spot ? toStage(geometry, spot) : null;
      if (spot && !place.inside) return null;
      var node = element('div', 'demo-comment');
      if (place) at(node, place.x, place.y);
      else node.classList.add('demo-comment-whole');
      var label = typeof mark.label === 'string' && mark.label ? mark.label.slice(0, 4) : String(number);
      var pin = element('span', 'demo-pin', label);
      var bubble = element('div', 'demo-bubble');
      var visitor = mark.author === 'visitor';
      var name = typeof mark.name === 'string' && mark.name ? mark.name.slice(0, 80) : (visitor ? 'A visitor' : 'The presenter');
      bubble.append(element('strong', '', name + (visitor ? ' (visitor)' : '')),
        element('span', '', typeof mark.text === 'string' ? mark.text.slice(0, 2000) : ''));
      node.append(pin, bubble);
      node.setAttribute('data-comment', mark.id);
      node.setAttribute('data-author', visitor ? 'visitor' : 'person');
      return node;
    }

    /** Draw the marks shown at `moment` where their spots are now. */
    function place(moment) {
      var geometry = frameGeometry();
      var shown = stateAt(moment);
      var drawn = [];
      if (geometry) {
        shown.annotations.forEach(function (mark) {
          var node = drawAnnotation(geometry, mark);
          if (node) drawn.push(node);
        });
        shown.comments.forEach(function (mark, index) {
          var node = drawComment(geometry, mark, index + 1);
          if (node) drawn.push(node);
        });
      }
      marks.replaceChildren.apply(marks, drawn);
    }

    function show(moment, force) {
      if (!dragging) timeline.value = String(Math.round(moment));
      timeline.setAttribute('aria-valuetext', clock(moment) + ' of ' + clock(length));
      time.textContent = clock(moment) + ' / ' + clock(length);
      var current = -1;
      chapters.forEach(function (chapter, index) { if (chapter.at <= moment) current = index; });
      chapterButtons.forEach(function (jump, index) {
        if (index === current) jump.setAttribute('aria-current', 'true');
        else jump.removeAttribute('aria-current');
      });
      if (force || Math.abs(moment - shownAt) >= 50) {
        shownAt = moment;
        place(moment);
      }
    }

    // Pictures and styles load after a jump; place the marks again once they have.
    var settling = [];
    function settle() {
      settling.forEach(clearTimeout);
      settling = [60, 300, 1000].map(function (wait) {
        return setTimeout(function () { if (!playing) place(now()); }, wait);
      });
    }

    function loop() {
      if (!playing) return;
      show(now());
      requestAnimationFrame(loop);
    }

    function play() {
      var from = now();
      if (from >= length - 50) from = 0;
      replayer.play(from);
      playing = true;
      setButton(true);
      requestAnimationFrame(loop);
    }

    function pause() {
      replayer.pause();
      playing = false;
      setButton(false);
      show(now(), true);
    }

    function seek(moment) {
      var target = Math.max(0, Math.min(length, Math.round(moment)));
      if (playing) replayer.play(target);
      else replayer.pause(target);
      show(target, true);
      settle();
    }

    replayer.on('finish', function () {
      playing = false;
      setButton(false);
      show(length, true);
    });

    button.addEventListener('click', function () { if (playing) pause(); else play(); });
    timeline.max = String(length);
    var pendingSeek = null;
    timeline.addEventListener('input', function () {
      dragging = true;
      var wanted = Number(timeline.value);
      time.textContent = clock(wanted) + ' / ' + clock(length);
      if (pendingSeek !== null) return;
      pendingSeek = requestAnimationFrame(function () {
        pendingSeek = null;
        seek(Number(timeline.value));
      });
    });
    timeline.addEventListener('change', function () {
      dragging = false;
      seek(Number(timeline.value));
    });
    document.addEventListener('keydown', function (event) {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      var onTimeline = event.target === timeline;
      if (event.key === ' ' || event.key === 'k') {
        if (event.target === button && event.key === ' ') return; // the button's own click
        event.preventDefault();
        if (playing) pause(); else play();
      } else if (!onTimeline && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
        event.preventDefault();
        seek(now() + (event.key === 'ArrowLeft' ? -SEEK_STEP : SEEK_STEP));
      }
    });

    button.disabled = false;
    timeline.disabled = false;
    root.setAttribute('data-length', String(length));
    replayer.pause(0);
    fit();
    show(0, true);
    settle();
    say('');
    requestAnimationFrame(function () {
      requestAnimationFrame(function () { document.documentElement.setAttribute('data-ready', ''); });
    });
    window.__imprintDemo = { length: length, now: now, seek: seek, play: play, pause: pause, frame: function () { return replayer.iframe; } };
  }

  // -- Starting --

  if (!Replayer) {
    say('This Demo cannot play here: its player did not load.');
    return;
  }
  say('Loading the Demo\u2026');
  fetchText(ENTRY).then(function (text) {
    var manifest = JSON.parse(text);
    if (!manifest || typeof manifest !== 'object') throw new Error('demo.json is not a Demo');
    var names = (Array.isArray(manifest.events) ? manifest.events : ['events.jsonl']).filter(function (name) {
      return typeof name === 'string' && EVENT_FILE.test(name);
    });
    return Promise.all(names.map(fetchText)).then(function (texts) { return [manifest, texts]; });
  }).then(function (loaded) {
    var demo = read(loaded[0], loaded[1]);
    if (!demo.rr.length) throw new Error('it holds no recording of the page');
    return ownCopies(demo).then(function () { start(demo, loaded[0]); });
  }).catch(function (error) {
    say('This Demo could not be loaded: ' + (error && error.message ? error.message : String(error)));
  });
})();
