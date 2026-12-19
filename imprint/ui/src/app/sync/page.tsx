"use client";

import { useUiMode } from "@/lib/ui-mode";
import { QRCodeSVG } from "qrcode.react";
import { useCallback, useId, useRef, useState, useSyncExternalStore } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Hint } from "@/components/hint";
import { PairedDevices } from "@/components/paired-devices";
import { Pager } from "@/components/review/pager";
import { toast } from "sonner";
import { Spinner } from "@/components/loaders";
import { SyncProgressGroup } from "@/components/sync-progress";
import {
  downloadExport,
  uploadImport,
  streamSyncServe,
  streamSyncReceive,
  cancelSync,
  approveSync,
  type SyncApprovalDecision,
} from "@/lib/sync-api";
import {
  getDesktopHistory,
  scanDesktopExports,
  type DesktopExportEntry,
  type DesktopScanResult,
} from "@/lib/desktop-learn";
import { getWorkspaces } from "@/lib/api";
import type { SyncDirection, SyncEvent, SyncStats, DatasetProgress } from "@/lib/types";
import {
  Download,
  Upload,
  Copy,
  Check,
  Radio,
  Plug,
  MonitorSmartphone,
  RefreshCw,
  Inbox,
  FileArchive,
  X,
  Archive,
  Link2,
} from "lucide-react";
import { useEffect } from "react";

// ── Helpers ────────────────────────────────────────────────────

function formatStats(s: SyncStats | undefined): string {
  if (!s) return "";
  const parts: string[] = [];
  if (s.memories) {
    parts.push(`${s.memories.inserted} memories inserted, ${s.memories.updated ?? 0} retagged, ${s.memories.skipped} skipped`);
  }
  if (s.facts) {
    parts.push(`${s.facts.inserted} facts inserted, ${s.facts.updated ?? 0} updated, ${s.facts.skipped} skipped`);
  }
  return parts.join(" · ");
}

function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    waiting: "Waiting for peer...",
    connected: "Connected to relay",
    handshake_sent: "Authenticating...",
    handshake_ok: "Authenticated",
    sending: "Sending data...",
    send_complete: "Send complete",
    receiving: "Receiving data...",
    storing: "Storing records...",
    pulling: "Pulling remote data...",
    pushing: "Pushing local data...",
    // progress phases
    send: "Sending data...",
    push: "Sending data...",
    receive: "Receiving data...",
    pull: "Receiving data...",
    store: "Storing records...",
  };
  return labels[status] || status;
}

// ── Visual building blocks ─────────────────────────────────────

type Tone = "neutral" | "waiting" | "success" | "danger";

const TONES: Record<Tone, string> = {
  neutral: "border-border bg-muted text-foreground",
  waiting: "border-warning/30 bg-warning/10 text-warning",
  success: "border-success/30 bg-success/10 text-success",
  // Red text keeps AA only on a plain card, not on a red tint.
  danger: "border-destructive/40 bg-card text-destructive",
};

function statusTone(status: string): Tone {
  if (status === "waiting") return "waiting";
  if (status === "connected" || status === "handshake_ok") return "success";
  return "neutral";
}

/** A session's state, as a pill: a spinner while work is under way. */
function StatusPill({ tone, busy, children }: { tone: Tone; busy?: boolean; children: React.ReactNode }) {
  return (
    <span className={`inline-flex w-fit items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${TONES[tone]}`}>
      {busy ? <Spinner className="size-3" /> : <span className="size-1.5 rounded-full bg-current" aria-hidden />}
      {children}
    </span>
  );
}

/** The other device, as both prompts show it before you decide. */
function DeviceCard({ device, title, children }: { device: Peer; title?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="flex gap-3 rounded-xl border border-border bg-background p-4">
      <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-muted">
        <MonitorSmartphone className="size-4" aria-hidden />
      </span>
      <div className="min-w-0 space-y-1">
        {title && <p className="text-sm font-medium">{title}</p>}
        <p className="text-sm">
          <span className="font-semibold">{device.hostname || "Unknown device"}</span>
          <span className="text-muted-foreground"> · {[device.user, device.os].filter(Boolean).join(" · ")}</span>
        </p>
        <p className="font-mono text-xs text-muted-foreground">fingerprint: {device.fingerprint || "unknown"}</p>
        {children && <p className="pt-1 text-sm text-muted-foreground">{children}</p>}
      </div>
    </div>
  );
}

function StatLine({ label, stats }: { label: string; stats: SyncStats }) {
  return (
    <p className="text-sm">
      <span className="font-medium">{label}:</span>{" "}
      <span className="text-muted-foreground">{formatStats(stats)}</span>
    </p>
  );
}

/** Pairing is opt-in on both devices; see ADR 0020. */
function AutoSyncOption({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-border bg-background p-3.5 transition-colors hover:border-foreground/30 has-data-checked:border-foreground has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring">
      <Checkbox checked={checked} onCheckedChange={onChange} className="mt-0.5" />
      <span className="text-sm">
        <span className="block font-medium">Enable automatic sync with this device</span>
        <span className="block text-xs text-muted-foreground">
          After this session, keep the workspace in step whenever both devices run Istaryo. Both devices must opt in;
          only this workspace and the approved direction are remembered. The notes you wrote in it travel too, word for word, unless you turned that off in Settings.
        </span>
      </span>
    </label>
  );
}

const FIELD = "h-9 w-full max-w-xs rounded-lg border border-input bg-background px-3 text-sm";

// ── Copy button ────────────────────────────────────────────────

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  function copy() {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      toast.success("Code copied");
      setTimeout(() => setCopied(false), 1500);
    }, () => toast.error("Could not copy: select the code and copy it instead."));
  }
  return (
    <Hint label="Copy">
      <Button variant="ghost" size="icon-sm" onClick={copy} aria-label="Copy code">
        {copied ? (
          <Check className="text-success" aria-hidden />
        ) : (
          <Copy className="text-muted-foreground" aria-hidden />
        )}
      </Button>
    </Hint>
  );
}

// ── Export card ─────────────────────────────────────────────────

function ExportCard() {
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [message, setMessage] = useState("");

  async function doExport() {
    setState("loading");
    setMessage("");
    try {
      await downloadExport();
      setState("done");
      setMessage("Download started");
    } catch (e: unknown) {
      setState("error");
      setMessage(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm font-semibold">
          <Download className="size-4" /> Export Snapshot
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          Creates a Qdrant snapshot + knowledge graph backup and downloads it as a zip file.
        </p>
        <Button size="lg" onClick={doExport} disabled={state === "loading"}>
          {state === "loading" ? (
            <>
              <Spinner className="w-4 h-4" /> Exporting...
            </>
          ) : (
            <>
              <Download className="w-4 h-4" /> Download Snapshot
            </>
          )}
        </Button>
        {message && (
          <p className={`text-xs ${state === "error" ? "text-destructive" : "text-success"}`}>
            {message}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

// ── Import card ────────────────────────────────────────────────

function ImportCard() {
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [message, setMessage] = useState("");
  const [filename, setFilename] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const fileObjRef = useRef<File | null>(null);

  function onFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (f) {
      fileObjRef.current = f;
      setFilename(f.name);
      setState("idle");
      setMessage("");
    }
  }

  async function doImport() {
    if (!fileObjRef.current) return;
    setState("loading");
    setMessage("");
    try {
      await uploadImport(fileObjRef.current);
      setState("done");
      setMessage("Import complete. Memories restored.");
      fileObjRef.current = null;
      setFilename("");
      if (fileRef.current) fileRef.current.value = "";
    } catch (e: unknown) {
      setState("error");
      setMessage(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm font-semibold">
          <Upload className="size-4" /> Import Snapshot
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          Restore a snapshot bundle from another device. Select a .zip export file.
        </p>
        {/* The Choose File button opens it. */}
        <input ref={fileRef} type="file" accept=".zip" onChange={onFileChange} hidden />
        <div className="flex items-center gap-2">
          <Button size="lg" variant="outline" onClick={() => fileRef.current?.click()}>
            Choose File
          </Button>
          {filename && (
            <span className="text-xs text-muted-foreground truncate max-w-[200px]">
              {filename}
            </span>
          )}
        </div>
        <Button
          size="lg"
          onClick={doImport}
          disabled={!filename || state === "loading"}
        >
          {state === "loading" ? (
            <>
              <Spinner className="w-4 h-4" /> Importing...
            </>
          ) : (
            <>
              <Upload className="w-4 h-4" /> Import
            </>
          )}
        </Button>
        {message && (
          <p className={`text-xs ${state === "error" ? "text-destructive" : "text-success"}`}>
            {message}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

// ── Live-sync options ──────────────────────────────────────────

type Workspaces = { active: string; workspaces: string[] };

const DIRECTIONS: { value: SyncDirection; label: string; serve: string; receive: string }[] = [
  {
    value: "both",
    label: "Two-way",
    serve: "The other device can pull this workspace and push its memories into it.",
    receive: "Import the other device's memories, then send this workspace back. You see who receives it and confirm first.",
  },
  {
    value: "send",
    label: "Send only",
    serve: "The other device can pull this workspace. Anything it pushes is refused.",
    receive: "Send this workspace to the other device after you confirm who receives it. Nothing is imported here.",
  },
  {
    value: "receive",
    label: "Receive only",
    serve: "The other device can push into this workspace. Nothing here is sent.",
    receive: "Import the other device's memories. Nothing here is sent.",
  },
];


// Mirrors the CLI's "Mode:" line for the provider (cmd/sync.go mode()).
function modeText(pull: boolean, push: boolean): string {
  if (pull && push) return "Two-way — peers can pull and push";
  if (pull) return "Send only — peers can pull, pushes are refused";
  return "Receive only — peers can push, pulls are refused";
}

// Mirrors the CLI's "Plan:" line for the joining side (syncPlan.String()).
function planText(pull: boolean, push: boolean, skipped: string[] = []): string {
  const phases = pull && push ? "pull, then push" : pull ? "pull only" : "push only";
  return ["Plan: " + phases, ...skipped].join(" — ");
}

const WORKSPACE_NAME = /^[a-z0-9][a-z0-9-]*$/;

// Same rules as config.validate_workspace_name; the server re-checks.
function workspaceProblem(name: string, known: boolean, direction: SyncDirection): string {
  if (!name) return "Enter a workspace name.";
  if (name.length > 40) return "Use at most 40 characters.";
  if (!WORKSPACE_NAME.test(name)) return "Use lowercase letters, digits and hyphens, starting with a letter or digit.";
  if (!known && direction === "send") return "Send only needs an existing workspace to send from.";
  return "";
}

function DirectionField({
  side,
  value,
  onChange,
}: {
  side: "serve" | "receive";
  value: SyncDirection;
  onChange: (direction: SyncDirection) => void;
}) {
  const legend = useId();
  return (
    <div>
      <p id={legend} className="mb-2 text-sm font-medium">Direction</p>
      <RadioGroup
        aria-labelledby={legend}
        value={value}
        onValueChange={(next) => onChange(next as SyncDirection)}
        className="gap-2 sm:grid-cols-3"
      >
        {DIRECTIONS.map((option) => (
          <label
            key={option.value}
            className={`flex cursor-pointer items-start gap-2.5 rounded-xl border bg-background p-3 text-xs transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring ${
              value === option.value ? "border-foreground ring-1 ring-foreground" : "border-border hover:border-foreground/30"
            }`}
          >
            <RadioGroupItem value={option.value} className="mt-0.5" />
            <span>
              <span className="block text-sm font-medium">{option.label}</span>
              <span className="text-muted-foreground">{option[side]}</span>
            </span>
          </label>
        ))}
      </RadioGroup>
    </div>
  );
}

// Live region for the negotiated plan, refusals and warnings.
function SessionNotes({ notes }: { notes: string[] }) {
  return (
    <div role="status" className="space-y-1 text-sm text-muted-foreground">
      {notes.map((note, i) => (
        <p key={i}>{note}</p>
      ))}
    </div>
  );
}

// ── Serve panel ────────────────────────────────────────────────

type Peer = { hostname: string; os: string; fingerprint: string; user: string };

type ServedSession = { workspace: string; pull: boolean; push: boolean };

type ServeState =
  | { phase: "idle" }
  | { phase: "waiting"; code: string; sessionId: string }
  | { phase: "awaiting_approval"; code: string; sessionId: string; peer: Peer; submitting: boolean }
  | { phase: "connected"; code: string; sessionId: string; peer: Peer }
  | { phase: "syncing"; sessionId: string; status: string; datasets: Record<string, DatasetProgress> }
  | { phase: "done"; receivedStats?: SyncStats }
  | { phase: "error"; message: string };

function approvalText(served: ServedSession | null): string {
  if (!served) return "Approve to let this device sync with you.";
  const ws = `workspace “${served.workspace}”`;
  if (served.pull && served.push) return `Approve to let this device read and write ${ws}.`;
  if (served.pull) return `Approve to let this device read ${ws}. Anything it pushes is refused.`;
  return `Approve to let this device write into ${ws}. Nothing is sent to it.`;
}

function refusalNote(request: SyncEvent["request"]): string {
  return request === "pull"
    ? "Refused the other device's pull: this session is receive-only, so nothing was sent."
    : "Refused the other device's push: this session is send-only, so nothing was imported.";
}

function ServePanel({ workspaces }: { workspaces: Workspaces }) {
  const [state, setState] = useState<ServeState>({ phase: "idle" });
  const [chosen, setChosen] = useState<string | null>(null);
  const [direction, setDirection] = useState<SyncDirection>("both");
  const [relay, setRelay] = useState("");
  const { simple } = useUiMode();
  const [served, setServed] = useState<ServedSession | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [remember, setRemember] = useState(false);
  const ctrlRef = useRef<AbortController | null>(null);
  const workspaceId = useId();
  const relayId = useId();
  const workspace = chosen ?? workspaces.active;

  const start = useCallback(() => {
    const datasets: Record<string, DatasetProgress> = {};
    let sessionId = "";
    let code = "";
    let peer: Peer = { hostname: "", os: "", fingerprint: "", user: "" };
    let receivedStats: SyncStats | undefined;
    setServed(null);
    setNotes([]);
    const note = (text: string) => setNotes((current) => [...current, text]);

    const ctrl = streamSyncServe({ workspace, direction, relay: relay.trim(), remember }, (ev: SyncEvent) => {
      switch (ev.type) {
        case "room":
          code = ev.target || "";
          sessionId = ev.session_id || "";
          setServed({ workspace: ev.workspace || workspace, pull: Boolean(ev.pull), push: Boolean(ev.push) });
          setState({ phase: "waiting", code, sessionId });
          break;
        case "status":
          if (ev.status === "waiting") {
            setState({ phase: "waiting", code, sessionId });
          } else {
            if (ev.status === "send_complete") note("Sent this workspace to the other device.");
            setState({ phase: "syncing", sessionId, status: ev.status || "", datasets: { ...datasets } });
          }
          break;
        case "approval_required":
          peer = {
            hostname: ev.hostname || "",
            os: ev.os || "",
            fingerprint: ev.fingerprint || "",
            user: ev.user || "",
          };
          setState({ phase: "awaiting_approval", code, sessionId, peer, submitting: false });
          break;
        case "auto_accepted":
          peer = {
            hostname: ev.hostname || "",
            os: ev.os || "",
            fingerprint: ev.fingerprint || "",
            user: ev.user || "",
          };
          setState({ phase: "connected", code, sessionId, peer });
          break;
        case "peer_connected":
          peer = {
            hostname: ev.hostname || "",
            os: ev.os || "",
            fingerprint: ev.fingerprint || "",
            user: ev.user || "",
          };
          setState({ phase: "connected", code, sessionId, peer });
          break;
        case "refused":
          note(refusalNote(ev.request));
          break;
        case "paired":
          note("Device paired for automatic sync with this workspace and approved direction.");
          break;
        case "warning":
          note(ev.message || "Warning");
          break;
        case "progress":
          datasets[ev.dataset || ""] = {
            dataset: ev.dataset || "",
            done: ev.done || 0,
            total: ev.total || 0,
          };
          setState({ phase: "syncing", sessionId, status: ev.phase || "", datasets: { ...datasets } });
          break;
        case "push_complete":
          // The provider's push_complete reports what it stored from the peer.
          receivedStats = ev.stats;
          break;
        case "done":
          setState({ phase: "done", receivedStats });
          break;
        case "cancelled":
          setState({ phase: "idle" });
          break;
        case "error":
          setState({ phase: "error", message: ev.message || "Unknown error" });
          break;
      }
    });
    ctrlRef.current = ctrl;
  }, [workspace, direction, relay, remember]);

  function stop() {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    if (
      state.phase === "waiting" ||
      state.phase === "awaiting_approval" ||
      state.phase === "connected" ||
      state.phase === "syncing"
    ) {
      cancelSync((state as { sessionId: string }).sessionId);
    }
    setState({ phase: "idle" });
  }

  function reset() {
    setState({ phase: "idle" });
  }

  async function decide(decision: SyncApprovalDecision) {
    if (state.phase !== "awaiting_approval" || state.submitting) return;
    const { sessionId } = state;
    setState({ ...state, submitting: true });
    try {
      await approveSync(sessionId, decision);
      // Server will emit peer_connected (or error on reject) via SSE.
    } catch (e) {
      setState({ phase: "error", message: e instanceof Error ? e.message : String(e) });
    }
  }

  return (
    <div className="space-y-5 p-5 sm:p-6">
      {state.phase === "idle" && (
        <>
          <p className="text-sm text-muted-foreground">
            Share one workspace with another device: you get a one-time code to give it. To share part of your
            memory, copy projects into a new workspace in Settings → Workspaces and serve it Send only.
          </p>
          <div className="space-y-1.5">
            <label htmlFor={workspaceId} className="block text-sm font-medium">
              Workspace to serve
            </label>
            <Select
              items={workspaces.workspaces.map((name) => ({
                value: name,
                label: name === workspaces.active ? `${name} (active)` : name,
              }))}
              value={workspace || null}
              onValueChange={(next) => { if (next) setChosen(next); }}
            >
              <SelectTrigger id={workspaceId} className="w-full max-w-xs data-[size=default]:h-9">
                <SelectValue placeholder="Loading workspaces…" />
              </SelectTrigger>
              <SelectContent>
                {workspaces.workspaces.map((name) => (
                  <SelectItem key={name} value={name}>
                    {name}
                    {name === workspaces.active ? " (active)" : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <DirectionField side="serve" value={direction} onChange={setDirection} />
          <AutoSyncOption checked={remember} onChange={setRemember} />
          {/* The simple dashboard (ADR 0182) always uses the public relay. */}
          {!simple && <div className="space-y-1.5">
            <label htmlFor={relayId} className="block text-sm font-medium">
              Relay <span className="font-normal text-muted-foreground">(optional)</span>
            </label>
            <Input
              id={relayId}
              value={relay}
              onChange={(e) => setRelay(e.target.value)}
              placeholder="public relay"
              className={`${FIELD} font-mono`}
            />
            <p className="text-xs text-muted-foreground">
              A self-hosted relay host, e.g. sync.example.com. Sessions are end-to-end encrypted either way.
            </p>
          </div>}
          <Button size="lg" onClick={start} disabled={!workspace}>
            <Radio className="size-4" /> {simple ? "Show a code" : "Start Serving"}
          </Button>
        </>
      )}

      {state.phase !== "idle" && served && (
        <p className="text-sm text-muted-foreground">
          Serving workspace <span className="font-mono text-foreground">{served.workspace}</span>
          {" · "}
          {modeText(served.pull, served.push)}
        </p>
      )}

      {state.phase === "waiting" && (
        <>
          <StatusPill tone="waiting" busy>Waiting for peer...</StatusPill>
          <div className="rounded-xl border border-dashed border-input bg-muted/40 p-5">
            <p className="text-sm font-medium">Share this code with the other device</p>
            {remember && direction === "both" && state.code && (
              <div className="mt-3 flex flex-wrap items-center gap-4">
                <QRCodeSVG value={state.code} size={180} marginSize={4} title="Pair with Istaryo for Android" />
                <p className="max-w-60 text-sm">In Istaryo on your phone, tap Scan QR code. Check the device on each screen before pairing.</p>
              </div>
            )}
            <div className="mt-3 flex items-center gap-2">
              <code className="rounded-lg border border-border bg-background px-4 py-2 font-mono text-lg tracking-wide">{state.code}</code>
              <CopyButton text={state.code} />
            </div>
            <p className="mt-3 text-xs text-muted-foreground">
              On the other machine: <code className="font-mono text-foreground">istaryo sync {state.code}</code>, or paste it
              in Devices and sync → Receive.
            </p>
          </div>
          <Button size="lg" variant="outline" onClick={stop}>
            <X className="size-4" /> Stop
          </Button>
        </>
      )}

      {state.phase === "awaiting_approval" && (
        <>
          <StatusPill tone="waiting">Incoming Sync Request</StatusPill>
          <DeviceCard device={state.peer}>The code was verified. {approvalText(served)}</DeviceCard>
          <div className="flex flex-wrap gap-2">
            <Button size="lg" onClick={() => decide("accept")} disabled={state.submitting}>
              <Check className="size-4" /> Accept
            </Button>
            <Button size="lg" variant="outline" onClick={() => decide("reject")} disabled={state.submitting} className="text-destructive">
              <X className="size-4" /> Reject
            </Button>
          </div>
          {state.submitting && (
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <Spinner className="size-3" /> Sending decision…
            </p>
          )}
        </>
      )}

      {state.phase === "connected" && (
        <>
          <StatusPill tone="success" busy>Peer Connected</StatusPill>
          <DeviceCard device={state.peer} />
        </>
      )}

      {state.phase === "syncing" && (
        <>
          <StatusPill tone={statusTone(state.status)} busy>{statusLabel(state.status)}</StatusPill>
          <SyncProgressGroup datasets={state.datasets} />
          <Button size="lg" variant="outline" onClick={stop}>
            <X className="size-4" /> Cancel
          </Button>
        </>
      )}

      {state.phase === "done" && (
        <>
          <StatusPill tone="success">Sync Complete</StatusPill>
          {state.receivedStats && <StatLine label="Received" stats={state.receivedStats} />}
        </>
      )}

      {state.phase === "error" && (
        <>
          <StatusPill tone="danger">Error</StatusPill>
          <p className="text-sm text-destructive">{state.message}</p>
        </>
      )}

      {state.phase !== "idle" && <SessionNotes notes={notes} />}

      {(state.phase === "done" || state.phase === "error") && (
        <Button size="lg" variant="outline" onClick={reset}>
          {state.phase === "done" ? "New Session" : "Retry"}
        </Button>
      )}
    </div>
  );
}

// ── Receive panel ──────────────────────────────────────────────

type ReceiveState =
  | { phase: "idle" }
  | { phase: "confirm_push"; sessionId: string; device: Peer; workspace: string; submitting: boolean }
  | { phase: "connecting" }
  | { phase: "handshake" }
  | { phase: "syncing"; sessionId: string; status: string; datasets: Record<string, DatasetProgress> }
  | { phase: "done"; pullStats?: SyncStats; pushStats?: SyncStats }
  | { phase: "error"; message: string };

function ReceivePanel({ workspaces }: { workspaces: Workspaces }) {
  const [state, setState] = useState<ReceiveState>({ phase: "idle" });
  const [codeInput, setCodeInput] = useState("");
  const [typed, setTyped] = useState<string | null>(null);
  // Joining only receives unless the user opts in to sending.
  const [direction, setDirection] = useState<SyncDirection>("receive");
  const [notes, setNotes] = useState<string[]>([]);
  const [remember, setRemember] = useState(false);
  const ctrlRef = useRef<AbortController | null>(null);
  const codeId = useId();
  const workspaceId = useId();

  const loading = typed === null && !workspaces.active;
  const workspace = (typed ?? workspaces.active).trim();
  const known = workspaces.workspaces.includes(workspace);
  const problem = loading ? "" : workspaceProblem(workspace, known, direction);

  function connect() {
    const code = codeInput.trim();
    if (!code || loading || problem) return;

    setState({ phase: "connecting" });
    setNotes([]);
    const note = (text: string) => setNotes((current) => [...current, text]);

    const datasets: Record<string, DatasetProgress> = {};
    let sessionId = "";
    let pullStats: SyncStats | undefined;
    let pushStats: SyncStats | undefined;

    const ctrl = streamSyncReceive(code, { workspace, direction, remember }, (ev: SyncEvent) => {
      switch (ev.type) {
        case "session":
          sessionId = ev.session_id || "";
          break;
        case "status":
          if (ev.status === "connected" || ev.status === "handshake_sent") {
            setState({ phase: "handshake" });
          } else if (ev.status === "handshake_ok") {
            setState({ phase: "syncing", sessionId, status: "handshake_ok", datasets: {} });
          } else {
            setState({ phase: "syncing", sessionId, status: ev.status || "", datasets: { ...datasets } });
          }
          break;
        case "peer_connected":
          note(`Connected to ${ev.hostname || "the other device"} (id ${ev.fingerprint || "unknown"}).`);
          break;
        case "confirm_push":
          setState({
            phase: "confirm_push",
            sessionId,
            workspace: ev.workspace || workspace,
            device: { hostname: ev.hostname || "", os: ev.os || "", fingerprint: ev.fingerprint || "", user: ev.user || "" },
            submitting: false,
          });
          break;
        case "plan":
          note(planText(Boolean(ev.pull), Boolean(ev.push), ev.skipped));
          break;
        case "workspace_created":
          note(`Created workspace “${ev.workspace}”.`);
          break;
        case "paired":
          note("Device paired for automatic sync with this workspace and approved direction.");
          break;
        case "warning":
          note(ev.message || "Warning");
          break;
        case "progress":
          datasets[ev.dataset || ""] = {
            dataset: ev.dataset || "",
            done: ev.done || 0,
            total: ev.total || 0,
          };
          setState({ phase: "syncing", sessionId, status: ev.phase || "", datasets: { ...datasets } });
          break;
        case "pull_complete":
          pullStats = ev.stats;
          break;
        case "push_complete":
          pushStats = ev.stats;
          break;
        case "done":
          setState({
            phase: "done",
            pullStats: ev.pull_stats || pullStats,
            pushStats: ev.push_stats || pushStats,
          });
          break;
        case "cancelled":
          setState({ phase: "idle" });
          break;
        case "error":
          setState({ phase: "error", message: ev.message || "Unknown error" });
          break;
      }
    });
    ctrlRef.current = ctrl;
  }

  async function decidePush(decision: SyncApprovalDecision) {
    if (state.phase !== "confirm_push" || state.submitting) return;
    setState({ ...state, submitting: true });
    try {
      await approveSync(state.sessionId, decision);
    } catch (e) {
      setState({ phase: "error", message: e instanceof Error ? e.message : String(e) });
    }
  }

  function stop() {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    if (state.phase === "syncing" || state.phase === "confirm_push") {
      cancelSync(state.sessionId);
    }
    setState({ phase: "idle" });
  }

  function reset() {
    setCodeInput("");
    setNotes([]);
    setState({ phase: "idle" });
  }

  return (
    <div className="space-y-5 p-5 sm:p-6">
      {state.phase === "idle" && (
        <>
          <p className="text-sm text-muted-foreground">
            Connect to a device that is serving a workspace, with the code it shows.
          </p>
          <div className="space-y-1.5">
            <label htmlFor={codeId} className="block text-sm font-medium">
              Code
            </label>
            <Input
              id={codeId}
              value={codeInput}
              onChange={(e) => setCodeInput(e.target.value)}
              placeholder="7f3a9c21-Ab3xY9Kq or wss://host/7f3a9c21-Ab3xY9Kq"
              autoComplete="off"
              className={`${FIELD} max-w-md font-mono`}
              onKeyDown={(e) => e.key === "Enter" && connect()}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor={workspaceId} className="block text-sm font-medium">
              Workspace on this device
            </label>
            <Input
              id={workspaceId}
              list={`${workspaceId}-known`}
              value={typed ?? workspaces.active}
              onChange={(e) => setTyped(e.target.value)}
              placeholder="workspace-name"
              aria-describedby={`${workspaceId}-hint`}
              aria-invalid={problem ? true : undefined}
              className={`${FIELD} font-mono`}
              onKeyDown={(e) => e.key === "Enter" && connect()}
            />
            <datalist id={`${workspaceId}-known`}>
              {workspaces.workspaces.map((name) => (
                <option key={name} value={name} />
              ))}
            </datalist>
            <p id={`${workspaceId}-hint`} className={`text-xs ${problem ? "text-destructive" : "text-muted-foreground"}`}>
              {problem ||
                (loading
                  ? "Loading workspaces…"
                  : known
                    ? `Syncs “${workspace}”${workspace === workspaces.active ? " (active)" : ""}. The active workspace is not changed.`
                    : `New workspace — created when the other device's memories arrive.`)}
            </p>
          </div>
          <DirectionField side="receive" value={direction} onChange={setDirection} />
          <AutoSyncOption checked={remember} onChange={setRemember} />
          <Button size="lg" onClick={connect} disabled={!codeInput.trim() || loading || Boolean(problem)}>
            <Plug className="size-4" /> Connect
          </Button>
        </>
      )}

      {state.phase === "confirm_push" && (
        <>
          <StatusPill tone="waiting">Send this workspace?</StatusPill>
          <DeviceCard device={state.device} title={<>Send <span className="font-mono">{state.workspace}</span> to this device?</>}>
            This is the device that served the code. If you do not recognise it, do not send: the pull still runs.
          </DeviceCard>
          <div className="flex flex-wrap gap-2">
            <Button size="lg" onClick={() => decidePush("accept")} disabled={state.submitting}>
              <Check className="size-4" /> Send
            </Button>
            <Button size="lg" variant="outline" onClick={() => decidePush("reject")} disabled={state.submitting}>
              <X className="size-4" /> Don&apos;t send
            </Button>
          </div>
        </>
      )}

      {state.phase === "connecting" && <StatusPill tone="neutral" busy>Connecting to relay...</StatusPill>}

      {state.phase === "handshake" && <StatusPill tone="neutral" busy>Authenticating...</StatusPill>}

      {state.phase === "syncing" && (
        <>
          <StatusPill tone={statusTone(state.status)} busy>{statusLabel(state.status)}</StatusPill>
          <SyncProgressGroup datasets={state.datasets} />
          <Button size="lg" variant="outline" onClick={stop}>
            <X className="size-4" /> Cancel
          </Button>
        </>
      )}

      {state.phase === "done" && (
        <>
          <StatusPill tone="success">Sync Complete</StatusPill>
          {state.pullStats && <StatLine label="Pulled" stats={state.pullStats} />}
          {state.pushStats && <StatLine label="Pushed" stats={state.pushStats} />}
        </>
      )}

      {state.phase === "error" && (
        <>
          <StatusPill tone="danger">Error</StatusPill>
          <p className="text-sm text-destructive">{state.message}</p>
        </>
      )}

      {state.phase !== "idle" && <SessionNotes notes={notes} />}

      {(state.phase === "done" || state.phase === "error") && (
        <Button size="lg" variant="outline" onClick={reset}>
          {state.phase === "done" ? "New Session" : "Retry"}
        </Button>
      )}
    </div>
  );
}

// ── Desktop exports panel ──────────────────────────────────────

function relativeTime(ts: number): string {
  const diff = Math.floor(Date.now() / 1000) - ts;
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

function originBadge(origin: string) {
  const map: Record<string, string> = {
    claude: "border-border text-foreground",
    chatgpt: "border-border text-foreground",
    unknown: "border-muted-foreground/40 text-muted-foreground",
  };
  return map[origin] || map.unknown;
}

/** Indexed exports per page of the history. */
const EXPORTS_PER_PAGE = 10;

function DesktopExportsCard() {
  const [history, setHistory] = useState<DesktopExportEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [lastScan, setLastScan] = useState<DesktopScanResult | null>(null);
  const [error, setError] = useState("");
  const [page, setPage] = useState(0);
  const pages = Math.max(1, Math.ceil(history.length / EXPORTS_PER_PAGE));
  const current = Math.min(page, pages - 1);
  const shown = history.slice(current * EXPORTS_PER_PAGE, (current + 1) * EXPORTS_PER_PAGE);

  const reloadHistory = useCallback(async () => {
    try {
      const h = await getDesktopHistory();
      const entries = Object.values(h.seen).sort(
        (a, b) => b.indexed_at - a.indexed_at,
      );
      setHistory(entries);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    getDesktopHistory().then((result) => {
      if (!cancelled) setHistory(Object.values(result.seen).sort((a, b) => b.indexed_at - a.indexed_at));
    }).catch((error) => { if (!cancelled) setError(String(error)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);

  async function refresh() {
    setRefreshing(true);
    await reloadHistory();
    setRefreshing(false);
  }

  async function scan() {
    setScanning(true);
    setError("");
    try {
      const res = await scanDesktopExports();
      setLastScan(res);
      await reloadHistory();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setScanning(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm font-semibold">
          <Inbox className="size-4" /> Desktop App Exports
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-xs text-muted-foreground">
          Auto-ingest Claude Desktop / ChatGPT Desktop conversation exports from
          your Downloads folder. Request an export in the vendor&apos;s app
          (Settings → Export data), drop the zip in Downloads, then scan —
          already-indexed zips are skipped by SHA.
        </p>

        <div className="flex items-center gap-2">
          <Button size="lg" onClick={scan} disabled={scanning}>
            {scanning ? (
              <>
                <Spinner className="w-4 h-4" /> Scanning…
              </>
            ) : (
              <>
                <RefreshCw className="w-4 h-4" /> Scan Downloads now
              </>
            )}
          </Button>
          <Button size="lg" variant="outline" onClick={refresh} disabled={loading || refreshing}>
            {refreshing ? <Spinner className="w-3.5 h-3.5" /> : <RefreshCw className="w-3.5 h-3.5" />} Refresh history
          </Button>
        </div>

        {error && (
          <p role="alert" className="text-xs text-destructive">{error}</p>
        )}

        {lastScan && (
          <div className="rounded-xl border border-border bg-muted/40 p-3 text-xs space-y-1 font-mono">
            <div className="flex gap-3">
              <span className="text-muted-foreground w-36">Roots scanned</span>
              <span>{lastScan.roots.length}</span>
            </div>
            <div className="flex gap-3">
              <span className="text-muted-foreground w-36">Candidates seen</span>
              <span>{lastScan.scanned}</span>
            </div>
            <div className="flex gap-3">
              <span className="text-muted-foreground w-36">Skipped (SHA match)</span>
              <span>{lastScan.skipped_seen}</span>
            </div>
            <div className="flex gap-3">
              <span className="text-muted-foreground w-36">Newly indexed</span>
              <span className={lastScan.indexed_zips > 0 ? "text-success" : ""}>
                {lastScan.indexed_zips}
              </span>
            </div>
            <div className="flex gap-3">
              <span className="text-muted-foreground w-36">Chunks stored</span>
              <span>{lastScan.inserted_chunks}</span>
            </div>
          </div>
        )}

        <div>
          <div className="text-xs font-medium mb-2 flex items-center gap-2">
            <FileArchive className="w-3.5 h-3.5" />
            Indexed exports
            <span className="text-muted-foreground">· {history.length}</span>
          </div>
          {loading && history.length === 0 ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Spinner className="w-3 h-3" /> Loading…
            </div>
          ) : history.length === 0 ? (
            <Empty className="border border-dashed border-border p-5">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <FileArchive aria-hidden />
                </EmptyMedia>
                <EmptyTitle>No exports indexed yet</EmptyTitle>
                <EmptyDescription className="text-xs">
                  Export from claude.ai or chat.openai.com, then click
                  <span className="font-mono"> Scan Downloads now</span>.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          ) : (
            <div className="@container/page">
            <div className="overflow-x-auto rounded-xl border border-border">
              <Table className="text-xs">
                <TableHeader>
                  <TableRow>
                    <TableHead>Origin</TableHead>
                    <TableHead>File</TableHead>
                    <TableHead className="text-right">Chunks</TableHead>
                    <TableHead className="text-right">Indexed</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((e) => {
                    const fileName = e.path.split("/").pop() || e.path;
                    return (
                      <TableRow key={e.path + e.indexed_at}>
                        <TableCell>
                          <Badge variant="outline" className={originBadge(e.origin)}>
                            {e.origin}
                          </Badge>
                        </TableCell>
                        <TableCell className="max-w-0 w-full truncate font-mono" title={e.path}>
                          {fileName}
                        </TableCell>
                        <TableCell className="text-right tabular-nums text-muted-foreground">{e.chunks}</TableCell>
                        <TableCell className="text-right tabular-nums text-muted-foreground" title={new Date(e.indexed_at * 1000).toLocaleString()}>
                          {relativeTime(e.indexed_at)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
            {pages > 1 && <Pager page={current} pages={pages} size={EXPORTS_PER_PAGE} shown={shown.length} total={history.length} onPage={setPage} />}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

// ── Page ───────────────────────────────────────────────────────

/** The page's sections, one tab each; the address keeps the open one. */
const SECTIONS = ["paired", "live", "snapshots"] as const;
type Section = (typeof SECTIONS)[number];

function onHashChange(changed: () => void) {
  window.addEventListener("hashchange", changed);
  return () => window.removeEventListener("hashchange", changed);
}

function linkedSection(): Section {
  const hash = window.location.hash.slice(1);
  return (SECTIONS as readonly string[]).includes(hash) ? (hash as Section) : "paired";
}

export default function SyncPage() {
  const [workspaces, setWorkspaces] = useState<Workspaces>({ active: "", workspaces: [] });
  // The static page renders the first tab; the browser then opens the linked one.
  const section = useSyncExternalStore(onHashChange, linkedSection, () => "paired" as Section);
  // The simple dashboard calls this page Devices and leaves snapshots to the advanced one (ADR 0182).
  const { simple } = useUiMode();

  useEffect(() => {
    let cancelled = false;
    getWorkspaces().then((result) => {
      if (!cancelled) setWorkspaces(result);
    }).catch(() => {});
    return () => { cancelled = true; };
  }, []);

  function open(next: Section) {
    window.history.replaceState(null, "", `#${next}`);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 px-4 py-6 sm:px-10 sm:py-8">
      <header data-tour="page-header">
        <h1 className="text-2xl font-semibold tracking-tight">{simple ? "Devices" : "Devices and sync"}</h1>
        <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
          {simple
            ? <>Connect your other computers, or a colleague&apos;s, so they hold the same memory. What they exchange is encrypted from end to end: nobody in between can read it.</>
            : <>Share a workspace with another machine or a colleague. Sessions are end-to-end encrypted: the relay never
              sees the code&apos;s secret, your devices or your memories.</>}
        </p>
      </header>

      <Tabs value={section} onValueChange={(value) => open(value as Section)} className="gap-6">
        <TabsList variant="line" data-tour="devices-tabs" className="w-full justify-start overflow-x-auto border-b border-border">
          <TabsTrigger value="paired" className="flex-none px-2.5 sm:px-3">
            <Link2 className="hidden size-3.5 sm:block" /> Paired devices
          </TabsTrigger>
          <TabsTrigger value="live" className="flex-none px-2.5 sm:px-3">
            <Radio className="hidden size-3.5 sm:block" /> {simple ? "Connect a device" : "Live sync"}
          </TabsTrigger>
          {(!simple || section === "snapshots") && <TabsTrigger value="snapshots" className="flex-none px-2.5 sm:px-3">
            <Archive className="hidden size-3.5 sm:block" /> Snapshots
          </TabsTrigger>}
        </TabsList>

        <TabsContent value="paired">
          <PairedDevices onPair={() => open("live")} />
        </TabsContent>

        <TabsContent value="live">
          <section aria-labelledby="live-sync-title" className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
            <Tabs defaultValue="serve" className="gap-0">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4 sm:px-6">
                <div>
                  <h3 id="live-sync-title" className="font-semibold">{simple ? "Connect a device" : "Live sync"}</h3>
                  <p className="text-xs text-muted-foreground">{simple ? "One computer shows a code, the other enters it." : "One workspace per session, one way or both."}</p>
                </div>
                <TabsList>
                  <TabsTrigger value="serve" className="px-3">
                    <Radio className="size-3.5" /> {simple ? "Show a code" : "Serve"}
                  </TabsTrigger>
                  <TabsTrigger value="receive" className="px-3">
                    <Plug className="size-3.5" /> {simple ? "Enter a code" : "Receive"}
                  </TabsTrigger>
                </TabsList>
              </div>
              <TabsContent value="serve">
                <ServePanel workspaces={workspaces} />
              </TabsContent>
              <TabsContent value="receive">
                <ReceivePanel workspaces={workspaces} />
              </TabsContent>
            </Tabs>
          </section>
        </TabsContent>

        <TabsContent value="snapshots" className="space-y-6">
          <section aria-labelledby="snapshots-title" className="space-y-3">
            <div>
              <h3 id="snapshots-title" className="font-semibold">Snapshots</h3>
              <p className="text-sm text-muted-foreground">
                Move memory without a network: export a zip here and import it on the other machine.
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <ExportCard />
              <ImportCard />
            </div>
          </section>
          <DesktopExportsCard />
        </TabsContent>
      </Tabs>
    </div>
  );
}
