import { test, expect } from '@playwright/test';
import { base, mockUi } from './ui-fixtures';
import { slack } from './slack';
import { FOLDER, SANDBOX, marksAt, mockDemo, playerOf, ready, replayOf, twoPages } from './demo-fixtures';

// A Demo (ADR 0419) on the dashboard: its frame shows Imprint's player, which
// replays the recorded Presentation with play, pause, a timeline and Chapters,
// and draws the person's Annotations and the Comments at their moments. The
// origin and the recording are demo-fixtures.ts's.

test.beforeEach(async ({ page }) => {
  await base(page);
  await mockUi(page, { mode: 'advanced', tutorials: false });
});

test('a Demo shows in its own frame with the player, the presented page and its files', async ({ page }) => {
  const served = await mockDemo(page);
  await page.goto('/artifacts/?id=A-demo1');
  await expect(page.getByRole('heading', { name: 'Launch walkthrough' })).toBeVisible();
  await expect(page.getByText('Demo', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Launch plan, v2' })).toHaveAttribute('href', '/artifacts/?id=A-plan1&v=p2');
  // The player's frame keeps the origin's own origin and asks for no pin tool; Comments go on the whole Demo.
  const iframe = page.locator('iframe');
  await expect(iframe).toHaveAttribute('src', `${FOLDER}demo.json?view`);
  await expect(iframe).toHaveAttribute('sandbox', `${SANDBOX} allow-same-origin`);
  await expect(page.getByRole('button', { name: 'Comment', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'On the whole Artifact' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Compare' })).toHaveCount(0);

  const frame = await ready(page);
  expect(await frame.evaluate(() => origin)).toBe('http://127.0.0.1:8421');
  const player = playerOf(page);
  const replay = replayOf(page);
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:03');
  await expect(replay.locator('#status')).toHaveText('Status: draft');
  // The presented Version's style and picture, from beside the player.
  await expect.poll(() => replay.locator('h1').evaluate(h1 => getComputedStyle(h1).color)).toBe('rgb(154, 52, 18)');
  await expect.poll(() => replay.locator('img').evaluate(img => (img as HTMLImageElement).naturalWidth)).toBe(48);
  expect(served).toEqual(expect.arrayContaining(['/tok/default/A-demo1/d1/presented/style.css',
    '/tok/default/A-demo1/d1/presented/img/dot.png', '/tok/default/A-demo1/d1/events.jsonl']));
  // A sampled canvas shows its picture though nothing recorded runs in the replay's frame.
  await expect.poll(() => replay.locator('canvas').evaluate(canvas => {
    const box = canvas.getBoundingClientRect();
    return [Math.round(box.width), Math.round(box.height), getComputedStyle(canvas).backgroundImage.startsWith('url("data:image/')];
  })).toEqual([160, 80, true]);
  await expect(player.locator('.demo-cursor-name')).toHaveText('Alex');
  expect(await marksAt(frame)).toEqual([]);
});

test('play runs the recording, pause holds it, and the timeline moves through it', async ({ page }) => {
  await mockDemo(page);
  await page.goto('/artifacts/?id=A-demo1');
  const frame = await ready(page);
  const player = playerOf(page);
  const replay = replayOf(page);

  await player.getByRole('button', { name: 'Play' }).click();
  await expect(player.getByRole('button', { name: 'Pause' })).toBeVisible();
  await expect(replay.locator('#status')).toHaveText('Status: ready to launch', { timeout: 5000 });
  await player.getByRole('button', { name: 'Pause' }).click();
  await expect(player.getByRole('button', { name: 'Play' })).toBeVisible();
  const held = await frame.evaluate(() => (window as unknown as { __imprintDemo: { now(): number } }).__imprintDemo.now());
  await page.waitForTimeout(600);
  expect(await frame.evaluate(() => (window as unknown as { __imprintDemo: { now(): number } }).__imprintDemo.now())).toBe(held);

  // Scrubbing back before the change shows the page as it was, and forward again as it became.
  const timeline = player.getByRole('slider', { name: 'Timeline' });
  const picture = () => replay.locator('canvas').evaluate(canvas => getComputedStyle(canvas).backgroundImage);
  await timeline.fill('500');
  await expect(replay.locator('#status')).toHaveText('Status: draft');
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:03');
  await expect.poll(() => marksAt(frame)).toEqual([]);
  await expect.poll(picture).toMatch(/^url\("data:image\//);
  const before = await picture();
  await timeline.fill('1700');
  await expect(replay.locator('#status')).toHaveText('Status: ready to launch');
  await expect(player.locator('.demo-time')).toHaveText('0:01 / 0:03');
  // The person's callout since 0.6 s and the visitor's Comment since 1.6 s, where they pinned them.
  await expect.poll(() => marksAt(frame)).toEqual(['a1', 'C-7k2pq']);
  const callout = player.locator('[data-annotation="a1"]');
  await expect(callout).toHaveAttribute('data-shape', 'callout');
  await expect(callout).toContainText('Our launch');
  const comment = player.locator('[data-comment="C-7k2pq"]');
  await expect(comment).toHaveAttribute('data-author', 'visitor');
  await expect(comment).toContainText('Dana (visitor)');
  await expect(comment).toContainText('Is Monday firm?');
  // The player draws every mark anew as the page's pictures and styles settle after the jump,
  // so their boxes are read in one pass in its frame, again until all are there and in place.
  const boxes = () => frame.evaluate(() => {
    const box = (selector: string) => {
      const node = document.querySelector(selector);
      if (!node) return null;
      const { y, width, height } = node.getBoundingClientRect();
      return { y, width, height };
    };
    return { said: box('[data-annotation="a1"] .demo-callout-text'), heading: box('[data-annotation="a1"]'),
      pinned: box('[data-comment="C-7k2pq"]') };
  });
  await expect(async () => {
    const { said, heading, pinned } = await boxes();
    expect(said, 'the callout text').not.toBeNull();
    expect(heading, 'the callout').not.toBeNull();
    expect(pinned, 'the Comment').not.toBeNull();
    // Its text reads on one line, not a letter a line in its point's box of no width.
    expect(said!.width).toBeGreaterThan(said!.height * 2);
    // Each at its spot: the Comment on the status line, below the heading the callout points at.
    expect(pinned!.y).toBeGreaterThan(heading!.y);
  }).toPass({ timeout: slack(5_000) });
  // The canvas's picture is the one sampled at 1.5 s.
  await expect.poll(picture).not.toBe(before);
  await timeline.fill('1200');
  await expect.poll(() => marksAt(frame)).toEqual(['a1']);
});

test('Chapters jump to their moments with the marks shown then', async ({ page }) => {
  await mockDemo(page);
  await page.goto('/artifacts/?id=A-demo1');
  const frame = await ready(page);
  const player = playerOf(page);
  const chapters = player.getByRole('navigation', { name: 'Chapters' });
  await expect(chapters.getByRole('button')).toHaveText(['0:00Overview', '0:01Status', '0:02Risks']);
  await expect(chapters.getByRole('button', { name: /Overview/ })).toHaveAttribute('aria-current', 'true');

  await chapters.getByRole('button', { name: /Risks/ }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:02 / 0:03');
  await expect(chapters.getByRole('button', { name: /Risks/ })).toHaveAttribute('aria-current', 'true');
  await expect(chapters.getByRole('button', { name: /Overview/ })).not.toHaveAttribute('aria-current', 'true');
  // The page was scrolled down to its risks at 2.4 s: the marks whose spots left the view are not drawn.
  await expect.poll(() => replayOf(page).locator('html').evaluate(html => html.ownerDocument.scrollingElement!.scrollTop))
    .toBeGreaterThan(300);
  await expect.poll(() => marksAt(frame)).toEqual([]);
  // Just before, the callout was taken away (2 s), the highlight and the arrow had come, the Comment stayed.
  await player.getByRole('slider', { name: 'Timeline' }).fill('2100');
  await expect(chapters.getByRole('button', { name: /Status/ })).toHaveAttribute('aria-current', 'true');
  await expect.poll(() => marksAt(frame)).toEqual(['a2', 'a3', 'C-7k2pq']);
  await expect(player.locator('[data-annotation="a2"]')).toHaveAttribute('data-shape', 'highlight');
  await expect(player.locator('[data-annotation="a2"]')).toContainText('Dates');
  await expect(player.locator('[data-annotation="a3"]')).toHaveAttribute('data-shape', 'arrow');

  await chapters.getByRole('button', { name: /Status/ }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:01 / 0:03');
  await expect.poll(() => marksAt(frame)).toEqual(['a1']);
  await chapters.getByRole('button', { name: /Overview/ }).click();
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:03');
  await expect.poll(() => marksAt(frame)).toEqual([]);
  await expect(replayOf(page).locator('#status')).toHaveText('Status: draft');
});

test('a thumbnail sees the first frame without the controls', async ({ page }) => {
  await mockDemo(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`${FOLDER}demo.json?view&still`);
  await expect(page.locator('html')).toHaveAttribute('data-ready', '');
  await expect(page.locator('.demo-controls')).toBeHidden();
  await expect(page.locator('.replayer-mouse')).toBeHidden();
  await expect(page.frameLocator('.replayer-wrapper iframe').locator('h1')).toHaveText('Launch plan');
});

test('a Demo of several pages replays each, with the marks of the page shown', async ({ page }) => {
  const served = await mockDemo(page, twoPages());
  await page.goto('/artifacts/?id=A-demo1');
  const frame = await ready(page);
  const player = playerOf(page);
  const replay = replayOf(page);
  const chapters = player.getByRole('navigation', { name: 'Chapters' });
  await expect(chapters.getByRole('button')).toHaveText(['0:00Overview', '0:01Status', '0:02Risks', '0:04Pricing']);
  await expect(player.locator('.demo-time')).toHaveText('0:00 / 0:05');

  // The second page from its key batch on: its own heading and files, and none of the first page's marks.
  await chapters.getByRole('button', { name: /Pricing/ }).click();
  await expect(replay.locator('h1')).toHaveText('Pricing');
  await expect(replay.locator('#plan')).toHaveText('Teams: 12 a seat');
  await expect.poll(() => replay.locator('h1').evaluate(h1 => getComputedStyle(h1).color)).toBe('rgb(154, 52, 18)');
  await expect.poll(() => replay.locator('img').evaluate(img => (img as HTMLImageElement).naturalWidth)).toBe(48);
  await expect.poll(() => marksAt(frame)).toEqual([]);
  // Its own callout, from its moment.
  const timeline = player.getByRole('slider', { name: 'Timeline' });
  await timeline.fill('4500');
  await expect.poll(() => marksAt(frame)).toEqual(['b1']);
  await expect(player.locator('[data-annotation="b1"]')).toContainText('New price');
  await timeline.fill('4900');
  await expect(replay.locator('#plan')).toHaveText('Teams: 10 a seat');
  await expect.poll(() => marksAt(frame)).toEqual(['b1']);

  // Back on the first page, as it was then.
  await timeline.fill('1700');
  await expect(replay.locator('h1')).toHaveText('Launch plan');
  await expect(replay.locator('#status')).toHaveText('Status: ready to launch');
  await expect.poll(() => marksAt(frame)).toEqual(['a1', 'C-7k2pq']);
  expect(served.filter(path => path.includes('/presented/'))).toEqual(expect.arrayContaining([
    '/tok/default/A-demo1/d1/presented/style.css', '/tok/default/A-demo1/d1/presented/img/dot.png']));
});
