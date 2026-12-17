import type { SyncDirection, SyncEvent } from "./types";

import { personHeaders, refusalMessage } from "./api";
import { API_BASE } from "./api-base";

// ── Snapshot export / import ───────────────────────────────────

/** The export hands over the whole workspace, so the API makes it only for a POST
 * that carries the launch secret (ADR 0367); the answer is saved from a blob. */
export async function downloadExport(): Promise<void> {
  const res = await fetch(`${API_BASE}/api/sync/export/download`, {
    method: "POST",
    headers: personHeaders(),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(refusalMessage(res.status, err, `Export failed: ${res.status}`));
  }
  const blob = await res.blob();
  const disposition = res.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/);
  const filename = match?.[1] || "imprint-export.zip";

  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export async function uploadImport(file: File): Promise<{ ok: boolean }> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/sync/import/upload`, {
    method: "POST",
    headers: personHeaders(),
    body: form,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(refusalMessage(res.status, err, `Import failed: ${res.status}`));
  }
  return res.json();
}

// ── Live sync SSE streams ──────────────────────────────────────

function readSSE(
  res: Response,
  onEvent: (ev: SyncEvent) => void,
): void {
  const reader = res.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";

  (async () => {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (line.startsWith("data: ")) {
          try {
            onEvent(JSON.parse(line.slice(6)));
          } catch {}
        }
      }
    }
  })();
}

/** Which workspace a live session uses and what this machine allows. */
export interface SyncSessionOptions {
  workspace: string;
  direction: SyncDirection;
  remember?: boolean;
  /** Serving only: relay host; empty uses the public relay. */
  relay?: string;
}

/** Report a rejected request with the server's reason when it gave one. */
async function failure(res: Response): Promise<SyncEvent> {
  const body = await res.json().catch(() => ({}));
  return { type: "error", message: refusalMessage(res.status, body, `Server error: ${res.status}`) };
}

export function streamSyncServe(
  options: SyncSessionOptions,
  onEvent: (ev: SyncEvent) => void,
): AbortController {
  const ctrl = new AbortController();
  fetch(`${API_BASE}/api/sync/serve`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...personHeaders() },
    body: JSON.stringify({ workspace: options.workspace, direction: options.direction, relay: options.relay || "", ...(options.remember ? { remember: true } : {}) }),
    signal: ctrl.signal,
  }).then(async (res) => {
    if (!res.ok) {
      onEvent(await failure(res));
      return;
    }
    readSSE(res, onEvent);
  }).catch((err) => {
    if (err.name !== "AbortError") {
      onEvent({ type: "error", message: err.message });
    }
  });
  return ctrl;
}

export function streamSyncReceive(
  code: string,
  options: SyncSessionOptions,
  onEvent: (ev: SyncEvent) => void,
): AbortController {
  const ctrl = new AbortController();
  fetch(`${API_BASE}/api/sync/receive`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...personHeaders() },
    body: JSON.stringify({ code, workspace: options.workspace, direction: options.direction, ...(options.remember ? { remember: true } : {}) }),
    signal: ctrl.signal,
  }).then(async (res) => {
    if (!res.ok) {
      onEvent(await failure(res));
      return;
    }
    readSSE(res, onEvent);
  }).catch((err) => {
    if (err.name !== "AbortError") {
      onEvent({ type: "error", message: err.message });
    }
  });
  return ctrl;
}

export async function cancelSync(sessionId: string): Promise<void> {
  await fetch(`${API_BASE}/api/sync/cancel`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...personHeaders() },
    body: JSON.stringify({ session_id: sessionId }),
  });
}

export type SyncApprovalDecision = "accept" | "reject";

export interface PairedDevice {
  id: string;
  peer: { hostname: string; fingerprint: string; os: string; user: string };
  workspace: string;
  remote_workspace: string;
  relay: string;
  direction: SyncDirection;
  enabled: boolean;
  lets_peer_answer?: boolean;
  state: "active" | "end_pending" | "forget_pending";
  created_at: number;
  /** When the device last answered on its pairing; null until the first reconnect. */
  last_seen: number | null;
  last_sync: number | null;
  last_error: string;
  /** What the running automatic sync is doing; absent between attempts. */
  activity?: PairedSyncActivity | null;
  /** What the last completed sync moved, by dataset: records received and sent. */
  last_result?: {
    received: Record<string, number>;
    sent: Record<string, number>;
    /** Deleted here because the other device deleted them (ADR 0176). */
    deleted?: Record<string, number>;
    /** Deletions the other device asked for and this one refused as too many at once. */
    deletions_refused?: number;
  } | null;
  /** When the devices last compared, whether or not anything changed. */
  last_checked?: number | null;
}

export interface PairedSyncActivity {
  stage: "connecting" | "comparing" | "sending" | "receiving" | "storing";
  /** When the attempt started and when this was written (seconds). */
  since: number;
  at: number;
  /** While records move: which kind, and how many of how many. */
  dataset?: string;
  done?: number;
  total?: number;
}

export async function getPairedDevices(): Promise<PairedDevice[]> {
  const res = await fetch(`${API_BASE}/api/sync/peers`);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || "Could not load paired devices");
  return (await res.json()).peers;
}

/** Pause/resume; end this workspace's pairing on both devices, or only here; forget the device on both
 * (the peer is told); remove it from this device only, now. */
export type PairedDeviceAction = "enabled" | "lets_peer_answer" | "end" | "end_here" | "forget" | "remove";

export async function controlPairedDevice(id: string, action: PairedDeviceAction, enabled?: boolean): Promise<void> {
  const res = await fetch(`${API_BASE}/api/sync/peers/${encodeURIComponent(id)}`, {
    method: "POST", headers: { "Content-Type": "application/json", ...personHeaders() },
    body: JSON.stringify(action === "enabled" || action === "lets_peer_answer" ? { action, enabled } : { action, confirm: true }),
  });
  if (!res.ok) throw new Error(refusalMessage(res.status, await res.json().catch(() => ({})), "Could not update paired device"));
}

export async function approveSync(
  sessionId: string,
  decision: SyncApprovalDecision,
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/sync/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...personHeaders() },
    body: JSON.stringify({ session_id: sessionId, decision }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(refusalMessage(res.status, err, `Approval failed: ${res.status}`));
  }
}
