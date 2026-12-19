"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { AdvancedPageNotice } from "./advanced-page-notice";
import { PagesRow } from "./nav/pages-row";
import { TopBar } from "./top-bar";

/** The window is a fixed frame: the top row and the row of pages stay put and
 * <main> is the one page scroller. <main> is positioned so that it is also the
 * containing block of the page: absolutely positioned content (sr-only labels,
 * overlays) then scrolls and clips with the page instead of stretching the
 * document into a second scroller. Pages flow inside it; only fixed-size
 * panels (logs, previews, side lists), dialog bodies and full-height pages
 * scroll on their own. */
export function DashboardShell({ children, overlays }: { children: React.ReactNode; overlays?: React.ReactNode }) {
  const route = usePathname().replace(/\/$/, "");
  const companion = route === "/companion";
  const launcher = route === "/launcher" || route === "/launcher/halo";
  // The hidden "Hey Echo" listener window (ADR 0137) has no shell and no overlays.
  // The Android export has its own navigation and no desktop background jobs.
  const floating = companion || launcher || route === "/wake" || route === "/satellite";
  useEffect(() => {
    document.documentElement.classList.toggle("companion-document", companion);
    document.documentElement.classList.toggle("launcher-document", launcher);
    return () => document.documentElement.classList.remove("companion-document", "launcher-document");
  }, [companion, launcher]);
  return (
    <>
      <div className="flex h-full min-w-0 flex-1 flex-col">
        {!floating && (
          <>
            {/* Focus only: a hash of its own would replace the Agents page's, which names the open tab. */}
            <a href="#main-content" onClick={(event) => { event.preventDefault(); document.getElementById("main-content")?.focus(); }} className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:bg-background focus:p-3">Skip to content</a>
            <TopBar />
            <PagesRow />
          </>
        )}
        <main id="main-content" tabIndex={-1} className={`relative min-h-0 flex-1 ${floating ? "overflow-hidden" : "overflow-y-auto"}`}>
          {!floating && <AdvancedPageNotice />}
          {children}
        </main>
      </div>
      {!floating && overlays}
    </>
  );
}
