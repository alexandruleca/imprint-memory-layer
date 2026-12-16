/** The dashboard's side of the pin tool's messages (ADR 0417), the protocol
 * `imprint/artifacts/pin.js` documents. The Artifact's frame runs at an
 * opaque origin, so its messages arrive from the origin "null": the viewer
 * takes one only when `event.source` is its frame's window, and only in the
 * shapes read here. The page's own scripts share that window and can send
 * the same messages, so a spot is a suggestion the person writes about and
 * saves outside the frame. This file imports nothing, so tests read it. */

/** A spot in a Version, as pin.js reports it and imprint/artifacts/anchors.py reads it. */
export type PinSpot =
  | { type: "element"; path: string; x: number; y: number; screen?: string }
  | { type: "board"; page: string; x: number; y: number }
  | { type: "point"; x: number; y: number }
  | { type: "passage"; quote: string; prefix: string; suffix: string };

/** What the frame tells the dashboard. */
export type FrameMessage =
  /** `seq` is the dashboard's `hello` it answers, absent when the pin tool just started. */
  | { type: "ready"; kind: string; seq?: number }
  | { type: "spot"; pin: PinSpot }
  | { type: "placed"; placed: string[]; missing: string[] }
  | { type: "open"; id: string }
  | { type: "escape" };

/** A pin the dashboard asks the frame to draw. */
export type DrawnPin = { id: string; label: string; pin: PinSpot; state: "open" | "resolved" | "new"; visitor: boolean };

export const QUOTE_CHARS = 500;
export const CONTEXT_CHARS = 64;
const MAX_STEPS = 64;
const MAX_PINS = 500;
const STEP = /^[A-Za-z][A-Za-z0-9-]{0,63}:nth-of-type\([1-9][0-9]{0,4}\)$/;
const KINDS = new Set(["page", "document", "diagram", "svg", "image", "code", "deck"]);

const fraction = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
const shortId = (value: unknown): value is string => typeof value === "string" && value.length > 0 && value.length <= 16;

/** A spot in one of its three shapes, with no other field, or null. */
export function readSpot(value: unknown): PinSpot | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const pin = value as Record<string, unknown>;
  if (pin.type === "element") {
    if (typeof pin.path !== "string" || !fraction(pin.x) || !fraction(pin.y)) return null;
    const steps = pin.path ? pin.path.split(" > ") : [];
    if (steps.length > MAX_STEPS || !steps.every((step) => STEP.test(step))) return null;
    return { type: "element", path: pin.path, x: pin.x, y: pin.y };
  }
  if (pin.type === "point") return fraction(pin.x) && fraction(pin.y) ? { type: "point", x: pin.x, y: pin.y } : null;
  if (pin.type === "passage") {
    const { quote, prefix, suffix } = pin;
    if (typeof quote !== "string" || !quote.trim() || quote.length > QUOTE_CHARS) return null;
    if (typeof prefix !== "string" || prefix.length > CONTEXT_CHARS || typeof suffix !== "string" || suffix.length > CONTEXT_CHARS) return null;
    return { type: "passage", quote, prefix, suffix };
  }
  return null;
}

/** One message from the frame in its documented shape, rebuilt from the
 * fields it may carry; null for anything else. */
export function readFrameMessage(data: unknown): FrameMessage | null {
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  const message = data as Record<string, unknown>;
  if (message.imprint !== "pin" || message.v !== 1) return null;
  switch (message.type) {
    case "ready": {
      const { kind, seq } = message;
      if (seq !== undefined && !(typeof seq === "number" && Number.isSafeInteger(seq) && seq > 0)) return null;
      return { type: "ready", kind: typeof kind === "string" && KINDS.has(kind) ? kind : "page", ...(seq === undefined ? {} : { seq }) };
    }
    case "spot": {
      const pin = readSpot(message.pin);
      return pin && { type: "spot", pin };
    }
    case "placed": {
      const { placed, missing } = message;
      const ids = (list: unknown): list is string[] => Array.isArray(list) && list.length <= MAX_PINS && list.every(shortId);
      return ids(placed) && ids(missing) ? { type: "placed", placed: [...placed], missing: [...missing] } : null;
    }
    case "open":
      return shortId(message.id) ? { type: "open", id: message.id } : null;
    case "escape":
      return { type: "escape" };
    default:
      return null;
  }
}

/** A message for the frame; `hello` asks the page in the frame to answer with `ready` and the same `seq`. */
export function toFrame(message: { type: "mode"; on: boolean } | { type: "pins"; pins: DrawnPin[] } | { type: "focus"; id: string }
  | { type: "hello"; seq: number }) {
  return { imprint: "pin", v: 1, ...message };
}

/** A Version's frame address with the pin tool asked for. */
export function withPinTool(view: string): string {
  const [address, fragment] = view.split("#", 2);
  const asked = `${address}${address.includes("?") ? "&" : "?"}pin`;
  return fragment === undefined ? asked : `${asked}#${fragment}`;
}
