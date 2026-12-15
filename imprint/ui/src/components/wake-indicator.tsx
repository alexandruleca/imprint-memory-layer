"use client";

import { Pause, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useWakeState } from "@/lib/wake";

/** Top-bar notice while the desktop app listens for "Hey Echo" (ADR 0137): it
 * shows whenever the hidden listener exists, on every page, with Pause and Off. */
export function WakeIndicator() {
  const wake = useWakeState();
  if (!wake?.listening) return null;
  return (
    <div role="status" aria-label="Listening for Hey Echo" className="flex min-w-24 shrink-[20] items-center min-[1400px]:min-w-42 gap-1 rounded-full border border-primary/40 bg-primary/10 py-0.5 pr-1 pl-3 text-xs" title="Listening for “Hey Echo”">
      <span className="size-2 shrink-0 rounded-full bg-primary" aria-hidden />
      <span className="ml-1 min-w-0 flex-1 truncate font-medium">Listening for “Hey Echo”</span>
      <Button size="xs" variant="ghost" aria-label="Pause listening for 1 hour" onClick={() => window.electronAPI?.controlWake?.("pause")}>
        <Pause /> <span className="max-[1400px]:hidden">1 hour</span>
      </Button>
      <Button size="xs" variant="ghost" aria-label="Turn off Hey Echo" onClick={() => window.electronAPI?.controlWake?.("off")}>
        <X /> <span className="max-[1400px]:hidden">Off</span>
      </Button>
    </div>
  );
}
