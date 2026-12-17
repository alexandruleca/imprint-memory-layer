// Real Electron permission handlers and OS consent IPC (ADR 0069) with synthetic
// devices, no fake permission UI, no speech models, no API/user memories, and a
// disposable Electron profile.
import { _electron as electron } from '../imprint/ui/node_modules/@playwright/test/index.mjs';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
const require = createRequire(import.meta.url);
const root = path.dirname(fileURLToPath(import.meta.url));
const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'imprint-microphone-'));
// The app opens only a service it started itself (ADR 0336), so it starts this one.
const project = path.join(profile, 'project');
await fs.mkdir(path.join(project, 'imprint'), { recursive: true });
await fs.writeFile(path.join(project, 'imprint', '__init__.py'), '');
await fs.writeFile(path.join(project, 'imprint', 'desktop_server.py'), `
import http.server, os, sys, threading

class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Disposable microphone fixture</title>")

    def log_message(self, *args):
        pass

# The app asks its service to stop by closing this pipe.
threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Page).serve_forever()
`);
const free = http.createServer();
await new Promise(resolve => free.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${free.address().port}`;
await new Promise(resolve => free.close(resolve));
let app;
try {
  const env = { ...process.env, XDG_CONFIG_HOME: profile };
  delete env.ELECTRON_RUN_AS_NODE;
  app = await electron.launch({ executablePath: require('electron'), env,
    args: [path.join(root, 'main.js'), `--imprint-url=${origin}`, `--user-data-dir=${profile}`,
      `--project-dir=${project}`, `--data-dir=${path.join(profile, 'data')}`,
      `--python=${process.env.IMPRINT_SMOKE_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')}`,
      '--use-fake-device-for-media-stream', ...process.platform === 'linux' ? ['--no-sandbox'] : []] });
  assert.equal(await app.evaluate(({ app }) => app.getPath('userData')), profile);
  // Use the dashboard only once the app has shown it and finished loading it;
  // navigating while startup still loads or swaps windows aborts the request.
  let page;
  for (let i = 0; i < 100; i++) {
    page = app.windows().find(window => window.url().startsWith(origin));
    if (page && await app.evaluate(({ BrowserWindow }, url) => BrowserWindow.getAllWindows().some(window =>
      window.webContents.getURL().startsWith(url) && window.isVisible() && !window.webContents.isLoading()), origin)) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.ok(page, 'dashboard opened');
  assert.equal((await page.evaluate(() => window.electronAPI.requestMicrophoneAccess())).status, 'page');
  assert.equal(await page.evaluate(() => window.electronAPI.openMicrophoneSettings()), false);
  if (process.platform !== 'darwin') {
    const capture = async constraints => page.evaluate(async constraints => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia(constraints);
        const tracks = stream.getTracks().map(track => track.kind);
        stream.getTracks().forEach(track => track.stop());
        return tracks;
      } catch (error) { return error.name; }
    }, constraints);
    assert.equal(await capture({ audio: true }), 'NotAllowedError');
    for (const route of ['/voice/', '/companion/', '/notes/', '/chat/']) {
      await page.goto(origin + route);
      const consent = await page.evaluate(() => window.electronAPI.requestMicrophoneAccess());
      assert.ok(['granted', 'unmanaged', 'unknown', 'not-determined'].includes(consent.status), JSON.stringify(consent));
      assert.deepEqual(await capture({ audio: true }), ['audio']);
      assert.equal(await capture({ video: true }), 'NotAllowedError');
      assert.equal(await capture({ audio: true, video: true }), 'NotAllowedError');
      await page.evaluate(() => { const frame = document.createElement('iframe'); frame.src = location.pathname; document.body.append(frame); });
      const frame = await page.waitForSelector('iframe');
      const child = await frame.contentFrame();
      await child.waitForLoadState();
      assert.equal(await child.evaluate(async () => {
        try { const stream = await navigator.mediaDevices.getUserMedia({ audio: true }); stream.getTracks().forEach(track => track.stop()); return 'unexpected grant'; }
        catch (error) { return error.name; }
      }), 'NotAllowedError');
    }
    // A meeting recording's computer audio (ADR 0131): only the Recordings page
    // may ask for a screen capture, and its request reaches the loopback. The
    // machine may have no audio output to loop back, so any outcome but a
    // refusal counts.
    const display = async () => page.evaluate(async () => {
      try {
        const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
        const tracks = stream.getTracks().map(track => track.kind).sort();
        stream.getTracks().forEach(track => track.stop());
        return tracks;
      } catch (error) { return error.name; }
    });
    await page.goto(origin + '/voice/');
    assert.equal(await display(), 'NotAllowedError');
    await page.goto(origin + '/recordings/');
    const recording = await display();
    assert.notEqual(recording, 'NotAllowedError');
    console.log(JSON.stringify({ recordingsDisplayCapture: recording }));
  }
  console.log(JSON.stringify({ platform: process.platform, productionPermissionHandlers: true,
    syntheticCapture: process.platform !== 'darwin', permissionUIBypass: false,
    limits: ['synthetic devices only', ...process.platform === 'darwin' ? ['interactive TCC capture not exercised'] : [],
      ...process.platform === 'linux' ? ['WSL/Xvfb smoke uses no-sandbox'] : []] }));
} finally {
  await app?.close();
  await fs.rm(profile, { recursive: true, force: true });
}
