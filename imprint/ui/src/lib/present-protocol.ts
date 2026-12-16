/** The dashboard's side of a Presentation (ADR 0418): the bridge's messages,
 * which `imprint/artifacts/present.js` documents, and the Presentation events
 * and local API events of docs/public-link-channels.md. The presented page
 * runs at an opaque origin, so its messages arrive from the origin "null":
 * the dashboard takes one only when `event.source` is its frame's window,
 * and only in the shapes read here, rebuilt field by field. The page's own
 * scripts share that window and can send the same messages, so what the
 * bridge sends is the page's: the dashboard passes it on to visitors, whose
 * viewer replays it in a sandbox, and never acts on it otherwise. Every
 * message carries the key of the folder the Version is presented under,
 * which a site outside the Version opened in the frame does not know. This
 * file imports only the pin protocol, so tests read it.
 *
 * Presence (ADR 0425): the person's server names every visitor of the
 * Presentation on the events stream, with their pointers and pings. The
 * dashboard draws them in a layer of its own above the frame, never in the
 * page, and asks the bridge only where a spot is (`locate`) and to scroll one
 * into view (`goto`): spots and numbers, never a name. None of it is in what
 * the dashboard posts.
 *
 * The person's place and pointer (ADR 0426): the bridge also tells the spot
 * of content at the top of the person's view and the one under their pointer,
 * which the dashboard posts as `place` and `pointer` events, so that a visitor
 * who follows in their own copy, laid out at their own size, is kept at the
 * same content with the person's pointer drawn on it. A Demo keeps neither
 * (`LIVE_ONLY_KINDS`). */

import { readSpot, type PinSpot } from "./pin-protocol";

/** One rrweb event, as rrweb 2.4.0's recorder emits it. */
export type RrEvent = { type: number; data: Record<string, unknown>; timestamp: number };

/** What the bridge tells the dashboard. */
export type BridgeMessage =
  /** The bridge runs in the page at `page`, its path inside the Version, of the Version at `version`
   * (`<workspace>/<artifact>/<version>` on the origin); either null when it is not one. `seq` is the
   * dashboard's `hello` it answers, absent when the bridge just started. */
  | { type: "ready"; page: string | null; version: string | null; seq?: number }
  | { type: "events"; events: RrEvent[] }
  /** rrweb's Meta and FullSnapshot events, in that order. */
  | { type: "snapshot"; events: RrEvent[] }
  | { type: "where"; heading: string }
  /** Where the spots of the dashboard's `locate` numbered `seq` are in the frame's view, those on this page. */
  | { type: "located"; seq: number; at: Located[] }
  /** The person's place (ADR 0426): the spot of content at the top of their view. */
  | { type: "place"; spot: PresenceSpot }
  /** The spot under the person's pointer, null once it left the window. */
  | { type: "pointer"; spot: PresenceSpot | null };

/** A spot of a `locate` in the frame's view, in CSS pixels from its top left corner; `where` says whether that is
 * inside the view or past which of its edges. */
export type Located = { id: number; x: number; y: number; where: LocatedWhere };
export type LocatedWhere = "in" | "above" | "below" | "left" | "right";

/** A visitor's spot: an element or a point, never a passage. */
export type PresenceSpot = Extract<PinSpot, { type: "element" | "point" }>;
/** Where a visitor's pointer or ping is: the page of the Version they see, the spot under it there, and, while they
 * follow, the same point in the person's view (the person's CSS pixels); `view` is null otherwise. */
export type PresenceAt = { page: string; spot: PresenceSpot; view: { x: number; y: number } | null };
/** A visitor of the Presentation as the person's server names them: by the relay's number for their connection, the
 * name they chose (or `Visitor N`), whether they follow, hid their pointer or use a touch screen, and, while they do
 * not follow, the page and heading they are at. */
export type PresenceVisitor = {
  id: number; name: string; following: boolean; hidden: boolean; touch: boolean;
  where: { page: string; heading: string } | null;
};
/** One spot the dashboard asks the bridge to find: `id` is the dashboard's own number for it in that `locate`. */
export type LocateSpot = { id: number; page: string; pin: PresenceSpot };

export type AnnotationShape = "callout" | "highlight" | "arrow";
/** An Annotation the person drew, as the bridge draws it and the stream carries it, on the
 * Version's page at `page` (the stream leaves that out: it carries only the page's own). */
export type Annotation = { id: string; shape: AnnotationShape; pin: PinSpot; to: PinSpot | null; text: string; t: number; page: string };
/** A Comment shown to visitors as a pin. */
export type ShownComment = {
  id: string; pin: PinSpot; label: string; author: "person" | "visitor"; name: string; text: string;
};

/** One element of a batch's `events` (docs/public-link-channels.md, Presentation events). */
export type CanvasView = { page: string; screen: string | null; x: number; y: number; width: number; height: number };
export type PresentEvent =
  | { k: "canvas"; view: CanvasView }
  | { k: "meta"; name: string; version: string; base: string; page: string }
  | { k: "rr"; e: RrEvent }
  | { k: "where"; heading: string; t: number }
  | { k: "annotation"; id: string; op: "add"; shape: AnnotationShape; pin: PinSpot; to: PinSpot | null; text: string; t: number }
  | { k: "annotation"; id: string; op: "remove"; t: number }
  | { k: "chapter"; title: string; slide?: string; t: number }
  | ({ k: "comment"; op: "add"; t: number } & ShownComment)
  | { k: "comment"; id: string; op: "hide"; t: number }
  /** Where the person is (ADR 0426): the page of the Version and the spot of content at the top of their view, which
   * a visitor following in their own copy keeps at the top of theirs. */
  | { k: "place"; page: string; spot: PresenceSpot; t: number }
  /** The person's pointer, drawn by its spot in a visitor's own copy; `at` null once it left the window. */
  | { k: "pointer"; at: { page: string; spot: PresenceSpot } | null; t: number }
  | { k: "end"; reason: "stopped" };

/** The events only a live Presentation needs: a Demo replays the person's view itself, whose rrweb events carry the
 * scroll and the pointer, and keeps neither (ADR 0426). */
export const LIVE_ONLY_KINDS: ReadonlySet<PresentEvent["k"]> = new Set(["place", "pointer", "canvas"]);

export type Batch = { key: boolean; events: PresentEvent[] };

/** What the person's server says on the events stream. */
export type StreamEvent =
  | { type: "snapshot" }
  | { type: "visitors"; count: number }
  | { type: "comment"; id: string }
  | { type: "end"; reason: string }
  /** Everyone present now, on each change. */
  | { type: "presence"; visitors: PresenceVisitor[] }
  /** The pointers that moved; `at` null for one that left or was hidden. */
  | { type: "pointers"; p: { id: number; at: PresenceAt | null }[] }
  | { type: "ping"; id: number; at: PresenceAt };

/** A visitor's colour: their number modulo 8 in this list, the same for the person and every visitor. */
export const PRESENCE_COLOURS = ["#e11d48", "#2563eb", "#16a34a", "#d97706", "#7c3aed", "#0891b2", "#db2777", "#65a30d"] as const;
export const presenceColour = (id: number) => PRESENCE_COLOURS[id % PRESENCE_COLOURS.length];

/** rrweb's event types, Meta and FullSnapshot. */
export const RR_META = 4;
export const RR_FULL_SNAPSHOT = 2;
/** The bridge's limits (present.js). */
export const HEADING_CHARS = 200;
export const ANNOTATION_TEXT_CHARS = 500;
export const CHAPTER_CHARS = 120;
const MAX_EVENTS = 10_000;
/** The most of one message's events, as JSON: far above any page's snapshot. */
const MAX_JSON_CHARS = 64 * 1024 * 1024;

/** The prefix that stands for the Version's files in what visitors get: the
 * frame's own prefix holds the Artifact origin's token (ADR 0407), which
 * never leaves the device. The viewer replaces it with its own copy's. */
export const STAND_IN_BASE = "https://version.imprint.invalid/";
const STAND_IN_ORIGIN = "https://origin.imprint.invalid/";

/** Where the frame's Version lives: its folder's address, and the origin's
 * address with its token, from the Version's frame address
 * (`<origin>/<token>/<workspace>/<artifact>/<version>/<path>`); while it is
 * presented, also the folder it is presented under (`presentedView`). */
export type FrameOrigin = { base: string; root: string; token: string; presented?: string };

/** The presented folder's key: 16 random bytes, as imprint/artifacts/origin.py takes it. */
const PRESENT_KEY = /^[A-Za-z0-9_-]{16,64}$/;
/** A file's path inside a Version (imprint/artifacts/files.py, clean_path). */
const VERSION_PATH = /^[A-Za-z0-9_][A-Za-z0-9._-]*(\/[A-Za-z0-9_][A-Za-z0-9._-]*)*$/;
const MAX_PATH_CHARS = 512;
/** A Version's folder on the origin, `<workspace>/<artifact>/<version>`. */
const VERSION_FOLDER = /^[A-Za-z0-9_.-]{1,128}\/[A-Za-z0-9_.-]{1,128}\/[A-Za-z0-9_.-]{1,128}$/;
/** Presence's limits: the relay's numbers for visitor connections, a visitor's name as the device shows it (60
 * characters, and " (visitor)" after the person's own name), the person's view in CSS pixels, and the most
 * visitors or spots one message names, far above a link's visitor cap. */
const MAX_VISITOR_ID = 2_147_483_647;
const PRESENCE_NAME_CHARS = 70;
const MAX_VIEW = 100_000;
export const MAX_PRESENCE = 500;
/** How far outside the view a located spot may be: beyond any page's length. */
const MAX_LOCATED = 10_000_000;
const LOCATED_WHERE = new Set<LocatedWhere>(["in", "above", "below", "left", "right"]);
/** Control and direction characters, which a name the server passes on should not hold anyway. */
// eslint-disable-next-line no-control-regex
const UNPRINTABLE = /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/g;

export function presentKey(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** The Version's frame address under the folder the Artifact origin presents it
 * from, `<version>/.present-<key>/<path>`: every page the person opens there
 * carries the pin tool, rrweb's recorder and the Presentation bridge. */
export function presentedView(view: string, key: string): string | null {
  const origin = frameOrigin(view);
  if (!origin || !PRESENT_KEY.test(key)) return null;
  return `${origin.base}.present-${key}/${view.slice(origin.base.length)}`;
}

/** The address of the Version's page `target` in the presented folder, as Go to opens it. The entry opens as the
 * frame first opened it (`view`, the Version's own address with the pin tool asked): a document, diagram, picture
 * or code Version is shown by the origin's `?view` of its entry, without which the frame gets the raw file and no
 * bridge. */
export function presentedPage(origin: FrameOrigin & { presented: string }, target: string, entry: string, view: string): string {
  if (target === entry && view.startsWith(origin.base)) return `${origin.presented}${view.slice(origin.base.length)}`;
  return `${origin.presented}${target.split("/").map(encodeURIComponent).join("/")}`;
}

/** The frame's addresses with the presented folder's. */
export function presentedOrigin(view: string, key: string): FrameOrigin | null {
  const origin = frameOrigin(view);
  return origin && PRESENT_KEY.test(key) ? { ...origin, presented: `${origin.base}.present-${key}/` } : null;
}

/** The Version's folder on the origin, as the bridge says it in `ready`. */
export function versionFolder(origin: FrameOrigin): string {
  return origin.base.slice(origin.root.length, -1);
}

export function frameOrigin(view: string): FrameOrigin | null {
  let url: URL;
  try { url = new URL(view); } catch { return null; }
  const parts = url.pathname.split("/");
  if (parts.length < 6 || parts.slice(1, 5).some((part) => !part)) return null;
  const root = `${url.origin}/${parts[1]}/`;
  return { base: `${root}${parts.slice(2, 5).join("/")}/`, root, token: parts[1] };
}

/** A value (a batch, as the session posts it) as JSON with the frame's
 * addresses and the origin's token replaced by stand-ins wherever they are,
 * read back: a plain copy without anything JSON cannot carry. Null when it
 * cannot be read, or is larger than any page's. */
export function withoutOrigin<T>(value: T, origin: FrameOrigin): T | null {
  let json: string | undefined;
  try { json = JSON.stringify(value); } catch { return null; }
  if (json === undefined || json.length > MAX_JSON_CHARS) return null;
  // The presented folder first: its files are the Version's own.
  if (origin.presented) json = json.split(origin.presented).join(STAND_IN_BASE);
  json = json.split(origin.base).join(STAND_IN_BASE).split(origin.root).join(STAND_IN_ORIGIN);
  // A token a page's own script wrote out (its address, say) goes too; a short
  // one, as in tests, could match ordinary text.
  if (origin.token.length >= 16) json = json.split(origin.token).join("token");
  return JSON.parse(json) as T;
}

function readRrEvent(value: unknown): RrEvent | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const event = value as Record<string, unknown>;
  const { type, timestamp, data } = event;
  if (typeof type !== "number" || !Number.isInteger(type) || type < 0 || type > 6) return null;
  if (typeof timestamp !== "number" || !Number.isFinite(timestamp)) return null;
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  return { type, data: data as Record<string, unknown>, timestamp };
}

function readRrEvents(value: unknown): RrEvent[] | null {
  if (!Array.isArray(value) || value.length > MAX_EVENTS) return null;
  const events = value.map(readRrEvent);
  return events.every((event): event is RrEvent => event !== null) ? events : null;
}

/** One message from the bridge of the folder presented with `key` in its
 * documented shape, rebuilt from the fields it may carry; null for anything
 * else. Events keep their data as the page made it: `withoutOrigin` copies
 * them before they leave. */
export function readBridgeMessage(data: unknown, key: string): BridgeMessage | null {
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  const message = data as Record<string, unknown>;
  if (message.imprint !== "present" || message.v !== 1 || !PRESENT_KEY.test(key) || message.key !== key) return null;
  switch (message.type) {
    case "ready": {
      const { page, version, seq } = message;
      if (seq !== undefined && !(typeof seq === "number" && Number.isSafeInteger(seq) && seq > 0)) return null;
      return {
        type: "ready",
        page: typeof page === "string" && page.length <= MAX_PATH_CHARS && VERSION_PATH.test(page) ? page : null,
        version: typeof version === "string" && VERSION_FOLDER.test(version) ? version : null,
        ...(seq === undefined ? {} : { seq }),
      };
    }
    case "events": {
      const events = readRrEvents(message.events);
      return events && events.length ? { type: "events", events } : null;
    }
    case "snapshot": {
      const events = readRrEvents(message.events);
      if (!events || events.length !== 2 || events[0].type !== RR_META || events[1].type !== RR_FULL_SNAPSHOT) return null;
      return { type: "snapshot", events };
    }
    case "where":
      return typeof message.heading === "string" && message.heading.length <= HEADING_CHARS
        ? { type: "where", heading: message.heading } : null;
    case "located": {
      const { seq, at } = message;
      if (!positive(seq) || !Array.isArray(at) || at.length > MAX_PRESENCE) return null;
      const spots = at.map(readLocated);
      return spots.every((spot): spot is Located => spot !== null) ? { type: "located", seq, at: spots } : null;
    }
    case "place": {
      const spot = readContentSpot(message.spot);
      return spot ? { type: "place", spot } : null;
    }
    case "pointer": {
      if (message.spot === null) return { type: "pointer", spot: null };
      const spot = readContentSpot(message.spot);
      return spot ? { type: "pointer", spot } : null;
    }
    default:
      return null;
  }
}

/** The longest path of an element spot a visitor's viewer takes (cmd/share/present.js `validPin`, as pin.js). */
const MAX_SPOT_PATH = 2048;

/** A spot of content the bridge found (the person's place or pointer), rebuilt: an element or a point, never a
 * passage, its path within the pin protocol's limits; null otherwise. */
function readContentSpot(value: unknown): PresenceSpot | null {
  const spot = readSpot(value);
  if (!spot || spot.type === "board" || spot.type === "passage" || (spot.type === "element" && spot.path.length > MAX_SPOT_PATH)) return null;
  return spot;
}

const positive = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value > 0;

function readLocated(value: unknown): Located | null {
  if (!isRecord(value)) return null;
  const { id, x, y, where } = value;
  const near = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && Math.abs(n) <= MAX_LOCATED;
  if (typeof id !== "number" || !Number.isInteger(id) || id < 0 || id >= MAX_PRESENCE || !near(x) || !near(y)) return null;
  return typeof where === "string" && LOCATED_WHERE.has(where as LocatedWhere) ? { id, x, y, where: where as LocatedWhere } : null;
}

/** A message for the bridge; `hello` asks the page in the frame to answer with `ready` and the same `seq`. `locate`
 * asks where these spots of this page are in the view, answered by `located` with the same `seq`, then again while
 * the view scrolls or the page moves; `goto` scrolls a spot of this page into view. Both carry the Presentation's
 * key, and spots alone: never who they are. */
export function toBridge(message: { type: "snapshot" } | { type: "stop" } | { type: "hello"; seq: number }
  | { type: "annotations"; annotations: Pick<Annotation, "id" | "shape" | "pin" | "to" | "text">[] }
  | { type: "locate"; key: string; seq: number; spots: LocateSpot[] }
  | { type: "goto"; key: string; page: string; pin: PresenceSpot }) {
  return { imprint: "present", v: 1, ...message };
}

const isRecord = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const versionPath = (value: unknown): value is string => typeof value === "string" && value.length <= MAX_PATH_CHARS && VERSION_PATH.test(value);
const visitorId = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 1 && value <= MAX_VISITOR_ID;

/** A visitor's pointer or ping position from the stream, rebuilt; null when it is not one. */
export function readPresenceAt(value: unknown): PresenceAt | null {
  if (!isRecord(value) || !versionPath(value.page)) return null;
  const spot = readSpot(value.spot);
  if (!spot || spot.type === "board" || spot.type === "passage") return null;
  const { view } = value;
  if (view === undefined || view === null) return { page: value.page, spot, view: null };
  const inView = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0 && n <= MAX_VIEW;
  if (!isRecord(view) || !inView(view.x) || !inView(view.y)) return null;
  return { page: value.page, spot, view: { x: view.x, y: view.y } };
}

function readVisitor(value: unknown): PresenceVisitor | null {
  if (!isRecord(value) || !visitorId(value.id) || typeof value.name !== "string") return null;
  const { where } = value;
  const place = isRecord(where) && versionPath(where.page) && typeof where.heading === "string" && where.heading.length <= HEADING_CHARS
    ? { page: where.page, heading: where.heading } : null;
  return {
    id: value.id, name: value.name.replace(UNPRINTABLE, "").trim().slice(0, PRESENCE_NAME_CHARS),
    following: value.following === true, hidden: value.hidden === true, touch: value.touch === true, where: place,
  };
}

/** One event of the local API's events stream, or null. */
export function readStreamEvent(value: unknown): StreamEvent | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const event = value as Record<string, unknown>;
  switch (event.type) {
    case "snapshot":
      return { type: "snapshot" };
    case "visitors":
      return typeof event.count === "number" && Number.isInteger(event.count) && event.count >= 0
        ? { type: "visitors", count: event.count } : null;
    case "comment":
      return typeof event.id === "string" && /^C-[a-z0-9]{1,16}$/.test(event.id) ? { type: "comment", id: event.id } : null;
    case "end":
      return { type: "end", reason: typeof event.reason === "string" && /^[a-z-]{1,40}$/.test(event.reason) ? event.reason : "ended" };
    // A visitor or pointer the server could not have meant is left out, not the rest with it.
    case "presence": {
      if (!Array.isArray(event.visitors) || event.visitors.length > MAX_PRESENCE) return null;
      const visitors = event.visitors.map(readVisitor).filter((visitor): visitor is PresenceVisitor => visitor !== null);
      return { type: "presence", visitors: visitors.filter((visitor, index) => visitors.findIndex((other) => other.id === visitor.id) === index) };
    }
    case "pointers": {
      if (!Array.isArray(event.p) || event.p.length > MAX_PRESENCE) return null;
      return {
        type: "pointers",
        p: event.p.flatMap((pointer: unknown): { id: number; at: PresenceAt | null }[] => {
          if (!isRecord(pointer) || !visitorId(pointer.id)) return [];
          if (pointer.at === null) return [{ id: pointer.id, at: null }];
          const at = readPresenceAt(pointer.at);
          return at ? [{ id: pointer.id, at }] : [];
        }),
      };
    }
    case "ping": {
      const at = readPresenceAt(event.at);
      return visitorId(event.id) && at ? { type: "ping", id: event.id, at } : null;
    }
    default:
      return null;
  }
}

/** Why a Presentation ended, said to the person. */
export function endedNotice(reason: string): string {
  switch (reason) {
    case "stopped": return "The Presentation was stopped.";
    case "link-ended": return "The Presentation ended with its link: it expired, was revoked or was taken down.";
    case "presenter-gone": return "The Presentation ended: the relay lost this device's connection.";
    case "not-presented": return "The Presentation ended: your server no longer presents this link.";
    default: return "The Presentation ended.";
  }
}

