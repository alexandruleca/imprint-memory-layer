"use client";

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { MessageSquareText, Minimize, Presentation } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { cn } from "@/lib/utils";

/** The browser's own full screen, or the window-filling overlay that stands
 * in for it; null while the Artifact is on its page. */
export type FullscreenMode = "native" | "overlay" | null;

/** How long a request may go unanswered before the overlay takes over: the
 * desktop app left it pending for as long as it refused full screen. */
export const FULLSCREEN_SETTLE_MS = 700;

/** Full screen that works for every Artifact: the browser's element full
 * screen for `target` when it is granted, else a fixed overlay over the
 * window, when the request is refused, missing (iPhone Safari) or still
 * unanswered after `FULLSCREEN_SETTLE_MS`. `target` is the page that holds
 * the Artifact, which stays while another Version opens, not the box that
 * shows it, which is made again for each Version: the browser leaves its own
 * full screen when its element goes (ADR 0428). In either mode the box covers
 * the screen (`fullscreenClass`). Escape leaves either, unless `escapeTaken`
 * says Escape belongs to something else first (Comment mode, a
 * Presentation's tool); the browser takes Escape itself in its own full
 * screen. While full, the rest of the dashboard around `target` is inert
 * (`inertBeside`); `target`'s own controls under the box are its owner's
 * to make inert. The focus goes back to where it was once full screen ends. */
export function useFullscreen<T extends HTMLElement>(target: RefObject<T | null>, escapeTaken?: () => boolean) {
  const [mode, setMode] = useState<FullscreenMode>(null);
  // Each request's number: an answer to an older one changes nothing.
  const asked = useRef(0);
  const opener = useRef<HTMLElement | null>(null);
  const taken = useRef(escapeTaken);
  useEffect(() => { taken.current = escapeTaken; });

  useEffect(() => {
    const changed = () => {
      if (target.current && document.fullscreenElement === target.current) setMode("native");
      else setMode((current) => (current === "native" ? null : current));
    };
    document.addEventListener("fullscreenchange", changed);
    return () => document.removeEventListener("fullscreenchange", changed);
  }, [target]);

  const enter = useCallback(() => {
    const element = target.current;
    if (!element) return;
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const request = ++asked.current;
    const fallBack = () => {
      if (asked.current === request && document.fullscreenElement !== element) setMode("overlay");
    };
    if (typeof element.requestFullscreen !== "function") {
      setMode("overlay");
      return;
    }
    let settled = false;
    element.requestFullscreen().then(() => { settled = true; }, () => { settled = true; fallBack(); });
    window.setTimeout(() => { if (!settled) fallBack(); }, FULLSCREEN_SETTLE_MS);
  }, [target]);

  const exit = useCallback(() => {
    asked.current += 1;  // a request still pending no longer opens the overlay
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
    setMode(null);
  }, []);

  // Escape leaves the overlay; a dialog over it, or Comment mode, takes it first. Heard before the page's
  // own handlers (capture), so Comment mode has not yet ended when this asks whether it takes Escape.
  useEffect(() => {
    if (mode !== "overlay") return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || taken.current?.()) return;
      if (document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"]')) return;
      exit();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [mode, exit]);

  // The dashboard around the page stays out of the keyboard's reach while the box covers it: Chromium makes what lies
  // outside its own full screen element inert, the window-filling view does not, and other browsers need not.
  useEffect(() => (mode ? inertBeside(target.current) : undefined), [mode, target]);

  // Back to the control that asked, once full screen ends: the browser takes no focus outside its full
  // screen element, so after it has left it.
  const was = useRef<FullscreenMode>(null);
  useEffect(() => {
    if (was.current && !mode) {
      const target = opener.current;
      const restore = () => { if (target?.isConnected) target.focus({ preventScroll: true }); };
      if (document.fullscreenElement) document.addEventListener("fullscreenchange", restore, { once: true });
      else restore();
    }
    was.current = mode;
  }, [mode]);

  return { mode, enter, exit };
}

/** Makes inert what the box covers around the page holding it, until the
 * returned function is called: every element beside the path from `page` up
 * to the body, except the body's children after that path, which the
 * dashboard draws over every page (its alerts and toasts, and the dialogs and
 * menus opened at the end of the body; dashboard-shell.tsx). Elements already
 * inert are left as they are. */
function inertBeside(page: HTMLElement | null) {
  const covered: HTMLElement[] = [];
  for (let node = page; node?.parentElement; node = node.parentElement) {
    const atBody = node.parentElement === document.body;
    for (const sibling of node.parentElement.children) {
      if (sibling === node && atBody) break;
      if (sibling !== node && sibling instanceof HTMLElement && !sibling.inert) covered.push(sibling);
    }
    if (atBody) break;
  }
  for (const element of covered) element.inert = true;
  return () => { for (const element of covered) element.inert = false; };
}

/** The box's look while full, in either mode: it covers the window, which in
 * the browser's own full screen is the screen, above the rest of the page
 * holding it and below the dialogs and toasts opened over it. */
export function fullscreenClass(mode: FullscreenMode) {
  return mode ? "fixed inset-0 z-50 h-dvh w-screen rounded-none border-0 ring-0" : "";
}

/** Over the Artifact while it fills the screen: what it is, its open
 * Comments, Present while a live link may be presented, and the way out. It
 * shows plainly for a moment, then rests faintly until pointed at or focused.
 * On a narrow screen its actions are icons, their names kept for assistive
 * technology, so the way out stays on the screen. */
export function FullscreenBar({ title, version, mode, open, onComments, onPresent, onExit }: {
  title: string; version: number; mode: Exclude<FullscreenMode, null>; open: number;
  onComments?: () => void; onPresent?: () => void; onExit: () => void;
}) {
  const [resting, setResting] = useState(false);
  const exit = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    exit.current?.focus({ preventScroll: true });
    const timer = window.setTimeout(() => setResting(true), 2500);
    return () => window.clearTimeout(timer);
  }, []);
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 z-20 flex justify-center p-3">
      <div role="group" aria-label="Full screen" data-fullscreen-bar={mode}
        className={cn("pointer-events-auto flex max-w-full min-w-0 items-center gap-2 rounded-full border border-white/10 bg-zinc-950/85 py-1 pr-1 pl-4 text-sm text-white shadow-2xl backdrop-blur-md transition-opacity duration-500 hover:opacity-100 focus-within:opacity-100",
          resting && "opacity-35")}>
        <span className="min-w-0 truncate font-medium">{title}</span>
        <span className="shrink-0 font-mono text-xs text-white/60">v{version}</span>
        {onComments && open > 0 && (
          <button type="button" onClick={onComments}
            className="inline-flex shrink-0 items-center gap-1 rounded-full bg-white/10 px-2 py-1 text-xs outline-none transition-colors hover:bg-white/20 focus-visible:ring-2 focus-visible:ring-white/60">
            <MessageSquareText className="size-3.5" aria-hidden /> {open} <span className="sr-only sm:not-sr-only">open</span>
          </button>
        )}
        {onPresent && (
          <button type="button" onClick={onPresent} title="Visitors of a live Public link follow you in the page"
            className="inline-flex shrink-0 items-center gap-1 rounded-full bg-red-600 px-2 py-1 text-xs font-medium text-white outline-none transition-colors hover:bg-red-500 focus-visible:ring-2 focus-visible:ring-white/60 sm:px-2.5">
            <Presentation className="size-3.5" aria-hidden /> <span className="sr-only sm:not-sr-only">Present</span>
          </button>
        )}
        <Kbd className="hidden shrink-0 border-white/15 bg-white/10 text-white/70 sm:inline-flex">Esc</Kbd>
        <Button ref={exit} size="sm" variant="secondary" className="shrink-0 rounded-full max-sm:px-2" onClick={onExit}>
          <Minimize /> <span className="sr-only sm:not-sr-only">Exit full screen</span>
        </Button>
      </div>
    </div>
  );
}
