// Artifact thumbnails in the desktop app (ADR 0409), in real Electron: a
// fixture plays the dashboard's claim and delivery API and the Artifact
// origin, which serves a page under the origin's sandboxing policy; the app's
// own module claims it, captures it in a hidden offscreen window and sends the
// PNG back as the person. Checks that the page's script ran (it fetches its
// own data), that the capture is a PNG of at least 1280x800 and that no
// window is left.
// Usage: node ui-electron/smoke-thumbnails.mjs [capture.png]
// IMPRINT_ELECTRON names the Electron binary when ui-electron has none installed.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
const require = createRequire(import.meta.url);
const root = path.dirname(fileURLToPath(import.meta.url));
const electron = process.env.IMPRINT_ELECTRON || require('electron');
const SECRET = 'smoke-secret';
const listen = server => new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(server.address().port)));

const seen = { claims: [], delivered: null, failed: null, data: false, pageOrigins: [] };
const origin = http.createServer((request, response) => {
  const own = `http://${request.headers.host}/token/default/A-smoke/vsmoke/`;
  const policy = [`default-src 'none'`, `script-src ${own} 'unsafe-inline'`, `style-src ${own} 'unsafe-inline'`, `connect-src ${own}`,
    `img-src ${own} data:`, `form-action 'none'`, `base-uri 'none'`, `sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox`].join('; ');
  response.setHeader('Content-Security-Policy', policy);
  response.setHeader('Access-Control-Allow-Origin', '*');
  if (request.url === '/token/default/A-smoke/vsmoke/data.json') {
    seen.data = true;
    response.setHeader('Content-Type', 'application/json');
    return response.end('{"plans": 3}');
  }
  if (request.url !== '/token/default/A-smoke/vsmoke/index.html') return response.writeHead(404).end();
  response.setHeader('Content-Type', 'text/html; charset=utf-8');
  response.end(`<!DOCTYPE html><style>html,body{margin:0;height:100%;background:#c33;color:#fff;font:40px sans-serif}</style>
<h1>Plans</h1><script>fetch('data.json').then(r => r.json()).then(d => { document.body.style.background = '#1a3'; document.querySelector('h1').textContent = d.plans + ' plans'; });</script>`);
});
const originPort = await listen(origin);
const api = http.createServer(async (request, response) => {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  if (request.headers.origin) seen.pageOrigins.push(request.headers.origin);
  if (request.headers['x-imprint-dashboard'] !== SECRET) return response.writeHead(403).end();
  response.setHeader('Content-Type', 'application/json');
  if (request.url === '/api/artifacts/thumbnails/claim') {
    seen.claims.push(request.url);
    const job = seen.claims.length === 1 ? { lease: 'lease-smoke-1', url: `http://127.0.0.1:${originPort}/token/default/A-smoke/vsmoke/index.html`,
      width: 1280, height: 800, settle_ms: 1500, time_limit: 30 } : null;
    return response.end(JSON.stringify({ job, next_poll: job ? 0 : 300 }));
  }
  if (request.url === '/api/artifacts/thumbnails/lease-smoke-1') { seen.delivered = Buffer.concat(chunks); return response.end('{"stored": {}}'); }
  if (request.url === '/api/artifacts/thumbnails/lease-smoke-1/failed') { seen.failed = Buffer.concat(chunks).toString(); return response.end('{"ok": true}'); }
  response.writeHead(404).end();
});
const apiPort = await listen(api);

const folder = await fs.mkdtemp(path.join(os.tmpdir(), 'imprint-thumbnails-'));
const main = path.join(folder, 'main.js');
await fs.writeFile(main, `const { app, BrowserWindow, session } = require('electron');
const http = require('node:http');
const { ThumbnailRenderer, apiRequest, captureVersion } = require(${JSON.stringify(path.join(root, 'thumbnails.js'))});
app.setPath('userData', ${JSON.stringify(path.join(folder, 'profile'))});
app.on('window-all-closed', () => {});
app.whenReady().then(async () => {
  const base = 'http://127.0.0.1:${apiPort}';
  const renderer = new ThumbnailRenderer({ request: apiRequest(http, base, () => ${JSON.stringify(SECRET)}),
    capture: job => captureVersion(job, { BrowserWindow, session }), dashboardOrigin: base });
  const done = await renderer.poll();
  process.stdout.write(JSON.stringify({ done, windows: BrowserWindow.getAllWindows().length }) + '\\n');
  app.quit();
}).catch(error => { console.error(error); app.exit(1); });
`);
const child = spawn(electron, [main], { stdio: ['ignore', 'pipe', 'inherit'] });
let output = '';
child.stdout.on('data', chunk => { output += chunk; });
const code = await Promise.race([new Promise(resolve => child.on('exit', resolve)),
  new Promise(resolve => setTimeout(() => { child.kill('SIGKILL'); resolve('timeout'); }, 90000))]);
origin.close();
api.close();
await fs.rm(folder, { recursive: true, force: true });
assert.equal(code, 0, `Electron ended with ${code}`);
const result = JSON.parse(output.trim().split('\n').at(-1));
assert.equal(seen.failed, null, `the capture failed: ${seen.failed}`);
assert.deepEqual(result, { done: 1, windows: 0 });
assert.equal(seen.data, true, 'the page\'s script did not run');
assert.deepEqual(seen.pageOrigins, [], 'a page reached the dashboard API');
const png = seen.delivered;
assert.deepEqual([...png.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const [width, height] = [png.readUInt32BE(16), png.readUInt32BE(20)];
assert.ok(width >= 1280 && height >= 800 && width * 800 === height * 1280, `captured ${width}x${height}`);
if (process.argv[2]) await fs.writeFile(process.argv[2], png);
console.log(`Captured ${width}x${height} (${png.length} bytes) offscreen; the page's script ran; no window left.`);
