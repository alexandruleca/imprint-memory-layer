"use client";

import Link from "next/link";
import { ChevronDown, House } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuLinkItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { AREAS } from "@/lib/pages";
import { cn } from "@/lib/utils";
import { AREA_ICONS } from "./areas";
import { NavLink } from "./nav-link";
import { useAreaPages, useNav } from "./use-nav";

/** On a phone, the area that is open, and a menu of them all: the top row's tabs do not fit there. */
export function AreaMenu() {
  const { home, area } = useNav();
  const pageOf = useAreaPages();
  const Icon = area ? AREA_ICONS[area] : House;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="outline" size="sm" className="shrink-0" />} data-tour="areas" aria-label={`Area: ${area ?? "Home"}`}>
        <Icon aria-hidden />{area ?? "Home"}<ChevronDown className="size-3.5 text-muted-foreground" aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-44">
        <DropdownMenuLinkItem render={<Link href="/" />} aria-current={home ? "page" : undefined} className={cn("py-1.5", home && "font-medium")}>
          <House aria-hidden />Home
        </DropdownMenuLinkItem>
        {AREAS.map((item) => {
          const ItemIcon = AREA_ICONS[item];
          const current = item === area;
          return (
            <DropdownMenuLinkItem key={item} render={<NavLink entry={pageOf(item)} />} aria-current={current ? "true" : undefined}
              className={cn("py-1.5", current && "bg-accent/60 font-medium")}>
              <ItemIcon aria-hidden />{item}
            </DropdownMenuLinkItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
