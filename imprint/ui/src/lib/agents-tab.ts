"use client";

import { useSyncExternalStore } from "react";
import { AGENTS_TABS, type AgentsTab } from "@/lib/pages";

/** The Agents page's open tab, which the address keeps (/agents/#board). The
 * page and the navigation both read it here, so they always agree. */

/** Addresses from before History had its name. */
const ALIASES: Record<string, AgentsTab> = { sessions: "history" };

function linkedTab(): AgentsTab {
  const hash = window.location.hash.slice(1);
  const tab = AGENTS_TABS.find((candidate) => candidate.hash === hash)?.hash ?? ALIASES[hash];
  if (tab) return tab;
  // A link to a Task without a tab (a notification's) opens it on the Board; one to a reason, the Needs-you list.
  const search = new URLSearchParams(window.location.search);
  return search.has("task") ? "board" : search.has("needs") ? "needs-you" : "live";
}

/** The address moved. A Next.js link or router.push to another tab of the open
 * page (a Board alert's Open) fires neither hashchange nor popstate; the
 * Navigation API reports it, during React's commit, so the answer waits a turn. */
function onAddress(changed: () => void) {
  const navigation = (window as { navigation?: EventTarget }).navigation;
  const moved = () => queueMicrotask(changed);
  window.addEventListener("hashchange", changed);
  window.addEventListener("popstate", changed);
  navigation?.addEventListener("currententrychange", moved);
  return () => {
    window.removeEventListener("hashchange", changed);
    window.removeEventListener("popstate", changed);
    navigation?.removeEventListener("currententrychange", moved);
  };
}

/** The open tab; Live for a tab the simple dashboard does not have. The
 * prerendered page shows Live, and the browser then opens the linked one. */
export function useAgentsTab(simple: boolean): AgentsTab {
  // A new function each render, so React reads the address again after the commit: Next.js moves it only then.
  const linked = useSyncExternalStore(onAddress, () => linkedTab(), () => "live" as const);
  return AGENTS_TABS.some((tab) => tab.hash === linked && (!simple || "simple" in tab)) ? linked : "live";
}

/** Open a tab while on the Agents page, as a step of its own in the history:
 * the navigation lists tabs as pages, so Back returns to the one before. */
export function openAgentsTab(tab: string) {
  if (window.location.hash === `#${tab}`) return;
  window.history.pushState(null, "", `${window.location.pathname}${window.location.search}#${tab}`);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}
