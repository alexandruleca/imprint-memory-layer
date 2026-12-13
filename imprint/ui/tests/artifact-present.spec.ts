import { test, expect } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import {
  bar, comment, events, frameOf, gotOutside, H1, holdFile, keyBatches, LINK, mockPresent, notPresented, now, ORIGIN, outside, person,
  presented, PRESENTED_SRC, rrJson, SECRET, startPresenting, TOKEN, OUTSIDE,
} from './present-fixtures';
import {
  frameOrigin, presentedOrigin, presentedView, readBridgeMessage, readStreamEvent, STAND_IN_BASE, versionFolder, withoutOrigin, type Batch,
  type RrEvent,
} from '../src/lib/present-protocol';
import { KEEPALIVE_MS, PresentSession, RETRY_MS } from '../src/lib/present-session';

// Presentations (ADR 0418), the person's side: Present on a live Public link,
// the bridge the Artifact origin adds to every page of the Version it serves
// under the presented folder the dashboard opens (`.present-<key>/`), and the
// stream the dashboard posts to its server. The origin
// here serves the real pin tool, recorder and bridge, composed as
// imprint/artifacts/origin.py composes them; the local API is mocked exactly
// as docs/public-link-channels.md describes it (present-fixtures.ts).

test.beforeEach(async ({ page }, info) => {
  await base(page);
  await mockUi(page, { mode: info.title.includes('simple') ? 'simple' : 'advanced', tutorials: false });
});

test('presenting asks for the name once, posts a key batch with meta and a full snapshot, then the page as the person uses it', async ({ page }) => {
  const state = await mockPresent(page);
  await page.goto('/artifacts/?id=A-plans');
  const iframe = page.locator('iframe');
  await expect(iframe).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  const naming = page.getByRole('dialog', { name: 'Your name for visitors' });
  await naming.getByLabel('Your name').fill('Alex');
  await naming.getByRole('button', { name: 'Present' }).click();
  await expect.poll(() => state.log.slice(0, 2)).toEqual(['name Alex', 'present']);
  await expect(bar(page)).toContainText('Presenting v3');
  await expect(bar(page).getByLabel('0 following')).toBeVisible();
  // The frame reloads the Version under the presented folder, whose pages carry the recorder and the bridge; the sandbox stays.
  await expect(iframe).toHaveAttribute('src', PRESENTED_SRC);
  await expect(iframe).toHaveAttribute('sandbox', 'allow-scripts allow-popups allow-popups-to-escape-sandbox');
  const frame = await presented(page);

  await expect.poll(() => keyBatches(state).length).toBe(1);
  const [first] = state.batches;
  expect(first.key).toBe(true);
  expect(first.events[0]).toEqual({ k: 'meta', name: 'Alex', version: 'p3', base: STAND_IN_BASE, page: 'index.html' });
  expect(first.events.slice(1, 3).map(e => (e.k === 'rr' ? e.e.type : e.k))).toEqual([4, 2]);
  // The frame's own address, behind the stand-in (the fixture's init script adds the secret's fragment in every frame).
  const meta = first.events[1] as { k: 'rr'; e: RrEvent };
  expect(String(meta.e.data.href).startsWith(`${STAND_IN_BASE}index.html?pin`)).toBe(true);
  // Every request carried the dashboard's secret, the events stream included.
  await expect.poll(() => state.log.includes('events')).toBe(true);
  expect(new Set(state.secrets)).toEqual(new Set([SECRET]));

  // What the person does in the page streams in batches; a password never leaves masked, even once the page
  // shows it as text (a "show password" button), nor what is typed into it then.
  await frameOf(page).locator('#secret').fill('hunter2-secret');
  await frame.evaluate(() => { (document.querySelector('#secret') as HTMLInputElement).type = 'text'; });
  await frameOf(page).locator('#secret').pressSequentially('-revealed');
  await frameOf(page).locator('#who').fill('Dana Visitor');
  await frame.evaluate(() => document.querySelector('h2')!.scrollIntoView());
  await expect.poll(() => rrJson(state)).toContain('Dana Visitor');
  await expect.poll(() => events(state).some(e => e.k === 'where' && e.heading === 'Pricing')).toBe(true);
  expect(state.batches.slice(1).every(batch => !batch.key)).toBe(true);
  // The canvas is sampled: its first picture arrives as a canvas mutation.
  await expect.poll(() => events(state).some(e => e.k === 'rr' && e.e.type === 3 && e.e.data.source === 9)).toBe(true);
  const all = JSON.stringify(state.batches);
  expect(all).not.toContain('hunter2-secret');
  expect(all).not.toContain('revealed');
  // The Artifact origin's address, which holds its token, never leaves the dashboard.
  expect(all).not.toContain(TOKEN);
  expect(all).not.toContain('127.0.0.1:8421');
  expect(all).not.toContain('.present-');
});

test('the bridge tells the person\'s place and pointer as spots of content, which the dashboard posts for visitors who follow in their own copy', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const places = () => events(state).flatMap(e => (e.k === 'place' ? [e] : []));
  const pointers = () => events(state).flatMap(e => (e.k === 'pointer' ? [e] : []));
  // Before anything moves, the place is at the top of the page.
  await expect.poll(() => places().length).toBeGreaterThan(0);
  expect(places()[0]).toMatchObject({ page: 'index.html', spot: { type: 'element', path: 'h1:nth-of-type(1)' } });
  // Scrolled to the Pricing heading: the content at the top of the view is the heading's top.
  await frame.evaluate(() => document.querySelector('h2')!.scrollIntoView());
  await expect.poll(() => places().at(-1)!.spot).toMatchObject({ type: 'element', path: 'h2:nth-of-type(1)' });
  const place = places().at(-1)!;
  expect(place.page).toBe('index.html');
  expect(place.spot.y).toBeLessThan(0.05);
  expect(Math.abs(place.spot.x - 0.5)).toBeLessThan(0.05);
  // The pointer over the paragraph below, as its element and the point in it; null once it leaves the page.
  await frameOf(page).getByText('Ten a month.').hover();
  await expect.poll(() => pointers().at(-1)?.at?.spot.type === 'element' && pointers().at(-1)!.at!.spot).toMatchObject({
    type: 'element', path: 'p:nth-of-type(1)' });
  expect(pointers().at(-1)!.at!.page).toBe('index.html');
  await page.mouse.move(2, 2);
  await expect.poll(() => pointers().at(-1)?.at).toBeNull();
  // Moves come together: twenty scrolls at once are one place, the last.
  const before = places().length;
  await frame.evaluate(() => {
    for (let i = 1; i <= 20; i++) {
      window.scrollTo(0, i * 20);
      document.dispatchEvent(new Event('scroll'));
    }
  });
  await page.waitForTimeout(600);
  expect(places().length - before).toBe(1);
  expect(places().at(-1)!.spot).not.toEqual(place.spot);
  // A visitor joining gets the latest place.
  const keys = keyBatches(state).length;
  state.push({ type: 'snapshot' });
  await expect.poll(() => keyBatches(state).length).toBeGreaterThan(keys);
  expect(keyBatches(state).at(-1)!.events.filter(e => e.k === 'place')).toEqual([places().at(-1)]);
});

test('a visitor joining asks for a key batch that carries every Annotation, Comment and the Chapter, and nothing of Imprint\'s is recorded', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [
    comment('C-abc12', 'Make the header darker'),
    comment('C-res34', 'Already done', { state: 'resolved', resolved: { at: now - 60, by: person } }),
  ] });
  const frame = await startPresenting(page, state);
  // The open Comment with a spot shows to visitors from the first key batch; the resolved one does not.
  expect(keyBatches(state)[0].events).toContainEqual(expect.objectContaining({
    k: 'comment', id: 'C-abc12', op: 'add', pin: H1, label: '1', author: 'person', name: 'Alex', text: 'Make the header darker',
  }));
  expect(JSON.stringify(state.batches)).not.toContain('C-res34');

  state.push({ type: 'visitors', count: 3 });
  await expect(bar(page).getByLabel('3 following')).toBeVisible();

  // A highlight: the tool takes a spot through the pin tool, as Comment mode does.
  await bar(page).getByRole('button', { name: 'Highlight' }).click();
  await expect(bar(page).getByRole('status')).toContainText('Click an element');
  await frameOf(page).locator('h1').click({ force: true });
  await expect.poll(() => events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'highlight'))
    .toMatchObject({ pin: { type: 'element', path: 'h1:nth-of-type(1)' }, to: null, text: '' });
  // A callout, with its text.
  await bar(page).getByRole('button', { name: 'Callout' }).click();
  await frameOf(page).locator('section p').first().click({ force: true });
  await bar(page).getByRole('form', { name: 'New callout' }).getByLabel('Callout text').fill('Our cheapest plan');
  await bar(page).getByRole('button', { name: 'Add' }).click();
  await expect.poll(() => events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'callout'))
    .toMatchObject({ pin: { type: 'element', path: 'section:nth-of-type(1) > p:nth-of-type(1)' }, text: 'Our cheapest plan' });
  // An arrow, from one spot to another.
  await bar(page).getByRole('button', { name: 'Arrow' }).click();
  await frameOf(page).locator('h1').click({ force: true });
  await expect(bar(page).getByRole('status')).toContainText('Now click where it points');
  await frameOf(page).locator('section p').nth(1).click({ force: true });
  await expect.poll(() => events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'arrow'))
    .toMatchObject({ pin: { path: 'h1:nth-of-type(1)' }, to: { path: 'section:nth-of-type(1) > p:nth-of-type(2)' } });
  await expect(bar(page).getByRole('list', { name: 'Annotations' }).getByRole('listitem')).toHaveCount(4);
  // The person's frame draws them, in the bridge's own layer.
  await expect.poll(() => frame.evaluate(() => document.querySelector('[data-imprint-present]')?.shadowRoot?.querySelectorAll('[data-annotation]').length ?? 0))
    .toBeGreaterThanOrEqual(3);
  await expect(frameOf(page).getByText('Our cheapest plan')).toBeVisible();

  // A Chapter.
  await bar(page).getByRole('button', { name: 'Chapter' }).click();
  await bar(page).getByLabel('Chapter title').fill('Pricing');
  await bar(page).getByRole('button', { name: 'Start chapter' }).click();
  await expect(bar(page)).toContainText('Chapter: Pricing');
  await expect.poll(() => events(state).some(e => e.k === 'chapter' && e.title === 'Pricing')).toBe(true);
  // Removing one takes it away for visitors too.
  await bar(page).getByRole('button', { name: 'Remove highlight' }).click();
  const highlight = events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'highlight')!;
  await expect.poll(() => events(state).some(e => e.k === 'annotation' && e.op === 'remove' && e.id === (highlight as { id: string }).id))
    .toBe(true);

  // A visitor joins: the server asks, the bridge takes a full snapshot, and the key batch carries everything still shown.
  state.push({ type: 'snapshot' });
  await expect.poll(() => keyBatches(state).length).toBe(2);
  const key = keyBatches(state)[1].events;
  // Then the person's place, and their pointer while it is over the page (ADR 0426).
  const kinds = key.map(e => (e.k === 'rr' ? `rr${e.e.type}` : e.k === 'annotation' && e.op === 'add' ? e.shape : e.k));
  expect(kinds.slice(0, 9)).toEqual(['meta', 'rr4', 'rr2', 'callout', 'arrow', 'comment', 'chapter', 'where', 'place']);
  expect(kinds.slice(9)).toEqual(kinds.length > 9 ? ['pointer'] : []);
  expect(key[0]).toEqual({ k: 'meta', name: 'Alex', version: 'p3', base: STAND_IN_BASE, page: 'index.html' });
  // Events before the snapshot went first, in their own batch.
  const keyAt = state.batches.indexOf(keyBatches(state)[1]);
  expect(state.batches.slice(0, keyAt).some(batch => !batch.key && batch.events.length > 0)).toBe(true);

  // Nothing Imprint drew in the page is in the recording: no pin, marker, callout text or layer.
  const recorded = rrJson(state);
  for (const ours of ['Our cheapest plan', 'data-annotation', 'data-imprint-pins', 'data-imprint-present', 'callout', 'imprintPin', 'rrwebRecord']) {
    expect(recorded, ours).not.toContain(ours);
  }
  // The page's own content is.
  expect(recorded).toContain('Basic');
});

test('moving to another page of the Version sends a key batch for it with its own Annotations, and a site outside is not presented', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-abc12', 'Make the header darker')] });
  await startPresenting(page, state);
  const comments = page.getByRole('region', { name: /Comments/ });
  // A highlight on the entry page.
  await bar(page).getByRole('button', { name: 'Highlight' }).click();
  await frameOf(page).locator('h1').click({ force: true });
  await expect.poll(() => events(state).some(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'highlight')).toBe(true);
  const highlight = events(state).find(e => e.k === 'annotation' && e.op === 'add' && e.shape === 'highlight') as { id: string };

  // The person follows a link to the Version's second page: its own bridge runs there and starts a key batch for it.
  await frameOf(page).getByRole('link', { name: 'About us' }).click();
  await expect.poll(() => keyBatches(state).length).toBe(2);
  const about = keyBatches(state)[1].events;
  expect(about[0]).toEqual({ k: 'meta', name: 'Alex', version: 'p3', base: STAND_IN_BASE, page: 'docs/about.html' });
  expect(about.slice(1, 3).map(e => (e.k === 'rr' ? e.e.type : e.k))).toEqual([4, 2]);
  // (The fixture's init script adds the secret's fragment in every frame.)
  expect(String((about[1] as { k: 'rr'; e: RrEvent }).e.data.href).replace(/#.*$/, '')).toBe(`${STAND_IN_BASE}docs/about.html`);
  // Its picture is named by the Version's own path, behind the stand-in; nothing of the presented folder or the token leaves.
  expect(JSON.stringify(about)).toContain(`${STAND_IN_BASE}logo.svg`);
  // The entry page's highlight and Comment are not this page's.
  expect(about.some(e => e.k === 'annotation' || e.k === 'comment')).toBe(false);
  await expect(bar(page).getByLabel('Page')).toHaveText('docs/about.html');
  await expect(bar(page).getByRole('listitem', { name: 'Highlight, on index.html' })).toBeVisible();
  // Comments are pinned to the entry page: Comment mode waits for it.
  await expect(page.getByRole('button', { name: 'Comment', exact: true })).toBeDisabled();
  await expect(comments.getByRole('listitem', { name: 'Comment 1' })).toBeVisible();

  // A callout on this page streams, and a visitor who joins here gets it, and not the entry page's highlight.
  await bar(page).getByRole('button', { name: 'Callout' }).click();
  await frameOf(page).locator('h1').click({ force: true });
  await bar(page).getByLabel('Callout text').fill('Who we are');
  await bar(page).getByRole('button', { name: 'Add' }).click();
  await expect.poll(() => events(state).some(e => e.k === 'annotation' && e.op === 'add' && e.text === 'Who we are')).toBe(true);
  await expect(frameOf(page).getByText('Who we are')).toBeVisible();
  state.push({ type: 'snapshot' });
  await expect.poll(() => keyBatches(state).length).toBe(3);
  const joined = keyBatches(state)[2].events;
  expect(joined[0]).toMatchObject({ k: 'meta', page: 'docs/about.html' });
  expect(joined.filter(e => e.k === 'annotation').map(e => (e as { text: string }).text)).toEqual(['Who we are']);

  // Back on the entry page: its key batch carries its highlight and the Comment again, and not the callout.
  await frameOf(page).getByRole('link', { name: 'Back to plans' }).click();
  await expect.poll(() => keyBatches(state).length).toBe(4);
  const back = keyBatches(state)[3].events;
  expect(back[0]).toMatchObject({ k: 'meta', page: 'index.html' });
  expect(back.filter(e => e.k === 'annotation').map(e => (e as { id: string }).id)).toEqual([highlight.id]);
  expect(back).toContainEqual(expect.objectContaining({ k: 'comment', id: 'C-abc12', op: 'add' }));
  await expect(page.getByRole('button', { name: 'Comment', exact: true })).toBeEnabled();
  await expect(bar(page).getByLabel('Page')).toHaveCount(0);

  // A site outside the Version is not presented: the bar says so, and visitors keep the last page.
  await frameOf(page).getByRole('link', { name: 'Elsewhere' }).click();
  await expect(notPresented(page)).toBeVisible();
  await expect(bar(page).getByRole('button', { name: 'Highlight', exact: true })).toBeDisabled();
  await page.waitForTimeout(500);
  expect(keyBatches(state)).toHaveLength(4);
  const pages = events(state).filter(e => e.k === 'rr' && e.e.type === 4).map(e => String((e as { k: 'rr'; e: RrEvent }).e.data.href));
  expect(pages.map(href => href.replace(/[?#].*$/, ''))).toEqual([`${STAND_IN_BASE}index.html`, `${STAND_IN_BASE}docs/about.html`,
    `${STAND_IN_BASE}docs/about.html`, `${STAND_IN_BASE}index.html`]);
  const all = JSON.stringify(state.batches);
  expect(all).not.toContain(TOKEN);
  expect(all).not.toContain('.present-');
});

test('back from a site outside within a second, the Version\'s page is presented again and stays so', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const about = frame.url().replace('/index.html', '/docs/about.html');
  await frameOf(page).getByRole('link', { name: 'Elsewhere' }).click();
  let away = await outside(page);
  // Back at once: the entry page loads again, well within the second the outside site had to show it is not the Version's.
  await away.evaluate(() => history.back());
  await expect.poll(() => keyBatches(state).length).toBe(2);
  expect(keyBatches(state)[1].events[0]).toMatchObject({ k: 'meta', page: 'index.html' });
  await page.waitForTimeout(1_500);
  await expect(notPresented(page)).toHaveCount(0);
  await expect(bar(page).getByRole('button', { name: 'Highlight', exact: true })).toBeEnabled();
  await frameOf(page).locator('#who').fill('Back again');
  await expect.poll(() => rrJson(state)).toContain('Back again');

  // Again, to a page of the Version whose picture is still loading: its bridge answers before it ever fires its load.
  const release = holdFile(state, 'logo.svg');
  await frameOf(page).getByRole('link', { name: 'Elsewhere' }).click();
  away = await outside(page);
  await away.evaluate((to) => { location.href = to; }, about);
  await expect.poll(() => keyBatches(state).length).toBe(3);
  expect(keyBatches(state)[2].events[0]).toMatchObject({ k: 'meta', page: 'docs/about.html' });
  await page.waitForTimeout(1_500);
  expect(await frame.evaluate(() => document.readyState)).toBe('interactive');
  await expect(notPresented(page)).toHaveCount(0);
  await frame.evaluate(() => { document.querySelector('h1')!.textContent = 'Still loading'; });
  await expect.poll(() => rrJson(state)).toContain('Still loading');
  release();
});

test('a page of the Version that answers late is presented again from a full snapshot', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  // The page's own script holds the dashboard's asks for longer than the dashboard waits, as a busy page would.
  await frame.evaluate(() => { location.href = 'slow.html'; });
  await expect.poll(() => keyBatches(state).length).toBe(2);
  await expect(notPresented(page)).toBeVisible();
  // Meanwhile what it sends is not taken: once it answers, visitors get the page again from a full snapshot.
  await frame.evaluate(() => { document.querySelector('h1')!.textContent = 'Changed meanwhile'; });
  await page.waitForTimeout(500);
  expect(rrJson(state)).not.toContain('Changed meanwhile');
  await frame.evaluate(() => (window as unknown as { answer: () => void }).answer());
  await expect(notPresented(page)).toHaveCount(0);
  await expect.poll(() => keyBatches(state).length).toBe(3);
  expect(keyBatches(state).map(batch => batch.events[0])).toEqual([expect.objectContaining({ page: 'index.html' }),
    expect.objectContaining({ page: 'slow.html' }), expect.objectContaining({ page: 'slow.html' })]);
  expect(JSON.stringify(keyBatches(state)[2])).toContain('Changed meanwhile');
});

test('a site outside opened before the Version\'s page finished loading is not presented', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const release = holdFile(state, 'logo.svg');
  const frame = await startPresenting(page, state);
  await frameOf(page).getByRole('link', { name: 'About us' }).click();
  // Its bridge runs and its key batch goes out while its picture still loads: the page never fires its load.
  await expect.poll(() => keyBatches(state).length).toBe(2);
  expect(keyBatches(state)[1].events[0]).toMatchObject({ k: 'meta', page: 'docs/about.html' });
  expect(await frame.evaluate(() => document.readyState)).toBe('interactive');
  await frame.evaluate((address) => { location.href = address; }, OUTSIDE);
  await outside(page);
  await expect(notPresented(page)).toBeVisible();
  await expect(bar(page).getByRole('button', { name: 'Highlight', exact: true })).toBeDisabled();
  release();
});

test('a page under the presented folder that is not one of the Version\'s is not presented, and nothing of it reaches visitors', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const entry = frame.url();
  const key = /\/\.present-([A-Za-z0-9_-]+)\//.exec(entry)![1];
  // Another Artifact's page under the same key (with the entry page's path), and a page the Version's files do not list.
  for (const address of [`${ORIGIN}/default/A-other/v1/.present-${key}/index.html`, `${ORIGIN}/default/A-plans/p3/.present-${key}/extra.html`]) {
    const before = keyBatches(state).length;
    await frame.evaluate((to) => { location.href = to; }, address);
    await expect.poll(() => frame.url().startsWith(address)).toBe(true);
    await expect(notPresented(page)).toBeVisible();
    // Its bridge runs there, as on any page under the folder: what it records, and what changes there, stays there.
    await expect.poll(() => frame.evaluate(() => (window as unknown as { __imprintPresent?: boolean }).__imprintPresent === true)).toBe(true);
    await frame.evaluate(() => { document.querySelector('h1')!.textContent = 'Typed there'; });
    state.push({ type: 'snapshot' });
    await page.waitForTimeout(700);
    expect(keyBatches(state)).toHaveLength(before);
    // Back on the Version's entry page, it is presented again.
    await frame.evaluate((to) => { location.href = to; }, entry);
    await expect.poll(() => keyBatches(state).length).toBe(before + 1);
    await expect(notPresented(page)).toHaveCount(0);
  }
  expect(keyBatches(state).map(batch => batch.events[0])).toEqual(Array(3).fill(expect.objectContaining({ k: 'meta', page: 'index.html' })));
  const all = JSON.stringify(state.batches);
  for (const theirs of ['Other secret', 'Extra secret', 'Typed there']) expect(all, theirs).not.toContain(theirs);
});

test('a site outside the Version in the frame gets nothing of the Comments or Annotations, presenting or not', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-abc12', 'Make the header darker')] });
  const comments = page.getByRole('region', { name: /Comments/ });
  // Not presenting: the frame shows the Version with the pin tool, which draws the Comment's pin.
  await page.goto('/artifacts/?id=A-plans');
  await expect(frameOf(page).getByRole('button', { name: 'Comment 1' })).toBeVisible();
  await frameOf(page).getByRole('link', { name: 'Elsewhere' }).click();
  let away = await outside(page);
  // Comment mode, and showing a Comment's pin, would reach the page in the frame.
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await comments.getByRole('button', { name: 'Show Comment 1 on the page' }).click();
  await page.waitForTimeout(500);
  expect(await gotOutside(away)).toEqual([]);
  await page.keyboard.press('Escape');

  // Presenting: a callout on the entry page, then the site outside.
  await startPresenting(page, state);
  await bar(page).getByRole('button', { name: 'Callout' }).click();
  await frameOf(page).locator('h1').click({ force: true });
  await bar(page).getByLabel('Callout text').fill('Secret plan');
  await bar(page).getByRole('button', { name: 'Add' }).click();
  await bar(page).getByRole('button', { name: 'Highlight' }).click();
  await frameOf(page).locator('section p').first().click({ force: true });
  await expect(bar(page).getByRole('list', { name: 'Annotations' }).getByRole('listitem')).toHaveCount(3);
  await frameOf(page).getByRole('link', { name: 'Elsewhere' }).click();
  away = await outside(page);
  await expect(notPresented(page)).toBeVisible();
  // The person removes an Annotation, and a visitor's Comment arrives, while the site is there.
  await bar(page).getByRole('button', { name: 'Remove highlight' }).click();
  const spot = { type: 'element', path: 'section:nth-of-type(1) > p:nth-of-type(2)', x: 0.2, y: 0.5 };
  state.comments = [...state.comments, comment('C-vis44', 'Is Pro yearly?', {
    author: { kind: 'visitor', name: 'Dana', link: LINK }, pin: spot, here: spot }) as ReturnType<typeof comment>];
  state.push({ type: 'comment', id: 'C-vis44' });
  await expect(comments.getByRole('listitem', { name: 'Comment 2' })).toBeVisible();
  await page.waitForTimeout(700);
  expect(await gotOutside(away)).toEqual([]);
  // Stopping there: the frame goes back to the Version (held here, so the site stays a while), and the
  // pin tool's answers from before presenting are no answer for the site.
  const release = holdFile(state, 'index.html');
  await bar(page).getByRole('button', { name: 'Stop' }).click();
  await expect(bar(page)).toHaveCount(0);
  await page.waitForTimeout(500);
  expect(away.url().startsWith(OUTSIDE)).toBe(true);
  expect(await gotOutside(away)).toEqual([]);
  release();
});

test('nothing visitors get holds the origin\'s address or token: not a heading, nor a Comment\'s passage', async ({ page }) => {
  // A page that shows its own address, and a Comment on a passage of it.
  const passage = { type: 'passage', quote: `${ORIGIN}/default/A-plans/p3/index.html`, prefix: `token ${TOKEN}`, suffix: '' };
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-pas12', 'Shorten the address', { pin: passage, here: passage })] });
  const frame = await startPresenting(page, state);
  // Once the page has loaded and its first heading went out, a script changes the heading's text: that is reported too.
  await frame.waitForFunction(() => document.readyState === 'complete');
  await expect.poll(() => events(state).some(e => e.k === 'where')).toBe(true);
  await page.waitForTimeout(400);
  await frame.evaluate(() => { document.querySelector('h1')!.textContent = `Address ${location.href}`; });
  await expect.poll(() => events(state).some(e => e.k === 'where' && e.heading.startsWith('Address '))).toBe(true);
  expect(events(state).find(e => e.k === 'where' && e.heading.startsWith('Address '))).toMatchObject({
    heading: expect.stringMatching(new RegExp(`^Address ${STAND_IN_BASE.replace(/[.]/g, '\\.')}index\\.html`)) });
  expect(keyBatches(state)[0].events).toContainEqual(expect.objectContaining({
    k: 'comment', id: 'C-pas12', pin: { type: 'passage', quote: `${STAND_IN_BASE}index.html`, prefix: 'token token', suffix: '' } }));
  // A visitor who joins gets the heading again, in the key batch.
  state.push({ type: 'snapshot' });
  await expect.poll(() => keyBatches(state).length).toBe(2);
  const all = JSON.stringify(state.batches);
  expect(all).not.toContain(TOKEN);
  expect(all).not.toContain('127.0.0.1:8421');
  expect(all).not.toContain('.present-');
});

test('the pointer over a pin or an Annotation is the pointer over the page\'s body, never a node of Imprint\'s layers', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-abc12', 'Make the header darker')] });
  const frame = await startPresenting(page, state);
  // The body's id in the recording, from the first full snapshot.
  type Node = { id: number; tagName?: string; childNodes?: Node[] };
  const full = keyBatches(state)[0].events.find(e => e.k === 'rr' && e.e.type === 2) as { k: 'rr'; e: RrEvent };
  const find = (node: Node, tag: string): Node | undefined => node.tagName === tag ? node
    : (node.childNodes ?? []).map(child => find(child, tag)).find(Boolean);
  const body = find(full.e.data.node as Node, 'body')!.id;
  const pointer = () => events(state).flatMap(e => (e.k === 'rr' && e.e.type === 3 ? [e.e.data] : []));
  // The Comment's pin takes the pointer in the pin tool's layer; a click on it opens the Comment.
  const pin = frameOf(page).getByRole('button', { name: 'Comment 1' });
  await pin.hover();
  await pin.click();
  await expect(page.getByRole('region', { name: /Comments/ }).getByRole('listitem', { name: 'Comment 1' })).toHaveAttribute('aria-current', 'true');
  await expect.poll(() => pointer().some(data => data.source === 2 && data.type === 2 && data.id === body)).toBe(true);
  // rrweb samples the pointer's moves: move over the pin until a sample lands there.
  const box = (await pin.boundingBox())!;
  let step = 0;
  await expect(async () => {
    step = (step + 1) % 4;
    await page.mouse.move(box.x + 2 + step, box.y + 2 + step, { steps: 3 });
    expect(pointer().some(data => data.source === 1 && (data.positions as { id: number }[]).some(position => position.id === body))).toBe(true);
  }).toPass({ intervals: [300, 600, 1000], timeout: 15_000 });
  // rrweb sends a sample of the pointer up to half a second after it took it. Over a pin the pin tool redraws
  // meanwhile, the sample names a node gone from the page: that is the body too.
  const before = pointer().length;
  await page.mouse.move(box.x - 40, box.y + box.height / 2);
  // Past rrweb's 50 ms between samples, a sample over the pin waits for rrweb's next send.
  await page.waitForTimeout(120);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  // A change in the page makes the pin tool draw its pins again, as new nodes.
  await frame.evaluate(() => document.body.appendChild(document.createElement('i')));
  await expect.poll(() => pointer().slice(before).filter(data => data.source === 1)
    .flatMap(data => data.positions as { x: number }[]).length).toBeGreaterThanOrEqual(2);
  // Every node a pointer event names is one the recording itself holds: the snapshot's, or one a mutation added.
  const known = new Set<number>();
  const walk = (node: Node) => { known.add(node.id); (node.childNodes ?? []).forEach(walk); };
  walk(full.e.data.node as Node);
  for (const data of pointer()) if (data.source === 0) for (const add of (data.adds as { node: Node }[])) walk(add.node);
  for (const data of pointer()) {
    if (data.source === 2) expect(known.has(data.id as number), `click on ${data.id}`).toBe(true);
    if (data.source === 1) for (const position of data.positions as { id: number }[]) expect(known.has(position.id), `move over ${position.id}`).toBe(true);
  }
});

test('a Comment hidden before presenting never reaches visitors, and stays hidden for the next Presentation', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-abc12', 'Make the header darker'), comment('C-def34', 'Bigger buttons')] });
  await page.goto('/artifacts/?id=A-plans');
  const item = page.getByRole('region', { name: /Comments/ }).getByRole('listitem', { name: 'Comment 1' });
  // A live link shows this Version, so the person may choose before pressing Present.
  await item.getByRole('button', { name: 'Hide from visitors' }).click();
  await expect(item.getByRole('button', { name: 'Show to visitors' })).toBeVisible();
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect.poll(() => keyBatches(state).length).toBeGreaterThan(0);
  const first = keyBatches(state)[0].events;
  expect(first).toContainEqual(expect.objectContaining({ k: 'comment', id: 'C-def34', op: 'add' }));
  expect(JSON.stringify(state.batches)).not.toContain('C-abc12');
  await bar(page).getByRole('button', { name: 'Stop' }).click();
  await expect(bar(page)).toHaveCount(0);
  await expect(item.getByRole('button', { name: 'Show to visitors' })).toBeVisible();
});

test('leaving the Artifact while the server starts the Presentation stops it there and posts nothing', async ({ page }) => {
  let release = () => {};
  const state = await mockPresent(page, { name: 'Alex', hold: new Promise<void>(resolve => { release = resolve; }) });
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect(bar(page)).toContainText('Starting');
  await expect.poll(() => state.starts).toBe(1);
  await page.getByRole('button', { name: 'All Artifacts' }).click();
  await expect(bar(page)).toHaveCount(0);
  release();
  await expect.poll(() => state.stops).toBe(1);
  await page.waitForTimeout(KEEPALIVE_MS + 1_000);
  expect(state.batches).toEqual([]);
});

test('the tools in a frame inside the Version would stand down: only the dashboard\'s frame is presented', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  // The Version's page that frames another: the origin serves the inner page with the tools, as it serves any frame.
  await frame.evaluate(() => { location.href = 'deck.html'; });
  await expect.poll(() => keyBatches(state).some(batch => batch.events[0].k === 'meta' && batch.events[0].page === 'deck.html')).toBe(true);
  await expect.poll(() => page.frames().some(f => f.url().includes('/slide.html'))).toBe(true);
  const slide = page.frames().find(f => f.url().includes('/slide.html'))!;
  await expect.poll(() => slide.evaluate(() => document.readyState)).toBe('complete');
  expect(await slide.evaluate(() => [typeof (window as unknown as Record<string, unknown>).__imprintPresent,
    typeof (window as unknown as Record<string, unknown>).__imprintPin])).toEqual(['undefined', 'undefined']);
  // Nothing of Imprint's reaches the page that frames it, and the inner page's pin layer and recorder never start.
  await page.waitForTimeout(700);
  const got = await frame.evaluate(() => (window as unknown as { got: unknown[] }).got);
  expect(JSON.stringify(got)).not.toContain('"imprint"');
  expect(await slide.evaluate(() => document.querySelector('[data-imprint-pins], [data-imprint-present]'))).toBeNull();
});

test('the person hides a Comment from visitors and shows it again, and a visitor\'s Comment arriving live shows as a pin', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', comments: [comment('C-abc12', 'Make the header darker')] });
  await startPresenting(page, state);
  const item = page.getByRole('region', { name: /Comments/ }).getByRole('listitem', { name: 'Comment 1' });
  await item.getByRole('button', { name: 'Hide from visitors' }).click();
  await expect.poll(() => events(state).some(e => e.k === 'comment' && e.op === 'hide' && e.id === 'C-abc12')).toBe(true);
  expect(events(state).find(e => e.k === 'comment' && e.op === 'hide')).toEqual({ k: 'comment', id: 'C-abc12', op: 'hide', t: expect.any(Number) });
  await item.getByRole('button', { name: 'Show to visitors' }).click();
  await expect.poll(() => events(state).filter(e => e.k === 'comment' && e.op === 'add' && e.id === 'C-abc12').length).toBe(2);

  // The device stored a visitor's Comment and names it on the stream; the dashboard reads it with the Comments.
  const spot = { type: 'element', path: 'section:nth-of-type(1) > p:nth-of-type(2)', x: 0.2, y: 0.5 };
  state.comments = [...state.comments, comment('C-vis44', 'Is Pro yearly?', {
    author: { kind: 'visitor', name: 'Dana', link: LINK }, pin: spot, here: spot }) as ReturnType<typeof comment>];
  state.push({ type: 'comment', id: 'C-vis44' });
  await expect.poll(() => events(state).find(e => e.k === 'comment' && e.op === 'add' && e.id === 'C-vis44')).toMatchObject({
    pin: spot, label: '2', author: 'visitor', name: 'Dana', text: 'Is Pro yearly?',
  });
  await expect(page.getByRole('region', { name: /Comments/ }).getByRole('listitem', { name: 'Comment 2' })).toContainText('“Dana” (unverified)');
});

test('Stop posts the end, then stops, and the frame shows the Version alone again', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  await bar(page).getByRole('button', { name: 'Stop' }).click();
  await expect.poll(() => state.stops).toBe(1);
  expect(state.log.slice(-2)).toEqual(['end', 'stop']);
  expect(state.batches.at(-1)!.events.at(-1)).toEqual({ k: 'end', reason: 'stopped' });
  await expect(bar(page)).toHaveCount(0);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
  const posted = state.batches.length;
  await page.waitForTimeout(600);
  expect(state.batches.length).toBe(posted);
  await expect(page.getByRole('button', { name: 'Present', exact: true })).toBeVisible();
});

test('the end of the Presentation on the server leaves presenting mode with a notice', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  state.push({ type: 'end', reason: 'link-ended' });
  await expect(page.getByRole('status').filter({ hasText: 'ended with its link' })).toBeVisible();
  await expect(bar(page)).toHaveCount(0);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
  expect(state.stops).toBe(0);
});

test('a link the server cannot present says why and starts nothing', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex', refuse: true });
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('button', { name: 'Present', exact: true }).click();
  await expect(page.getByText('No relay connection announced the link')).toBeVisible();
  await expect(bar(page)).toHaveCount(0);
  expect(state.starts).toBe(1);
  await expect(page.locator('iframe')).toHaveAttribute('src', `${ORIGIN}/default/A-plans/p3/index.html?pin`);
});

test('the dashboard takes the bridge\'s messages only from the presented frame, only in their shapes, rebuilt', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  const frame = await startPresenting(page, state);
  const forged = (marker: string) => ({ imprint: 'present', v: 1, type: 'events',
    events: [{ type: 3, timestamp: Date.now(), data: { source: 2, type: 1, id: 1, x: 1, y: 1, marker } }] });
  // From the dashboard's own window, and from another frame of it.
  await page.evaluate((message) => window.postMessage(message, '*'), forged('from-the-dashboard'));
  await page.evaluate((message) => {
    const other = document.createElement('iframe');
    other.srcdoc = `<script>parent.postMessage(${JSON.stringify(message)}, '*')</script>`;
    document.body.appendChild(other);
  }, forged('from-another-frame'));
  // From the frame: without the presented folder's key (a site outside the Version opened there does not know it),
  // or with it, outside the documented shapes.
  const key = await frame.evaluate(() => /\/\.present-([A-Za-z0-9_-]+)\//.exec(location.pathname)![1]);
  for (const message of [
    forged('no-key'),
    { ...forged('wrong-key'), key: 'A'.repeat(22) },
    { ...forged('wrong-version'), v: 2, key },
    { ...forged('wrong-type'), key, events: [{ type: 9, timestamp: 1, data: { marker: 'wrong-type' } }] },
    { imprint: 'present', v: 1, key, type: 'snapshot', events: [{ type: 2, timestamp: 1, data: { marker: 'half-snapshot' } }] },
    { imprint: 'present', v: 1, key, type: 'where', heading: 'long-heading'.repeat(40) },
    { imprint: 'pin', v: 1, key, type: 'events', events: forged('other-protocol').events },
  ]) await frame.evaluate((sent) => parent.postMessage(sent, '*'), message);
  // A well-formed message from the frame is the page's, passed on rebuilt: only an event's type, data and time.
  await frame.evaluate((sent) => parent.postMessage(sent, '*'), {
    ...forged('from-the-frame'), key, events: [{ ...forged('from-the-frame').events[0], extra: 'dropped-field' }] });
  await expect.poll(() => rrJson(state)).toContain('from-the-frame');
  await page.waitForTimeout(500);
  const all = JSON.stringify(state.batches);
  for (const marker of ['from-the-dashboard', 'from-another-frame', 'no-key', 'wrong-key', 'wrong-version', 'wrong-type', 'half-snapshot',
    'long-heading', 'other-protocol', 'dropped-field']) expect(all, marker).not.toContain(marker);
  expect(keyBatches(state)).toHaveLength(1);
});

test('the simple dashboard shows the same Present button and presenter bar', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await startPresenting(page, state);
  for (const name of ['Callout', 'Highlight', 'Arrow', 'Chapter', 'Stop']) {
    await expect(bar(page).getByRole('button', { name })).toBeVisible();
  }
  await expect(bar(page).getByLabel('0 following')).toBeVisible();
});

test('Present in the Public links list presents that link', async ({ page }) => {
  const state = await mockPresent(page, { name: 'Alex' });
  await page.goto('/artifacts/?id=A-plans');
  await page.getByRole('toolbar', { name: 'Artifact' }).getByRole('button', { name: /^Share/ }).click();
  await page.getByRole('button', { name: /Public links/ }).click();
  await page.getByRole('dialog').getByRole('listitem', { name: 'Link to v3, live' }).getByRole('button', { name: 'Present' }).click();
  await expect(bar(page)).toContainText('Presenting v3');
  await expect.poll(() => state.starts).toBe(1);
});

test('the Presentation protocol reads only its documented shapes', () => {
  const meta = { type: 4, timestamp: 1, data: { href: 'x', width: 1, height: 1 } };
  const full = { type: 2, timestamp: 2, data: { node: {}, initialOffset: { left: 0, top: 0 } } };
  const key = 'k'.repeat(22);
  const read = (message: Record<string, unknown>) => readBridgeMessage({ imprint: 'present', v: 1, key, ...message }, key);
  expect(read({ type: 'ready', page: 'docs/about.html', version: 'default/A-plans/p3', extra: 1 }))
    .toStrictEqual({ type: 'ready', page: 'docs/about.html', version: 'default/A-plans/p3' });
  for (const page of ['', '../index.html', '/index.html', 'docs//a.html', '.present-x/a.html', 'a b.html', 'x'.repeat(513), 7]) {
    expect(read({ type: 'ready', page, version: 'default/A-plans/p3' })).toEqual({ type: 'ready', page: null, version: 'default/A-plans/p3' });
  }
  for (const version of [undefined, '', 'default/A-plans', 'default/A-plans/p3/x', 'a/b/c d', `default/A-plans/${'v'.repeat(129)}`]) {
    expect(read({ type: 'ready', page: 'index.html', version })).toEqual({ type: 'ready', page: 'index.html', version: null });
  }
  // The answer to the dashboard's hello carries its number; a ready with any other number is no message.
  expect(read({ type: 'ready', page: 'index.html', version: 'default/A-plans/p3', seq: 7 }))
    .toEqual({ type: 'ready', page: 'index.html', version: 'default/A-plans/p3', seq: 7 });
  for (const seq of [0, -1, 1.5, '7', Number.MAX_SAFE_INTEGER + 2, null]) expect(read({ type: 'ready', page: 'index.html', seq })).toBeNull();
  // Only with the Presentation's key: not without it, with another, or when the dashboard holds none.
  expect(readBridgeMessage({ imprint: 'present', v: 1, type: 'ready', page: 'index.html' }, key)).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, key: 'j'.repeat(22), type: 'ready', page: 'index.html' }, key)).toBeNull();
  expect(readBridgeMessage({ imprint: 'present', v: 1, key: '', type: 'ready', page: 'index.html' }, '')).toBeNull();
  expect(read({ type: 'snapshot', events: [meta, full] })).toEqual({ type: 'snapshot', events: [meta, full] });
  expect(read({ type: 'snapshot', events: [full, meta] })).toBeNull();
  expect(read({ type: 'events', events: [] })).toBeNull();
  expect(read({ type: 'events', events: [{ ...meta, data: [] }] })).toBeNull();
  expect(read({ type: 'events', events: [{ ...meta, timestamp: Number.NaN }] })).toBeNull();
  expect(read({ type: 'where', heading: 'Pricing' })).toEqual({ type: 'where', heading: 'Pricing' });
  expect(read({ type: 'where', heading: 'x'.repeat(201) })).toBeNull();
  // The person's place and pointer (ADR 0426): an element or a point, rebuilt; never a passage, nor a path past 2048.
  const spot = { type: 'element', path: 'section:nth-of-type(2) > h2:nth-of-type(1)', x: 0.5, y: 0.25 };
  expect(read({ type: 'place', spot: { ...spot, extra: 1 }, view: { x: 1, y: 2 } })).toStrictEqual({ type: 'place', spot });
  expect(read({ type: 'place', spot: { type: 'point', x: 0.1, y: 0.2 } })).toStrictEqual({ type: 'place', spot: { type: 'point', x: 0.1, y: 0.2 } });
  expect(read({ type: 'pointer', spot })).toStrictEqual({ type: 'pointer', spot });
  expect(read({ type: 'pointer', spot: null })).toStrictEqual({ type: 'pointer', spot: null });
  const long = Array.from({ length: 30 }, () => `${'a'.repeat(60)}:nth-of-type(1)`).join(' > ');
  expect(long.length).toBeGreaterThan(2048);
  for (const bad of [undefined, { type: 'passage', quote: 'Ten', prefix: '', suffix: '' }, { ...spot, x: 1.5 }, { ...spot, path: long },
    { ...spot, path: 'div > script' }]) {
    expect(read({ type: 'place', spot: bad })).toBeNull();
    expect(read({ type: 'pointer', spot: bad })).toBeNull();
  }
  expect(read({ type: 'eval', code: '1' })).toBeNull();
  expect(readStreamEvent({ type: 'visitors', count: 2 })).toEqual({ type: 'visitors', count: 2 });
  expect(readStreamEvent({ type: 'visitors', count: -1 })).toBeNull();
  expect(readStreamEvent({ type: 'comment', id: 'C-7k2pq', text: 'ignored' })).toEqual({ type: 'comment', id: 'C-7k2pq' });
  expect(readStreamEvent({ type: 'comment', id: '<img>' })).toBeNull();
  expect(readStreamEvent({ type: 'end', reason: 'link-ended' })).toEqual({ type: 'end', reason: 'link-ended' });
  expect(readStreamEvent({ type: 'end', reason: '<b>' })).toEqual({ type: 'end', reason: 'ended' });
  const view = `${ORIGIN}/default/A-plans/p3/site/index.html?pin`;
  expect(presentedView(view, key)).toBe(`${ORIGIN}/default/A-plans/p3/.present-${key}/site/index.html?pin`);
  expect(presentedView(view, 'short')).toBeNull();
  expect(presentedView('http://127.0.0.1:8421/short', key)).toBeNull();
  const origin = frameOrigin(view)!;
  expect(origin).toEqual({ base: `${ORIGIN}/default/A-plans/p3/`, root: `${ORIGIN}/`, token: TOKEN });
  expect(versionFolder(origin)).toBe('default/A-plans/p3');
  expect(withoutOrigin({ src: `${ORIGIN}/default/A-plans/p3/logo.png`, other: `${ORIGIN}/default/A-other/v1/x.png`, text: `my ${TOKEN}` }, origin))
    .toEqual({ src: `${STAND_IN_BASE}logo.png`, other: 'https://origin.imprint.invalid/default/A-other/v1/x.png', text: 'my token' });
  // While presenting, the presented folder's files are the Version's own.
  const presentedAt = presentedOrigin(view, key)!;
  expect(withoutOrigin({ href: `${ORIGIN}/default/A-plans/p3/.present-${key}/docs/about.html`, src: `${ORIGIN}/default/A-plans/p3/logo.svg` },
    presentedAt)).toEqual({ href: `${STAND_IN_BASE}docs/about.html`, src: `${STAND_IN_BASE}logo.svg` });
  expect(frameOrigin('http://127.0.0.1:8421/short')).toBeNull();
});

test('a session posts nothing before its first key batch, keeps the Presentation alive, and starts over after a failed post', async () => {
  let clock = 1_000_000;
  const sent: Batch[] = [];
  const later: (() => void)[] = [];
  let failing = false;
  let asked = 0;
  let ended = 0;
  const session = new PresentSession({
    name: 'Alex', version: 'p3', entry: 'index.html', origin: frameOrigin(`${ORIGIN}/default/A-plans/p3/index.html`)!,
    send: async (batch) => { if (failing) throw new Error('offline'); sent.push(batch); return sent.length > 20 ? 'ended' : 'ok'; },
    askSnapshot: () => { asked += 1; }, onEnded: () => { ended += 1; },
    now: () => clock, later: (run) => { later.push(run); },
  });
  const settle = () => new Promise(resolve => setTimeout(resolve, 0));
  const meta = { type: 4, timestamp: 1, data: { href: `${ORIGIN}/default/A-plans/p3/index.html`, width: 1, height: 1 } };
  const full = { type: 2, timestamp: 2, data: { node: {} } };
  const move = { type: 3, timestamp: 3, data: { source: 1 } };

  // Before the first key batch, the page's events help nobody; an Annotation waits for that batch.
  session.takeEvents([move]);
  session.addAnnotation({ id: 'a1', shape: 'highlight', pin: H1, to: null, text: '', t: 5, page: 'index.html' });
  session.showComments([{ id: 'C-abc12', pin: H1, label: '1', author: 'person', name: 'Alex', text: 'Darker' }]);
  session.tick();
  await settle();
  expect(sent).toEqual([]);
  // Idle, it posts an empty batch at least every few seconds.
  clock += KEEPALIVE_MS;
  session.tick();
  await settle();
  expect(sent).toEqual([{ key: false, events: [] }]);
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[1].key).toBe(true);
  expect(sent[1].events.map(e => e.k)).toEqual(['meta', 'rr', 'rr', 'annotation', 'comment']);
  // The stream carries an Annotation without the page it belongs to.
  expect(sent[1].events[3]).toEqual({ k: 'annotation', id: 'a1', op: 'add', shape: 'highlight', pin: H1, to: null, text: '', t: 5 });
  expect(JSON.stringify(sent[1])).toContain(`${STAND_IN_BASE}index.html`);
  session.takeEvents([move]);
  session.tick();
  await settle();
  expect(sent[2]).toEqual({ key: false, events: [{ k: 'rr', e: move }] });

  // A post that fails drops what waits and asks for a new snapshot a little later.
  failing = true;
  session.takeEvents([move]);
  session.tick();
  await settle();
  expect(later).toHaveLength(1);
  expect(asked).toBe(0);
  failing = false;
  later[0]();
  expect(asked).toBe(1);
  session.takeEvents([move]);
  session.tick();
  await settle();
  expect(sent).toHaveLength(3);
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[3].key).toBe(true);

  // Another page of the Version: its key batch names it and carries its own Annotations, and the entry page's
  // Comments stay with the entry page. What belongs to another page is not streamed.
  session.setWhere('Plans');
  session.setPage('docs/about.html');
  session.takeSnapshot([{ ...meta, data: { ...meta.data, href: `${ORIGIN}/default/A-plans/p3/docs/about.html` } }, full]);
  session.addAnnotation({ id: 'a2', shape: 'callout', pin: H1, to: null, text: 'Who we are', t: 6, page: 'docs/about.html' });
  session.removeAnnotation('a1');
  session.showComments([]);
  session.tick();
  await settle();
  expect(sent[4]).toEqual({ key: false, events: [{ k: 'where', heading: 'Plans', t: clock }] });
  // The last page's heading is not the new page's.
  expect(sent[5].events[0]).toEqual({ k: 'meta', name: 'Alex', version: 'p3', base: STAND_IN_BASE, page: 'docs/about.html' });
  expect(sent[5].events.map(e => e.k)).toEqual(['meta', 'rr', 'rr']);
  expect(sent[6].events).toEqual([{ k: 'annotation', id: 'a2', op: 'add', shape: 'callout', pin: H1, to: null, text: 'Who we are', t: 6 }]);
  expect(sent).toHaveLength(7);
  session.setPage('index.html');
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[7].events.map(e => e.k)).toEqual(['meta', 'rr', 'rr']);
  expect(sent[7].events[0]).toMatchObject({ page: 'index.html' });

  // Stop posts the end after what waits.
  session.startChapter('Pricing');
  await session.stop();
  expect(sent.at(-1)!.events.map(e => e.k)).toEqual(['chapter', 'end']);
  expect(session.live).toBe(false);
  expect(ended).toBe(0);
  expect(RETRY_MS).toBeGreaterThan(0);
});

test('a session posts the person\'s place and pointer as they come, and every key batch carries the latest on the page shown', async () => {
  let clock = 1_000;
  const sent: Batch[] = [];
  const session = new PresentSession({
    name: 'Alex', version: 'p3', entry: 'index.html', origin: frameOrigin(`${ORIGIN}/default/A-plans/p3/index.html`)!,
    send: async (batch) => { sent.push(batch); return 'ok'; }, askSnapshot: () => {}, onEnded: () => {}, now: () => clock,
  });
  const settle = () => new Promise(resolve => setTimeout(resolve, 0));
  const meta = { type: 4, timestamp: 1, data: { href: `${ORIGIN}/default/A-plans/p3/index.html`, width: 1, height: 1 } };
  const full = { type: 2, timestamp: 2, data: { node: {} } };
  const top = { type: 'element' as const, path: 'h1:nth-of-type(1)', x: 0.5, y: 0.1 };
  const over = { type: 'element' as const, path: 'section:nth-of-type(1) > p:nth-of-type(2)', x: 0.25, y: 0.5 };
  session.takeSnapshot([meta, full]);
  await settle();
  // A pointer already gone sends nothing; one that leaves sends null once.
  session.setPointer(null);
  session.setPlace(top);
  clock += 50;
  session.setPointer(over);
  session.tick();
  await settle();
  expect(sent[1].events).toEqual([{ k: 'place', page: 'index.html', spot: top, t: 1_000 },
    { k: 'pointer', at: { page: 'index.html', spot: over }, t: 1_050 }]);
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[2].events.slice(-2)).toEqual([{ k: 'place', page: 'index.html', spot: top, t: 1_000 },
    { k: 'pointer', at: { page: 'index.html', spot: over }, t: 1_050 }]);
  clock += 50;
  session.setPointer(null);
  session.setPointer(null);
  session.tick();
  await settle();
  expect(sent[3].events).toEqual([{ k: 'pointer', at: null, t: 1_100 }]);
  session.takeSnapshot([meta, full]);
  await settle();
  expect(sent[4].events.map(e => e.k)).toEqual(['meta', 'rr', 'rr', 'place']);
  // Another page: its key batch carries neither until its bridge says them.
  session.setPage('docs/about.html');
  session.takeSnapshot([{ ...meta, data: { ...meta.data, href: `${ORIGIN}/default/A-plans/p3/docs/about.html` } }, full]);
  await settle();
  expect(sent[5].events.map(e => e.k)).toEqual(['meta', 'rr', 'rr']);
  session.setPlace(over);
  session.tick();
  await settle();
  expect(sent[6].events).toEqual([{ k: 'place', page: 'docs/about.html', spot: over, t: 1_100 }]);
});

test('a session takes the origin\'s address and token out of every kind of event it posts', async () => {
  const sent: Batch[] = [];
  const key = 'k'.repeat(22);
  const session = new PresentSession({
    name: 'Alex', version: 'p3', entry: 'index.html', origin: presentedOrigin(`${ORIGIN}/default/A-plans/p3/index.html?pin`, key)!,
    send: async (batch) => { sent.push(batch); return 'ok'; }, askSnapshot: () => {}, onEnded: () => {},
  });
  const settle = () => new Promise(resolve => setTimeout(resolve, 0));
  const address = `${ORIGIN}/default/A-plans/p3/.present-${key}/index.html`;
  const leak = { type: 'passage' as const, quote: `Open ${address}`, prefix: `token ${TOKEN}`, suffix: `${ORIGIN}/` };
  session.setWhere(`Address ${address}`);
  session.addAnnotation({ id: 'a1', shape: 'callout', pin: leak, to: null, text: `See ${TOKEN}`, t: 1, page: 'index.html' });
  session.showComments([{ id: 'C-abc12', pin: leak, label: '1', author: 'person', name: 'Alex', text: `At ${address}` }]);
  session.startChapter(`About ${TOKEN}`);
  session.takeSnapshot([{ type: 4, timestamp: 1, data: { href: address, width: 1, height: 1 } }, { type: 2, timestamp: 2, data: { node: {} } }]);
  await settle();
  session.setWhere(`Now ${ORIGIN}/elsewhere`);
  session.addAnnotation({ id: 'a2', shape: 'arrow', pin: leak, to: leak, text: '', t: 2, page: 'index.html' });
  session.showComments([{ id: 'C-abc12', pin: leak, label: '1', author: 'person', name: 'Alex', text: `Moved to ${address}` }]);
  session.startChapter(`Then ${address}`);
  // A spot names no address, but whatever a page's own script put in one goes the same way.
  const named = { type: 'element' as const, path: `div:nth-of-type(1) ${address} ${TOKEN}`, x: 0.5, y: 0 };
  session.setPlace(named);
  session.setPointer(named);
  session.tick();
  await settle();
  session.takeSnapshot([{ type: 4, timestamp: 1, data: { href: address, width: 1, height: 1 } }, { type: 2, timestamp: 2, data: { node: {} } }]);
  await settle();
  expect(sent.map(batch => batch.events.map(e => e.k))).toEqual([
    ['meta', 'rr', 'rr', 'annotation', 'comment', 'chapter', 'where'], ['where', 'annotation', 'comment', 'chapter', 'place', 'pointer'],
    ['meta', 'rr', 'rr', 'annotation', 'annotation', 'comment', 'chapter', 'where', 'place', 'pointer']]);
  const all = JSON.stringify(sent);
  expect(all).not.toContain(TOKEN);
  expect(all).not.toContain('127.0.0.1:8421');
  expect(all).not.toContain('.present-');
  expect(sent[0].events.at(-1)).toMatchObject({ k: 'where', heading: `Address ${STAND_IN_BASE}index.html` });
});
