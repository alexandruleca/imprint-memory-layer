"use client";

import { useSyncExternalStore } from "react";

/** Whether this page runs in the desktop app's Agents window (ADR 0232): the
 * Agents page alone, without the dashboard's navigation, opened with
 * ?window=agents. layout.tsx marks the document as it loads, and the mark
 * stays when a link leaves the Agents page and over a reload there, so the
 * window keeps its own tabs as the way back. */
export function isAgentsWindow(): boolean {
  return document.documentElement.dataset.window === "agents";
}

/** The mark is set once, before React starts. */
const subscribe = () => () => {};

/** isAgentsWindow, for rendering: false on the prerendered page. */
export function useAgentsWindow(): boolean {
  return useSyncExternalStore(subscribe, isAgentsWindow, () => false);
}
