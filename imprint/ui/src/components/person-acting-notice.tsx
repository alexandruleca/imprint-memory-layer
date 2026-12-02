"use client";

import { useSyncExternalStore } from "react";
import { canActForPerson, PERSON_ACTING_CLOSED } from "@/lib/api";

/** The secret is fixed for the life of a page load; no subscription needed. */
function subscribe() {
  return () => {};
}

/** Shown when this page has no person-acting secret: browser tabs and a
 * desktop window opened without the launcher stay readable, and the notice
 * says how to reopen (ADR 0324). */
export function PersonActingNotice() {
  const closed = useSyncExternalStore(subscribe, () => !canActForPerson(), () => false);
  if (!closed) return null;
  return (
    <div role="status" data-testid="person-acting-closed"
      className="mx-4 mt-4 rounded-lg border border-border bg-muted/50 px-4 py-2.5 text-sm sm:mx-8">
      <p className="font-medium">Person-acting is read-only on this page</p>
      <p className="text-muted-foreground">{PERSON_ACTING_CLOSED}</p>
    </div>
  );
}
