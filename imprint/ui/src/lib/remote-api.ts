/** The browsers paired with this device as controllers, and the pairing of a
 * new one (ADR 0510), as /api/remote serves them. Every write acts for the
 * person, and so does reading a pairing, since it shows the code to compare:
 * each request carries the launch secret (ADR 0320). */

import { ApiError, personHeaders, refusalMessage } from "./api";
import { API_BASE } from "./api-base";

/** What a controller may do, in the API's order. */
export const CONTROLLER_PERMISSIONS = ["see", "write", "approve", "stop", "start"] as const;
export type ControllerPermission = (typeof CONTROLLER_PERMISSIONS)[number];

export interface RemoteController {
  id: string;
  name: string;
  permissions: string[];
  workspaces: string[];
  relay: string;
  /** Unix seconds. */
  paired_at: number;
  last_seen: number | null;
  revoked_at: number | null;
  /** Unused for 30 days. */
  expired: boolean;
  /** Whether it registered the passkey that every Allow needs. */
  passkey: boolean;
  /** Neither revoked nor expired. */
  usable: boolean;
}

export interface ControllerList {
  controllers: RemoteController[];
  /** Every permission a controller may hold, and those a new one holds unless the person changes them. */
  permissions: string[];
  defaults: string[];
  workspaces: string[];
  active: string;
}

export type PairingState = "waiting" | "arrived" | "paired" | "cancelled" | "expired";

export interface Pairing {
  id: string;
  state: PairingState;
  /** The code both screens show; only while the pairing has `arrived`. */
  code: string | null;
  /** The name the scanning browser suggested for itself. */
  suggested_name: string | null;
  relay: string;
  /** Unix seconds. */
  expires_at: number;
  /** The new controller's id once `paired`. */
  controller: string | null;
}

/** A new pairing, with what only its start returns: the controller page's
 * address, whose fragment holds the one-time token, and its QR as SVG. */
export interface NewPairing extends Pairing {
  url: string;
  qr: string;
}

export interface ControllerChoices {
  name: string;
  permissions: string[];
  workspaces: string[];
}

async function remote<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}/api/remote${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...personHeaders(), ...init?.headers },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({})) as Record<string, unknown>;
    throw new ApiError(refusalMessage(res.status, body, `Request failed (${res.status})`), body, res.status);
  }
  return res.json();
}

const strings = (value: unknown): string[] | null =>
  Array.isArray(value) && value.every((item) => typeof item === "string") ? value : null;

export async function getControllers(): Promise<ControllerList> {
  const list = await remote<Partial<ControllerList>>("/controllers");
  return {
    controllers: Array.isArray(list?.controllers) ? list.controllers : [],
    permissions: strings(list?.permissions) ?? [...CONTROLLER_PERMISSIONS],
    defaults: strings(list?.defaults) ?? ["see", "write", "approve", "stop"],
    workspaces: strings(list?.workspaces) ?? [],
    active: typeof list?.active === "string" ? list.active : "",
  };
}

export async function startPairing(): Promise<NewPairing> {
  return (await remote<{ pairing: NewPairing }>("/pairings", { method: "POST" })).pairing;
}

export async function getPairing(id: string): Promise<Pairing> {
  return (await remote<{ pairing: Pairing }>(`/pairings/${encodeURIComponent(id)}`)).pairing;
}

/** Confirms the code the person compared on both screens. */
export async function confirmPairing(id: string, body: ControllerChoices & { code: string }): Promise<RemoteController> {
  return (await remote<{ controller: RemoteController }>(`/pairings/${encodeURIComponent(id)}/confirm`, {
    method: "POST", body: JSON.stringify(body),
  })).controller;
}

export async function cancelPairing(id: string): Promise<Pairing> {
  return (await remote<{ pairing: Pairing }>(`/pairings/${encodeURIComponent(id)}/cancel`, { method: "POST" })).pairing;
}

export async function changeController(id: string, body: Partial<ControllerChoices>): Promise<RemoteController> {
  return (await remote<{ controller: RemoteController }>(`/controllers/${encodeURIComponent(id)}`, {
    method: "PATCH", body: JSON.stringify(body),
  })).controller;
}

export async function revokeController(id: string): Promise<RemoteController> {
  return (await remote<{ controller: RemoteController }>(`/controllers/${encodeURIComponent(id)}/revoke`, {
    method: "POST",
  })).controller;
}
