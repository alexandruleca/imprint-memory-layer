"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowUpCircle, ExternalLink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Spinner } from "@/components/loaders";
import { getUpdate, getVersion, restartServer, startUpdate, type UpdateInfo, type UpdateMethod } from "@/lib/api";

const STEPS: Record<UpdateMethod, string> = {
  archive:
    "Istaryo downloads the release, checks it against the published checksums, installs it and restarts the dashboard.",
  "windows-setup":
    "Istaryo downloads the installer, checks it against the published checksums and runs it in the background. The dashboard restarts when it finishes.",
  "macos-pkg":
    "Istaryo downloads the installer, checks it against the published checksums and opens it. Follow its steps; the dashboard restarts when it finishes.",
};

type Phase =
  | { kind: "idle" }
  | { kind: "starting" }
  // Until the new version serves; the dashboard then reloads into it.
  | { kind: "updating" }
  // The new version is running, but the person may decline the reload.
  | { kind: "ready" }
  // The updater or the installer exited with an error.
  | { kind: "stopped" }
  // The installer finished, yet this server still runs the old version.
  | { kind: "installed"; serving: string }
  | { kind: "error"; message: string };

const POLL_MS = 2000;
// After asking the server to restart into the installed release.
const RESTART_WAIT_MS = 60_000;

/** Top-bar notice for a newer release, and the dialog that installs it. */
export function UpdateButton() {
  const [info, setInfo] = useState<UpdateInfo | null>(null);
  const [open, setOpen] = useState(false);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [log, setLog] = useState<string[]>([]);
  // When this dialog asked the server to restart because the installer
  // finished without the restart reaching it.
  const restarted = useRef(0);

  useEffect(() => {
    getUpdate().then(setInfo).catch(() => {});
  }, []);

  const target = info?.latest;
  const watching = phase.kind === "updating";
  useEffect(() => {
    if (!watching || !target) return;
    let active = true;
    const timer = setInterval(async () => {
      try {
        const [{ version }, status] = await Promise.all([getVersion(), getUpdate()]);
        if (!active) return; // A slower poll may finish after the last one.
        if (version === target) {
          // Ask only once, even when unsaved words keep this page open.
          active = false;
          setPhase({ kind: "ready" });
          return window.location.reload();
        }
        setLog(status.log);
        // A successful exit hands over to the installer or the server restart.
        if (status.failed) return setPhase({ kind: "stopped" });
        if (restarted.current) {
          if (Date.now() - restarted.current > RESTART_WAIT_MS) setPhase({ kind: "installed", serving: version });
        } else if (status.installer === "succeeded") {
          // The installer is done, but its restart of this server did not
          // happen: restart it here. The new server then serves the release.
          restarted.current = Date.now();
          await restartServer().catch(() => {});
        }
      } catch {
        // The server is restarting.
      }
    }, POLL_MS);
    return () => { active = false; clearInterval(timer); };
  }, [watching, target]);

  async function begin() {
    setPhase({ kind: "starting" });
    setLog([]);
    restarted.current = 0;
    try {
      await startUpdate();
      setPhase({ kind: "updating" });
    } catch (e) {
      setPhase({ kind: "error", message: e instanceof Error ? e.message : String(e) });
    }
  }

  if (!info?.update_available || !target) return null;
  const busy = phase.kind === "starting" || phase.kind === "updating";
  const action = busy ? "Updating" : phase.kind === "ready" ? "Reload" : "Update";
  const label = `${action} to ${target}${busy ? "…" : ""}`;

  return (
    <>
      <Button onClick={() => setOpen(true)} className="shrink-0 max-[1100px]:px-2" aria-label={label} title={label}>
        {busy ? <Spinner /> : <ArrowUpCircle aria-hidden />}
        <span className="max-[1100px]:hidden min-[1500px]:hidden">{action}</span>
        <span className="hidden min-[1500px]:inline">{label}</span>
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent showCloseButton={false} className="gap-0 p-0 sm:max-w-lg">
          <DialogHeader className="gap-1 border-b border-border px-6 py-4">
            <DialogTitle>Update Istaryo</DialogTitle>
            <DialogDescription className="flex flex-wrap items-center gap-x-2">
              <span>
                {info.current} → <span className="font-medium text-foreground">{target}</span>
              </span>
              {info.prerelease && <Badge variant="outline">Dev build</Badge>}
              {info.url && (
                <a href={info.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1">
                  Release notes <ExternalLink className="size-3" aria-hidden />
                </a>
              )}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 px-6 py-5 text-sm">
            <Body phase={phase} info={info} target={target} log={log} />
            {info.auto && !info.unsupported && phase.kind === "idle" && (
              <p className="text-xs text-muted-foreground">
                {info.auto_state || "Istaryo installs it by itself when nothing is in progress and the computer is idle. Update now installs it now."}
              </p>
            )}
          </div>
          <DialogFooter className="mx-0 mb-0 px-6 py-3">
            <Button variant="ghost" onClick={() => setOpen(false)}>
              {busy ? "Hide" : "Close"}
            </Button>
            {phase.kind === "ready" && <Button onClick={() => window.location.reload()}>Reload dashboard</Button>}
            {!info.unsupported && (phase.kind === "idle" || phase.kind === "stopped" || phase.kind === "error") && (
              <Button onClick={begin}>
                {phase.kind === "idle" ? "Update now" : "Try again"}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function Body({ phase, info, target, log }: { phase: Phase; info: UpdateInfo; target: string; log: string[] }) {
  if (info.unsupported) {
    return <p>This installation can&apos;t update itself: {info.unsupported}.</p>;
  }
  const steps = info.method ? STEPS[info.method] : "";
  return (
    <>
      {phase.kind === "idle" && (
        <>
          <p>{steps}</p>
          <p className="text-muted-foreground">Your memories, workspaces and settings are kept. Running jobs must finish first.</p>
        </>
      )}
      {(phase.kind === "starting" || phase.kind === "updating") && (
        <p role="status" className="flex items-center gap-2">
          <Spinner /> Updating to {target}. The dashboard reloads when the new version is running.
        </p>
      )}
      {phase.kind === "ready" && <p role="status">Istaryo {target} is running. Save your work, then reload the dashboard.</p>}
      {phase.kind === "stopped" && (
        <p role="alert">The update to {target} failed. Its log shows why.</p>
      )}
      {phase.kind === "installed" && (
        <p role="alert">
          The installer finished, but the dashboard still runs {phase.serving}. Close and reopen Istaryo to start {target}.
        </p>
      )}
      {phase.kind === "error" && <p role="alert" className="text-destructive">{phase.message}</p>}
      {log.length > 0 && (
        <pre aria-label="Updater log" className="max-h-48 overflow-auto rounded-lg bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
          {log.join("\n")}
        </pre>
      )}
    </>
  );
}
