"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { useAgentsTab } from "@/lib/agents-tab";
import { areaEntries, pageAt, type Area, type NavEntry, type Page } from "@/lib/pages";
import { useUiMode } from "@/lib/ui-mode";
import { useStoredString } from "@/lib/use-stored";

/** Where the viewer is, as the navigation shows it. */
export function useNav() {
  const { simple, known, board } = useUiMode();
  const agentsTab = useAgentsTab(simple, board);
  const page = pageAt(usePathname());
  const isOpen = (candidate: Page) => candidate === page;
  return {
    /** The open page's area; none on Home. */
    area: page?.area,
    home: page?.href === "/",
    simple, board,
    /** The mode can be drawn; until then nothing is that differs between the two dashboards. */
    known,
    isOpen,
    /** Whether a link is the open page: for a tab, the open tab of that page. */
    isCurrent: (entry: NavEntry) => isOpen(entry.page) && (!entry.tab || entry.tab === agentsTab),
  };
}

const LAST_KEY = "imprint.nav.last";

function parse(raw: string | null): Record<string, unknown> {
  try {
    const stored: unknown = JSON.parse(raw ?? "{}");
    return stored && typeof stored === "object" ? stored as Record<string, unknown> : {};
  } catch {
    return {};
  }
}

/** Keep each area's last open page in this browser, for useAreaPages. */
export function useRememberPage() {
  const { area, simple, known, board, isCurrent } = useNav();
  const [raw, store] = useStoredString(LAST_KEY);
  const current = area && known ? areaEntries(area, simple, board).find(isCurrent)?.href : undefined;
  useEffect(() => {
    const last = parse(raw);
    if (area && current && last[area] !== current) store(JSON.stringify({ ...last, [area]: current }));
  }, [area, current, raw, store]);
}

/** The page an area opens on: the one last open there, while the dashboard
 * shown still lists it, else the area's first. */
export function useAreaPages(): (area: Area) => NavEntry {
  const { simple, board } = useNav();
  const [raw] = useStoredString(LAST_KEY);
  const last = parse(raw);
  return (area) => {
    const entries = areaEntries(area, simple, board);
    return entries.find((entry) => entry.href === last[area]) ?? entries[0];
  };
}
