/** Who is at a Presentation, as the person's dashboard shows it (ADR 0425,
 * docs/public-link-channels.md, Presence): the visitors the person's server
 * names on the events stream, their pointers and their pings, and where the
 * presented page's bridge found their spots in the frame's view. The
 * dashboard draws them in a layer of its own above the frame and never posts
 * them: nothing here reaches `PresentSession`, so neither visitors nor a Demo
 * get them. It holds no React state, so pointers moving ten times a second
 * redraw only what subscribes, and tests drive it without a page. */

import {
  MAX_PRESENCE, presenceColour, type Located, type LocatedWhere, type LocateSpot, type PresenceAt, type PresenceSpot, type PresenceVisitor, type StreamEvent,
} from "./present-protocol";

/** How long a ping shows. */
export const PING_MS = 3_000;
/** The most pings shown at once: a few seconds of every visitor's, at one every 2 seconds each. */
const MAX_PINGS = 200;

export type Ping = { key: string; id: number; at: PresenceAt };
export type PresenceState = {
  /** Everyone present, in the server's order. */
  visitors: readonly PresenceVisitor[];
  /** The pointers shown, by visitor. */
  pointers: ReadonlyMap<number, PresenceAt>;
  /** Pings shown now, each for `PING_MS`. */
  pings: readonly Ping[];
  /** The person's switch: visitors' pointers drawn or not. Pings show either way. */
  showPointers: boolean;
  /** Where the bridge last found the spots asked for, on the page they were asked for, by key. */
  places: { page: string; at: ReadonlyMap<string, Located> } | null;
};
/** A spot of the page shown to find in the view: a pointer's (`v<id>`) or a ping's (`p<n>`). */
export type Wanted = { key: string; pin: PresenceSpot };
/** Where Go to takes the person: a page of the Version, and the spot to scroll into view there, if any. */
export type Target = { page: string; pin: PresenceSpot | null };

export type DrawnPointer = { id: number; name: string; colour: string; x: number; y: number };
/** A visitor whose pointer or ping is on the page shown, past an edge of the view. */
export type DrawnTag = { id: number; name: string; colour: string; edge: Exclude<LocatedWhere, "in">; x: number; y: number; ping: boolean };
export type DrawnPing = { key: string; id: number; colour: string; x: number; y: number };
export type Drawn = { pointers: DrawnPointer[]; tags: DrawnTag[]; pings: DrawnPing[] };

const EMPTY: PresenceState = { visitors: [], pointers: new Map(), pings: [], showPointers: true, places: null };

/** How a visitor is named where they are drawn and listed. */
export const visitorName = (visitor: PresenceVisitor | undefined) => visitor?.name || "A visitor";

/** A follower's pointer is where they see it in the person's view; anyone else's is found by its spot. */
const byView = (visitor: PresenceVisitor | undefined, at: PresenceAt) => !!visitor?.following && at.view !== null;

export class PresenceStore {
  private state: PresenceState = EMPTY;
  private readonly listeners = new Set<() => void>();
  /** The last `locate`: its number, the page it asked about, and the key of each spot by its id. */
  private asked: { seq: number; page: string; keys: string[] } | null = null;
  private seq = 0;
  private pinged = 0;
  private readonly timers = new Set<unknown>();
  private readonly pingListeners = new Set<(ping: Ping, visitor: PresenceVisitor | undefined) => void>();
  private readonly later: (run: () => void, ms: number) => unknown;
  private readonly cancel: (timer: unknown) => void;

  constructor(options: { later?: (run: () => void, ms: number) => unknown; cancel?: (timer: unknown) => void } = {}) {
    this.later = options.later ?? ((run, ms) => setTimeout(run, ms));
    this.cancel = options.cancel ?? ((timer) => clearTimeout(timer as ReturnType<typeof setTimeout>));
  }

  /** For `useSyncExternalStore`: the same object until something changes. */
  readonly snapshot = () => this.state;
  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  /** Told of each ping as it comes, with the visitor when they are present: the dashboard offers Go to. */
  readonly onPing = (listener: (ping: Ping, visitor: PresenceVisitor | undefined) => void) => {
    this.pingListeners.add(listener);
    return () => { this.pingListeners.delete(listener); };
  };

  /** One of the events stream's presence events; false for any other event. */
  take(event: StreamEvent): boolean {
    if (event.type === "presence") {
      const present = new Set(event.visitors.map((visitor) => visitor.id));
      const pointers = new Map([...this.state.pointers].filter(([id]) => present.has(id)));
      this.set({ visitors: event.visitors, pointers });
    } else if (event.type === "pointers") {
      const pointers = new Map(this.state.pointers);
      for (const { id, at } of event.p) {
        if (at) pointers.set(id, at);
        else pointers.delete(id);
      }
      this.set({ pointers });
    } else if (event.type === "ping") {
      this.pinged += 1;
      const ping: Ping = { key: `p${this.pinged}`, id: event.id, at: event.at };
      this.set({ pings: [...this.state.pings.slice(1 - MAX_PINGS), ping] });
      const timer = this.later(() => {
        this.timers.delete(timer);
        this.set({ pings: this.state.pings.filter((shown) => shown.key !== ping.key) });
      }, PING_MS);
      this.timers.add(timer);
      const visitor = this.state.visitors.find((present) => present.id === event.id);
      for (const listener of this.pingListeners) listener(ping, visitor);
    } else {
      return false;
    }
    return true;
  }

  setShowPointers(on: boolean) {
    if (on !== this.state.showPointers) this.set({ showPointers: on });
  }

  /** The next `locate` for these spots of `page` (`wantedSpots`), recorded so its answer can be read; null when
   * there is nothing to ask and the bridge was asked nothing either. */
  locate(page: string, wanted: Wanted[]): { seq: number; spots: LocateSpot[] } | null {
    if (!wanted.length && !this.asked?.keys.length) return null;
    // The bridge refuses an ask of more spots than it answers; pointers come first in `wantedSpots`, so past the
    // limit the newest pings are the ones not placed.
    const asked = wanted.slice(0, MAX_PRESENCE);
    this.seq += 1;
    this.asked = { seq: this.seq, page, keys: asked.map((spot) => spot.key) };
    return { seq: this.seq, spots: asked.map((spot, id) => ({ id, page, pin: spot.pin })) };
  }

  /** The bridge's answer: only to the last `locate`, and only for the ids it asked about. */
  located(answer: { seq: number; at: Located[] }) {
    const asked = this.asked;
    if (!asked || answer.seq !== asked.seq) return;
    const at = new Map<string, Located>();
    for (const spot of answer.at) {
      const key = asked.keys[spot.id];
      if (key !== undefined) at.set(key, spot);
    }
    this.set({ places: { page: asked.page, at } });
  }

  /** The Presentation ended: nobody is present any more. */
  reset() {
    for (const timer of this.timers) this.cancel(timer);
    this.timers.clear();
    this.asked = null;
    this.state = { ...EMPTY, showPointers: this.state.showPointers };
    this.emit();
  }

  private set(change: Partial<PresenceState>) {
    this.state = { ...this.state, ...change };
    this.emit();
  }

  private emit() {
    for (const listener of this.listeners) listener();
  }
}

/** The spots of `page` the bridge must find: visitors' pointers (while shown) and pings there that are not drawn by
 * the person's view. */
export function wantedSpots(state: PresenceState, page: string): Wanted[] {
  const roster = new Map(state.visitors.map((visitor) => [visitor.id, visitor]));
  const wanted: Wanted[] = [];
  if (state.showPointers) {
    for (const [id, at] of state.pointers) {
      const visitor = roster.get(id);
      if (visitor && !visitor.hidden && at.page === page && !byView(visitor, at)) wanted.push({ key: `v${id}`, pin: at.spot });
    }
  }
  for (const ping of state.pings) {
    if (ping.at.page === page && !byView(roster.get(ping.id), ping.at)) wanted.push({ key: ping.key, pin: ping.at.spot });
  }
  return wanted;
}

/** What the layer above the frame draws while it shows `page`: followers by their view, the rest where the bridge
 * found their spot, past an edge as a name tag; a spot on another page is not drawn. */
export function drawnOn(state: PresenceState, page: string): Drawn {
  const roster = new Map(state.visitors.map((visitor) => [visitor.id, visitor]));
  const found = state.places?.page === page ? state.places.at : null;
  const placeOf = (key: string, visitor: PresenceVisitor | undefined, at: PresenceAt): Located | null => {
    if (at.page !== page) return null;
    if (byView(visitor, at) && at.view) return { id: 0, x: at.view.x, y: at.view.y, where: "in" };
    return found?.get(key) ?? null;
  };
  const drawn: Drawn = { pointers: [], tags: [], pings: [] };
  const tags = new Map<number, DrawnTag>();
  if (state.showPointers) {
    for (const [id, at] of state.pointers) {
      const visitor = roster.get(id);
      const place = visitor && !visitor.hidden ? placeOf(`v${id}`, visitor, at) : null;
      if (!place || !visitor) continue;
      const shown = { id, name: visitorName(visitor), colour: presenceColour(id), x: place.x, y: place.y };
      if (place.where === "in") drawn.pointers.push(shown);
      else tags.set(id, { ...shown, edge: place.where, ping: false });
    }
  }
  for (const ping of state.pings) {
    const visitor = roster.get(ping.id);
    const place = placeOf(ping.key, visitor, ping.at);
    if (!place) continue;
    const colour = presenceColour(ping.id);
    if (place.where === "in") drawn.pings.push({ key: ping.key, id: ping.id, colour, x: place.x, y: place.y });
    else tags.set(ping.id, { id: ping.id, name: visitorName(visitor), colour, edge: place.where, x: place.x, y: place.y, ping: true });
  }
  drawn.tags = [...tags.values()];
  return drawn;
}

/** Where Go to takes the person for a visitor who does not follow: their page of the Version, and their pointer's
 * spot when it is on that page. Null for a follower, who sees what the person sees, or a page the Version does not
 * list. */
export function targetOf(state: PresenceState, visitor: PresenceVisitor, files: ReadonlySet<string>): Target | null {
  if (visitor.following) return null;
  const pointer = state.pointers.get(visitor.id);
  const page = visitor.where?.page ?? pointer?.page;
  if (!page || !files.has(page)) return null;
  return { page, pin: pointer?.page === page ? pointer.spot : null };
}
