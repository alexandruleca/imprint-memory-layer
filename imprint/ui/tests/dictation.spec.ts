import { test, expect, type Page } from '@playwright/test';
import { NotesApi, openNotes } from './notes-fixtures';
import { base } from './ui-fixtures';

type Mic = { frames: (speech: number, silence: number) => void; stopped: boolean };
type WindowWithMic = Window & { mic: Mic };

async function prepare(page: Page, phrases: string[], missing = false) {
  const state = { actions: [] as string[], bytes: [] as number[], sends: 0 };
  await page.addInitScript(() => {
    const mic = (window as unknown as WindowWithMic).mic = { stopped: false, frames: () => {} } as Mic;
    const track = { stop() { mic.stopped = true; } };
    Object.defineProperty(navigator, 'mediaDevices', {
      value: { getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }) },
    });
    const node = { connect: () => node, gain: { value: 0 } };
    Object.assign(window, {
      AudioContext: class {
        sampleRate = 48000;
        audioWorklet = { addModule: async () => {} };
        createGain() { return node; }
        createMediaStreamSource() { return node; }
        async close() {}
        async resume() {}
      },
      AudioWorkletNode: class {
        port: { onmessage: (event: { data: Float32Array }) => void } = { onmessage: () => {} };
        constructor() {
          mic.frames = (speech, silence) => {
            const sound = new Float32Array(960).fill(.15), quiet = new Float32Array(960);
            for (let i = 0; i < speech + silence; i++) this.port.onmessage({ data: i < speech ? sound : quiet });
          };
        }
        disconnect() {}
      },
    });
  });
  await page.routeWebSocket('**/api/voice/dictation', socket => {
    const send = (type: string, extra = {}) => socket.send(JSON.stringify({ type, ...extra }));
    socket.onMessage(message => {
      const raw = String(message);
      if (raw.startsWith('{')) {
        const { secret, action } = JSON.parse(raw);
        expect(secret).toBe('test-dashboard-secret');
        state.actions.push(action);
        if (action === 'install') return send('progress', { done: 37, total: 100 });
        return send(missing ? 'missing' : 'ready');
      }
      if (raw === 'stop') return send('stopped');
      const wav = Buffer.from(raw, 'base64');
      expect(wav.toString('ascii', 0, 4)).toBe('RIFF');
      expect(wav.readUInt32LE(24)).toBe(24000);
      expect(wav.length).toBeLessThanOrEqual(1440044);
      state.bytes.push(wav.length - 44);
      send('text', { text: phrases.shift() ?? '' });
    });
  });
  return state;
}

const speak = (page: Page, frames: number, silence = 30) =>
  page.evaluate(([n, quiet]) => (window as unknown as WindowWithMic).mic.frames(n, quiet), [frames, silence]);
const start = (page: Page) => page.getByRole('button', { name: 'Start dictation' });
const stop = (page: Page) => page.getByRole('button', { name: 'Stop dictation' });

test('Notes inserts at the live caret, keeps listening over a long pause and flushes on Stop', async ({ page }) => {
  const state = await prepare(page, ['Bună', 'Good evening']);
  const api = new NotesApi();
  api.model = false;
  await openNotes(page, api);
  const note = page.getByRole('textbox', { name: 'Note', exact: true });
  await expect(note).toHaveValue(/^Start at/);
  await note.fill('Today tomorrow');
  await note.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(5, 5));
  await start(page).click();
  await expect(stop(page)).toBeVisible();
  await speak(page, 25, 1800);
  await expect(note).toHaveValue('Today Bună tomorrow');
  await note.pressSequentially('!');
  await speak(page, 24, 0);
  await stop(page).click();
  await expect(note).toHaveValue('Today Bună! Good evening tomorrow');
  await expect(start(page)).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as WindowWithMic).mic.stopped)).toBe(true);
  await expect.poll(() => api.get('tour').body).toBe('Today Bună! Good evening tomorrow');
  expect(state.bytes).toHaveLength(2);
});

test('Chat keeps a continuous 34-second phrase in the draft and removes only the repeated join', async ({ page }) => {
  const state = await prepare(page, ['Un proiect nou', 'proiect nou în decembrie', 'în decembrie']);
  await base(page, { mode: 'advanced', tutorials: false });
  await page.route('**/api/chat/sessions', route => route.fulfill({ json: { sessions: [] } }));
  await page.route('**/api/chat/status', route => route.fulfill({ json: { provider: 'local', model_path: '', model_file: 'test.gguf', installed: true, model_ready: true } }));
  await page.route('**/api/chat', route => { state.sends++; return route.abort(); });
  await page.goto('/chat/');
  const box = page.getByRole('textbox', { name: 'Message' });
  await box.fill('Plan');
  await start(page).click();
  await expect(stop(page)).toBeVisible();
  await speak(page, 1700);
  await expect(box).toHaveValue('Plan Un proiect nou în decembrie');
  expect(state.bytes.reduce((a, b) => a + b)).toBe((1700 + 50 + 18) * 960);
  await speak(page, 20);
  await expect(box).toHaveValue('Plan Un proiect nou în decembrie în decembrie');
  await stop(page).click();
  await expect(page.getByRole('button', { name: 'Send message' })).toBeEnabled();
  expect(state.sends).toBe(0);
});

test('a missing model asks before downloading, then reports actual progress', async ({ page }) => {
  const state = await prepare(page, [], true);
  await openNotes(page, new NotesApi());
  await start(page).click();
  const download = page.getByRole('button', { name: /Download Eek Whisper/ });
  await expect(download).toBeVisible();
  expect(state.actions).toEqual(['start']);
  await download.click();
  await expect(page.getByText('Downloading · 37%')).toBeVisible();
  expect(state.actions).toEqual(['start', 'install']);
});

// The desktop app's OS consent check (ADR 0069) and its way out, as in Echo.
for (const platform of ['darwin', 'win32', 'linux']) {
  test(`${platform}: a refused microphone offers the system's settings, and a retry listens`, async ({ page }) => {
    await prepare(page, []);
    await page.addInitScript(platform => {
      let attempts = 0;
      Object.assign(window, { settingsOpened: 0 });
      window.electronAPI = { isElectron: true, platform, close() {}, quit() {}, minimize() {}, maximize() {},
        openCompanion() {}, closeCompanion() {}, pinCompanion() {},
        requestMicrophoneAccess: async () => ({ status: ++attempts === 1 ? 'denied' : platform === 'linux' ? 'unmanaged' : 'granted' }),
        openMicrophoneSettings: async () => { (window as unknown as { settingsOpened: number }).settingsOpened++; return true; } };
    }, platform);
    await openNotes(page, new NotesApi());
    const settings = page.getByRole('button', { name: 'Open microphone settings' });
    await expect(settings).toHaveCount(0);
    await start(page).click();
    await expect(page.getByRole('alert').filter({ hasText: 'Microphone permission denied' })).toBeVisible();
    if (platform === 'linux') await expect(settings).toHaveCount(0);
    else {
      await settings.click();
      expect(await page.evaluate(() => (window as unknown as { settingsOpened: number }).settingsOpened)).toBe(1);
    }
    await start(page).click();
    await expect(stop(page)).toBeVisible();
    await expect(settings).toHaveCount(0);
  });
}

test('a page the desktop app itself refuses does not blame the system', async ({ page }) => {
  await prepare(page, []);
  await page.addInitScript(() => {
    window.electronAPI = { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {}, requestMicrophoneAccess: async () => ({ status: 'page' }) };
  });
  await openNotes(page, new NotesApi());
  await start(page).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Istaryo itself blocked the microphone on this page' })).toBeVisible();
  await expect(page.getByText('Windows Settings')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Open microphone settings' })).toHaveCount(0);
});

test('the Notes microphone fits between the tools on a phone and closes when the editor leaves', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await prepare(page, []);
  await openNotes(page, new NotesApi(), { address: '/notes/?note=tour' });
  await expect(start(page)).toBeVisible();
  const bar = page.getByRole('group', { name: 'This note' });
  const centers = await bar.getByRole('button').evaluateAll(buttons => buttons.map(button => {
    const rect = button.getBoundingClientRect();
    return [rect.x + rect.width / 2, rect.y + rect.height / 2];
  }));
  expect(centers).toHaveLength(3);
  expect(centers[0][0]).toBeLessThan(centers[1][0]);
  expect(centers[1][0]).toBeLessThan(centers[2][0]);
  expect(centers[0][1]).toBeCloseTo(centers[1][1], 0);
  expect(centers[2][1]).toBeCloseTo(centers[1][1], 0);
  await start(page).click();
  await expect(stop(page)).toBeVisible();
  await page.getByRole('button', { name: 'Back to the list' }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as WindowWithMic).mic.stopped)).toBe(true);
});
