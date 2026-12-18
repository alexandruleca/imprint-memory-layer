import { test, expect, type Page, type WebSocketRoute } from '@playwright/test';
test.use({ launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] } });

async function prepare(page: Page, options: { conversation?: object | null; ready?: object } = {}) {
  const controls: { type?: string; id?: number; text?: string; audio?: string; samples?: number; of?: number; overlap?: boolean }[] = [];
  const state = { sockets: 0, closed: 0, sessions: 0, warmed: 0, conversation: options.conversation ?? null };
  let socket: WebSocketRoute;
  // Headless Chromium's fake-device enumeration can stall other requests under
  // parallel load; tests that care about devices list their own (audioDevices).
  await page.addInitScript(() => { navigator.mediaDevices.enumerateDevices = async () => []; });
  await page.route('**/api/**', route => {
    const url = route.request().url();
    if (url.endsWith('/voice/status')) return route.fulfill({ json: { installed: true, configured: true, supported: true, chat_provider: 'local', workspace: 'default' } });
    if (url.endsWith('/voice/sessions')) { state.sessions++; return route.fulfill({ json: { token: 'fixture-capability', workspace: 'default' } }); }
    if (url.endsWith('/voice/warm')) { state.warmed++; return route.fulfill({ json: { ok: true } }); }
    if (url.endsWith('/voice/conversation')) return route.fulfill({ json: { conversation: state.conversation } });
    if (url.endsWith('/workspaces')) return route.fulfill({ json: { active: 'default', known: ['default'] } });
    return route.fulfill({ json: { ok: true, version: 'test', jobs: [], requests: [] } });
  });
  await page.routeWebSocket('**/api/voice/stream', route => {
    socket = route; state.sockets++;
    route.onClose(() => { state.closed++; });
    route.onMessage(message => {
      const event = JSON.parse(message as string);
      controls.push(event);
      // A conversation the API kept is picked up with its turns, as the API sends them.
      const kept = state.conversation as { last_id?: number; turns?: object[] } | null;
      if (event.token) route.send(JSON.stringify({ type: 'ready', workspace: 'default', engine: 'chat',
        ...kept ? { resumed: true, last_id: kept.last_id, turns: kept.turns } : {}, ...options.ready }));
    });
  });
  return { controls, state, send: (event: object) => socket.send(JSON.stringify(event)) };
}

test('Echo loads its real 3D asset; microphone is off until explicitly enabled', async ({ page }) => {
  await prepare(page);
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/voice/');
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  await expect(page.getByRole('button', { name: 'Push to talk', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('status').filter({ hasText: 'Microphone off' })).toBeVisible();
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Type a question' })).toBeEnabled();
  expect(errors).toEqual([]);
});

test('a desktop without WebGL still projects the textured 3D anime head onto transparent canvas', async ({ page }) => {
  await prepare(page);
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(this: HTMLCanvasElement, type: string, ...args: unknown[]) {
      if (type === 'webgl' || type === 'webgl2') return null;
      return Reflect.apply(original, this, [type, ...args]);
    } as typeof original;
  });
  await page.goto('/companion/');
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-renderer', 'canvas-3d');
  await expect(page.locator('.voice-compact')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect.poll(() => page.locator('.echo-canvas canvas').evaluate(element => {
    const canvas = element as HTMLCanvasElement;
    const data = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
    let visible = 0;
    for (let index = 3; index < data.length; index += 4) if (data[index]) visible++;
    return visible;
  })).toBeGreaterThan(500);
  expect(await page.locator('.echo-canvas canvas').evaluate(element =>
    (element as HTMLCanvasElement).getContext('2d')!.getImageData(0, 0, 1, 1).data[3])).toBe(0);
});

test('Stop reply flushes playback and ignores stale response chunks; ending the conversation releases the connection', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  const input = page.getByRole('textbox', { name: 'Type a question' });
  await input.fill('Hello Echo');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.find(c => c.type === 'turn')?.text).toBe('Hello Echo');
  server.send({ type: 'text', id: 1, text: 'Hello back.' });
  server.send({ type: 'audio', id: 1, format: 'pcm16', sample_rate: 24000, data: Buffer.alloc(24000 * 2 * 3, 4).toString('base64') });
  await expect(page.locator('.voice-surface')).toHaveAttribute('data-phase', 'speaking');
  await page.getByRole('button', { name: 'Stop reply' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'cancel')).toBe(true);
  server.send({ type: 'text', id: 1, text: 'STALE' });
  server.send({ type: 'audio', id: 1, format: 'pcm16', sample_rate: 24000, data: 'AAAAAA==' });
  await expect(page.locator('.voice-surface')).toHaveAttribute('data-phase', 'ready');
  // What was answered before the stop stays readable, and says it was stopped.
  await expect(page.locator('.voice-transcript')).toContainText('Hello back.');
  await expect(page.locator('.voice-turn')).toContainText('Stopped');
  await expect(page.locator('.voice-transcript')).not.toContainText('STALE');
  await expect(page.getByRole('button', { name: 'Stop reply' })).toHaveCount(0);
  await page.getByRole('button', { name: 'End conversation' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'end')).toBe(true);
  await expect(page.getByRole('button', { name: 'Start conversation' })).toBeVisible();
  await expect(input).toBeEnabled(); // Typing again starts a new conversation.
});

test('completed Web Audio playback releases cumulative credit; a completed reply needs no acknowledgement', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('textbox', { name: 'Type a question' }).fill('Read this');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'turn')).toBe(true);
  const data = Buffer.alloc(2400 * 2).toString('base64');
  server.send({ type: 'audio', id: 1, data });
  server.send({ type: 'audio', id: 1, data });
  await expect.poll(() => server.controls.filter(c => c.type === 'playback').at(-1)?.samples).toBe(4800);
  server.send({ type: 'done', id: 1 });
  await expect(page.locator('.voice-surface')).toHaveAttribute('data-phase', 'ready');
  // The API keeps a reply when it completes (ADR 0145); nothing is cancelled.
  expect(server.controls.some(c => c.type === 'played' || c.type === 'cancel')).toBe(false);
});

test('compact companion hides dashboard chrome and exposes hands-free controls', async ({ page }) => {
  await prepare(page);
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await expect(page.getByRole('link', { name: 'Dashboard', exact: true })).toHaveCount(0);
  // Only talking stays on screen; everything else waits behind Companion settings.
  await expect(page.getByRole('button', { name: 'Close companion' })).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: 'Voice reasoning model' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Hands-free', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Hands-free', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await expect(page.getByRole('button', { name: 'Close companion' })).toBeVisible();
  await expect(page.getByRole('slider', { name: 'Speech detection threshold' })).toBeVisible();
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  await expect(page.locator('.voice-compact')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(page.locator('.voice-compact')).toHaveCSS('background-image', 'none');
  await expect(page.locator('.voice-compact')).toHaveCSS('border-top-width', '0px');
});

// The desktop bridge as the floating companion sees it; the main process owns pinning.
async function companionBridge(page: Page) {
  await page.addInitScript(() => {
    const calls: unknown[][] = [];
    let state = { open: true, pinned: false, shortcutAvailable: true };
    const listeners = new Set<(value: typeof state) => void>();
    const publish = (next: Partial<typeof state>) => { state = { ...state, ...next }; listeners.forEach(listener => listener(state)); };
    Object.assign(window, { companionCalls: calls, publishCompanion: publish });
    window.electronAPI = { isElectron: true, platform: 'darwin', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() { calls.push(['close']); },
      pinCompanion(pinned) { calls.push(['pin', pinned]); publish({ pinned }); },
      beginCompanionDrag(point) { calls.push(['drag-start', point.x, point.y]); },
      moveCompanionDrag(point) { calls.push(['drag-move', point.x, point.y]); },
      endCompanionDrag() { calls.push(['drag-end']); },
      getCompanionState: async () => state,
      onCompanionState: listener => { listeners.add(listener); return () => listeners.delete(listener); } };
  });
  return { calls: () => page.evaluate(() => (window as unknown as { companionCalls: unknown[][] }).companionCalls.map(call => call[0])) };
}

test('companion: a typed question starts the conversation; controls never drag the window', async ({ page }) => {
  const server = await prepare(page);
  const bridge = await companionBridge(page);
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await expect(page.getByRole('button', { name: 'Start conversation' })).toBeVisible();
  await page.locator('.voice-privacy').click();
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const question = page.getByRole('textbox', { name: 'Type a question' });
  await question.click();
  await page.keyboard.type('What did I decide about caching?');
  await expect(question).toHaveValue('What did I decide about caching?');
  await page.locator('.voice-text').click({ position: { x: 4, y: 16 } }); // the box's padding beside the field
  await page.getByText('Voice reasoning').click();
  await page.getByText('Companion settings', { exact: true }).click();
  expect(await bridge.calls()).not.toContain('drag-start');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.find(control => control.type === 'turn')?.text).toBe('What did I decide about caching?');
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  // Every control in the panel is outside the native drag region.
  const regions = await page.getByRole('dialog', { name: 'Companion settings' }).locator('select,input,button,label')
    .evaluateAll(elements => elements.map(element => getComputedStyle(element).getPropertyValue('app-region')));
  expect(regions.length).toBeGreaterThan(3);
  expect(regions.every(value => value === 'no-drag')).toBe(true);
});

test('companion: settings close with Escape; while open, a press on the head closes them instead of dragging', async ({ page }) => {
  await prepare(page);
  const bridge = await companionBridge(page);
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const dialog = page.getByRole('dialog', { name: 'Companion settings' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await expect(dialog).toBeVisible();
  // A point on the head that the panel does not cover.
  const box = (await page.locator('.voice-stage').boundingBox())!, panel = (await dialog.boundingBox())!;
  const head = { x: box.x + 6, y: Math.max(box.y + 6, Math.min(box.y + box.height - 6, panel.y + panel.height + 6)) };
  expect(head.x < panel.x || head.y > panel.y + panel.height).toBe(true);
  await page.mouse.click(head.x, head.y);
  await expect(dialog).toHaveCount(0);
  expect(await bridge.calls()).not.toContain('drag-start');
  await page.mouse.click(head.x, head.y);
  expect(await bridge.calls()).toEqual(['drag-start', 'drag-end']);
});

test('companion: the head drags the window, and a release it missed ends the drag', async ({ page }) => {
  await prepare(page);
  const bridge = await companionBridge(page);
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  const head = page.locator('.voice-stage');
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  const box = (await head.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 40, box.y + box.height / 2 + 20);
  await page.mouse.up();
  expect(await bridge.calls()).toEqual(['drag-start', 'drag-move', 'drag-end']);
  // The OS can swallow a release, for example when the window moves under it.
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await head.dispatchEvent('pointermove', { pointerId: 1, pointerType: 'mouse', isPrimary: true, buttons: 0, screenX: 5, screenY: 5 });
  await page.mouse.move(box.x + 10, box.y + 10);
  const calls = await bridge.calls();
  expect(calls.slice(3)).toEqual(['drag-start', 'drag-end']);
  await page.mouse.up();
});

test('companion: pin shows the on-top state the main process reports', async ({ page }) => {
  await prepare(page);
  const bridge = await companionBridge(page);
  await page.goto('/companion/');
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const pin = page.getByRole('button', { name: 'Keep companion on top' });
  const unpinnedColor = await pin.evaluate(element => getComputedStyle(element).color);
  await pin.click();
  const unpin = page.getByRole('button', { name: 'Unpin companion' });
  await expect(unpin).toHaveAttribute('aria-pressed', 'true');
  // The colour animates to the pinned one; a single read can catch its start.
  await expect.poll(() => unpin.evaluate(element => getComputedStyle(element).color)).not.toBe(unpinnedColor);
  expect(await bridge.calls()).toEqual(['pin']);
  // Unpinned elsewhere (the main process is the owner): the button follows.
  await page.evaluate(() => (window as unknown as { publishCompanion: (state: { pinned: boolean }) => void }).publishCompanion({ pinned: false }));
  await expect(page.getByRole('button', { name: 'Keep companion on top' })).toHaveAttribute('aria-pressed', 'false');
});

test('dashboard Floating Echo switch reflects native close and stops dashboard voice when showing', async ({ page }) => {
  await prepare(page);
  await page.addInitScript(() => {
    let state = { open: false, pinned: false };
    const listeners = new Set<(state: { open: boolean; pinned: boolean }) => void>();
    window.electronAPI = { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {},
      getCompanionState: async () => state,
      setCompanionVisible: async open => { state = { ...state, open }; listeners.forEach(listener => listener(state)); return state; },
      onCompanionState: listener => { listeners.add(listener); return () => listeners.delete(listener); } };
    window.addEventListener('test:companion-close', () => {
      state = { open: false, pinned: false }; listeners.forEach(listener => listener(state));
    });
  });
  await page.goto('/voice/');
  const toggle = page.getByRole('switch', { name: 'Floating Echo', exact: true });
  await expect(toggle).toHaveAccessibleName('Floating Echo');
  await expect(toggle).not.toBeChecked();
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expect(page.getByRole('button', { name: 'Start conversation' })).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new Event('test:companion-close')));
  await expect(toggle).not.toBeChecked();
  await toggle.click();
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect(toggle).not.toBeChecked();
});

test('a microphone that fails to open names the failure; only a refusal mentions permission', async ({ page }) => {
  await prepare(page);
  await page.addInitScript(() => {
    window.electronAPI = { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {} };
    const failures = [['Could not start audio source', 'NotReadableError'], ['Requested device not found', 'NotFoundError'],
      ['Permission denied', 'NotAllowedError']];
    navigator.mediaDevices.getUserMedia = async () => { const [message, name] = failures.shift()!; throw new DOMException(message, name); };
  });
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  const status = page.locator('.voice-privacy');
  const enable = page.getByRole('button', { name: 'Enable microphone' });
  await enable.click();
  await expect(status).toHaveText("The microphone couldn't start. Another app may be using it; close that app or choose another input in sound settings. (NotReadableError: Could not start audio source)");
  await enable.click();
  await expect(status).toHaveText('No microphone found. Connect or turn on a microphone, then try again. (NotFoundError: Requested device not found)');
  await enable.click();
  await expect(status).toHaveText('Microphone permission denied. In Windows Settings → Privacy & security → Microphone, turn on Microphone access and Let desktop apps access your microphone, then try again.');
  // A mode change rewrites the caption, not the explanation.
  await page.getByRole('button', { name: 'Hands-free', exact: true }).click();
  await expect(status).toContainText('Microphone permission denied');
});

test('a capture worklet that fails to load is reported as audio processing, in full in the companion', async ({ page }) => {
  await prepare(page);
  // Worklet module fetches bypass page routing; reject the way Chromium does when the fetch fails.
  await page.addInitScript(() => {
    AudioWorklet.prototype.addModule = async () => { throw new DOMException("Unable to load a worklet's module.", 'AbortError'); };
  });
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  const status = page.locator('.voice-privacy');
  await expect(status).toHaveText("Microphone audio processing failed to load. (AbortError: Unable to load a worklet's module.)");
  await expect(status).not.toContainText('permission');
  expect(await status.evaluate(element => element.scrollHeight <= element.clientHeight)).toBe(true);
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
});

test('push-to-talk captures through AudioWorklet and sends a bounded WAV on release', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  const hold = page.getByRole('button', { name: 'Hold to talk', exact: true });
  await expect(hold).toBeVisible();
  await hold.focus();
  await page.keyboard.down('Space');
  await expect(hold).toHaveAttribute('aria-pressed', 'true');
  await page.waitForTimeout(400); // Capture real worklet frames from Chromium's synthetic mic.
  await page.keyboard.up('Space');
  await expect.poll(() => server.controls.find(c => c.type === 'turn')?.audio).toBeTruthy();
  const wav = Buffer.from(server.controls.find(c => c.type === 'turn')!.audio!, 'base64');
  expect(wav.toString('ascii', 0, 4)).toBe('RIFF');
  expect(wav.readUInt32LE(24)).toBe(24000);
  expect(wav.length).toBeGreaterThan(4000);
  expect(wav.length).toBeLessThan(1440044);
  // Nothing recognizable in a deliberate hold: said plainly, with nothing left waiting (ADR 0145).
  server.send({ type: 'ignored', id: 1, reason: 'unheard' });
  await expect(page.locator('.voice-caption')).toContainText("I didn't catch that. Try again.");
  await expect(page.locator('.voice-turn')).toHaveCount(0);
  await page.getByRole('button', { name: 'End conversation' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Microphone off' })).toBeVisible();
});

test('Voice says plainly when it summarizes and when it looks back in the conversation', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('textbox', { name: 'Type a question' }).fill('Which port was billing on?');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'turn')).toBe(true);
  server.send({ type: 'state', id: 1, state: 'analyzing', text: 'Summarizing the earlier conversation…' });
  await expect(page.getByText('Summarizing the earlier conversation…')).toBeVisible();
  server.send({ type: 'tool', id: 1, name: 'conversation_history', text: 'Searching earlier in this conversation for “billing port”' });
  await expect(page.getByText('Searching earlier in this conversation for “billing port”')).toBeVisible();
  server.send({ type: 'tool', id: 1, name: 'search' });
  await expect(page.getByText('Checking memory · search')).toBeVisible();
});

for (const path of ['/voice/', '/companion/']) {
  test(`opening ${path} wakes the chat model before any conversation starts`, async ({ page }) => {
    const server = await prepare(page);
    await page.goto(path);
    await expect.poll(() => server.state.warmed).toBe(1);
    expect(server.state.sessions).toBe(0);
  });
}

test('a stopped reply is never said to have been answered by another model', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('textbox', { name: 'Type a question' }).fill('Hello');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'turn')).toBe(true);
  await page.getByRole('button', { name: 'Stop reply' }).click();
  await expect(page.locator('.voice-turn')).toContainText('Stopped');
  server.send({ type: 'note', id: 1, text: 'Home server was asleep, so the model on this computer answered.' });
  server.send({ type: 'state', id: 1, state: 'thinking' });
  await expect(page.getByText('the model on this computer answered')).toHaveCount(0);
});

test('Voice says which model stood in for the chosen one', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('textbox', { name: 'Type a question' }).fill('Hello');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'turn')).toBe(true);
  server.send({ type: 'note', id: 1, text: 'Home server was asleep and is waking up, so the model on this computer answered.' });
  server.send({ type: 'text', id: 1, text: 'Hello there.' });
  server.send({ type: 'done', id: 1 });
  await expect(page.getByText('Hello there.')).toBeVisible();
  await expect(page.getByRole('note').filter({ hasText: 'Home server was asleep and is waking up, so the model on this computer answered.' })).toBeVisible();
});

test('first-time chat setup shows real download progress in Voice and ignores late progress after Stop reply', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('textbox', { name: 'Type a question' }).fill('Hello');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'turn')).toBe(true);
  server.send({ type: 'provision', id: 1, stage: 'download' });
  await expect(page.getByRole('heading', { name: 'Downloading your chat model' })).toBeVisible();
  await expect(page.getByRole('progressbar', { name: 'Local chat model preparation' })).not.toHaveAttribute('aria-valuenow');
  server.send({ type: 'provision', id: 1, stage: 'download', downloaded: 500000000, total: 1000000000 });
  await expect(page.getByRole('progressbar', { name: 'Local chat model preparation' })).toHaveAttribute('aria-valuenow', '50');
  await expect(page.getByText('500 MB of 1.00 GB')).toBeVisible();
  await expect(page.getByText(/Chat setup continues if you stop voice/)).toBeVisible();
  await page.getByRole('button', { name: 'Stop reply' }).click();
  server.send({ type: 'provision', id: 1, stage: 'download', downloaded: 900000000, total: 1000000000 });
  await expect(page.getByRole('region', { name: 'Local chat preparation' })).toHaveCount(0);
});

test('compact chat download keeps cancellation controls inside the viewport', async ({ page }) => {
  const server = await prepare(page); await page.setViewportSize({ width: 320, height: 420 });
  await page.goto('/companion/'); await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await page.getByRole('textbox', { name: 'Type a question' }).fill('Hello');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.some(c => c.type === 'turn')).toBe(true);
  server.send({ type: 'provision', id: 1, stage: 'download', downloaded: 1024, total: 4096 });
  await expect(page.getByRole('region', { name: 'Local chat preparation' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Stop reply' })).toBeVisible();
  expect(await page.locator('.voice-control-area').evaluate(el => el.getBoundingClientRect().bottom)).toBeLessThanOrEqual(420);
});

test('the orb is a handle: a drag moves it, a click opens its ring, a double-click the dashboard, keys work after a drag', async ({ page }) => {
  await page.addInitScript(() => {
    const calls: string[] = []; Object.assign(window, { launcherCalls: calls });
    window.electronAPI = { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {},
      openDashboard() { calls.push('open'); }, beginLauncherDrag() { calls.push('start'); },
      moveLauncherDrag() { calls.push('move'); }, endLauncherDrag() { calls.push('end'); },
      toggleLauncherRing(focus?: string | null) { calls.push(`ring:${focus ?? ''}`); },
      nudgeLauncher(delta: { x: number; y: number }) { calls.push(`nudge:${delta.x},${delta.y}`); },
      launcherMenu() { calls.push('menu'); } };
  });
  await prepare(page);
  await page.route('**/api/ping', route => route.fulfill({ status: 503, json: {} }));
  await page.setViewportSize({ width: 72, height: 72 }); await page.goto('/launcher/');
  await page.locator('.imprint-launcher[data-ready=true]').waitFor();
  const button = page.getByRole('button', { name: 'Istaryo' }); await button.waitFor();
  await expect(button).toHaveAttribute('aria-haspopup', 'menu');
  await expect(page.getByRole('link', { name: 'Skip to content' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Retry connection' })).toHaveCount(0);
  await page.keyboard.press('Tab'); await expect(button).toBeFocused();
  const calls = () => page.evaluate(() => (window as unknown as { launcherCalls: string[] }).launcherCalls.splice(0));
  await page.mouse.move(30, 30); await page.mouse.down(); await page.mouse.move(50, 45); await page.mouse.up();
  const dragged = await calls();
  expect(dragged).toContain('move'); expect(dragged.some(call => call.startsWith('ring') || call === 'open')).toBe(false);
  await button.press('Enter'); expect(await calls()).toEqual(['ring:first']);
  await button.press('ArrowUp'); expect(await calls()).toEqual(['ring:last']);
  await button.press('Alt+ArrowRight'); await button.press('Alt+Shift+ArrowUp');
  expect(await calls()).toEqual(['nudge:16,0', 'nudge:0,-64']);
  await button.press('Shift+F10'); expect(await calls()).toEqual(['menu']);
  await button.click(); expect((await calls()).filter(call => call !== 'start' && call !== 'end')).toEqual(['ring:']);
  await button.dblclick(); expect((await calls()).filter(call => call !== 'start' && call !== 'end')).toEqual(['ring:', 'open']);
});

test("Echo's look is picked from previews, saved, and loads its own model", async ({ page }) => {
  await prepare(page);
  const state = { value: 'echo', puts: [] as unknown[] };
  const choices = [
    { value: 'echo', label: 'Echo', detail: 'Synaptic core with a watching eye; fires as it thinks; robotic voice', unavailable: '' },
    { value: 'iris', label: 'Iris', detail: 'Indigo straight cut, pale lavender eyes; female voice', unavailable: '' },
    { value: 'kai', label: 'Kai', detail: 'Spiky orange hair, a determined frown; male voice', unavailable: '' },
  ];
  await page.route('**/api/config', route => route.fulfill({ json: { settings: [
    { key: 'voice.avatar', value: state.value, source: 'default', default: 'echo', type: 'str', env: 'IMPRINT_VOICE_AVATAR',
      desc: 'How Echo looks and sounds; change it anytime', choices, custom: false },
  ] } }));
  await page.route('**/api/config/voice.avatar', async route => {
    const body = route.request().postDataJSON();
    state.puts.push(body);
    state.value = body.value;
    await route.fulfill({ json: { ok: true, value: body.value } });
  });
  const models: string[] = [];
  page.on('request', request => { if (/\/models\/imprint-\w+\.glb$/.test(request.url())) models.push(request.url().split('/').pop()!); });

  await page.goto('/voice/');
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  expect(models).toEqual(['imprint-echo.glb']);
  const looks = page.getByRole('group', { name: "Echo's look" });
  await expect(looks.getByRole('button', { name: /^Echo:/ })).toHaveAttribute('aria-pressed', 'true');

  await looks.getByRole('button', { name: /^Kai:/ }).click();
  await expect.poll(() => state.puts).toEqual([{ value: 'kai' }]);
  await expect.poll(() => models).toEqual(['imprint-echo.glb', 'imprint-kai.glb']);
  await expect(page.locator('.echo-canvas')).toHaveAttribute('data-loaded', 'true');
  await expect(looks.getByRole('button', { name: /^Kai:/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('link', { name: 'Download 3D model' })).toHaveAttribute('href', '/models/imprint-kai.glb');
});

// The desktop bridge's OS consent check (ADR 0069), as each platform answers it.
for (const platform of ['darwin', 'win32', 'linux']) {
  test(`${platform}: an OS refusal stays visible with its own recovery, and a retry captures`, async ({ page }) => {
    await prepare(page);
    await page.addInitScript(platform => {
      let attempts = 0;
      Object.assign(window, { microphoneChecks: 0, microphoneSettingsOpened: 0 });
      window.electronAPI = { isElectron: true, platform, close() {}, quit() {}, minimize() {}, maximize() {},
        openCompanion() {}, closeCompanion() {}, pinCompanion() {},
        requestMicrophoneAccess: async () => {
          (window as unknown as { microphoneChecks: number }).microphoneChecks++;
          return { status: ++attempts === 1 ? 'denied' : platform === 'linux' ? 'unmanaged' : 'granted' };
        },
        openMicrophoneSettings: async () => { (window as unknown as { microphoneSettingsOpened: number }).microphoneSettingsOpened++; return true; } };
    }, platform);
    await page.goto('/voice/');
    await page.getByRole('button', { name: 'Start conversation' }).click();
    await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { microphoneChecks: number }).microphoneChecks)).toBe(0);
    await page.getByRole('button', { name: 'Enable microphone' }).click();
    const status = page.locator('.voice-privacy');
    await expect(status).toContainText('Microphone permission denied');
    if (platform === 'darwin') await expect(status).toContainText('then quit and reopen Istaryo');
    if (platform === 'win32') await expect(status).toContainText('Let desktop apps access your microphone');
    if (platform === 'linux') await expect(status).toContainText('audio input');
    await page.getByRole('button', { name: 'Hands-free', exact: true }).click();
    await expect(status).toContainText('Microphone permission denied');
    if (platform !== 'linux') {
      await page.getByRole('button', { name: 'Open microphone settings' }).click();
      expect(await page.evaluate(() => (window as unknown as { microphoneSettingsOpened: number }).microphoneSettingsOpened)).toBe(1);
    } else await expect(page.getByRole('button', { name: 'Open microphone settings' })).toHaveCount(0);
    await page.getByRole('button', { name: 'Enable microphone' }).click();
    await expect(page.locator('.voice-listening')).toBeVisible();
    await expect(status).toContainText('Mic on');
    await expect(page.getByRole('button', { name: 'Open microphone settings' })).toHaveCount(0);
  });
}

test('a system policy restriction or a failed consent check is not reported as a refusal', async ({ page }) => {
  await prepare(page);
  await page.addInitScript(() => {
    const answers = ['restricted', 'error', 'unknown'];
    window.electronAPI = { isElectron: true, platform: 'darwin', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {}, openMicrophoneSettings: async () => true,
      requestMicrophoneAccess: async () => ({ status: answers.shift()! }) };
  });
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  const status = page.locator('.voice-privacy'), enable = page.getByRole('button', { name: 'Enable microphone' });
  await enable.click();
  await expect(status).toHaveText('Microphone access is restricted by a system policy. Ask your device administrator; you can still type.');
  await enable.click();
  await expect(status).toHaveText("Istaryo couldn't check microphone permission. Quit and reopen Istaryo, then try again. (The system reports microphone access as error)");
  await enable.click(); // macOS has already asked; anything but a grant cannot proceed
  await expect(status).toContainText('as unknown');
  await expect(page.getByRole('button', { name: 'Open microphone settings' })).toHaveCount(0);
});

test('a missing microphone stays visible in the companion without suggesting permission settings', async ({ page }) => {
  await prepare(page);
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('Requested device not found', 'NotFoundError'); };
  });
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  await expect(page.locator('.voice-privacy')).toContainText('No microphone found');
  await expect(page.getByRole('button', { name: 'Open microphone settings' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await expect(page.getByRole('textbox', { name: 'Type a question' })).toBeEnabled();
});

test('stopping while OS consent is pending never opens a microphone after consent resolves', async ({ page }) => {
  await prepare(page);
  await page.addInitScript(() => {
    Object.assign(window, { resolveConsent: null, captureCalls: 0 });
    window.electronAPI = { isElectron: true, platform: 'darwin', close() {}, quit() {}, minimize() {}, maximize() {},
      openCompanion() {}, closeCompanion() {}, pinCompanion() {},
      requestMicrophoneAccess: () => new Promise(resolve => Object.assign(window, { resolveConsent: resolve })) };
    navigator.mediaDevices.getUserMedia = async () => { (window as unknown as { captureCalls: number }).captureCalls++; throw Error('unexpected capture'); };
  });
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  await expect.poll(() => page.evaluate(() => typeof (window as unknown as { resolveConsent: unknown }).resolveConsent)).toBe('function');
  await page.getByRole('button', { name: 'End conversation' }).click();
  await page.evaluate(() => (window as unknown as { resolveConsent: (value: object) => void }).resolveConsent({ status: 'granted' }));
  await expect(page.getByRole('button', { name: 'Start conversation' })).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { captureCalls: number }).captureCalls)).toBe(0);
});

test('an enabled microphone and the talk mode are remembered; clearing the choice stops automatic capture', async ({ page }) => {
  await prepare(page);
  await page.goto('/voice/');
  // Nothing remembered yet: a new conversation is typed until the user enables the microphone.
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  await expect(page.getByRole('button', { name: 'Hold to talk', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Hands-free', exact: true }).click();
  await page.goto('/companion/');
  // Opening the companion alone never captures.
  await expect(page.getByRole('status').filter({ hasText: 'Microphone off' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Hands-free', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await expect(page.locator('.voice-listening')).toHaveText(/Listening|Hearing you/);
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const remember = page.getByRole('checkbox', { name: 'Use microphone for conversations', exact: true });
  await expect(remember).toHaveAccessibleName('Use microphone for conversations');
  await expect(remember).toBeChecked();
  await page.getByText('Use microphone for conversations', { exact: true }).click();
  await expect(remember).not.toBeChecked();
  // Turning it off releases capture now and keeps the conversation for typing.
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Type a question' })).toBeEnabled();
  await page.getByRole('button', { name: 'End conversation' }).click();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
});

test('checking the remembered microphone in the companion never drags it; clearing it during consent drops the capture', async ({ page }) => {
  await prepare(page);
  const bridge = await companionBridge(page);
  await page.addInitScript(() => {
    Object.assign(window, { captureCalls: 0, resolveConsent: null });
    window.electronAPI!.requestMicrophoneAccess = () => new Promise(resolve => Object.assign(window, { resolveConsent: resolve }));
    navigator.mediaDevices.getUserMedia = async () => { (window as unknown as { captureCalls: number }).captureCalls++; throw Error('unexpected capture'); };
  });
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const checkbox = page.getByRole('checkbox', { name: 'Use microphone for conversations', exact: true });
  await expect(checkbox).toHaveAccessibleName('Use microphone for conversations');
  await page.getByText('Use microphone for conversations', { exact: true }).click();
  await expect(checkbox).toBeChecked();
  await expect.poll(() => page.evaluate(() => typeof (window as unknown as { resolveConsent: unknown }).resolveConsent)).toBe('function');
  await checkbox.click();
  await page.evaluate(() => (window as unknown as { resolveConsent: (value: object) => void }).resolveConsent({ status: 'granted' }));
  await expect(checkbox).not.toBeChecked();
  await expect(page.getByRole('textbox', { name: 'Type a question' })).toBeEnabled();
  expect(await page.evaluate(() => (window as unknown as { captureCalls: number }).captureCalls)).toBe(0);
  expect(await bridge.calls()).not.toContain('drag-start');
});

test('a new look or reasoning model during a conversation starts a new session once the old one releases the worker', async ({ page }) => {
  await prepare(page);
  let busy = false;
  const sessions: object[] = [], looks: string[] = [];
  await page.route('**/api/voice/status', route => route.fulfill({ json: { installed: true, supported: true, chat_provider: 'local', busy } }));
  await page.route('**/api/voice/sessions', route => { sessions.push(route.request().postDataJSON()); return route.fulfill({ json: { token: 'fixture', workspace: 'default' } }); });
  await page.route('**/api/config', route => route.fulfill({ json: { settings: [{ key: 'voice.avatar', value: 'echo', source: 'default', default: 'echo',
    type: 'str', env: 'IMPRINT_VOICE_AVATAR', desc: 'How Echo looks and sounds', custom: false, choices: ['echo', 'iris', 'kai'].map(value =>
      ({ value, label: value[0].toUpperCase() + value.slice(1), detail: value, unavailable: '' })) }] } }));
  await page.route('**/api/config/voice.avatar', route => { looks.push(route.request().postDataJSON().value); return route.fulfill({ json: { ok: true } }); });
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  expect(sessions).toEqual([{ engine: 'chat' }]);
  busy = true; // the old session has not released the worker yet
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const model = page.getByRole('combobox', { name: 'Voice reasoning model' });
  await expect(model).toBeEnabled();
  await model.selectOption('lfm');
  await expect(page.locator('.voice-caption')).toContainText('Waiting for the previous conversation');
  await page.keyboard.press('Escape');
  await page.getByRole('group', { name: "Echo's look" }).getByRole('button', { name: /^Iris:/ }).click();
  await expect.poll(() => looks).toEqual(['iris']);
  expect(sessions).toHaveLength(1);
  busy = false;
  await expect.poll(() => sessions.length).toBe(2);
  expect(sessions.at(-1)).toEqual({ engine: 'lfm' });
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
});

// A laptop with a headset and a dock: what enumerateDevices lists, and what
// capture and playback were asked for. Capture still opens the fake device.
async function audioDevices(page: Page) {
  await page.addInitScript(() => {
    const listed = [
      ['default', 'audioinput', 'Default - Built-in Microphone'], ['built-in-mic', 'audioinput', 'Built-in Microphone'],
      ['headset-mic', 'audioinput', 'USB Headset Microphone'],
      ['default', 'audiooutput', 'Default - Built-in Speakers'], ['built-in-out', 'audiooutput', 'Built-in Speakers'],
      ['dock-out', 'audiooutput', 'Dock Headphones'],
    ];
    const seen = { captures: [] as (string | null)[], sinks: [] as string[], stopped: 0 };
    (window as unknown as { audio: typeof seen }).audio = seen;
    navigator.mediaDevices.enumerateDevices = async () => listed.map(([deviceId, kind, label]) =>
      ({ deviceId, kind, label, groupId: '', toJSON() { return this; } }) as MediaDeviceInfo);
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async constraints => {
      const wanted = ((constraints?.audio as MediaTrackConstraints)?.deviceId as ConstrainDOMStringParameters)?.exact as string | undefined;
      seen.captures.push(wanted ?? null);
      if (wanted === 'unplugged-mic') throw new DOMException('No such device', 'OverconstrainedError');
      const stream = await open({ audio: true });
      stream.getTracks().forEach(track => track.addEventListener('ended', () => seen.stopped++));
      const stop = MediaStreamTrack.prototype.stop;
      stream.getTracks().forEach(track => { track.stop = function () { seen.stopped++; stop.call(this); }; });
      return stream;
    };
    (AudioContext.prototype as unknown as { setSinkId: (id: string) => Promise<void> }).setSinkId = async function (id: string) { seen.sinks.push(id); };
  });
  return () => page.evaluate(() => (window as unknown as { audio: { captures: (string | null)[]; sinks: string[]; stopped: number } }).audio);
}

for (const [page_, path] of [['the floating Echo', '/companion/'], ['the Voice tab', '/voice/']] as const) {
  test(`${page_} picks its microphone and speaker, switches them mid-conversation and remembers them`, async ({ page }) => {
    await prepare(page);
    const seen = await audioDevices(page);
    await page.goto(path);
    await page.getByRole('button', { name: 'Companion settings' }).click();
    const microphone = page.getByRole('combobox', { name: 'Microphone' });
    const speaker = page.getByRole('combobox', { name: 'Speaker' });
    await expect(microphone.locator('option')).toHaveText(['System default (Built-in Microphone)', 'Built-in Microphone', 'USB Headset Microphone']);
    await expect(speaker.locator('option')).toHaveText(['System default (Built-in Speakers)', 'Built-in Speakers', 'Dock Headphones']);
    await microphone.selectOption({ label: 'USB Headset Microphone' });
    await speaker.selectOption({ label: 'Dock Headphones' });
    await page.keyboard.press('Escape');

    await page.getByRole('button', { name: 'Start conversation' }).click();
    await page.getByRole('button', { name: 'Enable microphone' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Mic armed' })).toBeVisible();
    expect(await seen()).toMatchObject({ captures: ['headset-mic'], sinks: ['dock-out'] });

    await page.getByRole('button', { name: 'Companion settings' }).click();
    await microphone.selectOption({ label: 'Built-in Microphone' });
    await speaker.selectOption({ label: 'System default (Built-in Speakers)' });
    await expect.poll(async () => (await seen()).captures).toEqual(['headset-mic', 'built-in-mic']);
    expect((await seen()).stopped).toBeGreaterThan(0);  // The headset's capture was released.
    expect((await seen()).sinks).toEqual(['dock-out', '']);
    await expect(page.getByRole('status').filter({ hasText: 'Mic armed' })).toBeVisible();

    await page.reload();
    await page.getByRole('button', { name: 'Companion settings' }).click();
    await expect(page.getByRole('combobox', { name: 'Microphone' })).toHaveValue('built-in-mic');
    await expect(page.getByRole('combobox', { name: 'Speaker' })).toHaveValue('');
  });
}

test('a remembered microphone that is unplugged stays listed and capture uses the default', async ({ page }) => {
  await prepare(page);
  const seen = await audioDevices(page);
  await page.addInitScript(() => localStorage.setItem('imprint.voice.preferences.v1',
    JSON.stringify({ inputDevice: 'unplugged-mic', outputDevice: 'dock-out' })));
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const microphone = page.getByRole('combobox', { name: 'Microphone' });
  await expect(microphone).toHaveValue('unplugged-mic');
  await expect(microphone.locator('option:checked')).toHaveText('Not connected · uses the default');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Mic armed' })).toBeVisible();
  expect(await seen()).toMatchObject({ captures: ['unplugged-mic', null], sinks: ['dock-out'] });
});

// ── A question runs until it is answered or explicitly stopped (ADR 0145) ──

async function ask(page: Page, text: string) {
  await page.getByRole('textbox', { name: 'Type a question' }).fill(text);
  await page.getByRole('button', { name: 'Send question' }).click();
}

test('switching between push to talk and hands-free never cancels the reply in progress', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await ask(page, 'Where does billing run?');
  await expect.poll(() => server.controls.find(c => c.type === 'turn')?.id).toBe(1);
  server.send({ type: 'text', id: 1, text: 'Billing runs ' });
  await expect(page.locator('.voice-transcript')).toContainText('Billing runs');
  await page.getByRole('button', { name: 'Hands-free', exact: true }).click();
  await page.getByRole('button', { name: 'Push to talk', exact: true }).click();
  await page.getByRole('button', { name: 'Hands-free', exact: true }).click();
  server.send({ type: 'text', id: 1, text: 'in staging.' });
  server.send({ type: 'done', id: 1 });
  await expect(page.locator('.voice-transcript')).toContainText('Billing runs in staging.');
  await expect(page.locator('.voice-surface')).toHaveAttribute('data-phase', 'ready');
  expect(server.controls.filter(c => c.type === 'cancel')).toEqual([]);
});

test('a question asked during a reply waits its turn, shows as waiting and can be removed', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await ask(page, 'First question');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').length).toBe(1);
  server.send({ type: 'user', id: 1, text: 'First question' });
  server.send({ type: 'text', id: 1, text: 'Working on the first.' });
  await ask(page, 'Second question');
  await ask(page, 'Third question');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').map(c => c.id)).toEqual([1, 2, 3]);
  server.send({ type: 'queued', id: 2, position: 1 });
  server.send({ type: 'queued', id: 3, position: 2 });
  const waiting = page.locator('.voice-turn[data-state=queued]');
  await expect(waiting).toHaveCount(2);
  await expect(waiting.first()).toContainText('Waits for the answer before it');
  await expect(page.locator('.voice-caption')).toContainText('2 questions wait');
  await waiting.filter({ hasText: 'Second question' }).getByRole('button', { name: 'Remove waiting question' }).click();
  await expect.poll(() => server.controls.filter(c => c.type === 'cancel')).toEqual([{ type: 'cancel', id: 2 }]);
  await expect(waiting).toHaveCount(1);
  server.send({ type: 'done', id: 1 });
  server.send({ type: 'start', id: 3 });
  server.send({ type: 'text', id: 3, text: 'Third answer.' });
  server.send({ type: 'done', id: 3 });
  await expect(page.locator('.voice-transcript')).toContainText('Working on the first.');
  await expect(page.locator('.voice-transcript')).toContainText('Third answer.');
  await expect(page.locator('.voice-turn[data-state=done]')).toHaveCount(2);
});

test('speaking over a reply with push to talk sends the next question and cancels nothing', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Enable microphone' }).click();
  await ask(page, 'Tell me a long story');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').length).toBe(1);
  server.send({ type: 'text', id: 1, text: 'Once upon a time.' });
  server.send({ type: 'audio', id: 1, data: Buffer.alloc(24000 * 2 * 4, 3).toString('base64') });
  await expect(page.locator('.voice-surface')).toHaveAttribute('data-phase', 'speaking');
  const hold = page.getByRole('button', { name: 'Hold to talk', exact: true });
  await hold.focus();
  await page.keyboard.down('Space');
  await expect(page.locator('.voice-surface')).toHaveAttribute('data-phase', 'listening');
  await page.waitForTimeout(400);
  await page.keyboard.up('Space');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').length).toBe(2);
  const spoken = server.controls.filter(c => c.type === 'turn')[1];
  expect(spoken.audio).toBeTruthy();
  expect(spoken.overlap).toBe(true);
  server.send({ type: 'queued', id: 2, position: 1 });
  await expect(page.locator('.voice-turn[data-state=queued]')).toContainText('Your spoken question');
  server.send({ type: 'user', id: 2, text: 'And then?' });
  await expect(page.locator('.voice-turn[data-state=queued]')).toContainText('And then?');
  await expect(page.locator('.voice-transcript')).toContainText('Once upon a time.');
  expect(server.controls.some(c => c.type === 'cancel')).toBe(false);
});

test('a failed answer says so and asks again on Try again', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await ask(page, 'Which port?');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').length).toBe(1);
  server.send({ type: 'user', id: 1, text: 'Which port?' });
  server.send({ type: 'error', id: 1, error: 'The chat model could not reply. Open Chat to check its setup.' });
  const failed = page.locator('.voice-turn[data-state=failed]');
  await expect(failed).toContainText('The chat model could not reply');
  await failed.getByRole('button', { name: 'Try again' }).click();
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').at(-1)).toEqual({ type: 'turn', id: 2, text: 'Which port?' });
  await expect(failed).toHaveCount(0);
});

test('a window that comes back picks up the reply in progress, without the microphone', async ({ page }) => {
  const turns = [{ id: 3, user: 'Where is billing?', answer: 'Billing is on ', state: 'running', detail: '', error: '', away: false }];
  const server = await prepare(page, { conversation: { attached: false, busy: true, engine: 'chat', last_id: 3, turns },
    ready: { resumed: true, last_id: 3, turns } });
  let captures = 0;
  await page.addInitScript(() => { navigator.mediaDevices.getUserMedia = async () => { throw new Error('unexpected capture'); }; });
  page.on('console', message => { if (message.text().includes('unexpected capture')) captures++; });
  await page.addInitScript(() => localStorage.setItem('imprint.voice.preferences.v1', JSON.stringify({ microphoneEnabled: true })));
  await page.goto('/voice/');
  await expect(page.getByRole('status').filter({ hasText: 'Picked up where you left off' })).toBeVisible();
  await expect(page.locator('.voice-transcript')).toContainText('Billing is on');
  await expect(page.getByRole('button', { name: 'Stop reply' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Enable microphone' })).toBeVisible();
  server.send({ type: 'text', id: 3, text: 'port 8101.' });
  server.send({ type: 'done', id: 3 });
  await expect(page.locator('.voice-transcript')).toContainText('Billing is on port 8101.');
  await ask(page, 'And staging?');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').at(-1)).toEqual({ type: 'turn', id: 4, text: 'And staging?' });
  expect(captures).toBe(0);
});

test('an answer that finished while Echo was away is shown without connecting, and can be played', async ({ page }) => {
  const turns = [{ id: 1, user: 'Summarize today', answer: 'You fixed the queue.', state: 'done', detail: '', error: '', away: true }];
  const server = await prepare(page, { conversation: { attached: false, busy: false, engine: 'chat', last_id: 1, turns },
    ready: { resumed: true, last_id: 1, turns } });
  await page.goto('/voice/');
  await expect(page.locator('.voice-transcript')).toContainText('You fixed the queue.');
  await expect(page.locator('.voice-turn')).toContainText('Answered while Echo was away');
  expect(server.state.sessions).toBe(0);
  await page.getByRole('button', { name: 'Continue conversation' }).click();
  await page.getByRole('button', { name: 'Play answer' }).click();
  await expect.poll(() => server.controls.find(c => c.type === 'replay')).toEqual({ type: 'replay', id: 2, of: 1 });
  server.send({ type: 'audio', id: 2, data: Buffer.alloc(2400 * 2).toString('base64') });
  await expect.poll(() => server.controls.filter(c => c.type === 'playback' && c.id === 2).length).toBe(1);
  server.send({ type: 'done', id: 2 });
  await expect(page.locator('.voice-turn')).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Play again' })).toBeVisible();
});

test('hiding Echo lets go of the conversation without ending it; showing it again picks it up', async ({ page }) => {
  const server = await prepare(page);
  await page.addInitScript(() => {
    let hidden = false;
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
    Object.assign(window, { setHidden: (value: boolean) => { hidden = value; document.dispatchEvent(new Event('visibilitychange')); } });
  });
  const setHidden = (value: boolean) => page.evaluate(next => (window as unknown as { setHidden: (value: boolean) => void }).setHidden(next), value);
  await page.goto('/companion/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await ask(page, 'Long answer please');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').length).toBe(1);
  server.send({ type: 'text', id: 1, text: 'The first half. ' });
  await page.keyboard.press('Escape');
  await expect(page.locator('.voice-latest')).toContainText('The first half.');
  server.state.conversation = { attached: false, busy: true, engine: 'chat', last_id: 1,
    turns: [{ id: 1, user: 'Long answer please', answer: 'The first half. The second', state: 'running', detail: '', error: '', away: false }] };
  await setHidden(true);
  await expect.poll(() => server.state.closed).toBe(1);
  expect(server.controls.some(c => c.type === 'end' || c.type === 'cancel')).toBe(false);
  await setHidden(false);
  await expect.poll(() => server.state.sockets).toBe(2);
  server.send({ type: 'text', id: 1, text: ' half.' });
  await expect(page.locator('.voice-latest')).toContainText('The first half.');
  expect(server.controls.some(c => c.type === 'end' || c.type === 'cancel')).toBe(false);
});

test('the floating Echo keeps the newest answer and what waits on screen, with Stop reply beside the talk button', async ({ page }) => {
  const server = await prepare(page);
  await page.setViewportSize({ width: 380, height: 610 });
  await page.goto('/companion/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await ask(page, 'What changed?');
  await ask(page, 'And why?');
  await page.keyboard.press('Escape');
  server.send({ type: 'text', id: 1, text: 'The queue now keeps waiting jobs.' });
  server.send({ type: 'queued', id: 2, position: 1 });
  const latest = page.locator('.voice-latest');
  await expect(latest).toContainText('The queue now keeps waiting jobs.');
  await expect(latest.locator('.voice-turn[data-state=queued]')).toContainText('And why?');
  const stop = page.getByRole('button', { name: 'Stop reply' });
  await expect(stop).toBeVisible();
  expect(await latest.evaluate(element => element.getBoundingClientRect().bottom)).toBeLessThanOrEqual(610);
  await stop.click();
  await expect.poll(() => server.controls.filter(c => c.type === 'cancel')).toEqual([{ type: 'cancel' }]);
  // The newest stays on screen, stopped; settings list both.
  await expect(latest.locator('.voice-turn[data-state=stopped]')).toContainText('Stopped');
  await expect(stop).toHaveCount(0);
  await page.getByRole('button', { name: 'Companion settings' }).click();
  await expect(page.getByRole('dialog', { name: 'Companion settings' }).locator('.voice-turn[data-state=stopped]')).toHaveCount(2);
});

// ── Saved in Chat history, and carried on from it (ADR 0146) ─────────────
async function sessionBodies(page: Page) {
  const bodies: object[] = [];
  await page.route('**/api/voice/sessions', route => {
    bodies.push(route.request().postDataJSON());
    return route.fulfill({ json: { token: 'fixture-capability', workspace: 'default' } });
  });
  return bodies;
}

test('an earlier chat is carried on: Echo shows its last exchanges and numbers new questions after them', async ({ page }) => {
  const server = await prepare(page, { ready: { chat: { id: 'c1', title: 'Where is billing?' }, last_id: 0,
    turns: [{ id: -1, user: 'Where is billing?', answer: 'Port 8101.', state: 'done' }] } });
  const bodies = await sessionBodies(page);
  await page.route('**/api/chat/sessions', route => route.fulfill({ json: { sessions: [
    { id: 'c1', title: 'Where is billing?', created_at: 1, updated_at: 2, kind: 'voice' },
    { id: 'c2', title: 'Typed chat', created_at: 1, updated_at: 1, kind: 'chat' }] } }));
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Continue an earlier chat' }).click();
  const picker = page.getByRole('dialog', { name: 'Continue an earlier chat' });
  await expect(picker.getByRole('button')).toHaveCount(2);
  await expect(picker.getByRole('img', { name: 'Echo conversation' })).toHaveCount(1);
  await picker.getByRole('button', { name: /Where is billing\?/ }).click();
  await expect.poll(() => bodies).toEqual([{ engine: 'chat', chat: 'c1' }]);
  await expect(page.getByText('Continuing “Where is billing?”')).toBeVisible();
  await expect(page.locator('.voice-transcript')).toContainText('Port 8101.');
  await page.getByRole('textbox', { name: 'Type a question' }).fill('And staging?');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect.poll(() => server.controls.find(c => c.type === 'turn')).toMatchObject({ id: 1, text: 'And staging?' });
});

test('Continue with Echo from Chat waits for a click, and can start a new conversation instead', async ({ page }) => {
  await prepare(page, { ready: { chat: { id: 'c1', title: 'Typed chat' } } });
  const bodies = await sessionBodies(page);
  await page.route('**/api/chat/sessions/c1', route => route.fulfill({ json: { id: 'c1', title: 'Typed chat', created_at: 1, updated_at: 1, messages: [] } }));
  await page.goto('/voice/?chat=c1');
  await page.getByRole('button', { name: 'Start a new conversation instead' }).click();
  await expect(page.getByRole('button', { name: 'Start conversation' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Continue an earlier chat' })).toBeVisible();
  await page.goto('/voice/?chat=c1');
  const start = page.getByRole('button', { name: 'Continue “Typed chat”' });
  await expect(start).toBeVisible();
  expect(bodies).toEqual([]);
  await start.click();
  await expect.poll(() => bodies).toEqual([{ engine: 'chat', chat: 'c1' }]);
  await expect(page).toHaveURL(/\/voice\/$/);
});

test('Companion settings turn saving in Chat history off; the idle line says whether Echo saves', async ({ page }) => {
  await prepare(page);
  const puts: unknown[] = [];
  await page.route('**/api/config', route => route.fulfill({ json: { settings: [{ key: 'voice.save_conversations', value: true }] } }));
  await page.route('**/api/config/voice.save_conversations', route => {
    puts.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, value: false } });
  });
  await page.goto('/voice/');
  await expect(page.getByRole('status').filter({ hasText: 'runs locally · saved in Chat' })).toBeVisible();
  await page.getByRole('button', { name: 'Companion settings' }).click();
  const toggle = page.getByRole('switch', { name: 'Save conversations in Chat history', exact: true });
  await expect(toggle).toHaveAccessibleName('Save conversations in Chat history');
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect.poll(() => puts).toEqual([{ value: false }]);
  await expect(page.getByText('Off. Echo forgets a conversation once you end it or leave it for 30 minutes.')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('status').filter({ hasText: 'runs locally · not saved' })).toBeVisible();
});

// ADR 0159: Echo asks a clarifying question while answering; a tap, typed text
// or the next thing said answers it, and it never shows as a new question.
test('Echo shows the question it asks with its choices; a tapped choice answers it', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await ask(page, 'Which port does it use?');
  await expect.poll(() => server.controls.find(c => c.type === 'turn')?.id).toBe(1);
  server.send({ type: 'user', id: 1, text: 'Which port does it use?' });
  server.send({ type: 'question', id: 1, question_id: 'q1', question: 'Which project?', options: ['Imprint', 'Billing'], allow_other: true });
  const card = page.getByRole('group', { name: 'Which project?' });
  await expect(card).toContainText('Say or type your answer');
  await card.getByRole('button', { name: 'Billing' }).click();
  await expect.poll(() => server.controls.filter(c => c.type === 'answer'))
    .toEqual([{ type: 'answer', question_id: 'q1', text: 'Billing' }]);
  await expect(card).toContainText('You answered: Billing');
  await expect(card.getByRole('button', { name: 'Imprint' })).toBeDisabled();
  server.send({ type: 'answered', id: 1, question_id: 'q1', text: 'Billing' });
  server.send({ type: 'text', id: 1, text: 'Billing uses 8101.' });
  server.send({ type: 'done', id: 1 });
  await expect(page.locator('.voice-transcript')).toContainText('Billing uses 8101.');
  expect(server.controls.filter(c => c.type === 'cancel')).toEqual([]);
});

test('a typed answer to Echo is shown on its question, not as a new question', async ({ page }) => {
  const server = await prepare(page);
  await page.goto('/voice/');
  await page.getByRole('button', { name: 'Start conversation' }).click();
  await ask(page, 'Remind me later');
  await expect.poll(() => server.controls.find(c => c.type === 'turn')?.id).toBe(1);
  server.send({ type: 'question', id: 1, question_id: 'q2', question: 'What time should I remind you?', options: [], allow_other: true });
  await expect(page.getByRole('group', { name: 'What time should I remind you?' })).toBeVisible();
  await ask(page, 'At five');
  await expect.poll(() => server.controls.filter(c => c.type === 'turn').map(c => c.text)).toEqual(['Remind me later', 'At five']);
  server.send({ type: 'answering', id: 2, of: 1 });
  server.send({ type: 'answered', id: 1, question_id: 'q2', text: 'At five' });
  await expect(page.getByRole('group', { name: 'What time should I remind you?' })).toContainText('You answered: At five');
  await expect(page.locator('.voice-turn')).toHaveCount(1);
  await expect(page.locator('.voice-turn[data-state=queued]')).toHaveCount(0);
});
