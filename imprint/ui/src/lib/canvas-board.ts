/** A canvas's board (ADR 0470): where its screens and notes are, and the arithmetic of looking at it. */
export type Placed = { id: string; page: string; x: number; y: number };
export type ScreenLink = { selector: string; to: string };
export type Screen = Placed & { title: string; file: string; width: number; height: number; links?: ScreenLink[] };
export type Note = Placed & { text: string };
export type Board = { start?: string; screens: Screen[]; notes: Note[] };
/** A board point p is drawn at p * k + (x, y) of the view. */
export type View = { x: number; y: number; k: number };
export type Size = { width: number; height: number };
export type Box = Size & { x: number; y: number };

export const NOTE_WIDTH = 300;
const MIN_ZOOM = 0.01;
const MAX_ZOOM = 4;
/** Room around what is fitted into the view: titles go above it, the picked screen's button below. */
const EDGE = { side: 36, top: 40, bottom: 60 };
/** The bar of a full screen lies over the board's top. */
const FULL_TOP = 92;
/** Screens this close to the view, in drawn pixels, run already, so a pan meets them drawn. */
const NEAR = 200;
/** A screen drawn narrower than this shows nothing a person can tell apart. */
const READABLE = 40;

const placed = (value: unknown): value is Placed => {
  const item = value as Placed | null;
  return !!item && typeof item.id === "string" && typeof item.page === "string" && Number.isFinite(item.x) && Number.isFinite(item.y);
};

/** The board in `text`, or null for anything else: a paired device may have sent it. */
export function readBoard(text: string | null): Board | null {
  let value: { start?: unknown; screens?: unknown; notes?: unknown } | null;
  try { value = JSON.parse(text ?? ""); } catch { return null; }
  const screens = value?.screens;
  const notes = value?.notes ?? [];
  if (!Array.isArray(screens) || !screens.length || !Array.isArray(notes)) return null;
  const ids = new Set(screens.map((s) => s?.id));
  const start = value?.start;
  if (ids.size !== screens.length || (start !== undefined && (typeof start !== "string" || !ids.has(start)))) return null;
  const whole = screens.every((s: Screen) => placed(s) && typeof s.title === "string" && typeof s.file === "string"
    && s.file.split("/").every((part) => /^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/.test(part)) && /\.html?$/i.test(s.file)
    && [s.width, s.height].every((n) => Number.isInteger(n) && n > 0 && n <= 32768)
    && (s.links === undefined || (Array.isArray(s.links) && s.links.every((link) =>
      typeof link?.selector === "string" && ids.has(link.to)))));
  return whole && notes.every((n: Note) => placed(n) && typeof n.text === "string") ? { start, screens, notes } : null;
}

/** The board's pages in the order their first screens come. */
export const pagesOf = (board: Board) => [...new Set(board.screens.map((s) => s.page))];

/** Where the Artifact origin serves a screen, from the address of the board beside it. */
export const screenUrl = (view: string, file: string) => new URL(file, view).href;

/** A note is as tall as its text: an estimate at its largest type, enough to leave it room. */
const noteHeight = (text: string) => 32 + 33 * text.split("\n").reduce((lines, line) => lines + Math.max(1, Math.ceil(line.length / 22)), 0);

/** What a page covers, notes included. */
export function boundsOf(board: Board, page: string): Box {
  const boxes = [...board.screens.filter((s) => s.page === page),
    ...board.notes.filter((n) => n.page === page).map((n) => ({ x: n.x, y: n.y, width: NOTE_WIDTH, height: noteHeight(n.text) }))];
  const x = Math.min(...boxes.map((b) => b.x)), y = Math.min(...boxes.map((b) => b.y));
  return { x, y, width: Math.max(...boxes.map((b) => b.x + b.width)) - x, height: Math.max(...boxes.map((b) => b.y + b.height)) - y };
}

/** The view that centres `box`, whole, at its real size or smaller. */
export function fit(box: Box, size: Size, full = false): View {
  const top = full ? FULL_TOP : EDGE.top, height = size.height - top - EDGE.bottom;
  const k = Math.max(MIN_ZOOM, Math.min(1, (size.width - 2 * EDGE.side) / box.width, height / box.height));
  return { k, x: size.width / 2 - (box.x + box.width / 2) * k, y: top + height / 2 - (box.y + box.height / 2) * k };
}

/** `view` zoomed by `by` with the board point under `at` staying there. */
export function zoomed(view: View, by: number, at: { x: number; y: number }): View {
  const k = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, view.k * by));
  return { k, x: at.x - (at.x - view.x) * (k / view.k), y: at.y - (at.y - view.y) * (k / view.k) };
}

/** The screens that run: in the view or close to it, and drawn large enough to tell apart. */
export const runningIn = (screens: Screen[], view: View, size: Size, near = NEAR) => screens.filter((s) => {
  const left = s.x * view.k + view.x, top = s.y * view.k + view.y;
  return s.width * view.k >= READABLE && left < size.width + near && top < size.height + near
    && left + s.width * view.k > -near && top + s.height * view.k > -near;
});

/** The screen drawn at a point of the view, the last one where several lie over each other. */
export const screenAt = (screens: Screen[], view: View, at: { x: number; y: number }) => screens.findLast((s) => {
  const x = (at.x - view.x) / view.k, y = (at.y - view.y) / view.k;
  return x >= s.x && y >= s.y && x <= s.x + s.width && y <= s.y + s.height;
});
