"use client"

import * as React from "react"

/** Where dialogs mount: the element in the browser's own full screen while
 * there is one, since only what is inside it shows there (ADR 0427); the end
 * of the page otherwise. */
export const PortalContainer = React.createContext<HTMLElement | null>(null)
