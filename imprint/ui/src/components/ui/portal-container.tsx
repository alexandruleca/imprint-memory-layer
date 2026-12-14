"use client"

import { useSyncExternalStore } from "react"

const subscribe = (changed: () => void) => {
  document.addEventListener("fullscreenchange", changed)
  return () => document.removeEventListener("fullscreenchange", changed)
}

// The element in the browser's own full screen, when what is put inside it shows: not a frame or a video.
const holder = () => {
  const element = document.fullscreenElement
  if (!(element instanceof HTMLElement) || element instanceof HTMLIFrameElement || element instanceof HTMLMediaElement) return null
  return element
}

/** Where dialogs and the page's toasts mount: inside the element in the
 * browser's own full screen while there is one, since only what is inside it
 * shows there (ADR 0428); null, the end of the page, otherwise. */
export function usePortalContainer(): HTMLElement | null {
  return useSyncExternalStore(subscribe, holder, () => null)
}
