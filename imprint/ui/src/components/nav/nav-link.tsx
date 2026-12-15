"use client";

import Link from "next/link";
import { openAgentsTab } from "@/lib/agents-tab";
import type { NavEntry } from "@/lib/pages";
import { useNav } from "./use-nav";

/** A link to a page, or to a tab of the Agents page. While that page is open
 * the tab opens in place, so the filters in its address stay. */
export function NavLink({ entry, ...props }: { entry: NavEntry } & Omit<React.ComponentProps<typeof Link>, "href" | "onNavigate">) {
  const { isOpen } = useNav();
  return (
    <Link
      href={entry.href}
      onNavigate={(event) => {
        if (!entry.tab || !isOpen(entry.page)) return;
        event.preventDefault();
        openAgentsTab(entry.tab);
      }}
      {...props}
    />
  );
}
