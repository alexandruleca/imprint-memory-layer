import { useSyncExternalStore } from "react";
import { toast } from "sonner";
import { clockTime, dayLabel } from "@/components/timestamp";
import { periodStarts } from "@/lib/time-groups";
import { UNREACHED, type DraftView, type NoteDraft } from "@/lib/note-draft";

// Fingers get 44 px; a mouse keeps the dashboard's sizes.
export const TOUCH = "pointer-coarse:h-11";
export const TOUCH_ICON = "pointer-coarse:h-11 pointer-coarse:w-10";
export const TOUCH_SELECT = "pointer-coarse:data-[size=sm]:h-11";
export const TOUCH_ITEM = "pointer-coarse:py-3";
/** A line cut by the lower edge fades, so it reads as one that goes on. */
export const FADE = "[mask-image:linear-gradient(to_bottom,black_calc(100%-2.5rem),transparent)]";

/** The window shows the list and the note side by side (Tailwind's `lg`). */
export const isWide = () => window.matchMedia("(min-width: 64rem)").matches;

/** When what was pressed goes away, focus goes on to the first of these that is on screen. */
export const focusOn = (...selectors: string[]) => requestAnimationFrame(() => {
  for (const selector of selectors) {
    const el = [...document.querySelectorAll<HTMLElement>(selector)].find((found) => found.getClientRects().length);
    if (el) return el.focus();
  }
});
export const NOTE_TEXT = "#note-text";
export const NOTE_BACK = "#notes-back";
export const OPEN_ROW = '[data-row][aria-current="true"]';
/** Into the note: its text, or on a phone Back, which brings up no keyboard. */
export const focusNote = () => (isWide() ? focusOn(NOTE_TEXT, NOTE_BACK) : focusOn(NOTE_BACK));

/** Up and down move between the rows of a list. */
export function arrowKeys(e: React.KeyboardEvent<HTMLElement>) {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const rows = [...e.currentTarget.querySelectorAll<HTMLElement>("[data-row]")];
  const next = rows[rows.indexOf(document.activeElement as HTMLElement) + (e.key === "ArrowDown" ? 1 : -1)];
  if (next) { e.preventDefault(); next.focus(); }
}

export const capital = (text: string) => (text ? text[0].toUpperCase() + text.slice(1) : text);

/** "today at 16:18", "yesterday at 12:20", "13 Dec at 09:40". */
export function dayAndTime(at: number, now: Date) {
  const [today, yesterday] = periodStarts(now);
  const day = at >= today ? "today" : at >= yesterday ? "yesterday" : dayLabel(at, now);
  return `${day} at ${clockTime(at)}`;
}
/** A row's time: the clock under Today and Yesterday, whose heading names the day; else the date. */
export const rowTime = (at: number, now: Date) => (at >= periodStarts(now)[1] ? clockTime(at) : dayLabel(at, now));

/** "12 days", "1 day", "less than a day" until a note in the Trash is deleted for good. */
export function timeLeft(removedAt: number | undefined, now: Date) {
  const days = ((removedAt ?? 0) - now.getTime() / 1000) / 86400;
  return days < 1 ? "less than a day" : days <= 1 ? "1 day" : `${Math.ceil(days)} days`;
}

/** A draft as it is now; the component is drawn again after every change of it. */
export const useDraft = (draft: NoteDraft): DraftView => useSyncExternalStore(draft.subscribe, draft.snapshot, draft.snapshot);

/** Do something for the person; when it fails, say what was not done and why. */
export async function attempt<T>(work: () => Promise<T>, failure: string): Promise<T | undefined> {
  try {
    return await work();
  } catch (cause) {
    // `fetch` fails with a TypeError, and the browser's own words, when no answer came.
    const why = cause instanceof TypeError ? UNREACHED : cause instanceof Error ? cause.message : String(cause);
    toast.error(failure, { description: why });
  }
}
