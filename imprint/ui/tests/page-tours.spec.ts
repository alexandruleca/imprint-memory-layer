import { test, expect, type Page, type Request } from '@playwright/test';
import { PAGES } from '../src/lib/pages';
import { TOURS, WELCOME, stepsIn } from '../src/lib/tours';
import { mockCatalog } from './command-catalog';
import { base } from './ui-fixtures';
import { slack } from './slack';

// Every page has a short tutorial (ADR 0183), and every step that is not
// marked optional points at a control the page always shows.

const card = (page: Page) => page.locator('[data-tour-card]');
const welcomed = (page: Page, seen: string[] = [WELCOME.id]) =>
  page.addInitScript((ids) => { if (!localStorage.getItem('imprint.tours.seen')) localStorage.setItem('imprint.tours.seen', JSON.stringify(ids)); }, seen);

test('every page of the dashboard has a tutorial, and no tutorial is for a page that does not exist', () => {
  expect(TOURS.map(tour => tour.page).sort()).toEqual(PAGES.map(page => page.href).sort());
  for (const tour of [WELCOME, ...TOURS]) {
    expect(new Set(TOURS.map(t => t.id)).size).toBe(TOURS.length);
    for (const simple of [true, false]) {
      const steps = stepsIn(tour, simple);
      expect(steps.length, `${tour.id} has steps in ${simple ? 'simple' : 'advanced'}`).toBeGreaterThan(0);
      expect(steps.length, `${tour.id} is short`).toBeLessThanOrEqual(6);
      // The first step never depends on data, so the tutorial can start.
      expect(steps[0].optional, `${tour.id} starts with a step that is always there`).toBeFalsy();
    }
  }
});

for (const mode of ['simple', 'advanced'] as const) {
  for (const tour of TOURS) {
    test(`${mode}: the steps of ${tour.id} point at controls of the page`, async ({ page }) => {
      await base(page, { mode, tutorials: false });
      // Empty, well-formed answers where a page reads fields of its answer.
      // The catch-all `{}` from base() makes /topics throw on data.topics.length
      // and /sources on scope.exclusions.length; without these the header vanishes
      // once the answer renders, so the check races the crash (T-ps0dz). The
      // stricter settle below also needs well-formed answers for pages that
      // stay on their loading skeleton when `{}` never becomes list data.
      await page.route('**/api/schedule**', route => route.fulfill({ json: { entries: [], total: 0, next: null } }));
      await page.route('**/api/core', route => route.fulfill({ json: { memories: [], budget: 3000, used: 0, kinds: ['preference'], max_text: 500 } }));
      await page.route('**/api/graph?**', route => route.fulfill({ json: { scope: 'root', center: '', nodes: [], edges: [] } }));
      await page.route('**/api/agents?**', route => route.fulfill({ json: { running: [], sessions: [], next: null, total: 0, clients: [] } }));
      await page.route('**/api/recordings', route => route.fulfill({ json: { recordings: [], default_project: '' } }));
      await page.route('**/api/topics?**', route => route.fulfill({
        json: { topics: [], total: 0, matched: 0, topic_count: 0, offset: 0, limit: 50, sort: 'count' },
      }));
      await page.route('**/api/workspace/roots?**', route => route.fulfill({
        json: { workspace: 'default', roots: [], exclusions: [] },
      }));
      await page.route('**/api/chat/sessions', route => route.fulfill({ json: { sessions: [] } }));
      await page.route('**/api/organize', route => route.fulfill({
        json: { workspace: 'default', proposals: [], profiles: [], last_run: null },
      }));
      await page.route('**/api/queue**', route => route.fulfill({ json: { active: null, queued: [], recent: [] } }));
      await mockCatalog(page);
      const pageErrors: string[] = [];
      page.on('pageerror', error => pageErrors.push(error.message));
      const noPageErrors = () => expect(pageErrors, pageErrors.join('\n') || 'uncaught page error').toEqual([]);
      // Each path the page has asked for, and whether its first answer is in;
      // when a path was last asked or answered for the first time. Polls ask
      // again for paths already answered, so they do not keep the page unsettled.
      const answered = new Map<string, boolean>();
      let firstsSince = Date.now();
      const path = (request: Request) => new URL(request.url()).pathname;
      page.on('request', request => {
        if (!answered.has(path(request))) { answered.set(path(request), false); firstsSince = Date.now(); }
      });
      const answer = (request: Request) => {
        if (answered.get(path(request)) === false) { answered.set(path(request), true); firstsSince = Date.now(); }
      };
      page.on('requestfinished', answer);
      page.on('requestfailed', answer);
      await page.goto(`${tour.page}/`.replace('//', '/'));
      // Check the steps only once the page's first answers have rendered. Pages
      // without a skeleton in their static HTML (/sync, /search, /voice) show
      // their targets before they hydrate, networkidle can fire before hydration
      // and never again, and polling pages are never idle for long. So wait for
      // the page to have asked the API (it has hydrated), for a first answer to
      // every path it asked, and for half a second with no path new to it. A
      // page that throws on its answer then fails here via pageerror, every run.
      // On a busy host a page's lazy chunks (the companion on /voice) can take
      // seconds to arrive, longer than an expect's default wait.
      const settled = () => [...answered.keys()].some(p => p.startsWith('/api/'))
        && [...answered.values()].every(Boolean) && Date.now() - firstsSince >= 500;
      await expect.poll(settled, {
        message: 'the page asks for its data and every first answer is in', timeout: slack(15_000),
      }).toBe(true);
      await expect(page.locator('[data-slot="skeleton"]')).toHaveCount(0);
      noPageErrors();
      for (const step of stepsIn(tour, mode === 'simple')) {
        if (!step.target || step.optional) continue;
        await expect(page.locator(`[data-tour="${step.target}"]`).first(), `${step.title}: ${step.target}`).toBeVisible();
      }
      // An error thrown while the steps were checked fails the test too.
      noPageErrors();
    });
  }
}

test("a page's tutorial starts on the first visit, steps through its controls and is not shown again", async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: true });
  await welcomed(page);
  await page.route('**/api/schedule**', route => route.fulfill({ json: { entries: [], total: 0, next: null } }));
  await page.goto('/reminders/');
  await expect(card(page).getByRole('heading', { name: 'Set a reminder' })).toBeVisible();
  await expect(card(page)).toContainText('a question for Istaryo to answer later');
  await expect(card(page)).not.toContainText('scheduled job');
  // The step sits by the button it describes.
  const button = (await page.getByRole('button', { name: 'New' }).boundingBox())!;
  await expect.poll(async () => Math.abs((await card(page).boundingBox())!.y - (button.y + button.height))).toBeLessThan(40);
  await card(page).getByRole('button', { name: 'Next' }).click();
  await expect(card(page).getByRole('heading', { name: 'Upcoming' })).toBeVisible();
  await card(page).getByRole('button', { name: 'Done' }).click();
  await expect(card(page)).toHaveCount(0);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem('imprint.tours.seen')!))).toEqual([WELCOME.id, '/reminders']);

  await page.reload();
  await expect(page.getByRole('button', { name: 'New' })).toBeVisible();
  await page.waitForTimeout(800);
  await expect(card(page)).toHaveCount(0);

  // The help menu shows it again.
  await page.getByRole('button', { name: 'Help and tutorials' }).click();
  await page.getByRole('menuitem', { name: 'Show me around Reminders' }).click();
  await expect(card(page).getByRole('heading', { name: 'Set a reminder' })).toBeVisible();
});

test('the advanced dashboard has its own steps for the same page', async ({ page }) => {
  await base(page, { mode: 'advanced', tutorials: true });
  await welcomed(page);
  await page.route('**/api/schedule**', route => route.fulfill({ json: { entries: [], total: 0, next: null } }));
  await page.goto('/reminders/');
  await expect(card(page)).toContainText('a scheduled job such as re-indexing a folder');
});

test('moving to another page ends a tutorial without marking it seen, and the next page shows its own', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: true });
  await welcomed(page);
  await page.goto('/search/');
  await expect(card(page).getByRole('heading', { name: 'Search your memory' })).toBeVisible();
  await page.getByRole('navigation', { name: 'Imprint pages' }).getByRole('link', { name: 'Library' }).click();
  await expect(card(page).getByRole('heading', { name: 'Library' })).toBeVisible();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem('imprint.tours.seen')!))).toEqual([WELCOME.id]);
  // Skipped here, the search tutorial still waits for the next visit there.
  await card(page).getByRole('button', { name: 'Skip', exact: true }).click();
  await page.getByRole('navigation', { name: 'Imprint pages' }).getByRole('link', { name: 'Search' }).click();
  await expect(card(page).getByRole('heading', { name: 'Search your memory' })).toBeVisible();
});

test('a step whose control is not on the page is left out', async ({ page }) => {
  await base(page, { mode: 'simple', tutorials: true });
  await welcomed(page);
  await page.goto('/chat/');
  // A new chat has no "Continue with Echo" yet: two steps, not three.
  await expect(card(page).getByRole('heading', { name: 'Ask about anything you added' })).toBeVisible();
  await expect(card(page)).toContainText('1 of 2');
});
