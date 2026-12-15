"use client";

import { useSyncExternalStore } from "react";
import { Lock } from "lucide-react";
import { canActForPerson, PERSON_ACTING_CLOSED } from "@/lib/api";

/** The secret is fixed for the life of a page load; no subscription needed. */
function subscribe() {
  return () => {};
}

/** Compact top-bar note when this page has no person-acting secret: browser
 * tabs and a desktop window opened without the launcher stay readable, and
 * the note says how to reopen (ADR 0330). Lives in the TopBar so it adds no
 * height inside <main> and uses role="note" so it is not a second status
 * region. */
export function PersonActingNotice() {
  const closed = useSyncExternalStore(subscribe, () => !canActForPerson(), () => false);
  if (!closed) return null;
  return (
    <div role="note" data-testid="person-acting-closed" title={PERSON_ACTING_CLOSED}
      className="app-no-drag inline-flex h-8 max-w-md min-w-8 shrink-[20] items-center gap-2 overflow-hidden rounded-full border border-border bg-muted/50 px-2 text-xs text-muted-foreground sm:min-w-22 sm:px-3">
      <Lock className="size-3.5 shrink-0 text-foreground sm:hidden" aria-hidden />
      <span className="shrink-0 font-medium text-foreground max-sm:sr-only">Read-only</span>
      <span className="truncate max-sm:sr-only">{PERSON_ACTING_CLOSED}</span>
    </div>
  );
}
