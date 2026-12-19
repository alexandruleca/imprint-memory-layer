"use client";

import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";
import { canActForPerson, endHostedStartRequest, getHostedStartRequest } from "@/lib/api";
import { useCached } from "@/lib/use-cached";

// The form loads only when a request comes, so other pages do not carry it.
const AskedHostedSession = dynamic(() => import("./hosted").then((m) => m.AskedHostedSession), { ssr: false });

const noSubscription = () => () => {};

/** `istaryo rc start` asks for New session filled in (ADR 0512). A window that acts for the person shows it on any
 * page; only its Start starts a session. Starting or closing the form ends the request; a read-only page ignores it. */
export function HostedStartRequests() {
  const person = useSyncExternalStore(noSubscription, canActForPerson, () => false);
  const router = useRouter();
  const request = useCached(person ? "hosted-start-request" : null, getHostedStartRequest,
    { refreshInterval: 3_000, persist: false, global: true });
  const asked = request.data?.request ?? null;
  const [ended, setEnded] = useState<string | null>(null);
  function end(id: string) {
    setEnded(id);
    endHostedStartRequest(id).catch(() => {}); // Left waiting, it ends by itself after ten minutes.
  }
  if (!asked) return null;
  return (
    <AskedHostedSession key={asked.id} open={asked.id !== ended} asked={asked}
      onOpenChange={(open) => { if (!open) end(asked.id); }}
      onStarted={() => { end(asked.id); router.push("/agents#live"); }} />
  );
}
