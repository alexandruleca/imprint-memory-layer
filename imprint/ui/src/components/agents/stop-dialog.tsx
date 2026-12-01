"use client";

import { toast } from "sonner";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { stopDispatched, stopRemoteAgent, type LiveAgent } from "@/lib/api";
import type { RemoteDevice } from "./conversation";

/** Ask before stopping a Dispatched session. */
export function StopDialog({ agent, remote, name, open, onOpenChange, onChanged }: {
  agent: LiveAgent; remote?: RemoteDevice; name: string; open: boolean; onOpenChange: (open: boolean) => void; onChanged: () => void;
}) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Stop {name}?</AlertDialogTitle>
          <AlertDialogDescription>
            The Dispatcher stops this session and keeps its worktree{agent.task ? `; ${agent.task.id} goes back to the Board` : ""}.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep it running</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={async () => {
            onOpenChange(false);
            try {
              const run = agent.dispatched!.run;
              if (remote) await stopRemoteAgent(remote.fingerprint, agent.id, run);
              else await stopDispatched(run);
              toast.success(`Stopping ${name}`);
              onChanged();
            }
            catch (e) { toast.error("Not stopped", { description: e instanceof Error ? e.message : String(e) }); }
          }}>Stop</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
