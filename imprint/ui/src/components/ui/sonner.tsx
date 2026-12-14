"use client"

import { createPortal } from "react-dom"
import { Toaster as Sonner, type ToasterProps } from "sonner"
import { CircleCheckIcon, InfoIcon, TriangleAlertIcon, OctagonXIcon, Loader2Icon } from "lucide-react"
import { usePortalContainer } from "@/components/ui/portal-container"

// The dashboard has a single light theme (globals.css), so the toaster is
// pinned to it instead of following a theme provider. The page has one
// toaster: in the browser's own full screen it moves inside the element there,
// where alone it shows, and the toasts still open come with it (ADR 0428).
const Toaster = ({ ...props }: ToasterProps) => {
  const container = usePortalContainer()
  const toaster = (
    <Sonner
      theme="light"
      className="toaster group"
      icons={{
        success: (
          <CircleCheckIcon className="size-4" />
        ),
        info: (
          <InfoIcon className="size-4" />
        ),
        warning: (
          <TriangleAlertIcon className="size-4" />
        ),
        error: (
          <OctagonXIcon className="size-4" />
        ),
        loading: (
          <Loader2Icon className="size-4 animate-spin" />
        ),
      }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
          "--border-radius": "var(--radius)",
        } as React.CSSProperties
      }
      {...props}
    />
  )
  return container ? createPortal(toaster, container) : toaster
}

export { Toaster }
