"use client";

import { useEffect, useState, type ReactNode, type RefObject } from "react";
import { Check, ChevronDown, Monitor, Smartphone, Tablet, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Timestamp } from "@/components/timestamp";
import type { ArtifactDetail, ArtifactVersion } from "@/lib/api";
import { cn } from "@/lib/utils";
import { authorName } from "./artifact-card";

// The Artifact page's frame (the "Stage" layout): the Artifact fills the
// page, its controls float above it in two pills, and About, Versions,
// Comments and Share open in a panel beside it, over it on a narrower window,
// and as a sheet from a dock at the bottom on a phone.

export type PanelKey = "about" | "versions" | "comments" | "share";

/** How the page lays itself out at its width: the panel docked beside the
 * Artifact (`wide`), over its right side (`medium`), or a sheet above a
 * dock at the bottom (`phone`). */
export type StageLayout = "wide" | "medium" | "phone";
const DOCKED_FROM = 960;
const PHONE_BELOW = 640;
/** From these widths the toolbar's actions, then its panel buttons, show
 * their labels beside their icons; below, their icons and counts only. */
const ACTION_LABELS_FROM = DOCKED_FROM;
const PANEL_LABELS_FROM = 1400;

/** The page's width as it changes, and the layout it calls for; null until
 * measured. While the page itself is in the browser's full screen (an
 * Artifact's, ADR 0428) it is as wide as the screen, and it keeps the layout
 * it had beside the dashboard: what the box covers is not laid out again, so
 * the control that asked for full screen, the phone dock's or the toolbar's,
 * is still there to take the focus back when it ends. */
export function useStageLayout(ref: RefObject<HTMLElement | null>) {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    // The first observation arrives before the first paint.
    const observer = new ResizeObserver(([entry]) => {
      if (document.fullscreenElement !== element) setWidth(Math.round(entry.contentRect.width));
    });
    observer.observe(element);
    // Observed afresh as full screen starts or ends: once it has ended, the page's width is reported even when it is
    // the one last seen in full screen, as on a phone turned meanwhile.
    const again = () => { observer.unobserve(element); observer.observe(element); };
    document.addEventListener("fullscreenchange", again);
    return () => {
      document.removeEventListener("fullscreenchange", again);
      observer.disconnect();
    };
  }, [ref]);
  const layout: StageLayout | null = !width ? null : width < PHONE_BELOW ? "phone" : width < DOCKED_FROM ? "medium" : "wide";
  return { layout, labels: { actions: width >= ACTION_LABELS_FROM, panels: width >= PANEL_LABELS_FROM } };
}

/** The frame's width: the page's, or a tablet's or phone's, to see how the Artifact fits them. */
export type FrameWidth = "full" | "tablet" | "phone";
export const FRAME_WIDTHS: Record<FrameWidth, number | null> = { full: null, tablet: 834, phone: 390 };

/** A floating pill of controls over the stage. */
export function Pill({ children, className, ...rest }: React.ComponentProps<"div">) {
  return (
    <div {...rest}
      className={cn("flex items-center gap-0.5 rounded-full border border-border/70 bg-background/90 p-1 shadow-lg shadow-black/5 backdrop-blur-md dark:border-white/10 dark:shadow-black/30", className)}>
      {children}
    </div>
  );
}

/** Desktop, tablet or phone width for the frame. */
export function WidthSwitch({ value, onChange }: { value: FrameWidth; onChange: (value: FrameWidth) => void }) {
  const items = [
    { value: "full", label: "Full width", icon: Monitor },
    { value: "tablet", label: `Tablet width, ${FRAME_WIDTHS.tablet} pixels`, icon: Tablet },
    { value: "phone", label: `Phone width, ${FRAME_WIDTHS.phone} pixels`, icon: Smartphone },
  ] as const;
  return (
    <ToggleGroup aria-label="Frame width" size="sm" spacing={0} value={[value]}
      onValueChange={(next) => { if (next[0]) onChange(next[0] as FrameWidth); }}>
      {items.map(({ value: item, label, icon: Icon }) => (
        <ToggleGroupItem key={item} value={item} aria-label={label} title={label}
          className="rounded-full text-muted-foreground aria-pressed:bg-muted aria-pressed:text-foreground">
          <Icon />
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}

/** The Version shown, and every other one to open instead. */
export function VersionPicker({ artifact, shown, now, onOpen }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; now: Date; onOpen: (version: ArtifactVersion) => void;
}) {
  const latest = shown.id === artifact.latest;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button size="xs" variant="secondary" className="shrink-0 rounded-full font-mono" />}
        aria-label={`Version ${shown.number}${latest ? ", the latest" : ""}: choose another`}>
        v{shown.number}
        {latest && <span className="font-sans font-normal text-muted-foreground max-sm:hidden">· latest</span>}
        <ChevronDown />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-80 max-w-[calc(100vw-2rem)]">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Versions</DropdownMenuLabel>
          {artifact.versions.map((version) => (
            <DropdownMenuItem key={version.id} disabled={version.pruned} onClick={() => onOpen(version)} className="items-start py-2">
              <span className="w-7 shrink-0 font-mono text-xs font-semibold">v{version.number}</span>
              <span className="min-w-0 flex-1">
                <span className="line-clamp-2 text-[13px]">
                  {version.note || (version.pruned ? "Pruned" : "No note")}
                </span>
                <span className="block text-xs text-muted-foreground">
                  {authorName(version.by)} · <Timestamp seconds={version.at} now={now} />
                </span>
              </span>
              {version.id === shown.id && <Check className="size-4 shrink-0" aria-label="Shown" />}
            </DropdownMenuItem>
          ))}
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export type PanelTab = { key: PanelKey; label: string; count?: number | null; content: ReactNode };

export const PANEL_ID = "artifact-panel";

/** About, Versions, Comments and Share: beside the Artifact, over its side,
 * or as a sheet from the bottom, as `layout` says. */
export function SidePanel({ layout, value, tabs, onChange, onClose }: {
  layout: StageLayout; value: PanelKey; tabs: PanelTab[]; onChange: (key: PanelKey) => void; onClose: () => void;
}) {
  return (
    <aside id={PANEL_ID} aria-label="Artifact details" data-panel-layout={layout}
      className={cn("flex min-h-0 flex-col overflow-hidden border border-border bg-popover text-popover-foreground",
        layout === "wide" && "w-[22rem] shrink-0 rounded-2xl shadow-sm xl:w-[24rem]",
        layout === "medium" && "absolute top-0 right-0 bottom-0 z-20 w-[min(24rem,100%)] rounded-2xl shadow-2xl",
        layout === "phone" && "fixed inset-x-0 bottom-0 z-40 h-[78dvh] rounded-t-3xl border-b-0 shadow-[0_-12px_40px_-12px_rgb(0_0_0/0.35)]")}>
      {layout === "phone" && <span aria-hidden className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-muted-foreground/30" />}
      <Tabs value={value} onValueChange={(next) => onChange(next as PanelKey)} className="min-h-0 flex-1 gap-0">
        <div className="flex shrink-0 items-center gap-1 border-b border-border p-1.5">
          <TabsList variant="line" className="h-8 min-w-0 flex-1 justify-start overflow-x-auto">
            {tabs.map((tab) => (
              <TabsTrigger key={tab.key} value={tab.key} className="flex-none px-2 text-[13px]">
                {tab.label}
                {!!tab.count && <span className="text-xs tabular-nums text-muted-foreground">{tab.count}</span>}
              </TabsTrigger>
            ))}
          </TabsList>
          <Button size="icon-sm" variant="ghost" aria-label="Close the panel" onClick={onClose}><X /></Button>
        </div>
        {tabs.map((tab) => (
          <TabsContent key={tab.key} value={tab.key} className="min-h-0 overflow-y-auto overscroll-contain p-4">
            {tab.content}
          </TabsContent>
        ))}
      </Tabs>
    </aside>
  );
}
