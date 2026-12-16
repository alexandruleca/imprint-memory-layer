"use client";

import { useEffect, useState } from "react";
import { API_BASE } from "@/lib/api-base";
import { describeJob } from "@/lib/queue";
import { Button } from "@/components/ui/button";

type Activity = Parameters<typeof describeJob>[0];

// A busy computer can keep a running service from answering one check in time.
const CHECKS_MISSED = 3;

export function Heartbeat() {
  const [offline, setOffline] = useState(false);
  // While the service is down the desktop app still reads the running job,
  // such as setup replacing the runtime (ADR 0089).
  const [activity, setActivity] = useState<Activity | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let cancelled = false;
    let missed = 0;
    async function ping() {
      let answered = false;
      try {
        const response = await fetch(`${API_BASE}/api/ping`, { signal: AbortSignal.timeout(4000) });
        answered = response.ok;
      } catch { /* Unreachable. */ }
      missed = answered ? 0 : missed + 1;
      const down = missed >= CHECKS_MISSED;
      const running = down ? await window.electronAPI?.activity?.().catch(() => null) ?? null : null;
      // Below the limit what shows stays, so checking again does not hide the notice for a service still down.
      if (!cancelled && (answered || down)) { setOffline(down); setActivity(running); }
    }
    void ping();
    const interval = setInterval(ping, 5000);
    return () => { cancelled = true; clearInterval(interval); };
  }, [retry]);
  if (!offline) return null;
  return <div role="status" aria-live="polite" className="fixed bottom-4 left-1/2 -translate-x-1/2 z-40 rounded-lg border border-warning/50 bg-popover text-popover-foreground p-4 shadow-xl max-w-lg text-sm flex gap-3 items-center">
    {activity
      ? <p>Istaryo is busy: {describeJob(activity)}. The dashboard reconnects when it is done.</p>
      : <p>Local service is unavailable. Start Istaryo or wait for it to reconnect.</p>}
    <Button variant="link" className="h-auto shrink-0 p-0 underline" onClick={() => setRetry((value) => value + 1)}>Retry connection</Button>
  </div>;
}
