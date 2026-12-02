"use client";

import { useSyncExternalStore } from "react";
import { canActForPerson, PERSON_ACTING_CLOSED } from "@/lib/api";

/** The secret is fixed for the life of a page load; no subscription needed. */
function subscribe() {
  return () => {};
}

/** Compact top-bar note when this page has no person-acting secret: browser
 * tabs and a desktop window opened without the launcher stay readable, and
 * the note says how to reopen (ADR 0324). Lives in the TopBar so it adds no
 * height inside <main> and uses role="note" so it is not a second status
 * region. */
export function PersonActingNotice() {
  const closed = useSyncExternalStore(subscribe, () => !canActForPerson(), () => false);
  if (!closed) return null;
  return (
    <div role="note" data-testid="person-acting-closed" title={PERSON_ACTING_CLOSED}
      className="app-no-drag inline-flex min-w-0 max-w-md items-center gap-2 rounded-full border border-border bg-muted/50 px-3 py-1.5 text-xs text-muted-foreground">
      <span className="shrink-0 font-medium text-foreground">Read-only</span>
      <span className="truncate">{PERSON_ACTING_CLOSED}</span>
    </div>
  );
}
