'use strict';

// Thumbnails of Artifact Versions (ADR 0409). A dashboard server without
// Chrome or Edge leaves each Version to the desktop app: the app claims the
// next one, loads it from the Artifact origin in a hidden offscreen window of
// its own, captures it and sends the PNG back; the server scales and stores
// it. Claiming and sending act for the person, with the secret only this app
// holds (ADR 0320).

const LEASE = /^[A-Za-z0-9_-]{8,64}$/;
// Captures run in a session of their own, kept in memory: nothing an
// Artifact page stores reaches the dashboard or the next capture.
const PARTITION = 'imprint-artifact-thumbnails';
// How often the app looks whether it is time to ask the server again; the
// server says how long to wait in each answer.
const TICK = 10000;
const REST = 1000;
const RETRY = 60000;

function whole(value, low, high, fallback) {
  return Number.isInteger(value) && value >= low && value <= high ? value : fallback;
}

// A Version the server offered, checked: its address must be plain HTTP on
// 127.0.0.1 and not the dashboard's own origin, which the capture window
// must never load.
function thumbnailJob(value, dashboardOrigin) {
  if (!value || typeof value !== 'object' || typeof value.lease !== 'string' || !LEASE.test(value.lease)) return null;
  let url;
  try { url = new URL(value.url); } catch { return null; }
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || url.username || url.password
      || url.origin === dashboardOrigin) return null;
  return { lease: value.lease, url: url.toString(), width: whole(value.width, 320, 3840, 1280),
    height: whole(value.height, 200, 2400, 800), settleMs: whole(value.settle_ms, 0, 30000, 3000),
    timeLimit: whole(value.time_limit, 5, 300, 30) };
}

// A request to the dashboard's API as the person: { status, body }.
function apiRequest(http, base, secret) {
  return (method, pathname, body = null, type = 'application/json') => new Promise((resolve, reject) => {
    const data = body == null ? null : Buffer.isBuffer(body) ? body : Buffer.from(String(body));
    const headers = { 'X-Imprint-Dashboard': secret() || '', 'Content-Length': data ? data.length : 0 };
    if (data) headers['Content-Type'] = type;
    const req = http.request(`${base}${pathname}`, { method, timeout: 15000, headers }, res => {
      const chunks = [];
      res.on('data', chunk => chunks.push(Buffer.from(chunk)));
      res.on('end', () => resolve({ status: res.statusCode, body: Buffer.concat(chunks).toString('utf8') }));
      res.on('error', reject);
    });
    req.on('error', reject);
    req.on('timeout', () => req.destroy(new Error('The dashboard did not answer in time')));
    req.end(data || undefined);
  });
}

function within(promise, ms, what, timers) {
  let timer;
  const late = new Promise((_, reject) => { timer = timers.setTimeout(() => reject(new Error(what)), ms); });
  return Promise.race([promise, late]).finally(() => timers.clearTimeout(timer));
}

const lockedDown = new WeakSet();
// The capture session grants no permission and downloads nothing.
function lockDown(session) {
  if (!session || lockedDown.has(session)) return;
  lockedDown.add(session);
  session.setPermissionRequestHandler?.((_contents, _permission, callback) => callback(false));
  session.setPermissionCheckHandler?.(() => false);
  session.on?.('will-download', event => event.preventDefault());
}

// The PNG of one Version, rendered at the job's size in a hidden offscreen
// window without the app's preload, in the capture session, which the page
// cannot navigate away or open windows from. The window goes afterwards.
async function captureVersion(job, { BrowserWindow, session, timers = { setTimeout, clearTimeout } }) {
  lockDown(session?.fromPartition?.(PARTITION));
  const window = new BrowserWindow({
    show: false, width: job.width, height: job.height, useContentSize: true, frame: false, skipTaskbar: true,
    focusable: false, paintWhenInitiallyHidden: true, enableLargerThanScreen: true,
    webPreferences: { offscreen: true, partition: PARTITION, sandbox: true, contextIsolation: true, nodeIntegration: false,
      webSecurity: true, javascript: true, spellcheck: false, backgroundThrottling: false, devTools: false },
  });
  try {
    const contents = window.webContents;
    contents.setWindowOpenHandler(() => ({ action: 'deny' }));
    contents.on('will-navigate', event => event.preventDefault());
    contents.setAudioMuted?.(true);
    const deadline = Date.now() + job.timeLimit * 1000;
    await within(window.loadURL(job.url), job.timeLimit * 1000, `The page did not load within ${job.timeLimit} s`, timers);
    // Hidden, as headless Chrome's --hide-scrollbars hides them: the page's own policy does not apply to this.
    await contents.insertCSS?.('::-webkit-scrollbar { display: none !important; }', { cssOrigin: 'user' })?.catch(() => {});
    await new Promise(resolve => timers.setTimeout(resolve, Math.min(job.settleMs, Math.max(0, deadline - Date.now()))));
    const image = await within(contents.capturePage(), 10000, 'The window gave no capture', timers);
    if (!image || image.isEmpty()) throw new Error('The capture was empty');
    return image.toPNG();
  } finally {
    if (!window.isDestroyed()) window.destroy();
  }
}

// Asks the server for Versions to capture while it is time to, one at a
// time, and sends each capture, or why there is none, back.
class ThumbnailRenderer {
  constructor({ request, capture, dashboardOrigin, now = Date.now, rest = ms => new Promise(resolve => setTimeout(resolve, ms)) }) {
    Object.assign(this, { request, capture, dashboardOrigin, now, rest });
    this.nextAt = 0;
    this.busy = false;
    this.stopped = false;
  }

  stop() { this.stopped = true; }

  // Resolves to how many Versions it captured.
  async poll() {
    if (this.busy || this.stopped || this.now() < this.nextAt) return 0;
    this.busy = true;
    let done = 0;
    try {
      while (!this.stopped) {
        const answer = await this.request('POST', '/api/artifacts/thumbnails/claim');
        if (answer.status !== 200) { this.nextAt = this.now() + RETRY; break; }
        const body = JSON.parse(answer.body);
        this.nextAt = this.now() + 1000 * whole(body.next_poll, 0, 3600, 20);
        if (!body.job) break;
        const job = thumbnailJob(body.job, this.dashboardOrigin);
        if (!job) {
          if (typeof body.job.lease === 'string' && LEASE.test(body.job.lease)) {
            await this.request('POST', `/api/artifacts/thumbnails/${body.job.lease}/failed`,
              JSON.stringify({ reason: 'The desktop app refused the address it was given' }));
          }
          break;
        }
        let png;
        try {
          png = await this.capture(job);
        } catch (error) {
          await this.request('POST', `/api/artifacts/thumbnails/${job.lease}/failed`,
            JSON.stringify({ reason: String(error?.message || error).slice(0, 300) }));
          continue;
        }
        if (this.stopped) break;
        const sent = await this.request('POST', `/api/artifacts/thumbnails/${job.lease}`, png, 'image/png');
        if (sent.status === 200) done += 1;
        await this.rest(REST);
      }
    } catch {
      this.nextAt = this.now() + RETRY; // the server is away or restarting
    } finally {
      this.busy = false;
    }
    return done;
  }
}

module.exports = { PARTITION, TICK, thumbnailJob, apiRequest, captureVersion, ThumbnailRenderer };
