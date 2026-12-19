"use client";

import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";
import { canActForPerson, endHostedStartRequest, getHostedStartRequest, type HostedStartRequest } from "@/lib/api";
import { useCached } from "@/lib/use-cached";

// The form loads only when a request comes, so other pages do not carry it.
const AskedHostedSession = dynamic(() => import("./hosted").then((m) => m.AskedHostedSession), { ssr: false });

const noSubscription = () => () => {};

/** `istaryo rc start` asks for New session filled in (ADR 0512). A window that acts for the person shows it on any
 * page; only its Start starts a session. Starting or closing the form ends the request; a read-only page ignores it.
 * The form stays until the person closes it or starts: the request ending meanwhile (its ten minutes, or any local
 * process deleting it) must not take away the message they are writing. */
export function HostedStartRequests() {
  const person = useSyncExternalStore(noSubscription, canActForPerson, () => false);
  const router = useRouter();
  const request = useCached(person ? "hosted-start-request" : null, getHostedStartRequest,
    { refreshInterval: 3_000, persist: false, global: true });
  const asked = request.data?.request ?? null;
  const [shown, setShown] = useState<HostedStartRequest | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  // A new request replaces the shown one only once the person has closed it.
  if (asked && asked.id !== shown?.id && asked.id !== ended && (!shown || shown.id === ended)) setShown(asked);
  function end(id: string) {
    setEnded(id);
    endHostedStartRequest(id).catch(() => {}); // Left waiting, it ends by itself after ten minutes.
  }
  if (!shown) return null;
  return (
    <AskedHostedSession key={shown.id} open={shown.id !== ended} asked={shown}
      onOpenChange={(open) => { if (!open) end(shown.id); }}
      onStarted={() => { end(shown.id); router.push("/agents#live"); }} />
  );
}
