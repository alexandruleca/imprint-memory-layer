import { test, expect, type Page, type Route } from '@playwright/test';
import { NOTES, NOW, NotesApi, openNotes, stored } from './notes-fixtures';

test.use({ locale: 'en-GB', timezoneId: 'Europe/Bucharest' });

const list = (page: Page) => page.getByRole('navigation', { name: 'Notes', exact: true });
const row = (page: Page, name: string | RegExp) => list(page).getByRole('button', { name });
const text = (page: Page) => page.getByRole('textbox', { name: 'Note', exact: true });
const title = (page: Page) => page.getByRole('textbox', { name: 'Title' });
const saved = (page: Page) => page.getByTestId('note-saved');
const bar = (page: Page) => page.getByRole('group', { name: 'This note' });
/** The open note's own line about who took it. */
const taken = (page: Page) => page.locator('main p').getByText('Taken by Echo', { exact: true }).filter({ visible: true });
const withEcho = () => [...NOTES(), stored({ id: 'cement', title: 'Cement and the mixer', titled_by: 'model', made_by: 'echo', project: 'woodshop',
  body: 'Buy two bags of cement and ask Dan for the mixer on Saturday.', edited_at: NOW.getTime() / 1000 - 600 })];
const noteId = expect.stringMatching(/^[0-9a-f]{32}$/);
/** Nothing is waiting to be saved any more. */
const settle = async (page: Page) => { await page.clock.runFor(1000); await expect(saved(page)).toBeVisible(); };
/** Whether closing or reloading the page now asks the person first. */
const asks = (page: Page) => page.evaluate(() => !window.dispatchEvent(new Event('beforeunload', { cancelable: true })));
/** The page in the desktop app, whose preload script says what the app can do. */
const desktop = (page: Page, can = {}) => page.addInitScript(can => Object.assign(window, {
  electronAPI: { isElectron: true, platform: 'win32', close() {}, quit() {}, minimize() {}, maximize() {}, ...can },
}), can);
/** Holds the answers for `path` back; the result lets them go. */
const hold = (api: NotesApi, path: RegExp) => {
  let go = () => {};
  api.hold = { path, until: new Promise(resolve => { go = resolve; }) };
  return () => { api.hold = null; go(); };
};

test.describe('writing', () => {
  test('the last edited note is open, and typing saves only what changed', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(list(page).getByRole('heading')).toHaveText(['Today', 'Yesterday', 'Last month']);
    await expect(row(page, /Tour of the workshop/)).toHaveAttribute('aria-current', 'true');
    await expect(title(page)).toHaveValue('Tour of the workshop');
    await expect(saved(page)).toHaveText('Saved today at 16:18. Agents can read your notes, not change them.');
    expect(new URL(page.url()).searchParams.get('note')).toBe('tour');

    await text(page).press('Control+End');
    await text(page).pressSequentially(' Bye.');
    await expect(bar(page)).toContainText('Saving…');
    await settle(page);
    expect(api.saves).toEqual([{ revision: 4, body: expect.stringMatching(/finishing room\. Bye\.$/) }]);
    expect(api.get('tour').title).toBe('Tour of the workshop');
  });

  test('a new note is made by its first word, gets its address, and is named once it is left', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await page.getByRole('button', { name: 'New note' }).click();
    await expect(text(page)).toBeFocused();
    await expect(row(page, 'New note Nothing written yet')).toBeVisible();
    await page.clock.runFor(10_000);
    expect(api.saves).toEqual([]);

    await text(page).pressSequentially('buy oil for the saw');
    await expect(row(page, /buy oil for the saw/)).toHaveAttribute('aria-current', 'true');
    await settle(page);
    expect(api.saves).toEqual([{ id: noteId, title: '', body: 'buy oil for the saw' }]);
    await expect(list(page).getByRole('button', { name: /buy oil/ })).toHaveCount(1);
    await expect.poll(() => new URL(page.url()).searchParams.get('note')).toBe(api.saves[0].id);

    await row(page, /Van service/).click();
    await expect(title(page)).toHaveValue('Van service in January');
    await expect.poll(() => api.saves.at(-1)).toEqual({ revision: 1, done: true });
  });

  test('a title by the local model appears, says so, and a title typed over it stays', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await row(page, /Van service/).click();
    await expect(page.getByText('Title by Istaryo. Type your own and it stays.')).toBeVisible();

    await page.getByRole('button', { name: 'New note' }).click();
    await text(page).pressSequentially('the band saw needs oil');
    await settle(page);
    // The model writes the title without a new revision, while the person goes on typing.
    const made = api.notes.at(-1)!;
    Object.assign(made, { title: 'Oil for the band saw', titled_by: 'model' });
    await text(page).pressSequentially(' and a belt');
    await settle(page);
    await expect(title(page)).toHaveValue('Oil for the band saw');
    expect(made).toMatchObject({ title: 'Oil for the band saw', titled_by: 'model', body: 'the band saw needs oil and a belt' });

    await title(page).fill('Saw');
    await expect(page.getByText('Title by Istaryo.')).toHaveCount(0);
    await settle(page);
    expect(api.saves.at(-1)).toEqual({ revision: 2, title: 'Saw' });
  });

  test('what another window wrote is shown, and words written in both are both kept', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    api.change('tour', { body: 'Written on the laptop.' });
    await page.clock.runFor(6000);
    await expect(text(page)).toHaveValue('Written on the laptop.');

    api.change('tour', { body: 'Written on the laptop again.' });
    await text(page).fill('Written here.');
    await settle(page);
    expect(api.get('tour').body).toBe('Written here.');
    expect(api.saves.at(-1)).toEqual({ revision: 6, body: 'Written here.', keep: true });
    await expect(page.getByText('This note was also changed in another window or on another device.')).toBeVisible();
    await page.getByRole('button', { name: 'See it' }).click();
    await expect(page.getByTestId('note-version')).toHaveText('Written on the laptop again.');
    await expect(page.getByRole('complementary', { name: 'Versions' }).getByRole('button', { name: /From another window or device/ })).toBeVisible();
  });

  test('another window’s title does not touch the text being written', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    api.change('tour', { title: 'Tour on Friday' });
    await text(page).fill('Only the text.');
    await settle(page);
    expect(api.get('tour')).toMatchObject({ title: 'Tour on Friday', body: 'Only the text.' });
    expect(api.saves.at(-1)).not.toHaveProperty('keep');
    await expect(title(page)).toHaveValue('Tour on Friday');
    await expect(page.getByText('also changed in another window')).toHaveCount(0);
  });

  test('words that cannot be saved stay, across notes and pages, and are saved once the server answers', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    api.fail = { method: 'PATCH', path: /tour/, with: 'down' };
    await text(page).fill('Not lost.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. Istaryo could not be reached.');
    await row(page, /Van service/).click();
    await expect(title(page)).toHaveValue('Van service in January');
    await page.getByRole('link', { name: 'Search', exact: true }).first().click();
    await expect(page).toHaveURL(/search/);
    await page.goBack();
    await row(page, /Tour of the workshop/).click();
    await expect(text(page)).toHaveValue('Not lost.');
    api.fail = null;
    await page.clock.runFor(6000);
    await expect(saved(page)).toBeVisible();
    expect(api.get('tour').body).toBe('Not lost.');
  });

  test('a refusal is shown with a way to try again', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    api.fail = { method: 'PATCH', path: /tour/, with: 400, error: 'A note has at most 500,000 characters' };
    await text(page).fill('Too long, it says.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. A note has at most 500,000 characters');
    const tries = api.saves.length;
    await page.clock.runFor(20_000);
    expect(api.saves.length).toBe(tries);
    api.fail = null;
    await bar(page).getByRole('button', { name: 'Try again' }).click();
    await expect(saved(page)).toBeVisible();
    expect(api.get('tour').body).toBe('Too long, it says.');
  });

  test('closing the page right after a word saves it, by a request that outlives the page', async ({ page }) => {
    const api = new NotesApi();
    await page.addInitScript(() => {
      const sent: boolean[] = [], { fetch } = window;
      Object.assign(window, { sent });
      window.fetch = (input, init) => { if (init?.method === 'PATCH') sent.push(!!init.keepalive); return fetch(input, init); };
    });
    await openNotes(page, api);
    await text(page).fill('Last words.');
    expect(api.saves).toEqual([]);
    // Playwright sees no request of a page that is gone, so the page is only told that it goes.
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')));
    await expect.poll(() => api.get('tour').body).toBe('Last words.');
    expect(api.saves).toEqual([{ revision: 4, body: 'Last words.', done: true }]);
    expect(await page.evaluate(() => (window as unknown as { sent: boolean[] }).sent)).toEqual([true]);
  });

  test('the browser asks before words are lost, and only then', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await text(page).fill('Short words are sent on.');
    expect(await asks(page)).toBe(false);
    api.fail = { method: 'PATCH', path: /tour/, with: 'down' };
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    expect(await asks(page)).toBe(true);
    api.fail = null;
    await page.clock.runFor(6000);
    await expect(saved(page)).toBeVisible();
    expect(await asks(page)).toBe(false);
    await text(page).fill('long '.repeat(20_000));
    expect(await asks(page)).toBe(true);
  });

  test('words of a note that was left are still asked about, and saved, on another page', async ({ page }) => {
    const api = new NotesApi();
    // The desktop app turns the page's wish to stay into a question of its own.
    await desktop(page, { asksBeforeLeaving: true });
    await openNotes(page, api);
    api.fail = { method: 'PATCH', path: /tour/, with: 'down' };
    await text(page).fill('An hour of writing.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    await page.getByRole('link', { name: 'Search', exact: true }).first().click();
    await expect(page).toHaveURL(/search/);
    await expect(text(page)).toHaveCount(0);
    expect(await asks(page)).toBe(true);
    api.fail = null;
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')));
    await expect.poll(() => api.get('tour').body).toBe('An hour of writing.');
    await expect.poll(() => asks(page)).toBe(false);
  });

  test('a desktop app from before the Notes page is not held open, which it could not even quit from', async ({ page }) => {
    const api = new NotesApi();
    await desktop(page);
    await openNotes(page, api);
    api.fail = { method: 'PATCH', path: /tour/, with: 'down' };
    await text(page).fill('An hour of writing.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    expect(await asks(page)).toBe(false);
  });

  test('a note opened again while leaving it was still saving is looked after as before', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    const go = hold(api, /^\/tour/);
    await text(page).fill('First words.');
    await row(page, /Van service/).click();
    await expect(title(page)).toHaveValue('Van service in January');
    await row(page, /Tour of the workshop/).click();
    await expect(text(page)).toHaveValue('First words.');
    go();
    await settle(page);
    api.fail = { method: 'PATCH', path: /tour/, with: 'down' };
    await text(page).fill('More words.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    expect(await asks(page)).toBe(true);
    await row(page, /Van service/).click();
    await expect(title(page)).toHaveValue('Van service in January');
    await row(page, /Tour of the workshop/).click();
    await expect(text(page)).toHaveValue('More words.');
  });

  test('a save the server broke off is tried again by itself', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    api.fail = { method: 'PATCH', path: /tour/, with: 500, error: 'The database is locked' };
    await text(page).fill('Saved in the end.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. The database is locked');
    api.fail = null;
    await page.clock.runFor(6000);
    await expect(saved(page)).toBeVisible();
    expect(api.get('tour').body).toBe('Saved in the end.');
  });

  test('taking back the words that could not be saved leaves nothing to say', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    const { body } = api.get('tour');
    api.fail = { method: 'PATCH', path: /tour/, with: 400, error: 'A note has at most 500,000 characters' };
    await text(page).fill('Too long, it says.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    await text(page).fill(body);
    await expect(saved(page)).toBeVisible();
    await expect(bar(page).getByRole('alert')).toHaveCount(0);

    // Taken back while the refusal was still on its way.
    const go = hold(api, /^\/tour/), refused = page.waitForResponse(answer => answer.status() === 400);
    await text(page).fill('Too long, it says.');
    await page.clock.runFor(1000);
    await text(page).fill(body);
    go();
    await refused;
    await expect(saved(page)).toBeVisible();
    await expect(bar(page).getByRole('alert')).toHaveCount(0);
    expect(await asks(page)).toBe(false);
  });

  test('a new note that could not be saved stays in the list, says why, and opens first when the person comes back', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    api.fail = { method: 'POST', path: /^$/, with: 400, error: 'A note has at most 500,000 characters' };
    await page.getByRole('button', { name: 'New note' }).click();
    await text(page).fill('Far too long');
    await page.clock.runFor(1000);
    const why = bar(page).getByRole('alert');
    await expect(why).toHaveText('Not saved. A note has at most 500,000 characters');
    await row(page, /Van service/).click();
    await expect(title(page)).toHaveValue('Van service in January');
    await expect(row(page, /Far too long/)).toContainText('Not saved');
    await row(page, /Far too long/).click();
    await expect(text(page)).toHaveValue('Far too long');
    await expect(why).toBeVisible();

    await page.getByRole('link', { name: 'Search', exact: true }).first().click();
    await expect(page).toHaveURL(/search/);
    await page.getByRole('link', { name: 'Notes', exact: true }).first().click();
    await expect(text(page)).toHaveValue('Far too long');
    await expect(why).toBeVisible();
    api.fail = null;
    await bar(page).getByRole('button', { name: 'Try again' }).click();
    await expect(saved(page)).toBeVisible();
    await expect(row(page, /Far too long/)).toHaveCount(1);
    await expect(row(page, /Far too long/)).not.toContainText('Not saved');
  });

  test('the note whose words are not saved opens first, not the one edited last', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await row(page, /Van service/).click();
    api.fail = { method: 'PATCH', path: /service/, with: 400, error: 'A note has at most 500,000 characters' };
    await text(page).fill('Far too long');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    await row(page, /Tour of the workshop/).click();
    await expect(text(page)).toHaveValue(/band saw/);
    await expect(row(page, /Van service/)).toContainText('Not saved');
    await page.getByRole('link', { name: 'Search', exact: true }).first().click();
    await expect(page).toHaveURL(/search/);
    await page.getByRole('link', { name: 'Notes', exact: true }).first().click();
    await expect(text(page)).toHaveValue('Far too long');
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. A note has at most 500,000 characters');
  });

  test('a new note is not made again and again when the server stores it and then breaks', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    const tries = () => api.calls.filter(call => call === 'POST ').length;
    api.fail = { method: 'POST', path: /^$/, with: 500, error: 'The database is locked' };
    await page.getByRole('button', { name: 'New note' }).click();
    await text(page).fill('Once is enough.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. The database is locked');
    await page.clock.runFor(30_000);
    expect(tries()).toBe(1);

    // Without any answer it was hardly stored: that is tried again.
    api.fail = { method: 'POST', path: /^$/, with: 'down' };
    await bar(page).getByRole('button', { name: 'Try again' }).click();
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. Istaryo could not be reached.');
    api.fail = null;
    await page.clock.runFor(6000);
    await expect(saved(page)).toBeVisible();
    expect(api.notes.filter(note => note.body === 'Once is enough.')).toHaveLength(1);
  });

  test('a lost first reply leaves one note, including words typed before the retry', async ({ page }) => {
    const api = new NotesApi([]);
    api.loseReply = true;
    await openNotes(page, api);
    await text(page).fill('Before.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toHaveText('Not saved. Istaryo could not be reached.');
    expect(api.notes).toHaveLength(1);
    api.loseReply = false;
    await text(page).fill('Before. After.');
    await settle(page);
    expect(api.saves[0].id).toEqual(noteId);
    expect(api.saves[1].id).toBe(api.saves[0].id);
    expect(api.notes).toHaveLength(1);
    expect(api.notes[0].body).toBe('Before. After.');
    await expect(row(page, /Before/)).toHaveCount(1);
  });

  test('the first save leaves the space between two words of a title', async ({ page }) => {
    const api = new NotesApi([]);
    await openNotes(page, api);
    await title(page).fill('Workshop ');
    await settle(page);
    expect(api.notes[0].title).toBe('Workshop');
    await title(page).pressSequentially('tour');
    await settle(page);
    expect(api.notes[0].title).toBe('Workshop tour');
  });

  test('an edit elsewhere before the first reply reaches the page stays as a version', async ({ page }) => {
    const api = new NotesApi([]);
    api.loseReply = true;
    await openNotes(page, api);
    await text(page).fill('First.');
    await page.clock.runFor(1000);
    await expect(bar(page).getByRole('alert')).toBeVisible();
    api.change(api.notes[0].id, { body: 'From elsewhere.', title: 'New title' });
    await text(page).fill('First. Second.');
    await settle(page);
    expect(api.notes).toHaveLength(1);
    expect(api.notes[0]).toMatchObject({ title: 'New title', body: 'First. Second.' });
    expect(api.notes[0].versions[0]).toMatchObject({ body: 'From elsewhere.', reason: 'elsewhere' });
    await expect(title(page)).toHaveValue('New title');
  });

  test('the caret stays at its word when another window’s text arrives', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    const { body } = api.get('tour');
    const before = (words: string) => text(page).evaluate((area: HTMLTextAreaElement, words) => {
      area.focus();
      area.setSelectionRange(area.value.indexOf(words), area.value.indexOf(words));
    }, words);
    await before('Maria');
    api.change('tour', { body: `Bring gloves.\n${body}\nThen coffee.` });
    await page.clock.runFor(6000);
    await expect(text(page)).toHaveValue(/^Bring gloves\.[\s\S]*Then coffee\.$/);
    await page.keyboard.type('Anna or ');
    await settle(page);
    expect(api.get('tour').body).toContain('Ask Anna or Maria about');

    await before('Maria');
    api.change('tour', { body: api.get('tour').body.replace('Then coffee.', 'Then tea.') });
    await page.clock.runFor(6000);
    await expect(text(page)).toHaveValue(/Then tea\.$/);
    await page.keyboard.type('Eve or ');
    await settle(page);
    expect(api.get('tour').body).toContain('Ask Anna or Eve or Maria about');
  });

  test('a note deleted for good somewhere else becomes a new one when it was being written', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    api.notes = api.notes.filter(note => note.id !== 'tour');
    await text(page).fill('Still mine.');
    await settle(page);
    expect(api.notes.at(-1)).toMatchObject({ id: noteId, title: 'Tour of the workshop', body: 'Still mine.' });
  });
});

test.describe('the local model', () => {
  test('Summarize writes beside the text, and says when the text has changed since', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await bar(page).getByRole('button', { name: 'Summarize' }).click();
    const summary = page.getByRole('region', { name: 'Summary' });
    await expect(summary).toContainText('A walk through the workshop, with one question for Maria.');
    await expect(summary.getByRole('heading')).toHaveText('Summary by Istaryo');
    await text(page).press('Control+End');
    await text(page).pressSequentially('!');
    await expect(summary.getByRole('heading')).toHaveText('Summary by Istaryo. The note has changed since.');
    await settle(page);
    await expect(summary.getByRole('heading')).toHaveText('Summary by Istaryo. The note has changed since.');
    await row(page, /Van service/).click();
    await expect(bar(page).getByRole('button', { name: 'Summarize' })).toBeDisabled();
  });

  test('Tidy up saves first, locks the text meanwhile, and the person’s words come back', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await row(page, /Van service/).click();
    await expect(title(page)).toHaveValue('Van service in January');
    const go = hold(api, /tidy$/);
    await text(page).fill('call the garage about the van');
    await bar(page).getByRole('button', { name: 'Tidy up' }).click();
    await expect(bar(page)).toContainText('Tidying up. You can write again when it is done.');
    await expect(text(page)).not.toBeEditable();
    await expect(title(page)).not.toBeEditable();
    expect(api.get('service').body).toBe('call the garage about the van');
    go();
    await expect(text(page)).toHaveValue('Call the garage about the van.');
    await expect(text(page)).toBeEditable();
    await page.getByRole('button', { name: 'Bring back my words' }).click();
    await expect(text(page)).toHaveValue('call the garage about the van');
    await expect(page.getByText('Tidied up. Your own words are kept.')).toHaveCount(0);
  });

  test('the words before this Tidy up come back, not those before an earlier one', async ({ page }) => {
    const api = new NotesApi();
    const tour = api.get('tour');
    // Pasted over and undone: the latest version says what the note says.
    tour.versions.unshift({ number: 3, title: tour.title, body: tour.body, edited_at: tour.edited_at, reason: 'edited' });
    const { body } = tour;
    await openNotes(page, api);
    await bar(page).getByRole('button', { name: 'Tidy up' }).click();
    await expect(text(page)).toHaveValue(`${body}.`);
    await page.getByRole('button', { name: 'Bring back my words' }).click();
    await expect(text(page)).toHaveValue(body);
  });

  test('Tidy up can be stopped, and the note stays as it was', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    const before = api.get('tour').body;
    const go = hold(api, /tidy$/);
    await bar(page).getByRole('button', { name: 'Tidy up' }).click();
    await bar(page).getByRole('button', { name: 'Stop' }).click();
    await expect(bar(page)).toContainText('Stopping.');
    go();
    await expect(bar(page).getByRole('button', { name: 'Tidy up' })).toBeVisible();
    await expect(text(page)).toHaveValue(before);
    await expect(page.getByText('Tidied up.')).toHaveCount(0);
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(0);
  });

  test('what the model could not do is said, and changes nothing', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    api.fail = { method: 'POST', path: /tidy$/, with: 503, error: 'The local model changed more than it should have, so your note was left as it is' };
    await bar(page).getByRole('button', { name: 'Tidy up' }).click();
    await expect(page.locator('[data-sonner-toast]')).toContainText('The note was not tidied up');
    await expect(page.locator('[data-sonner-toast]')).toContainText('so your note was left as it is');
    await expect(text(page)).toBeEditable();
  });

  test('without the text model only dictation and the saved time remain', async ({ page }) => {
    const api = new NotesApi();
    api.model = false;
    await openNotes(page, api);
    await expect(saved(page)).toBeVisible();
    await expect(bar(page).getByRole('button')).toHaveCount(1);
    await expect(bar(page).getByRole('button', { name: 'Start dictation' })).toBeVisible();
    await page.getByRole('button', { name: 'New note' }).click();
    await expect(title(page)).toHaveAttribute('placeholder', 'Title');
  });
});

test.describe('projects', () => {
  test('a suggested project is taken with one click, or declined', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(row(page, /Quiz questions/).getByRole('img', { name: 'Istaryo suggests a project' })).toBeVisible();
    await row(page, /Quiz questions/).click();
    await expect(page.getByRole('status').getByText('It says “the Bookworm quiz”').filter({ visible: true })).toBeVisible();
    await page.getByRole('button', { name: 'Move to bookworm?' }).click();
    await expect(page.getByRole('combobox', { name: 'Project', exact: true })).toHaveText('bookworm');
    expect(api.get('quiz')).toMatchObject({ project: 'bookworm', picked: true, move: null });
    await expect(row(page, /Quiz questions/)).toContainText('bookworm');
    await expect(row(page, /Quiz questions/).getByRole('img')).toHaveCount(0);
  });

  test('a move Istaryo made says why and can be undone', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await row(page, /Weak passwords/).click();
    await expect(page.getByText('Moved here by itself: it says “The Bookworm sign-up”').filter({ visible: true })).toBeVisible();
    await page.getByRole('button', { name: 'Undo', exact: true }).click();
    await expect(page.getByRole('combobox', { name: 'Project', exact: true })).toHaveText('notes');
    expect(api.get('weak')).toMatchObject({ project: 'notes', move: null });
  });

  test('a note Echo took says so in the list, when open and in the Trash, whatever is changed in it', async ({ page }) => {
    const api = new NotesApi(withEcho());
    await openNotes(page, api);
    await expect(row(page, /Cement and the mixer.*Taken by Echo$/)).toBeVisible();
    await expect(row(page, /Taken by Echo/)).toHaveCount(1);
    await row(page, /Cement/).click();
    await expect(title(page)).toHaveValue('Cement and the mixer');
    await expect(taken(page)).toBeVisible();
    await expect(page.getByText('Title by Istaryo. Type your own and it stays.')).toBeVisible();

    await title(page).fill('Cement');
    await text(page).fill('Two bags, and a bucket.');
    await settle(page);
    await expect(page.getByText('Title by Istaryo.')).toHaveCount(0);
    await expect(taken(page)).toBeVisible();
    await expect(row(page, /^Cement.*Taken by Echo$/)).toHaveAttribute('aria-current', 'true');

    await page.getByRole('button', { name: 'More' }).click();
    await page.getByRole('menuitem', { name: 'Move to Trash' }).click();
    await page.getByRole('button', { name: /^Trash 2/ }).click();
    const trash = page.getByRole('navigation', { name: 'Trash', exact: true });
    await expect(trash.getByRole('button', { name: /^Cement.*left Taken by Echo$/ })).toBeVisible();
    await expect(trash.getByRole('button', { name: /Taken by Echo/ })).toHaveCount(1);
    await trash.getByRole('button', { name: /^Cement/ }).click();
    await expect(taken(page)).toBeVisible();
    await page.getByRole('button', { name: 'Restore', exact: true }).click();
    await expect(taken(page)).toBeVisible();
  });

  test('a note of the person has no such mark, titled by the model or saying it in its text', async ({ page }) => {
    const api = new NotesApi([...NOTES(), stored({ id: 'says', title: 'About Echo', body: 'This note was taken by Echo, I think.' })]);
    await openNotes(page, api);
    for (const name of [/Van service/, /About Echo/, /Tour of the workshop/]) {
      await row(page, name).click();
      await expect(row(page, name)).toHaveAttribute('aria-current', 'true');
      await expect(taken(page)).toHaveCount(0);
    }
    await expect(row(page, /Taken by Echo/)).toHaveCount(0);
  });

  test('the person picks a project, for a saved note and for a new one', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    const picker = page.getByRole('combobox', { name: 'Project', exact: true });
    await picker.click();
    await expect(page.getByRole('option')).toHaveText(['atlas', 'bookworm', 'notes', 'woodshop']);
    await page.getByRole('option', { name: 'atlas' }).click();
    await expect(picker).toHaveText('atlas');
    expect(api.get('tour')).toMatchObject({ project: 'atlas', picked: true });

    await page.getByRole('button', { name: 'New note' }).click();
    await picker.click();
    await page.getByRole('option', { name: 'bookworm' }).click();
    await text(page).fill('Cover ideas');
    await settle(page);
    expect(api.saves.at(-1)).toEqual({ id: noteId, title: '', body: 'Cover ideas', project: 'bookworm' });
  });

  test('words written while a project is picked keep those another window wrote meanwhile', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    const go = hold(api, /^\/tour/);
    await page.getByRole('combobox', { name: 'Project', exact: true }).click();
    await page.getByRole('option', { name: 'atlas' }).click();
    await expect.poll(() => api.calls.at(-1)).toBe('PATCH /tour');
    api.change('tour', { body: 'Written on the laptop.' });
    await text(page).fill('Written here.');
    go();
    await expect(page.getByRole('combobox', { name: 'Project', exact: true })).toHaveText('atlas');
    await settle(page);
    expect(api.get('tour')).toMatchObject({ body: 'Written here.', project: 'atlas' });
    expect(api.get('tour').versions[0]).toMatchObject({ body: 'Written on the laptop.', reason: 'elsewhere' });
    await expect(page.getByText('This note was also changed in another window or on another device.')).toBeVisible();
  });

  test('the page’s own words are not taken for another window’s when a project is picked while they are saved', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    // The server stores the save, then answers the pick, and only then the save.
    let store = () => {}, answer = () => {};
    const stored = new Promise<void>(resolve => { store = resolve; }), answered = new Promise<void>(resolve => { answer = resolve; });
    await page.route('**/api/notes/tour**', async route => {
      const { revision, project } = route.request().postDataJSON() ?? {};
      if (project) await stored;
      if (!revision) return api.answer(route);
      return api.answer({ request: () => route.request(), fulfill: async (options: object) => { await answered; await route.fulfill(options); } } as Route);
    });
    const picker = page.getByRole('combobox', { name: 'Project', exact: true });
    await picker.click();
    await page.getByRole('option', { name: 'atlas' }).click();
    await text(page).fill('First words.');
    await page.clock.runFor(1000);
    await expect.poll(() => api.get('tour').body).toBe('First words.');
    await text(page).fill('First words, and more.');
    store();
    await expect(picker).toHaveText('atlas');
    answer();
    await settle(page);
    expect(api.get('tour').body).toBe('First words, and more.');
    expect(api.get('tour').versions.map(version => version.reason)).toEqual(['tidied', 'edited']);
    await expect(page.getByText('also changed in another window')).toHaveCount(0);
  });

  test('the list is searched and narrowed to a project', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await page.getByRole('searchbox', { name: 'Find a note' }).fill('garage');
    await page.clock.runFor(300);
    await expect(list(page).getByRole('button')).toHaveText([/Van service in January/]);
    await page.getByRole('searchbox', { name: 'Find a note' }).fill('zebra');
    await page.clock.runFor(300);
    await expect(list(page)).toContainText('No note matches.');
    await page.getByRole('searchbox', { name: 'Find a note' }).fill('');
    await page.clock.runFor(300);
    await page.getByRole('combobox', { name: 'Show a project' }).click();
    await page.getByRole('option', { name: 'bookworm 1' }).click();
    await expect(list(page).getByRole('button')).toHaveText([/Weak passwords/]);
  });

  test('a long list is read in parts', async ({ page }) => {
    const api = new NotesApi(Array.from({ length: 260 }, (_, i) => stored({ id: `n${i}`, title: `Note ${i}`, edited_at: 1_797_000_000 - i * 60 })));
    await openNotes(page, api);
    await expect(list(page).getByRole('button', { name: /^Note / })).toHaveCount(50);
    for (const count of [100, 150, 200, 250, 260]) {
      await list(page).getByRole('button', { name: /Show more/ }).click();
      await expect(list(page).getByRole('button', { name: /^Note / })).toHaveCount(count);
    }
    await expect(list(page).getByRole('button', { name: /Show more/ })).toHaveCount(0);
  });
});

test.describe('versions and the Trash', () => {
  test('an older version shows what is gone since, and comes back', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await page.getByRole('button', { name: 'Versions' }).click();
    const versions = page.getByRole('complementary', { name: 'Versions' });
    await expect(versions.getByRole('button', { name: /at/ })).toHaveText(['Today at 13:20Before Tidy up', 'Yesterday at 16:20']);
    await expect(versions.getByRole('button', { name: /Today at 13:20/ })).toBeFocused();
    await expect(page.getByText('The marked part is not in it now.')).toBeVisible();
    await expect(page.getByTestId('note-version').locator('mark')).toHaveText('Skip the finishing room.');
    await expect(bar(page)).toHaveCount(0);
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    await expect(page.getByTestId('note-version')).toHaveText('bench, band saw');
    await page.getByRole('button', { name: 'Restore', exact: true }).click();
    await expect(text(page)).toHaveValue('bench, band saw');
    await expect(versions).toHaveCount(0);
    expect(api.get('tour').versions[0]).toMatchObject({ reason: 'restored', title: 'Tour of the workshop' });
  });

  test('a note without versions says so', async ({ page }) => {
    await openNotes(page, new NotesApi(), { address: '/notes/?note=service' });
    await page.getByRole('button', { name: 'Versions' }).click();
    await expect(page.getByText('This note has no earlier versions yet.')).toBeVisible();
    await expect(text(page)).toBeVisible();
  });

  test('a note goes to the Trash and comes back with Undo, or from the Trash', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    const bin = async () => {
      await page.getByRole('button', { name: 'More', exact: true }).click();
      await page.getByRole('menuitem', { name: 'Move to Trash' }).click();
    };
    await expect(title(page)).toHaveValue('Tour of the workshop');
    await bin();
    await expect(row(page, /Tour of the workshop/)).toHaveCount(0);
    await expect(title(page)).toHaveValue('Van service in January');
    await page.locator('[data-sonner-toast]').getByRole('button', { name: 'Undo' }).click();
    await expect(title(page)).toHaveValue('Tour of the workshop');
    await bin();
    await page.getByRole('button', { name: /^Trash 2/ }).click();
    const trash = page.getByRole('navigation', { name: 'Trash' });
    await expect(trash.getByRole('button')).toHaveText([/Tour of the workshop.*30 days left/, /Old list.*27 days left/]);
    await expect(page.getByText('In Trash. Deleted for good in 30 days.')).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Note', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Restore', exact: true }).click();
    await expect(row(page, /Tour of the workshop/)).toHaveAttribute('aria-current', 'true');
    await expect(list(page).getByRole('button')).toHaveText([/Tour of the workshop/, /Van service/, /Quiz questions/, /Weak passwords/]);
    await expect(text(page)).toBeFocused();
    expect(api.get('tour').trashed_at).toBeNull();
  });

  test('the list and the Trash keep their own notes, however quickly one follows the other', async ({ page }) => {
    await openNotes(page, new NotesApi());
    const trash = page.getByRole('navigation', { name: 'Trash' });
    await expect(title(page)).toHaveValue('Tour of the workshop');
    for (let visit = 0; visit < 2; visit++) {
      await page.getByRole('button', { name: /^Trash 1/ }).click();
      await expect(trash.getByRole('button')).toHaveText([/Old list/]);
      await expect(page.getByText('In Trash. Deleted for good in 27 days.')).toBeVisible();
      await page.getByRole('button', { name: 'All notes' }).click();
      await expect(list(page).getByRole('button')).toHaveText([/Tour of the workshop/, /Van service/, /Quiz questions/, /Weak passwords/]);
      await expect(title(page)).toHaveValue('Tour of the workshop');
    }
  });

  test('deleting for good asks first, and Escape keeps the note', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await page.getByRole('button', { name: /^Trash 1/ }).click();
    await page.getByRole('button', { name: 'Delete now' }).click();
    const dialog = page.getByRole('alertdialog');
    await expect(dialog).toContainText('“Old list” and its versions will be gone.');
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    expect(api.get('old')).toBeTruthy();
    await page.getByRole('button', { name: 'Delete now' }).click();
    await dialog.getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByText('Trash is empty.')).toBeVisible();
    expect(api.get('old')).toBeUndefined();
  });

  for (const saving of [false, true]) {
    test(`a note deleted for good stays deleted with words here unsaved${saving ? ', even on their way' : ''}`, async ({ page }) => {
      const api = new NotesApi();
      await openNotes(page, api);
      await expect(text(page)).toHaveValue(/band saw/);
      api.change('tour', { trashed_at: 1_797_000_000 });
      await text(page).fill('Never mind.');
      await page.clock.runFor(1000);
      await expect(page.getByText('Your last words here are not saved.')).toBeVisible();
      const go = hold(api, /^\/tour/);
      await page.getByRole('button', { name: 'Delete now' }).click();
      await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click();
      await expect.poll(() => api.calls.at(-1)).toBe('DELETE /tour');
      if (saving) {
        // The window goes out of sight, which saves what is left.
        await page.evaluate(() => {
          Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
          document.dispatchEvent(new Event('visibilitychange'));
        });
        await expect.poll(() => api.calls.at(-1)).toBe('PATCH /tour');
      }
      go();
      await expect(title(page)).toHaveValue('Van service in January');
      await page.clock.runFor(10_000);
      await expect(row(page, /Never mind|Tour of the workshop/)).toHaveCount(0);
      expect(api.notes.map(note => note.id)).toEqual(['service', 'quiz', 'weak', 'old']);
      expect(await asks(page)).toBe(false);
    });
  }

  test('words written while the note went to the Trash elsewhere are saved by restoring it', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    api.change('tour', { trashed_at: 1_797_000_000 });
    await text(page).fill('Wait, I need this.');
    await page.clock.runFor(1000);
    await expect(page.getByText('Your last words here are not saved. Restore the note and they are.')).toBeVisible();
    await page.getByRole('button', { name: 'Restore', exact: true }).click();
    await expect(text(page)).toHaveValue('Wait, I need this.');
    await expect.poll(() => api.get('tour')).toMatchObject({ body: 'Wait, I need this.', trashed_at: null });
  });

  test('restoring a note keeps what another window wrote in it before the Trash', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(text(page)).toHaveValue(/band saw/);
    api.change('tour', { body: 'Written on the laptop.' });
    api.change('tour', { trashed_at: 1_797_000_000 });
    await text(page).fill('Written here.');
    await page.clock.runFor(1000);
    await page.getByRole('button', { name: 'Restore', exact: true }).click();
    await expect.poll(() => api.get('tour')).toMatchObject({ body: 'Written here.', trashed_at: null });
    expect(api.get('tour').versions[0]).toMatchObject({ body: 'Written on the laptop.', reason: 'elsewhere' });
    await expect(page.getByText('This note was also changed in another window or on another device.')).toBeVisible();
  });

  test('a note already deleted for good somewhere else can be deleted here too', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await page.getByRole('button', { name: /^Trash 1/ }).click();
    await expect(page.getByRole('button', { name: 'Delete now' })).toBeVisible();
    api.notes = api.notes.filter(note => note.id !== 'old');
    await page.getByRole('button', { name: 'Delete now' }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByText('Choose a note to read or restore it.')).toBeVisible();
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(0);
  });
});

test.describe('the page', () => {
  test('the first visit explains itself beside an empty note', async ({ page }) => {
    const api = new NotesApi([]);
    await openNotes(page, api);
    await expect(page.getByText('There is no Save button.')).toBeVisible();
    await expect(page.getByText('Your notes will be listed here, newest first.')).toBeVisible();
    await expect(page.getByRole('searchbox')).toHaveCount(0);
    await text(page).fill('First!');
    await expect(page.getByText('There is no Save button.')).toHaveCount(0);
    await settle(page);
    await expect(row(page, /First!/)).toHaveCount(1);
    await expect(page.getByRole('searchbox')).toBeVisible();
  });

  test('a link opens its note, and a note that is gone says so', async ({ page }) => {
    await openNotes(page, new NotesApi(), { address: '/notes/?note=quiz' });
    await expect(title(page)).toHaveValue('Quiz questions');
    await page.goto('/notes/?note=nobody');
    await expect(page.getByText('This note was deleted, or is in another workspace.')).toBeVisible();
  });

  test('Back in the browser opens the note its address names, not the last edited one', async ({ page }) => {
    await openNotes(page, new NotesApi());
    await row(page, /Quiz questions/).click();
    await expect(page).toHaveURL(/note=quiz/);
    await page.getByRole('link', { name: 'Search', exact: true }).first().click();
    await expect(page).toHaveURL(/search/);
    await page.goBack();
    await expect(title(page)).toHaveValue('Quiz questions');
    await expect(row(page, /Quiz questions/)).toHaveAttribute('aria-current', 'true');
    await expect(page).toHaveURL(/note=quiz/);
  });

  test('without the dashboard’s secret nothing is asked for or shown', async ({ page }) => {
    const asked: string[] = [];
    await page.route('**/api/**', route => { asked.push(new URL(route.request().url()).pathname); return route.fulfill({ json: {} }); });
    await page.goto('/notes/');
    await expect(page.getByRole('heading', { name: 'Your notes open in your own dashboard' })).toBeVisible();
    expect(asked.filter(path => path.startsWith('/api/notes'))).toEqual([]);
  });

  test('a list that cannot be read says so and is read again', async ({ page }) => {
    const api = new NotesApi();
    api.fail = { method: 'GET', path: /^$/, with: 500, error: 'The database is locked' };
    await openNotes(page, api);
    await expect(page.getByText('Your notes could not be read. The database is locked')).toBeVisible();
    api.fail = null;
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(title(page)).toHaveValue('Tour of the workshop');
  });

  test('the notes are not left in the browser’s storage', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await text(page).fill('the safe opens with 4711');
    await settle(page);
    const kept = await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]));
    expect(kept).not.toContain('4711');
    expect(kept).not.toContain('Tour of the workshop');
  });

  test('the open row says what the list knows until its note is read', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    await expect(title(page)).toHaveValue('Tour of the workshop');
    const go = hold(api, /^\/weak$/);
    await row(page, /Weak passwords/).click();
    await expect(page.getByRole('status', { name: 'Loading the note' })).toBeVisible();
    const open = list(page).locator('[aria-current="true"]');
    await expect(open).toContainText('Weak passwords');
    await expect(open).toContainText('bookworm');
    await expect(open.getByRole('img', { name: 'Moved by Istaryo' })).toBeVisible();
    go();
    await expect(title(page)).toHaveValue('Weak passwords');
    await expect(open).toContainText('Weak passwords');
  });

  test('after Move to Trash the focus is on the note that took its place; without the server it says why not', async ({ page }) => {
    const api = new NotesApi();
    await openNotes(page, api);
    const bin = async () => {
      await page.getByRole('button', { name: 'More', exact: true }).click();
      await page.getByRole('menuitem', { name: 'Move to Trash' }).click();
    };
    api.fail = { method: 'DELETE', path: /tour/, with: 'down' };
    await bin();
    await expect(page.locator('[data-sonner-toast]')).toContainText('The note was not moved to the TrashIstaryo could not be reached.');
    api.fail = null;
    await bin();
    await expect(title(page)).toHaveValue('Van service in January');
    await expect(row(page, /Van service/)).toBeFocused();
  });

  test('the keyboard walks the list and goes on to the text', async ({ page }) => {
    await openNotes(page, new NotesApi());
    await row(page, /Tour of the workshop/).focus();
    await page.keyboard.press('ArrowDown');
    await expect(row(page, /Van service/)).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(title(page)).toHaveValue('Van service in January');
    await expect(text(page)).toBeFocused();
    await title(page).focus();
    await page.keyboard.press('Enter');
    await expect(text(page)).toBeFocused();
    await expect(title(page)).toHaveValue('Van service in January');
  });

  test.describe('on a phone', () => {
    test.use({ viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true });
    test('the list and the note take turns, and nothing is cut or too small to touch', async ({ page }) => {
      const api = new NotesApi(NOTES());
      await openNotes(page, api, { ui: { mode: 'simple', tutorials: false } });
      await expect(text(page)).toBeHidden();
      await row(page, /Quiz questions/).tap();
      await expect(title(page)).toHaveValue('Quiz questions');
      await expect(list(page)).toBeHidden();
      await expect(page.getByRole('button', { name: 'Back to the list' })).toBeFocused();
      const small = await page.locator('main').evaluate(main => [...main.querySelectorAll<HTMLElement>('button,[role=combobox]')]
        .filter(el => { const box = el.getBoundingClientRect(); return box.width > 1 && (box.width < 40 || box.height < 40); })
        .map(el => el.getAttribute('aria-label') || el.textContent));
      expect(small).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.getByRole('button', { name: 'Back to the list' }).tap();
      await expect(row(page, /Quiz questions/)).toBeFocused();
      await page.getByRole('button', { name: 'New note' }).tap();
      await text(page).fill('From the phone');
      await settle(page);
      expect(api.notes.at(-1)?.body).toBe('From the phone');
    });

    test('the mark of a note Echo took fits beside a long project name', async ({ page }) => {
      const api = new NotesApi(withEcho());
      Object.assign(api.get('cement'), { project: 'the-workshop-renovation-and-everything-around-it-2026', move: { state: 'moved', project: 'woodshop', because: 'the mixer' } });
      await openNotes(page, api);
      const mark = row(page, /Cement/).getByText('Echo');
      await expect(mark).toBeInViewport({ ratio: 1 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await row(page, /Cement/).tap();
      await expect(taken(page)).toBeInViewport({ ratio: 1 });
    });

    test('Back still lists a note trashed elsewhere while words here are unsaved', async ({ page }) => {
      const api = new NotesApi();
      await openNotes(page, api);
      await row(page, /Tour of the workshop/).tap();
      await expect(text(page)).toHaveValue(/band saw/);
      api.change('tour', { trashed_at: 1_797_000_000 });
      await text(page).fill('Wait, I need this.');
      await page.clock.runFor(1000);
      await expect(page.getByText('Your last words here are not saved. Restore the note and they are.')).toBeVisible();
      await page.getByRole('button', { name: 'Back to the list' }).tap();
      await expect(page.getByRole('button', { name: 'Trash 2' })).toBeVisible();
      const waiting = row(page, /Tour of the workshop.*Not saved/);
      await expect(waiting).toHaveCount(1);
      await expect(waiting).toBeFocused();
      await waiting.tap();
      await page.getByRole('button', { name: 'Restore', exact: true }).tap();
      await expect(text(page)).toHaveValue('Wait, I need this.');
      await expect.poll(() => api.get('tour').body).toBe('Wait, I need this.');
    });

    test('with the keyboard up, the text keeps some room above the bar', async ({ page }) => {
      await openNotes(page, new NotesApi(), { address: '/notes/?note=tour' });
      await expect(page.locator('meta[name="viewport"]')).toHaveAttribute('content', /interactive-widget=resizes-content/);
      await page.setViewportSize({ width: 390, height: 420 });
      const field = await text(page).boundingBox(), under = await bar(page).boundingBox();
      expect(under!.y - field!.y).toBeGreaterThan(48);
    });
  });
});
