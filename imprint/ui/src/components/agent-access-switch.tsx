"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Switch } from "@/components/ui/switch";
import { controlPairedDevice, type PairedDevice } from "@/lib/sync-api";

export function AgentAccessSwitch({ peer, onChanged }: { peer: PairedDevice; onChanged: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  if (peer.state !== "active") return null;
  // The label alone names the Switch, workspace included: the grant is per pair, and one device can be paired
  // in several workspaces, so the name tells them apart as the visible text does.
  return (
    <label className="flex items-center gap-2 text-xs">
      <Switch checked={peer.lets_peer_answer === true} disabled={busy || peer.direction === "receive"}
        title={peer.direction === "receive" ? "This pair only receives from the other device" : undefined}
        onCheckedChange={async (checked) => {
          setBusy(true);
          try {
            await controlPairedDevice(peer.id, "lets_peer_answer", checked);
            await onChanged();
          } catch (error) {
            toast.error("Could not change agent access", { description: error instanceof Error ? error.message : String(error) });
          } finally {
            setBusy(false);
          }
        }} />
      Let {peer.peer.hostname} answer my agents <span className="text-muted-foreground">· {peer.workspace}</span>
    </label>
  );
}
