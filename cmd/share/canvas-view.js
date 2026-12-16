'use strict';
// The viewer owns geometry and navigation. All HTML stays in frames at the isolated page origin.
// A viewer without this module opens the same bundle's readable index.
window.ImprintCanvas = function (origin, files) {
  const blob = files.find(file => file.path === 'board.json');
  if (!blob) return null;
  let board;
  try { board = JSON.parse(new TextDecoder().decode(blob.data)); } catch { return null; }
  const screens = board?.screens;
  const html = new Set(files.filter(file => file.type === 'text/html').map(file => file.path));
  const placed = item => item && typeof item.page === 'string' && Number.isFinite(item.x) && Number.isFinite(item.y);
  if (!Array.isArray(screens) || !screens.length || screens.some(s => !placed(s) ||
      typeof s.id !== 'string' || typeof s.title !== 'string' || !html.has(s.file) ||
      !s.file.split('/').every(part => /^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(part)) ||
      ![s.width, s.height].every(n => Number.isInteger(n) && n > 0 && n <= 32768))) return null;
  const byId = new Map(screens.map(s => [s.id, s]));
  if (byId.size !== screens.length || screens.some(s => s.links !== undefined &&
      (!Array.isArray(s.links) || s.links.some(l => typeof l?.selector !== 'string' || !byId.has(l.to))))) return null;
  const notes = Array.isArray(board.notes) ? board.notes.filter(n => placed(n) && typeof n.text === 'string') : [];
  const first = byId.get(board.start) || screens[0];
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const button = (label, action, cls) => {
    const node = el('button', cls, label);
    node.onclick = action;
    return node;
  };
  const root = el('section', 'canvas-view'), bar = el('div', 'canvas-actions');
  const area = el('div', 'canvas-area'), world = el('div', 'canvas-world');
  area.tabIndex = 0;
  area.setAttribute('aria-label', 'Canvas board');
  area.append(world);
  root.append(bar, area);
  let page = screens[0].page, picked = null, frame = null, history = [], held = null;
  let x = 0, y = 0, k = 1, fitted = true;
  const choose = el('select');
  choose.setAttribute('aria-label', 'Screens');
  choose.append(new Option('Screens', ''), ...screens.map(s => new Option(s.page + ' · ' + s.title, s.id)));
  choose.onchange = () => {
    picked = byId.get(choose.value);
    if (picked) { page = picked.page; drawPage(); }
  };
  function makeFrame(s, play) {
    const f = el('iframe');
    // The per-link page origin is separate from the viewer. Its service worker needs that origin to serve the files.
    f.setAttribute('sandbox', 'allow-scripts allow-same-origin');
    f.referrerPolicy = 'no-referrer';
    f.title = s.title;
    f.src = origin + '/' + s.file;
    if (play) f.onload = () => f.contentWindow?.postMessage({type: 'imprint:canvas:configure', links: s.links || [], play: true}, origin);
    return f;
  }
  function draw() {
    world.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
    for (const card of world.querySelectorAll('.canvas-screen')) {
      const s = byId.get(card.dataset.screen);
      const near = s.width * k >= 32 && x + s.x * k < area.clientWidth + 180 && y + s.y * k < area.clientHeight + 180 &&
        x + (s.x + s.width) * k > -180 && y + (s.y + s.height) * k > -180;
      const preview = card.querySelector('iframe');
      if (!near) preview?.remove();
      else if (!preview) {
        const f = makeFrame(s, false);
        f.inert = true;
        f.style.pointerEvents = 'none';
        card.append(f);
      }
    }
  }
  const onPage = () => screens.filter(s => s.page === page);
  function fit() {
    const boxes = picked ? [picked] : [...onPage(), ...notes.filter(n => n.page === page)
      .map(n => ({...n, width: 300, height: 36 + 32 * Math.ceil(n.text.length / 20)}))];
    const left = Math.min(...boxes.map(s => s.x)), top = Math.min(...boxes.map(s => s.y));
    const w = Math.max(...boxes.map(s => s.x + s.width)) - left;
    const h = Math.max(...boxes.map(s => s.y + s.height)) - top;
    k = Math.max(.01, Math.min(1, (area.clientWidth - 48) / w, (area.clientHeight - 80) / h));
    x = area.clientWidth / 2 - (left + w/2) * k;
    y = area.clientHeight / 2 - (top + h/2) * k;
    fitted = true;
    draw();
  }
  function zoom(by) {
    const next = Math.min(4, Math.max(.01, k * by));
    x += (area.clientWidth / 2 - x) * (1 - next/k);
    y += (area.clientHeight / 2 - y) * (1 - next/k);
    k = next;
    fitted = false;
    draw();
  }
  function drawPage() {
    const cards = onPage().map(s => {
      const card = el('div', 'canvas-screen');
      card.dataset.screen = s.id;
      Object.assign(card.style, {left: s.x+'px', top: s.y+'px', width: s.width+'px', height: s.height+'px'});
      card.append(el('span', '', s.title));
      return card;
    });
    for (const n of notes.filter(n => n.page === page)) {
      const note = el('div', 'canvas-note', n.text);
      Object.assign(note.style, {left: n.x+'px', top: n.y+'px'});
      cards.push(note);
    }
    world.replaceChildren(...cards);
    fit();
  }
  function back() {
    frame = null;
    history = [];
    root.replaceChildren(bar, area);
    bar.replaceChildren(choose, button('−', () => zoom(0.8)), button('+', () => zoom(1.25)),
      button('Fit', () => { picked = null; choose.value = ''; fit(); }),
      button('Play', () => open(picked || first, true), 'play'));
    area.focus({preventScroll: true});
  }
  function open(s, play) {
    const room = el('div', 'canvas-alone');
    frame = makeFrame(s, play);
    Object.assign(frame.style, {width: s.width+'px', height: s.height+'px'});
    room.append(frame);
    root.replaceChildren(bar, room);
    bar.replaceChildren(button('Board', back));
    if (play) {
      history.push(s);
      const previous = button('Back', () => { history.pop(); open(history.pop(), true); });
      previous.disabled = history.length < 2;
      bar.append(previous, button('Restart', () => { const start = history[0]; history = []; open(start, true); }));
    }
    bar.append(el('strong', '', s.title));
    bar.firstChild.focus({preventScroll: true});
  }
  let drag = null;
  area.onpointerdown = e => {
    if (held || e.button !== 0) return;
    area.setPointerCapture(e.pointerId);
    drag = {x, y, left: e.clientX, top: e.clientY, screen: e.target.closest('[data-screen]')?.dataset.screen};
  };
  area.onpointermove = e => {
    if (!drag || held) return;
    x = drag.x + e.clientX - drag.left;
    y = drag.y + e.clientY - drag.top;
    fitted = false;
    draw();
  };
  area.onpointerup = e => {
    if (drag && !held && Math.hypot(e.clientX-drag.left, e.clientY-drag.top) < 5 && byId.has(drag.screen))
      open(byId.get(drag.screen), false);
    drag = null;
  };
  area.onpointercancel = () => { drag = null; };
  area.addEventListener('wheel', e => {
    e.preventDefault();
    if (held) return;
    if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY / 100));
    else { x -= e.deltaX; y -= e.deltaY; fitted = false; draw(); }
  }, {passive: false});
  root.onkeydown = e => { if (!held && e.key === 'Escape' && frame) back(); };
  window.addEventListener('message', e => {
    if (!frame || held || !history.length || e.source !== frame.contentWindow || e.origin !== origin) return;
    const {type, to} = e.data || {};
    if (type === 'imprint:canvas:exit') back();
    if (type === 'imprint:canvas:open' && history.at(-1).links?.some(l => l.to === to) && byId.has(to)) open(byId.get(to), true);
  });
  function follow(view) {
    if (!view) {
      root.inert = false;
      held = null;
      return;
    }
    const start = byId.get(view.page), screen = byId.get(view.screen);
    if (!start || (view.screen && !screen)) return;
    root.inert = true;
    held = view;
    drag = null;
    if (screen) {
      if (!frame || frame.src !== origin + '/' + screen.file) { history = []; open(screen, false); }
      return;
    }
    if (frame) back();
    if (page !== start.page) { page = start.page; picked = null; choose.value = ''; drawPage(); }
    k = Math.min(area.clientWidth/view.width, area.clientHeight/view.height);
    x = area.clientWidth/2 - (view.x + view.width/2) * k;
    y = area.clientHeight/2 - (view.y + view.height/2) * k;
    draw();
  }
  return {
    mount(stage, fallback) {
      fallback.style.display = 'none';
      stage.append(root);
      back();
      drawPage();
      new ResizeObserver(() => {
        if (held) follow(held);
        else if (!frame && fitted) fit();
      }).observe(root);
    },
    follow,
  };
};
