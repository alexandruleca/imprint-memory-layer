"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useNeedsYou } from "@/components/home/needs-you";
import { Badge } from "@/components/ui/badge";
import { useAgentsWindow } from "@/lib/agents-window";
import { useIsElectron } from "@/lib/electron";
import { areaEntries, homeEntries, PAGES, pageAt, pageEntries, type NavEntry } from "@/lib/pages";
import { cn } from "@/lib/utils";
import { AreaMenu } from "./area-menu";
import { NavLink } from "./nav-link";
import { useNav } from "./use-nav";

/** The row below the top row: the open page and its siblings, each one click
 * away (ADR 0442). On Home, which has none, it lists the daily pages. An area
 * of one page needs no row, except on a phone, where the row holds the menu of
 * areas. The desktop app's Agents window has only the Agents page's tabs. */
export function PagesRow() {
  const { area, simple, known, board, isCurrent } = useNav();
  const agentsWindow = useAgentsWindow();
  const isElectron = useIsElectron();
  // Until the mode is known the row keeps its place empty, so the simple
  // dashboard never flashes the advanced pages.
  const entries = !known ? [] : agentsWindow ? pageEntries(pageAt("/agents")!, simple, board) : area ? areaEntries(area, simple, board) : homeEntries(simple, board);
  const alone = !agentsWindow && !!area && PAGES.filter((page) => page.area === area).length === 1;
  const label = agentsWindow ? "Agents" : area ? `${area} pages` : "Everyday pages";
  return (
    <div className={cn("flex h-11 shrink-0 items-center gap-2 border-b border-border bg-card px-2 md:h-10 md:px-3", alone && "md:hidden")}>
      {!agentsWindow && <div data-nav="areas" className="shrink-0 md:hidden"><AreaMenu /></div>}
      {!agentsWindow && !area && known && <span className="hidden shrink-0 pl-1.5 text-xs text-muted-foreground md:inline" aria-hidden>Jump to</span>}
      {!alone && <Strip key={label} label={label} entries={entries} isCurrent={isCurrent} />}
      {isElectron && !alone && <div data-drag-handle className="app-drag hidden h-full min-w-0 flex-1 md:block" />}
    </div>
  );
}

/** The row's links. When they do not fit they scroll sideways: the open one
 * is brought into view, and a fading edge with an arrow says where more are. */
function Strip({ label, entries, isCurrent }: { label: string; entries: NavEntry[]; isCurrent: (entry: NavEntry) => boolean }) {
  const strip = useRef<HTMLElement>(null);
  const [more, setMore] = useState({ before: false, after: false });
  const current = entries.find(isCurrent)?.href;

  useEffect(() => {
    const el = strip.current;
    if (!el) return;
    const measure = () => {
      const before = el.scrollLeft > 1;
      const after = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
      setMore((was) => (was.before === before && was.after === after ? was : { before, after }));
    };
    const sizes = new ResizeObserver(measure);
    sizes.observe(el);
    for (const link of el.children) sizes.observe(link);
    el.addEventListener("scroll", measure, { passive: true });
    return () => { sizes.disconnect(); el.removeEventListener("scroll", measure); };
  }, [entries.length]);

  useEffect(() => {
    const el = strip.current;
    const link = el?.querySelector<HTMLElement>('[aria-current="page"]');
    if (el && link) el.scrollLeft = link.offsetLeft - (el.clientWidth - link.offsetWidth) / 2;
  }, [current, entries.length]);

  const scroll = (by: 1 | -1) => strip.current?.scrollBy({ left: by * strip.current.clientWidth * 0.7, behavior: "smooth" });
  return (
    <div className="relative flex h-full min-w-0 flex-1 md:flex-initial">
      <nav ref={strip} aria-label={label} data-tour="pages-row"
        className="relative flex min-w-0 flex-1 scroll-px-10 [scrollbar-width:none] items-center gap-0.5 overflow-x-auto">
        {entries.map((entry, i) => (
          <Fragment key={entry.href}>
            {/* The Agents page's tabs read as one group beside the area's other pages. */}
            {i > 0 && entry.page !== entries[i - 1].page && (entry.tab || entries[i - 1].tab) && label !== "Everyday pages"
              && <span className="mx-1.5 h-4 w-px shrink-0 bg-border" aria-hidden />}
            <NavLink entry={entry} aria-current={isCurrent(entry) ? "page" : undefined}
              className="flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-[13px] whitespace-nowrap text-muted-foreground outline-none transition-colors hover:bg-accent/60 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset aria-[current=page]:bg-accent aria-[current=page]:font-medium aria-[current=page]:text-foreground">
              <entry.icon className="size-3.5" aria-hidden />
              {entry.name}
              {entry.tab === "needs-you" && <NeedsYouCount />}
            </NavLink>
          </Fragment>
        ))}
      </nav>
      {more.before && <Edge side="before" onClick={() => scroll(-1)} />}
      {more.after && <Edge side="after" onClick={() => scroll(1)} />}
    </div>
  );
}

/** More links beyond this edge. For the pointer only: with the keyboard each link is focused in turn, which scrolls it into view. */
function Edge({ side, onClick }: { side: "before" | "after"; onClick: () => void }) {
  const Icon = side === "before" ? ChevronLeft : ChevronRight;
  return (
    <button type="button" tabIndex={-1} aria-hidden data-more={side} onClick={onClick}
      className={cn(
        "absolute inset-y-0 flex w-10 items-center from-card from-40% to-transparent text-muted-foreground hover:text-foreground",
        side === "before" ? "left-0 justify-start bg-linear-to-r" : "right-0 justify-end bg-linear-to-l",
      )}>
      <Icon className="size-4" aria-hidden />
    </button>
  );
}

/** How many entries wait for the person, as the Needs-you list groups them (ADR 0248). */
function NeedsYouCount() {
  const { entries } = useNeedsYou();
  if (!entries.length) return null;
  return <Badge variant="secondary" className="h-4 min-w-4 px-1 text-[10px] tabular-nums" aria-label={`${entries.length} waiting`}>{entries.length}</Badge>;
}
