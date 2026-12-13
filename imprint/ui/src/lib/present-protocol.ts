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
 * file imports only the pin protocol, so tests read it. */

import type { PinSpot } from "./pin-protocol";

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
  | { type: "where"; heading: string };

export type AnnotationShape = "callout" | "highlight" | "arrow";
/** An Annotation the person drew, as the bridge draws it and the stream carries it, on the
 * Version's page at `page` (the stream leaves that out: it carries only the page's own). */
export type Annotation = { id: string; shape: AnnotationShape; pin: PinSpot; to: PinSpot | null; text: string; t: number; page: string };
/** A Comment shown to visitors as a pin. */
export type ShownComment = {
  id: string; pin: PinSpot; label: string; author: "person" | "visitor"; name: string; text: string;
};

/** One element of a batch's `events` (docs/public-link-channels.md, Presentation events). */
export type PresentEvent =
  | { k: "meta"; name: string; version: string; base: string; page: string }
  | { k: "rr"; e: RrEvent }
  | { k: "where"; heading: string; t: number }
  | { k: "annotation"; id: string; op: "add"; shape: AnnotationShape; pin: PinSpot; to: PinSpot | null; text: string; t: number }
  | { k: "annotation"; id: string; op: "remove"; t: number }
  | { k: "chapter"; title: string; t: number }
  | ({ k: "comment"; op: "add"; t: number } & ShownComment)
  | { k: "comment"; id: string; op: "hide"; t: number }
  | { k: "end"; reason: "stopped" };

export type Batch = { key: boolean; events: PresentEvent[] };

/** What the person's server says on the events stream. */
export type StreamEvent =
  | { type: "snapshot" }
  | { type: "visitors"; count: number }
  | { type: "comment"; id: string }
  | { type: "end"; reason: string };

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
    default:
      return null;
  }
}

/** A message for the bridge; `hello` asks the page in the frame to answer with `ready` and the same `seq`. */
export function toBridge(message: { type: "snapshot" } | { type: "stop" } | { type: "hello"; seq: number }
  | { type: "annotations"; annotations: Pick<Annotation, "id" | "shape" | "pin" | "to" | "text">[] }) {
  return { imprint: "present", v: 1, ...message };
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

