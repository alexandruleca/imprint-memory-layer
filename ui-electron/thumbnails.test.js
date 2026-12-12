'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { PARTITION, thumbnailJob, apiRequest, captureVersion, ThumbnailRenderer } = require('./thumbnails');

const DASHBOARD = 'http://127.0.0.1:8420';
const PAGE = 'http://127.0.0.1:8421/token/default/A-7k2pq/vabcdefghjk/index.html';
const JOB = { lease: 'lease-0001', url: PAGE, width: 1280, height: 800, settle_ms: 0, time_limit: 30 };

test('a job is a loopback address of the Artifact origin, never the dashboard or another host', () => {
  assert.deepEqual(thumbnailJob(JOB, DASHBOARD), { lease: 'lease-0001', url: PAGE, width: 1280, height: 800, settleMs: 0, timeLimit: 30 });
  assert.equal(thumbnailJob({ ...JOB, url: `${PAGE.replace('index.html', 'notes.md')}?view` }, DASHBOARD).url.endsWith('notes.md?view'), true);
  for (const url of [`${DASHBOARD}/api/tasks`, 'https://127.0.0.1:8421/x', 'http://localhost:8421/x', 'http://evil.test:8421/x',
    'http://user@127.0.0.1:8421/x', 'file:///etc/passwd', 'not a url']) {
    assert.equal(thumbnailJob({ ...JOB, url }, DASHBOARD), null, url);
  }
  for (const lease of ['', 'short', 'has space in it', 'x'.repeat(65), 7]) assert.equal(thumbnailJob({ ...JOB, lease }, DASHBOARD), null);
  assert.equal(thumbnailJob(null, DASHBOARD), null);
  const odd = thumbnailJob({ ...JOB, width: 99999, height: 'tall', settle_ms: -1, time_limit: 1.5 }, DASHBOARD);
  assert.deepEqual([odd.width, odd.height, odd.settleMs, odd.timeLimit], [1280, 800, 3000, 30]);
});

test('requests carry the person-acting secret and the body with its type and length', async () => {
  const sent = [];
  const http = { request(url, options, callback) {
    const req = new EventEmitter();
    req.destroy = error => req.emit('error', error);
    req.end = body => {
      sent.push({ url, options, body });
      const res = new EventEmitter();
      res.statusCode = 201;
      callback(res);
      res.emit('data', 'o');
      res.emit('data', Buffer.from('k'));
      res.emit('end');
    };
    return req;
  } };
  const request = apiRequest(http, DASHBOARD, () => 'secret');
  assert.deepEqual(await request('POST', '/api/artifacts/thumbnails/lease-0001', Buffer.from('png'), 'image/png'), { status: 201, body: 'ok' });
  assert.equal(sent[0].url, `${DASHBOARD}/api/artifacts/thumbnails/lease-0001`);
  assert.deepEqual(sent[0].options.headers, { 'X-Imprint-Dashboard': 'secret', 'Content-Length': 3, 'Content-Type': 'image/png' });
  assert.equal(sent[0].options.method, 'POST');
  await request('POST', '/api/artifacts/thumbnails/claim');
  assert.deepEqual(sent[1].options.headers, { 'X-Imprint-Dashboard': 'secret', 'Content-Length': 0 });
  assert.equal(sent[1].body, undefined);
  const silent = { request() {
    const req = new EventEmitter();
    req.destroy = error => req.emit('error', error);
    req.end = () => queueMicrotask(() => req.emit('timeout'));
    return req;
  } };
  await assert.rejects(apiRequest(silent, DASHBOARD, () => 'secret')('POST', '/x'), /did not answer in time/);
});

function doubles({ load = async () => {}, image = { isEmpty: () => false, toPNG: () => Buffer.from('png') } } = {}) {
  const windows = [];
  const sessions = new Map();
  class BrowserWindow {
    constructor(options) {
      this.options = options;
      this.destroyed = false;
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = handler => { this.openHandler = handler; };
      this.webContents.setAudioMuted = muted => { this.muted = muted; };
      this.webContents.insertCSS = async (css, options) => { this.css = [css, options]; };
      this.webContents.capturePage = async () => image;
      windows.push(this);
    }
    loadURL(url) { this.url = url; return load(url); }
    isDestroyed() { return this.destroyed; }
    destroy() { this.destroyed = true; }
  }
  const session = { fromPartition(name) {
    if (!sessions.has(name)) {
      const ses = new EventEmitter();
      ses.setPermissionRequestHandler = handler => { ses.request = handler; };
      ses.setPermissionCheckHandler = handler => { ses.check = handler; };
      sessions.set(name, ses);
    }
    return sessions.get(name);
  } };
  return { BrowserWindow, session, windows, sessions };
}

test('a Version is captured in a hidden offscreen window of its own session, which goes afterwards', async () => {
  const d = doubles();
  const png = await captureVersion(thumbnailJob(JOB, DASHBOARD), d);
  assert.deepEqual(png, Buffer.from('png'));
  const [window] = d.windows;
  assert.equal(window.url, PAGE);
  assert.equal(window.options.show, false);
  assert.deepEqual([window.options.width, window.options.height], [1280, 800]);
  const prefs = window.options.webPreferences;
  assert.deepEqual([prefs.offscreen, prefs.partition, prefs.sandbox, prefs.contextIsolation, prefs.nodeIntegration, prefs.preload],
    [true, PARTITION, true, true, false, undefined]);
  assert.equal(window.destroyed, true);
  assert.equal(window.muted, true);
  assert.match(window.css[0], /scrollbar/);
  assert.deepEqual(window.openHandler({ url: 'https://example.com' }), { action: 'deny' });
  const away = { prevented: false, preventDefault() { this.prevented = true; } };
  window.webContents.emit('will-navigate', away, 'https://example.com');
  assert.equal(away.prevented, true);
  // The capture session grants nothing and downloads nothing.
  const ses = d.sessions.get(PARTITION);
  let granted = null;
  ses.request(null, 'media', value => { granted = value; });
  assert.equal(granted, false);
  assert.equal(ses.check(), false);
  const download = { prevented: false, preventDefault() { this.prevented = true; } };
  ses.emit('will-download', download);
  assert.equal(download.prevented, true);
  await captureVersion(thumbnailJob(JOB, DASHBOARD), d);
  assert.equal(ses.listenerCount('will-download'), 1);  // locked down once
});

test('a page that does not load in time or gives an empty capture fails, and its window still goes', async () => {
  const late = doubles({ load: () => new Promise(() => {}) });
  const instant = { setTimeout: (fn, ms) => setTimeout(fn, ms > 1000 ? 1 : ms), clearTimeout };
  await assert.rejects(captureVersion(thumbnailJob(JOB, DASHBOARD), { ...late, timers: instant }), /did not load within 30 s/);
  assert.equal(late.windows[0].destroyed, true);
  const empty = doubles({ image: { isEmpty: () => true } });
  await assert.rejects(captureVersion(thumbnailJob(JOB, DASHBOARD), empty), /empty/);
  assert.equal(empty.windows[0].destroyed, true);
});

function server(answers) {
  const calls = [];
  const request = async (method, pathname, body, type) => {
    calls.push([method, pathname, body, type]);
    if (pathname.endsWith('/claim')) {
      const next = answers.shift();
      return next instanceof Error ? Promise.reject(next) : { status: next?.status || 200, body: JSON.stringify(next || { job: null, next_poll: 20 }) };
    }
    return { status: 200, body: '{}' };
  };
  return { calls, request };
}

test('the renderer claims Versions one at a time until none is left, then waits as the server says', async () => {
  let now = 0;
  const api = server([{ job: JOB, next_poll: 0 }, { job: { ...JOB, lease: 'lease-0002' }, next_poll: 0 }, { job: null, next_poll: 300 }]);
  const captured = [];
  const renderer = new ThumbnailRenderer({ request: api.request, dashboardOrigin: DASHBOARD, now: () => now, rest: async () => {},
    capture: async job => { captured.push(job.lease); return Buffer.from(job.lease); } });
  assert.equal(await renderer.poll(), 2);
  assert.deepEqual(captured, ['lease-0001', 'lease-0002']);
  assert.deepEqual(api.calls.map(call => call.slice(0, 2)), [['POST', '/api/artifacts/thumbnails/claim'],
    ['POST', '/api/artifacts/thumbnails/lease-0001'], ['POST', '/api/artifacts/thumbnails/claim'],
    ['POST', '/api/artifacts/thumbnails/lease-0002'], ['POST', '/api/artifacts/thumbnails/claim']]);
  assert.deepEqual(api.calls[1].slice(2), [Buffer.from('lease-0001'), 'image/png']);
  now = 299000;
  assert.equal(await renderer.poll(), 0);
  assert.equal(api.calls.length, 5);  // not yet time to ask
  now = 300000;
  await renderer.poll();
  assert.equal(api.calls.length, 6);
});

test('a failed capture or an address the app refuses is reported, and an absent server is asked again later', async () => {
  let now = 0;
  const api = server([{ job: JOB, next_poll: 0 }, { job: { ...JOB, lease: 'lease-0002', url: `${DASHBOARD}/api/tasks` }, next_poll: 0 },
    new Error('ECONNREFUSED')]);
  const renderer = new ThumbnailRenderer({ request: api.request, dashboardOrigin: DASHBOARD, now: () => now, rest: async () => {},
    capture: async () => { throw new Error('The page did not load within 30 s'); } });
  assert.equal(await renderer.poll(), 0);
  assert.deepEqual(api.calls[1], ['POST', '/api/artifacts/thumbnails/lease-0001/failed',
    JSON.stringify({ reason: 'The page did not load within 30 s' }), undefined]);
  assert.deepEqual(api.calls[3].slice(0, 3), ['POST', '/api/artifacts/thumbnails/lease-0002/failed',
    JSON.stringify({ reason: 'The desktop app refused the address it was given' })]);
  assert.equal(api.calls.length, 4);
  await renderer.poll();  // the refused address ended that pass; the server is away now
  assert.equal(api.calls.length, 5);
  now = 59999;
  await renderer.poll();
  assert.equal(api.calls.length, 5);
  now = 60000;
  await renderer.poll();
  assert.equal(api.calls.length, 6);
  const refusing = server([{ status: 403, job: null }]);
  const outsider = new ThumbnailRenderer({ request: refusing.request, dashboardOrigin: DASHBOARD, now: () => 0, capture: async () => null });
  assert.equal(await outsider.poll(), 0);
  assert.equal(outsider.nextAt, 60000);
});

test('one pass at a time, and none once stopped', async () => {
  let release;
  const api = server([{ job: JOB, next_poll: 0 }]);
  const renderer = new ThumbnailRenderer({ request: api.request, dashboardOrigin: DASHBOARD, rest: async () => {},
    capture: () => new Promise(resolve => { release = resolve; }) });
  const first = renderer.poll();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(await renderer.poll(), 0);
  renderer.stop();
  release(Buffer.from('png'));
  assert.equal(await first, 0);  // stopped while capturing: nothing is sent
  assert.equal(api.calls.filter(call => call[1].endsWith('lease-0001')).length, 0);
  assert.equal(await renderer.poll(), 0);
});
