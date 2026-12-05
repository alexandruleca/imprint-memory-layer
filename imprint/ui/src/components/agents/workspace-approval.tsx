"use client";

import { useState } from "react";
import { Check, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { approveWorkspaceRequest, declineWorkspaceRequest, type WorkspaceRequest } from "@/lib/api";
import { cn } from "@/lib/utils";

/**
 * Approve or decline an agent's request to use a workspace for a project
 * folder this device has not approved for it (ADR 0386). Approve does what
 * `imprint workspace use` does in that folder: it approves the folder as a
 * root of the workspace and writes .imprint/workspace.json there; when other
 * workspaces' roots cover the folder, approving also confirms the sharing
 * shown here. Decline forgets the request and changes nothing.
 */
export function WorkspaceApproval({ request, onAnswered, className }: {
  request: WorkspaceRequest; onAnswered?: () => void; className?: string;
}) {
  const [sending, setSending] = useState(false);
  const [done, setDone] = useState<"approved" | "declined" | null>(null);
  const shared = request.overlaps.length > 0;

  async function answer(approve: boolean) {
    if (sending) return;
    setSending(true);
    try {
      if (approve) {
        const result = await approveWorkspaceRequest(request.id, shared);
        toast.success(`${result.project} uses workspace ${result.workspace}`, {
          description: `Wrote ${result.file}. The agent switches on its next use_workspace call.`,
        });
      } else {
        await declineWorkspaceRequest(request.id);
        toast.success("Declined", { description: `Nothing changed in ${request.folder}.` });
      }
      setDone(approve ? "approved" : "declined");
      onAnswered?.();
    } catch (e) {
      toast.error(approve ? "Not approved" : "Not declined", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setSending(false);
    }
  }

  if (done) return <p className={cn("text-xs text-muted-foreground", className)} data-testid="workspace-answered">
    {done === "approved" ? "Approved" : "Declined"}.
  </p>;

  return (
    <div className={cn("grid gap-1.5", className)} data-testid="workspace-approval">
      <p className="text-xs text-muted-foreground">
        Approving makes <span className="font-mono break-all">{request.folder}</span> a root of{" "}
        <span className="font-medium text-foreground">{request.workspace}</span> on this device and writes{" "}
        <span className="font-mono">.imprint/workspace.json</span> there
        {shared && <>, shared with <span className="font-medium text-foreground">{request.overlaps.join(", ")}</span></>}.
        You can also run <code className="font-mono">imprint workspace use {request.workspace}</code> in the folder.
      </p>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" disabled={sending} onClick={() => void answer(true)}>
          <Check aria-hidden /> {shared ? "Approve and share" : "Approve"}
        </Button>
        <Button size="sm" variant="outline" disabled={sending} onClick={() => void answer(false)}>
          <X aria-hidden /> Decline
        </Button>
      </div>
    </div>
  );
}
