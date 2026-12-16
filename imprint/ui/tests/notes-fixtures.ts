import type { Page, Route } from '@playwright/test';
import { base, type Ui } from './ui-fixtures';

/** Tuesday afternoon; the notes below are dated from it. */
export const NOW = new Date('2026-12-15T16:20:00+02:00');
const now = () => NOW.getTime() / 1000;
const HOUR = 3600, DAY = 86400;

type Move = { state: 'moved' | 'suggested'; project: string; because: string };
type Version = { number: number; title: string; body: string; edited_at: number; reason: string };
export type Stored = {
  id: string; title: string; titled_by: string; made_by: 'person' | 'echo'; body: string; project: string; picked: boolean; edited_at: number;
  trashed_at: number | null; revision: number; move: Move | null; summary: string; summary_of: number; error: string; versions: Version[];
};

export const stored = (note: Partial<Stored> & { id: string }): Stored => ({
  title: '', titled_by: note.title ? 'person' : '', made_by: 'person', body: '', project: 'notes', picked: false, edited_at: now() - HOUR,
  trashed_at: null, revision: 1, move: null, summary: '', summary_of: 0, error: '', versions: [], ...note,
});

export const NOTES = (): Stored[] => [
  stored({ id: 'tour', title: 'Tour of the workshop', project: 'woodshop', edited_at: now() - 2 * 60,
    body: 'Start at the bench by the window, then the band saw.\nAsk Maria about the new dust collector before Friday, and bring the spare belts.\nEnd at the finishing room.',
    revision: 4, versions: [
      { number: 2, title: 'Tour of the workshop', body: 'Start at the bench by the window, then the band saw.\nSkip the finishing room.', edited_at: now() - 3 * HOUR, reason: 'tidied' },
      { number: 1, title: '', body: 'bench, band saw', edited_at: now() - DAY, reason: 'edited' },
    ] }),
  stored({ id: 'service', title: 'Van service in January', titled_by: 'model', body: 'the van needs its service in january, call the garage', edited_at: now() - 4 * HOUR }),
  stored({ id: 'quiz', title: 'Quiz questions', body: 'Ten questions for the Bookworm quiz.', edited_at: now() - DAY - HOUR,
    move: { state: 'suggested', project: 'bookworm', because: 'the Bookworm quiz' } }),
  stored({ id: 'weak', title: 'Weak passwords', project: 'bookworm', body: 'The Bookworm sign-up takes short passwords.', edited_at: now() - 20 * DAY,
    move: { state: 'moved', project: 'bookworm', because: 'The Bookworm sign-up' } }),
  stored({ id: 'old', title: 'Old list', body: 'milk, nails', edited_at: now() - 9 * DAY, trashed_at: now() - 3 * DAY }),
];

/** `/api/notes` in memory, with its revisions, versions and refusals. */
export class NotesApi {
  notes: Stored[];
  model = true;
  /** Every request, as "PATCH /tour". */
  calls: string[] = [];
  /** The bodies of the saves, in order. */
  saves: Record<string, unknown>[] = [];
  /** Answer instead of the API: an HTTP status, or 'down' for no answer at all. */
  fail: { method: string; path: RegExp; with: number | 'down'; error?: string } | null = null;
  /** Holds an answer back until the test lets it go. */
  hold: { path: RegExp; until: Promise<void> } | null = null;
  private stopping = false;
  /** Lose the reply after storing the first save. */
  loseReply = false;

  constructor(notes: Stored[] = NOTES()) { this.notes = notes; }
  get(id: string) { return this.notes.find(note => note.id === id)!; }

  private heading(title: string, body: string) { return title || (body.split('\n').map(line => line.trim()).find(Boolean) ?? ''); }
  private facts(note: Stored) {
    return {
      id: note.id, title: note.title, titled_by: note.titled_by, heading: this.heading(note.title, note.body), project: note.project,
      picked: note.picked, made_by: note.made_by, created_at: note.edited_at, edited_at: note.edited_at, trashed_at: note.trashed_at,
      revision: note.revision, move: note.trashed_at ? null : note.move, ...(note.trashed_at && { removed_at: note.trashed_at + 30 * DAY }),
    };
  }
  private whole(note: Stored) {
    return { ...this.facts(note), body: note.body, summary: note.summary, summary_current: !!note.summary && note.summary_of === note.revision,
      searchable: !note.error, error: note.error, source: `note/${note.id}` };
  }
  /** Change a note as another window, a device or the local model would. */
  change(id: string, words: Partial<Stored>, reason = '') {
    const note = this.get(id);
    const last = note.versions[0];
    // As the API: the same text is not kept twice, and what it was kept for last counts.
    if (reason && last?.title === note.title && last.body === note.body) last.reason = reason;
    else if (reason) note.versions.unshift({ number: (last?.number ?? 0) + 1, title: note.title, body: note.body, edited_at: note.edited_at, reason });
    Object.assign(note, words, { revision: note.revision + 1 });
  }

  async answer(route: Route) {
    const request = route.request(), url = new URL(request.url());
    const path = url.pathname.replace(/^\/api\/notes/, ''), method = request.method();
    const ok = (json: unknown) => route.fulfill({ json });
    const refuse = (status: number, error: string, code?: string) => route.fulfill({ status, json: { error, code } });
    this.calls.push(`${method} ${path}`);
    if (request.headers()['x-imprint-dashboard'] !== 'test-dashboard-secret') return refuse(403, "Only the person's dashboard may do this");
    if (path && this.hold?.path.test(path)) await this.hold.until;
    if (this.fail && this.fail.method === method && this.fail.path.test(path)) {
      return this.fail.with === 'down' ? route.abort('connectionrefused') : refuse(this.fail.with, this.fail.error ?? 'It broke');
    }
    const body = request.postDataJSON() ?? {};
    if (!path && method === 'GET') {
      const ask = url.searchParams, wanted = (ask.get('query') ?? '').toLowerCase(), project = ask.get('project') ?? '';
      const rows = this.notes.filter(note => !!note.trashed_at === (ask.get('view') === 'trash')).sort((a, b) => b.edited_at - a.edited_at);
      const found = rows.filter(note => (!project || note.project === project) && `${note.title} ${note.body}`.toLowerCase().includes(wanted));
      const offset = Number(ask.get('offset')), projects: Record<string, number> = {};
      for (const note of rows) projects[note.project] = (projects[note.project] ?? 0) + 1;
      return ok({
        notes: found.slice(offset, offset + Number(ask.get('limit'))).map(note => ({ ...this.facts(note), excerpt: note.body.slice(0, 240) })),
        total: found.length, projects, trashed: this.notes.filter(note => note.trashed_at).length, model: this.model, trash_days: 30,
      });
    }
    if (!path) {
      this.saves.push(body);
      const existing = body.id && this.get(body.id);
      if (existing) return ok(this.whole(existing));
      const note = stored({ id: body.id, title: body.title.trim(), body: body.body, project: body.project ?? 'notes', picked: !!body.project, edited_at: now() });
      this.notes.push(note);
      if (this.loseReply) return route.abort('connectionreset');
      return ok(this.whole(note));
    }
    const [, id, ...rest] = path.split('/'), action = rest.join('/');
    const note = this.get(id);
    if (!note) return refuse(404, 'This note does not exist', 'missing');
    if (method === 'GET' && !action) return ok(this.whole(note));
    if (action === 'versions') return ok({ versions: note.versions.map(v => ({ ...v, heading: this.heading(v.title, v.body), kept_at: v.edited_at })), kept: 10 });
    if (method === 'DELETE') {
      if (url.searchParams.get('forever') === 'true') this.notes = this.notes.filter(other => other !== note);
      else Object.assign(note, { trashed_at: now(), revision: note.revision + 1 });
      return ok(this.whole(note));
    }
    if (action === 'restore') { Object.assign(note, { trashed_at: null, revision: note.revision + 1 }); return ok(this.whole(note)); }
    if (action === 'move') {
      if (body.accept && note.move?.state === 'suggested') Object.assign(note, { project: note.move.project, picked: true });
      if (!body.accept && note.move?.state === 'moved') note.project = 'notes';
      note.move = null;
      return ok(this.whole(note));
    }
    if (action === 'summarize') {
      if (!this.model) return refuse(503, 'The local model is not installed', 'model');
      Object.assign(note, { summary: 'A walk through the workshop, with one question for Maria.', summary_of: note.revision });
      return ok(this.whole(note));
    }
    if (action === 'tidy/stop') { this.stopping = true; return ok({ stopping: true }); }
    if (body.project !== undefined) { Object.assign(note, { project: body.project, picked: true, move: null }); return ok(this.whole(note)); }

    if (method === 'PATCH') this.saves.push(body);
    if (note.trashed_at) return refuse(400, 'This note is in the Trash. Restore it to change it.', 'trashed');
    if (body.revision !== note.revision) return refuse(409, 'This note was changed somewhere else. Read it again before saving.', 'changed');
    if (action === 'tidy') {
      if (this.stopping) { this.stopping = false; return refuse(409, 'Tidy up was stopped. Your note is as it was.', 'stopped'); }
      this.change(id, { body: `${note.body[0].toUpperCase()}${note.body.slice(1)}.` }, 'tidied');
      return ok(this.whole(note));
    }
    if (action.startsWith('versions/')) {
      const version = note.versions.find(v => v.number === Number(rest[1]))!;
      this.change(id, { title: version.title, titled_by: version.title ? 'person' : '', body: version.body, edited_at: now() }, 'restored');
      return ok(this.whole(note));
    }
    const title = body.title?.trim();
    if ((title ?? note.title) !== note.title || (body.body ?? note.body) !== note.body) {
      this.change(id, { title: title ?? note.title, titled_by: title === undefined ? note.titled_by : title ? 'person' : '', body: body.body ?? note.body, edited_at: now() }, body.keep ? 'elsewhere' : '');
    }
    return ok(this.whole(note));
  }
}

/** The Notes page on `api`, at `address`. Time stands at NOW, and timers run. */
export async function openNotes(page: Page, api: NotesApi, { address = '/notes/', ui = { mode: 'advanced', tutorials: false } as Ui } = {}) {
  await base(page, ui);
  await page.route('**/api/notes**', route => api.answer(route));
  await page.route('**/api/notes/**', route => api.answer(route));
  await page.route('**/api/projects', route => route.fulfill({ json: { projects: [{ name: 'bookworm', count: 30 }, { name: 'woodshop', count: 12 }, { name: 'atlas', count: 4 }], total: 3 } }));
  await page.clock.install({ time: NOW });
  await page.goto(address);
}
