/**
 * A Note while it is open on the Notes page: the words in its fields, what
 * the server has of them, and everything that is under way for it.
 *
 * It lives outside the page's components, so a save, or Tidy up, goes on when
 * the person opens another Note or page, and words that could not be saved
 * are still there when they come back.
 *
 * - Typing is saved `SAVE_AFTER_MS` after the last key, and at least every
 *   `SAVE_WITHIN_MS`. Only the fields that changed are sent: a title the local
 *   model wrote meanwhile is not erased by a save of the text.
 * - A save names the revision it was written on. When the Note moved on
 *   (another window, a paired device), the fields the person did not touch take
 *   the newer words; where both changed, the person's are saved over the
 *   others, which stay as a version (`clash`). Nothing is asked and nothing lost.
 * - A save that fails is tried again by itself, unless the server refused the words.
 *   `unsavedDrafts` lists the Notes that wait, so the page can always lead back to them.
 */
import {
  ApiError, changedSinceShown, createNote, decideNoteMove, getNote, getNoteVersions, pickNoteProject, removeNote, restoreNote,
  restoreNoteVersion, saveNote, SENT_ON, stopTidyingNote, summarizeNote, tidyNote, trashNote, type Note,
} from "./api";

export const SAVE_AFTER_MS = 800;
export const SAVE_WITHIN_MS = 5000;
export const RETRY_MS = 5000;
/** The project new Notes start in. */
export const NOTES_PROJECT = "notes";

type Words = { title: string; body: string };
const FIELDS = ["title", "body"] as const;
export type Busy = "summarize" | "tidy" | "restore";

/** A draft as the page shows it: another object after every change. */
export type DraftView = Words & {
  key: string;
  id: string | null;
  /** The Note as the server last gave it; null before the first reading or save. */
  note: Note | null;
  /** What it is called now: its title, else its first line, as the API's `heading`; "" without a word. */
  heading: string;
  project: string;
  /** The title is the local model's and the person has not typed over it. */
  titledByModel: boolean;
  /** Echo took the Note: the person did not write it here. */
  byEcho: boolean;
  trashed: boolean;
  /** A new Note without a word yet. */
  blank: boolean;
  unsaved: boolean;
  saving: boolean;
  /** Why the words are not saved, or why the Note could not be read; "" when all is well. */
  error: string;
  /** Another window or device had changed the same words: those are in the versions. */
  clash: boolean;
  busy: Busy | null;
  /** Tidy up ends after the part the local model is at. */
  stopping: boolean;
  /** The text is Tidy up's, and the person has not typed since. */
  tidied: boolean;
  /** Deleted for good, here or somewhere else. */
  gone: boolean;
};

export class NoteDraft {
  /** What the page knows it by, from before a new Note has an id. */
  readonly key: string;
  readonly workspace: string;
  /** Started here, not opened from the list. */
  readonly made: boolean;
  /** On the page now, so it is not forgotten. */
  open = true;
  id: string | null;
  gone = false;
  body = "";
  private title = "";
  private note: Note | null = null;
  /** The project picked before the first save. */
  private picked = "";
  /** The words the server has, as they were typed: it trims some. */
  private saved: Words = { title: "", body: "" };
  private saving = false;
  private error = "";
  private clash = false;
  private busy: Busy | null = null;
  private stopping = false;
  private tidied = false;

  private timer: ReturnType<typeof setTimeout> | undefined;
  /** When the oldest words not yet saved were typed. */
  private since = 0;
  private running: Promise<boolean> | null = null;
  /** Saved since the server was last told that the person left the Note. */
  private touched = false;
  private left = false;
  private keep = false;
  /** Being deleted for good, with whatever was written in it. */
  private removing = false;
  /** What is on its way to the server. */
  private sent: Words | null = null;
  /** While the first reply is uncertain, repeat that save and send later words as edits. */
  private first: (Words & { id: string }) | null = null;
  /** The first reading, for what waits for the words. */
  private reading: Promise<void> | null = null;
  private listeners = new Set<() => void>();
  private view: DraftView;

  constructor(workspace: string, key: string, id: string | null) {
    this.workspace = workspace;
    this.key = key;
    this.id = id;
    this.made = id === null;
    this.view = this.look();
  }

  // ── What the page shows ─────────────────────────────────────

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  snapshot = () => this.view;
  private changed() {
    this.view = this.look();
    this.listeners.forEach((listener) => listener());
    lookForUnsaved();
  }
  private look(): DraftView {
    const { key, id, note, title, body, saving, clash, busy, stopping, tidied, gone, unsaved, blank } = this;
    // Words taken back need no saving: whatever was wrong with them is nothing to tell.
    const error = unsaved || !(note || this.made) ? this.error : "";
    return {
      key, id, note, title, body, saving, error, clash, busy, stopping, tidied, gone, unsaved, blank,
      heading: headingOf(title, body), project: note?.project ?? (this.picked || NOTES_PROJECT), trashed: !!note?.trashed_at,
      titledByModel: note?.titled_by === "model" && !!title && title === this.saved.title,
      byEcho: note?.made_by === "echo",
    };
  }

  get unsaved() { return FIELDS.some((field) => this[field] !== this.saved[field]); }
  get blank() { return !this.id && !this.title.trim() && !this.body.trim(); }
  /** Nothing would be lost, or stop, if the page forgot it. */
  get settled() { return !this.unsaved && !this.running && !this.busy; }
  /** A save of these words failed. */
  get failed() { return !!this.error && this.unsaved && !this.blank; }
  /** A last request, sent on as the page goes away, could not save these words: it failed
   * before, it is too long for that, or another one is still on its way. */
  get atRisk() {
    return this.failed || (this.unsaved && !this.blank && (new Blob([JSON.stringify([this.title, this.body])]).size > SENT_ON - 200
      || (!!this.sent && FIELDS.some((field) => this.sent?.[field] !== this[field]))));
  }

  // ── Reading ─────────────────────────────────────────────────

  /** Take in the server's answer. Words typed since the last save stay. */
  private take(answer: Note) {
    const before = this.note;
    for (const field of FIELDS) {
      if (before && answer[field] === before[field]) continue;
      if (this[field] === this.saved[field]) this[field] = this.saved[field] = answer[field];
    }
    this.note = answer;
    this.id = answer.id;
  }

  /** Take in an answer while words may wait here. Where they will replace another window's, those are kept as a version. */
  private meet(answer: Note) {
    const { note, sent } = this;
    if (note && FIELDS.some((field) => this[field] !== this.saved[field]
      && ![note[field], this[field], sent?.[field]].includes(answer[field]))) this.keep = this.clash = true;
    this.take(answer);
  }

  /** Read the Note again: a title or a move the local model made, or another window's words. */
  async refresh() {
    const { id } = this;
    if (!id || !this.note || this.unsaved || this.running || this.busy) return;
    const seen = this.view;
    let answer: Note;
    try {
      answer = await getNote(this.workspace, id);
    } catch (cause) {
      if (code(cause) === "missing") { this.gone = true; this.changed(); }
      return; // The next look may reach the server; what is shown stays.
    }
    // Typed, saved or acted on meanwhile: that answer is the newer one.
    if (seen !== this.view || JSON.stringify(answer) === JSON.stringify(this.note)) return;
    this.take(answer);
    this.changed();
  }

  /** The first reading of a Note the list shows; done at once when its words are here. */
  load(): Promise<void> {
    if (this.note || this.made) return Promise.resolve();
    return this.reading ??= this.read().finally(() => { this.reading = null; });
  }
  private async read() {
    const { id } = this;
    if (!id) return;
    this.error = "";
    this.changed();
    try {
      this.take(await getNote(this.workspace, id));
    } catch (cause) {
      if (code(cause) === "missing") this.gone = true;
      else this.error = said(cause);
    }
    this.changed();
  }

  // ── Writing ─────────────────────────────────────────────────

  write(words: Partial<Words>) {
    if (!this.unsaved) this.error = "";
    Object.assign(this, words);
    if (words.body !== undefined) this.tidied = false;
    if (this.unsaved) {
      this.since ||= Date.now();
      this.schedule(Math.max(0, Math.min(SAVE_AFTER_MS, this.since + SAVE_WITHIN_MS - Date.now())));
    }
    this.changed();
  }

  private schedule(ms: number) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.save(), ms);
  }

  /** Save what is not saved yet; true once the server has all of it.
   * `left`: the person went on to something else, so the Note is titled and
   * placed now. */
  save({ left = false } = {}): Promise<boolean> {
    clearTimeout(this.timer);
    this.left ||= left;
    return this.running ??= this.saveAll().finally(() => {
      this.running = this.sent = null;
      this.saving = false;
      this.changed();
    });
  }

  private async saveAll(): Promise<boolean> {
    for (;;) {
      const words = { title: this.title, body: this.body };
      const fields = FIELDS.filter((field) => words[field] !== this.saved[field]);
      const tell = this.left && !!this.note && (this.touched || !!fields.length);
      // A new Note is made by its first word, not by a space.
      if (!tell && (!fields.length || this.blank)) {
        this.error = "";
        break;
      }
      this.saving = true;
      this.sent = this.first ?? words;
      this.since = 0;
      this.changed();
      try {
        const { note } = this;
        if (!note) {
          const first = this.first ??= { id: newNoteId(), ...words };
          const answer = await createNote(this.workspace, { ...first, ...(this.picked && { project: this.picked }) });
          this.first = null;
          this.saved = { title: first.title, body: first.body };
          // On the first revision the server only trimmed our words. Leave
          // them as typed. A later edit or a model title is news on a retry.
          this.note = answer.revision > 1 || answer.titled_by === "model" ? { ...answer, ...this.saved } : answer;
          this.meet(answer);
          this.touched = true;
          this.error = "";
          continue;
        }
        const answer = await saveNote(this.workspace, note.id, {
          revision: note.revision, ...Object.fromEntries(fields.map((field) => [field, words[field]])),
          ...(tell && { done: true }), ...(this.keep && { keep: true }),
        });
        // What was sent is saved, whatever the server trimmed from it: only the other fields can hold news.
        const news = { ...note };
        for (const field of fields) {
          this.saved[field] = words[field];
          news[field] = answer[field];
        }
        this.note = news;
        this.take(answer);
        this.touched = !tell;
        if (tell) this.left = false;
        this.keep = false;
        this.error = "";
      } catch (cause) {
        if (!(await this.recover(cause))) return false;
      }
    }
    this.left = false;
    return true;
  }

  /** After a refused save: true when it can be sent again at once. */
  private async recover(cause: unknown): Promise<boolean> {
    const { note } = this;
    if (note && changedSinceShown(cause)) {
      try {
        this.meet(await getNote(this.workspace, note.id));
        return true;
      } catch (again) {
        cause = again;
      }
    }
    if (note && code(cause) === "missing") {
      this.gone = !this.unsaved || this.removing;
      if (this.gone) return false;
      // Deleted for good somewhere else: the words typed here become a Note of their own.
      this.note = this.id = null;
      this.picked = note.picked ? note.project : "";
      this.saved = { title: "", body: "" };
      return true;
    }
    if (note && code(cause) === "trashed") this.note = { ...note, trashed_at: note.trashed_at ?? Date.now() / 1000 };
    // A rejected first save can be corrected. A lost answer or a server
    // failure leaves its outcome uncertain, so keep its id for the retry.
    if (!note && cause instanceof ApiError && cause.status === 400) this.first = null;
    if (!(cause instanceof ApiError) || (cause.status >= 500 && note)) this.schedule(RETRY_MS);
    return this.refused(said(cause));
  }

  private refused(why: string): false {
    this.error = why;
    return false;
  }

  // ── Everything else ─────────────────────────────────────────

  /** Run `work` on the saved Note and show its answer; rejects with why it was not done. */
  private async act(work: (note: Note) => Promise<Note>) {
    if (!(await this.save())) throw new Error(this.error);
    if (!this.note) return;
    this.meet(await work(this.note));
    this.changed();
  }

  async pick(project: string) {
    if (!this.note) {
      this.picked = project;
      this.changed();
      return;
    }
    await this.act((note) => pickNoteProject(this.workspace, note.id, project));
  }

  /** Answer the move or the suggestion that is shown. */
  async decide(accept: boolean) {
    const shown = this.note?.move?.project;
    if (!shown) return;
    try {
      await this.act((note) => decideNoteMove(this.workspace, note.id, accept, shown));
    } catch (cause) {
      void this.refresh(); // It may be another one by now.
      throw cause;
    }
  }

  trash() { return this.act((note) => trashNote(this.workspace, note.id)); }
  /** Out of the Trash; then what could not be saved while it was there is. */
  async restore() {
    if (!this.note) return;
    this.meet(await restoreNote(this.workspace, this.note.id));
    await this.save();
    this.changed();
  }
  async remove() {
    this.removing = true;
    try {
      if (this.note) await removeNote(this.workspace, this.note.id);
    } catch (cause) {
      if (code(cause) !== "missing") { // Else it is gone already.
        this.removing = false;
        throw cause;
      }
    }
    clearTimeout(this.timer);
    this.saved = { title: this.title, body: this.body };
    this.gone = true;
    this.changed();
  }

  private async whileBusy(busy: Busy, work: () => Promise<void>) {
    if (this.busy) return;
    this.busy = busy;
    this.changed();
    try {
      await work();
    } finally {
      this.busy = null;
      this.stopping = false;
      this.changed();
    }
  }

  summarize() {
    return this.whileBusy("summarize", async () => {
      if (!(await this.save())) throw new Error(this.error);
      const { note } = this;
      if (!note) return;
      const { summary, summary_current } = await summarizeNote(this.workspace, note.id);
      // The person may have gone on writing: only the summary is news.
      if (this.note) this.note = { ...this.note, summary, summary_current: summary_current && this.note.revision === note.revision };
    });
  }

  /** The text cannot be changed meanwhile. False when the person stopped it. */
  async tidy(): Promise<boolean> {
    let done = false;
    await this.whileBusy("tidy", async () => {
      try {
        await this.act((note) => tidyNote(this.workspace, note.id, note.revision));
        done = this.tidied = true;
      } catch (cause) {
        if (!(code(cause) === "stopped")) throw cause;
      }
    });
    return done;
  }

  async stopTidying() {
    if (this.busy !== "tidy" || !this.id) return;
    this.stopping = true;
    this.changed();
    try {
      await stopTidyingNote(this.workspace, this.id);
    } catch (cause) {
      this.stopping = false;
      this.changed();
      throw cause;
    }
  }

  restoreVersion(number: number) {
    return this.whileBusy("restore", async () => {
      await this.act((note) => restoreNoteVersion(this.workspace, note.id, number, note.revision));
      this.tidied = false;
    });
  }

  /** The text as it was before Tidy up. */
  async bringBack() {
    if (!this.id) return;
    const { versions } = await getNoteVersions(this.workspace, this.id);
    const before = versions.find((version) => version.reason === "tidied");
    if (!before) throw new Error("The text before Tidy up is no longer kept.");
    await this.restoreVersion(before.number);
  }

  dismissClash() {
    this.clash = false;
    this.changed();
  }
}

function newNoteId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function headingOf(title: string, body: string): string {
  if (title.trim()) return title.trim();
  const first = body.split("\n").map((line) => line.trim().replace(/^#+/, "").trim()).find(Boolean) ?? "";
  return first.length <= 80 ? first : `${first.slice(0, 79).trimEnd()}…`;
}

export const UNREACHED = "Istaryo could not be reached.";
const said = (cause: unknown) => (cause instanceof ApiError ? cause.message : UNREACHED);
/** What the API calls the refusal: `missing`, `trashed`, `changed`, `stopped`, `model`. */
const code = (cause: unknown) => (cause instanceof ApiError ? cause.body.code : undefined);

// ── The Notes of this tab ─────────────────────────────────────────

const drafts = new Map<string, NoteDraft>();
let made = 0;

const watchers = new Set<() => void>();
let failed: readonly NoteDraft[] = [];
/** The Notes of this tab whose words could not be saved: another array only when they are others. */
export const unsavedDrafts = () => failed;
export const watchUnsaved = (watcher: () => void) => {
  watchers.add(watcher);
  return () => { watchers.delete(watcher); };
};
function lookForUnsaved() {
  const now = [...drafts.values()].filter((draft) => draft.failed);
  if (now.length === failed.length && now.every((draft, at) => draft === failed[at])) return;
  failed = now;
  watchers.forEach((watcher) => watcher());
}

/** A new Note, made on the server by its first word. */
export function newDraft(workspace: string): NoteDraft {
  const draft = new NoteDraft(workspace, `new-${++made}`, null);
  drafts.set(draft.key, draft);
  return draft;
}

/** The Note with this id: as it was left when words of it are not saved yet, else read again. */
export function openDraft(workspace: string, id: string): NoteDraft {
  const known = [...drafts.values()].find((draft) => draft.workspace === workspace && draft.id === id && !draft.gone);
  if (known) {
    known.open = true;
    void known.refresh();
    return known;
  }
  const draft = new NoteDraft(workspace, id, id);
  drafts.set(id, draft);
  void draft.load();
  return draft;
}

/** The person went on to something else: it is saved, titled and placed, and then forgotten unless something is left to do. */
export async function leaveDraft(draft: NoteDraft) {
  draft.open = false;
  await draft.save({ left: true });
  // The person may have come back to it meanwhile.
  if (!draft.open && draft.settled && drafts.get(draft.key) === draft) drafts.delete(draft.key);
}

let guarded = false;

/** Saves what is left when the page goes away, and asks before words are lost. It stays for as long as
 * the dashboard is open: words of a Note that was left may still wait while another page is shown. */
export function guardDrafts(): void {
  if (guarded) return;
  guarded = true;
  const save = (left: boolean) => { for (const draft of drafts.values()) if (draft.unsaved) void draft.save({ left }); };
  const away = () => save(true);
  // A phone may end the page once it is out of sight, without another word.
  const hidden = () => { if (document.visibilityState === "hidden") save(false); };
  // A desktop shell from before this page asks nothing: it would only stay, and could not even quit.
  const ask = (event: BeforeUnloadEvent) => {
    if (window.electronAPI && !window.electronAPI.asksBeforeLeaving) return;
    if ([...drafts.values()].some((draft) => draft.atRisk)) event.preventDefault();
  };
  window.addEventListener("pagehide", away);
  window.addEventListener("beforeunload", ask);
  document.addEventListener("visibilitychange", hidden);
}
