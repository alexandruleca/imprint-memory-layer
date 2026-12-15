"use client";

import { Power, Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLinkItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { getVersion } from "@/lib/api";
import { useIsElectron } from "@/lib/electron";
import { areaEntries } from "@/lib/pages";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { NavLink } from "./nav-link";
import { useNav } from "./use-nav";

/** The gear at the end of the top row: the pages for this device, the desktop app's Quit and the installed version. */
export function GearMenu() {
  const { area, simple, known, isCurrent } = useNav();
  const isElectron = useIsElectron();
  // The same in every workspace; kept across pages and reloads (ADR 0152).
  const version = useCached("version", getVersion, { global: true, revalidateOnFocus: false, revalidateOnJobs: false, dedupeMs: 60_000 }).data?.version;
  const active = area === "Settings";
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={<Button variant="ghost" size="icon"
          className={cn("app-no-drag shrink-0 text-muted-foreground hover:text-foreground", active && "bg-accent text-foreground ring-1 ring-foreground/15")} />}
        aria-label="Settings and system"
        aria-current={active ? "true" : undefined}
        data-tour="gear"
      >
        <Settings aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        {known && areaEntries("Settings", simple).map((entry) => (
          <DropdownMenuLinkItem key={entry.href} render={<NavLink entry={entry} />} aria-current={isCurrent(entry) ? "page" : undefined}
            className={cn("py-1.5", isCurrent(entry) && "bg-accent/60 font-medium")}>
            <entry.icon aria-hidden />{entry.name}
          </DropdownMenuLinkItem>
        ))}
        {isElectron && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem aria-label="Quit Istaryo" className="items-start py-1.5" onClick={() => window.electronAPI?.quit()}>
              <Power className="mt-0.5" aria-hidden />
              <span className="flex flex-col">
                <span>Quit Istaryo</span>
                <span className="text-xs text-muted-foreground">And stop its background service</span>
              </span>
            </DropdownMenuItem>
          </>
        )}
        <DropdownMenuSeparator />
        <p className="truncate px-1.5 py-1 text-xs text-muted-foreground">Istaryo {version || "…"}</p>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
