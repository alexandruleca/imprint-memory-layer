/** A Presentation's stream as the dashboard sends it (ADR 0418,
 * docs/public-link-channels.md): rrweb's events from the bridge, cut into
 * batches in their order, a key batch for each full snapshot, and what the
 * person shows besides the page (Annotations, Comments, the Chapter, where
 * they are), kept so every key batch carries it again. Annotations belong to
 * the page they were made on and Comments to the Version's entry page, so a
 * key batch carries those of the page shown, and the stream only theirs.
 * The person's place and pointer on the page shown (ADR 0426) go as they
 * come, and every key batch carries the latest of each, so a visitor who
 * joins lands at the person's place. Every batch leaves through
 * `withoutOrigin`, so nothing of it names the frame's addresses or the
 * Artifact origin's token. It holds no React state and reaches the server
 * only through `send`, so tests drive it with a clock of their own. */

import {
  STAND_IN_BASE, withoutOrigin, type Annotation, type Batch, type FrameOrigin, type PresenceSpot, type PresentEvent, type RrEvent,
  type ShownComment,
} from "./present-protocol";

/** How often the dashboard posts at least: an empty batch when nothing changed. */
export const KEEPALIVE_MS = 8_000;
/** How long after a failed post it asks the page for a new full snapshot. */
export const RETRY_MS = 2_000;

export type SessionOptions = {
  /** The person's display name, the presented Version's id and its entry page's path, for each key batch's `meta`. */
  name: string;
  version: string;
  entry: string;
  origin: FrameOrigin;
  /** Posts one batch: "ok", or "ended" when the server no longer presents the link; throws when it cannot. */
  send: (batch: Batch) => Promise<"ok" | "ended">;
  /** Asks the page's bridge for a full snapshot. */
  askSnapshot: () => void;
  /** The server ended the Presentation. */
  onEnded: () => void;
  now?: () => number;
  later?: (run: () => void, ms: number) => unknown;
};

export class PresentSession {
  private readonly options: SessionOptions;
  private readonly now: () => number;
  /** Whether a key batch went out since the start or the last failure: events before it help nobody. */
  private keyed = false;
  private pending: PresentEvent[] = [];
  private outbox: Batch[] = [];
  private draining: Promise<void> | null = null;
  private lastPost: number;
  private retrying = false;
  private ended = false;
  private annotations = new Map<string, Annotation>();
  private comments = new Map<string, ShownComment>();
  private canvas: Extract<PresentEvent, { k: "canvas" }> | null = null;
  private chapter: { title: string; slide?: string; t: number } | null = null;
  private where: { heading: string; t: number } | null = null;
  /** The person's place and pointer on the page shown, for each key batch. */
  private place: { spot: PresenceSpot; t: number } | null = null;
  private pointer: { spot: PresenceSpot; t: number } | null = null;
  private page: string;

  constructor(options: SessionOptions) {
    this.options = options;
    this.now = options.now ?? Date.now;
    this.lastPost = this.now();
    this.page = options.entry;
  }

  get live() { return !this.ended; }

  /** The frame opened another page of the Version: its full snapshot, next, starts a key batch for it. */
  setPage(page: string) {
    if (page === this.page) return;
    this.page = page;
    // The heading, the place and the pointer were the last page's; the new page's bridge says its own.
    this.where = null;
    this.place = null;
    this.pointer = null;
  }

  /** rrweb events the page emitted: passed on once a key batch went out. */
  takeEvents(events: RrEvent[]) {
    if (!this.keyed || this.ended) return;
    for (const e of events) this.pending.push({ k: "rr", e });
  }

  /** A full snapshot: what came before it goes first, then a key batch. */
  takeSnapshot(events: RrEvent[]) {
    if (this.ended) return;
    this.cut();
    this.outbox.push({ key: true, events: this.keyEvents(events) });
    this.keyed = true;
    void this.drain();
  }

  /** Canvas frames are opaque. Follow the board coordinates in each visitor's copy. */
  showCanvas(view: import("./present-protocol").CanvasView) {
    const first = !this.canvas;
    this.canvas = { k: "canvas", view };
    if (first) this.takeSnapshot([]);
    else this.queue(this.canvas);
  }

  setWhere(heading: string) {
    this.where = { heading, t: this.now() };
    this.queue({ k: "where", ...this.where });
  }

  /** The spot of content at the top of the person's view, on the page shown. */
  setPlace(spot: PresenceSpot) {
    this.place = { spot, t: this.now() };
    this.queue({ k: "place", page: this.page, ...this.place });
  }

  /** The spot under the person's pointer on the page shown, or null once it left the window. */
  setPointer(spot: PresenceSpot | null) {
    if (!spot && !this.pointer) return;
    this.pointer = spot ? { spot, t: this.now() } : null;
    this.queue({ k: "pointer", at: spot ? { page: this.page, spot } : null, t: this.now() });
  }

  addAnnotation(annotation: Annotation) {
    this.annotations.set(annotation.id, annotation);
    if (annotation.page === this.page) this.queue(annotationEvent(annotation));
  }

  removeAnnotation(id: string) {
    const removed = this.annotations.get(id);
    if (!removed) return;
    this.annotations.delete(id);
    if (removed.page === this.page) this.queue({ k: "annotation", id, op: "remove", t: this.now() });
  }

  /** The current Chapter travels in key batches too, including for late visitors. */
  showSlide(id: string, title: string) {
    if (this.chapter?.slide === id) return false;
    this.startChapter(title, id);
    return true;
  }

  startChapter(title: string, slide = this.chapter?.slide) {
    this.chapter = { title, ...(slide ? { slide } : {}), t: this.now() };
    this.queue({ k: "chapter", ...this.chapter });
  }

  /** The Comments shown to visitors now, on the entry page: new or changed ones are added, the rest hidden. */
  showComments(shown: ShownComment[]) {
    const next = new Map(shown.map((comment) => [comment.id, comment]));
    const here = this.page === this.options.entry;
    for (const id of [...this.comments.keys()]) {
      if (next.has(id)) continue;
      this.comments.delete(id);
      if (here) this.queue({ k: "comment", id, op: "hide", t: this.now() });
    }
    for (const comment of shown) {
      const before = this.comments.get(comment.id);
      if (before && JSON.stringify(before) === JSON.stringify(comment)) continue;
      this.comments.set(comment.id, comment);
      if (here) this.queue({ k: "comment", op: "add", ...comment, t: this.now() });
    }
  }

  /** Called a few times a second: posts what waits, and keeps the Presentation alive. */
  tick() {
    if (this.ended) return;
    this.cut();
    if (!this.outbox.length && !this.draining && this.now() - this.lastPost >= KEEPALIVE_MS) {
      this.outbox.push({ key: false, events: [] });
    }
    void this.drain();
  }

  /** The person stops: what waits, then the end, all posted before this resolves. */
  async stop() {
    if (this.ended) return;
    if (this.keyed) this.pending.push({ k: "end", reason: "stopped" });
    this.cut();
    // A drain about to finish may not see the last batch: drain until none waits.
    while (this.outbox.length && !this.ended) await this.drain();
    this.ended = true;
  }

  /** The Presentation is over: nothing more is posted. */
  close() {
    this.ended = true;
    this.pending = [];
    this.outbox = [];
  }

  private keyEvents(snapshot: RrEvent[]): PresentEvent[] {
    const t = this.now();
    const comments = this.page === this.options.entry ? [...this.comments.values()] : [];
    return [
      { k: "meta", name: this.options.name, version: this.options.version, base: STAND_IN_BASE, page: this.page },
      ...(this.canvas ? [this.canvas] : []),
      ...snapshot.map((e): PresentEvent => ({ k: "rr", e })),
      ...[...this.annotations.values()].filter((annotation) => annotation.page === this.page).map(annotationEvent),
      ...comments.map((comment): PresentEvent => ({ k: "comment", op: "add", ...comment, t })),
      ...(this.chapter ? [{ k: "chapter" as const, ...this.chapter }] : []),
      ...(this.where ? [{ k: "where" as const, ...this.where }] : []),
      ...(this.place ? [{ k: "place" as const, page: this.page, ...this.place }] : []),
      ...(this.pointer ? [{ k: "pointer" as const, at: { page: this.page, spot: this.pointer.spot }, t: this.pointer.t }] : []),
    ];
  }

  private queue(event: PresentEvent) {
    // Before the first key batch it is kept for that batch, which carries it.
    if (this.keyed && !this.ended) this.pending.push(event);
  }

  private cut() {
    if (this.pending.length) this.outbox.push({ key: false, events: this.pending.splice(0) });
  }

  private drain(): Promise<void> {
    if (!this.draining) this.draining = this.post().finally(() => { this.draining = null; });
    return this.draining;
  }

  private async post() {
    while (this.outbox.length && !this.ended) {
      // The one way out: whatever an event carries (the page's text in a heading, a Comment's or an
      // Annotation's passage, rrweb's addresses), the frame's addresses and the token are replaced.
      const batch = withoutOrigin(this.outbox[0], this.options.origin);
      if (!batch) {
        this.failed();
        return;
      }
      let answer: "ok" | "ended";
      try {
        answer = await this.options.send(batch);
      } catch {
        this.failed();
        return;
      }
      this.outbox.shift();
      this.lastPost = this.now();
      if (answer === "ended") {
        this.close();
        this.options.onEnded();
        return;
      }
    }
  }

  /** A batch did not reach the server: visitors would miss part of the page, so
   * everything waiting goes, and a new full snapshot starts again from scratch. */
  private failed() {
    this.outbox = [];
    this.pending = [];
    this.keyed = false;
    if (this.retrying) return;
    this.retrying = true;
    (this.options.later ?? setTimeout)(() => {
      this.retrying = false;
      if (!this.ended) this.options.askSnapshot();
    }, RETRY_MS);
  }
}

function annotationEvent({ id, shape, pin, to, text, t }: Annotation): PresentEvent {
  return { k: "annotation", id, op: "add", shape, pin, to, text, t };
}

/** A new Annotation's id: short, as the bridge and the stream take it. */
export function annotationId(): string {
  const bytes = new Uint8Array(6);
  crypto.getRandomValues(bytes);
  return `a${Array.from(bytes, (b) => b.toString(36).padStart(2, "0")).join("").slice(0, 10)}`;
}

