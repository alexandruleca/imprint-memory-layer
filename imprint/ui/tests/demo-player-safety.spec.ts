import { test, expect, type Page } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import { STAND_IN, demoOf, el, marksAt, mockDemo, playerOf, ready, replayOf } from './demo-fixtures';

// A Demo replays what a page held while it was presented, and a page is an
// agent's work: whatever its recording carries, nothing of it runs in the
// player (ADR 0419). The replay's frame is sandboxed with allow-same-origin
// alone and the player's page keeps every load to its own Version's folder,
// so no script, handler, nested document, plugin, refresh or base address in
// the recording runs or reaches out, and the person's marks are text.

const EVIL = 'https://evil.example/';
/** What each payload tries, each step on its own: a mark in its own window and the player's, the player's and the
 * dashboard's titles, requests out and a dialog. */
const RUN = "self.__ran=1;try{parent.__ran=1;parent.document.title='pwned'}catch(e){}try{top.document.title='pwned'}catch(e){}"
  + `try{fetch('${EVIL}fetch')}catch(e){}try{new Image().src='${EVIL}image'}catch(e){}alert(1)`;
const HTML = `<img src=x onerror="${RUN}"><script>${RUN}</script>`;

type Node = Record<string, unknown>;
let ids = 100;
const element = (tagName: string, attributes: Record<string, string>, childNodes: Node[] = [], extra: Node = {}): Node =>
  ({ type: 2, id: ids++, tagName, attributes, childNodes, ...extra });
const text = (textContent: string): Node => ({ type: 3, id: ids++, textContent });

/** A page whose snapshot carries every way a document can run or load something. */
function hostilePage(at: number) {
  const head = element('head', {}, [
    element('base', { href: EVIL }),
    element('meta', { 'http-equiv': 'refresh', content: `0;url=javascript:${RUN}` }),
    element('script', {}, [text(RUN)]),
    element('link', { rel: 'stylesheet', href: `${STAND_IN}style.css` }),
  ]);
  const main = element('main', {}, [
    element('h1', {}, [text('Launch plan')]),
    element('p', { id: 'status' }, [text('Status: draft')]),
    element('img', { src: 'relative.png', onerror: RUN }),
    element('img', { src: `${EVIL}direct.png`, onload: RUN, onerror: RUN }),
    element('iframe', { srcdoc: `<script>${RUN}</script>` }),
    element('iframe', { src: `data:text/html,<script>${RUN}</script>` }),
    element('iframe', { rr_src: `${EVIL}frame` }),
    element('object', { data: `${EVIL}object.swf`, type: 'application/x-shockwave-flash' }),
    element('embed', { src: `${EVIL}embed.swf` }),
    element('svg', { onload: RUN, xmlns: 'http://www.w3.org/2000/svg' }, [element('script', {}, [text(RUN)], { isSVG: true })], { isSVG: true }),
    element('details', { open: '', ontoggle: RUN }, [element('summary', {}, [text('More')])]),
    element('input', { autofocus: '', onfocus: RUN }),
    element('a', { id: 'go', href: `javascript:${RUN}` }, [text('Go')]),
    element('form', { action: `${EVIL}form` }, [element('button', { formaction: `javascript:${RUN}` }, [text('Send')])]),
  ]);
  const events = [
    { type: 4, timestamp: at, data: { href: `${STAND_IN}index.html`, width: 1000, height: 640 } },
    { type: 2, timestamp: at + 10, data: { initialOffset: { left: 0, top: 0 }, node: { type: 0, id: 1, childNodes: [
      { type: 1, id: 2, name: 'html', publicId: '', systemId: '' },
      element('html', { lang: 'en' }, [head, element('body', { onload: RUN }, [main])]),
    ] } } },
  ];
  return { events, main: main.id as number };
}

/** What the page's changes add afterwards: scripts, handlers and addresses. */
function hostileChanges(at: number, parent: number) {
  const added = (node: Node) => ({ parentId: parent, nextId: null, node });
  return [
    { type: 3, timestamp: at, data: { source: 0, texts: [], removes: [], attributes: [], adds: [
      added(element('script', {}, [text(RUN)])),
      added(element('img', { src: 'x', onerror: RUN })),
      added(element('iframe', { srcdoc: `<img src=x onerror="${RUN}">` })),
      added(element('svg', { onload: RUN }, [], { isSVG: true })),
    ] } },
    { type: 3, timestamp: at + 200, data: { source: 0, texts: [], removes: [], adds: [],
      attributes: [{ id: parent, attributes: { onclick: RUN, onmouseover: RUN, style: `background:url(${EVIL}style.png)` } }] } },
    // A click and a pointer over the page, which a handler would answer.
    { type: 3, timestamp: at + 400, data: { source: 2, type: 2, id: parent, x: 20, y: 20 } },
    { type: 3, timestamp: at + 500, data: { source: 1, positions: [{ x: 30, y: 30, id: parent, timeOffset: 0 }] } },
  ];
}

function hostileDemo() {
  ids = 100;
  const t0 = 1_797_146_986_107;
  const page = hostilePage(t0);
  const changes = hostileChanges(t0 + 600, page.main);
  const events = [
    { k: 'meta', name: `<b>${HTML}</b>`, version: 'p2', base: STAND_IN, page: 'index.html' },
    ...page.events.map((e) => ({ k: 'rr', e })),
    { k: 'chapter', title: `Overview ${HTML}`, t: t0 },
    { k: 'annotation', id: 'a1', op: 'add', shape: 'callout', pin: el('h1:nth-of-type(1)'), to: null, text: `Callout ${HTML}`, t: t0 + 100 },
    { k: 'comment', id: 'C-7k2pq', op: 'add', pin: el('p:nth-of-type(1)'), label: `1${HTML}`, author: 'visitor', name: `Dana ${HTML}`,
      text: `Comment ${HTML}`, t: t0 + 200 },
    ...changes.map((e) => ({ k: 'rr', e })),
    { k: 'end', reason: 'stopped' },
  ];
  return demoOf(events, { length: 1500, chapters: [{ title: `Overview ${HTML}`, at: 0 }] });
}

/** Everything the recording could set off: dialogs, and requests out of the page from any frame. The
 * player's policy refuses those before they leave (Chromium still reports each as a request that failed
 * with `csp`), so none may reach the network or fail for another reason. */
async function watch(page: Page) {
  const dialogs: string[] = [];
  const reached: string[] = [];
  const asked = new Set<string>();
  const refused = new Set<string>();
  const outside = (url: string) => !url.startsWith('http://127.0.0.1:') && !url.startsWith('data:') && !url.startsWith('blob:');
  page.on('dialog', (dialog) => { dialogs.push(dialog.message()); void dialog.dismiss(); });
  page.on('request', (request) => { if (outside(request.url())) asked.add(request.url()); });
  page.on('requestfailed', (request) => { if (request.failure()?.errorText === 'csp') refused.add(request.url()); });
  await page.route((url) => outside(url.href), (route) => { reached.push(route.request().url()); return route.abort(); });
  return { dialogs, reached, unrefused: () => [...asked].filter((url) => !refused.has(url)) };
}

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

test('nothing a recording carries runs in the player or reaches out', async ({ page }) => {
  const seen = await watch(page);
  await mockDemo(page, hostileDemo());
  await page.goto('/artifacts/?id=A-demo1');
  const frame = await ready(page);
  const title = await page.title();
  const player = playerOf(page);
  const replay = replayOf(page);
  await expect(replay.locator('h1')).toHaveText('Launch plan');
  // The replay's frame runs no script, whatever its document says.
  await expect(player.locator('.replayer-wrapper iframe')).toHaveAttribute('sandbox', 'allow-same-origin');

  await player.getByRole('button', { name: 'Play' }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:01 / 0:01', { timeout: 6000 });
  // Scrubbing through it again applies the snapshot and every change once more.
  const timeline = player.getByRole('slider', { name: 'Timeline' });
  for (const at of ['0', '700', '1500']) await timeline.fill(at);
  // What a visitor's click would set off, though the replay takes no input.
  for (const target of ['#go', 'summary', 'button', 'main']) await replay.locator(target).dispatchEvent('click');
  await replay.locator('input').dispatchEvent('focus');
  await page.waitForTimeout(1000);
  const ran = () => (window as unknown as { __ran?: number }).__ran ?? null;
  expect([await frame.evaluate(ran), await replay.locator('html').evaluate(ran)]).toEqual([null, null]);

  expect(seen.dialogs).toEqual([]);
  expect(seen.reached).toEqual([]);
  await expect.poll(seen.unrefused).toEqual([]);
  expect(await page.title()).toBe(title);
  expect(await frame.evaluate(() => document.title)).toBe('Launch walkthrough');
  // The marks and the names are text.
  await timeline.fill('400');
  await expect.poll(() => marksAt(frame)).toEqual(['a1', 'C-7k2pq']);
  // As the text it is, as far as the player shows it.
  const shown = (text: string) => text.slice(0, 120);
  await expect(player.locator('[data-annotation="a1"]')).toContainText(shown(`Callout ${HTML}`));
  await expect(player.locator('[data-comment="C-7k2pq"]')).toContainText(shown(`Comment ${HTML}`));
  const chapters = player.getByRole('navigation', { name: 'Chapters' });
  await expect(chapters.getByRole('button')).toContainText([shown(`Overview ${HTML}`)]);
  expect(await frame.evaluate(() => document.querySelectorAll(
    '[data-annotation] img, [data-annotation] script, [data-comment] img, [data-comment] script, nav img, nav script, '
    + '.demo-cursor-name *').length)).toBe(0);
  expect(seen.dialogs).toEqual([]);
  expect(seen.reached).toEqual([]);
  await expect.poll(seen.unrefused).toEqual([]);
  expect(await page.title()).toBe(title);
});
