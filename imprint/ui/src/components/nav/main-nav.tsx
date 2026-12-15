"use client";

import Link from "next/link";
import { LogoMark } from "@/components/logo-mark";
import { TAB_AREAS } from "@/lib/pages";
import { cn } from "@/lib/utils";
import { AREA_ICONS } from "./areas";
import { NavLink } from "./nav-link";
import { useAreaPages, useNav } from "./use-nav";

/** The start of the top row: the logo, which is Home, and the three tabs.
 * A phone has the tabs in the row below, behind one button (AreaMenu). */
export function MainNav() {
  const { home, area } = useNav();
  const pageOf = useAreaPages();
  return (
    <nav aria-label="Main" className="flex h-full shrink-0 items-center gap-1 xl:gap-2">
      <Link href="/" aria-label="Istaryo home" aria-current={home ? "page" : undefined}
        className={cn(
          "flex h-8 shrink-0 items-center gap-2 rounded-md px-1.5 outline-none transition-colors hover:bg-accent/60 focus-visible:ring-3 focus-visible:ring-ring/50",
          home && "bg-accent",
        )}>
        <LogoMark className="size-6" />
        <span className="hidden text-[15px] font-bold tracking-tight xl:inline">Istaryo</span>
      </Link>
      <div data-tour="areas" className="hidden h-full items-stretch md:flex">
        {TAB_AREAS.map((tab) => {
          const Icon = AREA_ICONS[tab];
          const entry = pageOf(tab);
          const current = tab === area;
          return (
            <NavLink key={tab} entry={entry} aria-current={current ? (entry.name === tab ? "page" : "true") : undefined}
              className={cn(
                "relative flex items-center gap-2 rounded-md px-2 text-sm font-medium text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset lg:px-3",
                current && "text-foreground after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full after:bg-primary",
              )}>
              <Icon className="hidden size-4 lg:block" aria-hidden />
              {tab}
            </NavLink>
          );
        })}
      </div>
    </nav>
  );
}
