"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { toast } from "sonner";
import { AlertTriangle, Copy, KeyRound, MoreHorizontal, Pencil, QrCode, RefreshCw, ShieldOff, Smartphone } from "lucide-react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Field, FieldContent, FieldDescription, FieldLabel, FieldLegend, FieldSet, FieldTitle } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/loaders";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import {
  cancelPairing,
  changeController,
  confirmPairing,
  getControllers,
  getPairing,
  revokeController,
  startPairing,
  type ControllerChoices,
  type ControllerList,
  type NewPairing,
  type RemoteController,
} from "@/lib/remote-api";

/** What each permission lets a controller do (ADR 0510). */
const PERMISSION: Record<string, { label: string; detail: string }> = {
  see: { label: "See", detail: "Sessions whose remote control is on, and their conversations." },
  write: { label: "Write", detail: "Send them messages and prompts." },
  approve: { label: "Approve", detail: "Answer permission prompts and questions. Allow also needs its passkey." },
  stop: { label: "Stop", detail: "Stop a turn or a Dispatched run." },
  start: { label: "Start", detail: "Start new sessions. This also needs a grant on each device." },
};

const permissionLabel = (permission: string) => PERMISSION[permission]?.label ?? permission;

/** The longest name the API keeps (remote_controllers.NAME_CHARS). */
const NAME_CHARS = 60;

const WARN = "border-warning/30 bg-warning/10 text-warning";
const PILL = "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium";

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function ago(ts: number): string {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString();
}

/** "9:05": minutes and seconds left. */
function countdown(seconds: number): string {
  const left = Math.max(0, Math.floor(seconds));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}

/** The API's order, whatever order they were ticked in. */
function ordered(chosen: string[], all: string[]): string[] {
  return [...all.filter((item) => chosen.includes(item)), ...chosen.filter((item) => !all.includes(item))];
}

function sameSet(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((item) => b.includes(item));
}

function State({ controller }: { controller: RemoteController }) {
  const [tone, text] = controller.revoked_at
    ? ["border-border bg-muted text-muted-foreground", "Revoked"]
    : controller.expired
      ? ["border-border bg-muted text-muted-foreground", "Expired"]
      : ["border-success/30 bg-success/10 text-success", "Active"];
  return (
    <span className={`${PILL} ${tone}`}>
      <span className="size-1.5 rounded-full bg-current" aria-hidden />
      {text}
    </span>
  );
}

/** Why a controller no longer works, or when it was last used. */
function seenLine(controller: RemoteController): string {
  if (controller.revoked_at) return `Revoked ${ago(controller.revoked_at)}: the browser must pair again`;
  if (controller.expired) return "Unused for 30 days: the browser must pair again";
  return `Last seen ${ago(controller.last_seen ?? controller.paired_at)}`;
}

// ── Name, permissions and workspaces ───────────────────────────

function ChoiceFields({
  choices,
  onChange,
  permissions,
  workspaces,
  active,
}: {
  choices: ControllerChoices;
  onChange: (next: ControllerChoices) => void;
  permissions: string[];
  workspaces: string[];
  active: string;
}) {
  const id = useId();
  const toggle = (list: string[], item: string, on: boolean) => (on ? [...list.filter((x) => x !== item), item] : list.filter((x) => x !== item));
  const unnamed = !choices.name.trim();
  const noWorkspace = choices.workspaces.length === 0;
  return (
    <>
      <Field>
        <FieldLabel htmlFor={`${id}-name`}>Name</FieldLabel>
        <Input id={`${id}-name`} value={choices.name} maxLength={NAME_CHARS} required autoComplete="off" placeholder="My phone"
          aria-invalid={unnamed || undefined} aria-describedby={`${id}-name-help`}
          onChange={(event) => onChange({ ...choices, name: event.target.value })} />
        <FieldDescription id={`${id}-name-help`} className={cn("text-xs", unnamed && "text-destructive")}>
          {unnamed ? "Name the controller." : "Every action it takes names it."}
        </FieldDescription>
      </Field>
      <FieldSet className="gap-2">
        <FieldLegend variant="label" className="mb-0">Permissions</FieldLegend>
        {permissions.map((permission) => (
          <FieldLabel key={permission} className="w-full">
            <Field orientation="horizontal">
              <Checkbox checked={choices.permissions.includes(permission)} aria-labelledby={`${id}-${permission}`}
                aria-describedby={`${id}-${permission}-detail`}
                onCheckedChange={(on) => onChange({ ...choices, permissions: ordered(toggle(choices.permissions, permission, on), permissions) })} />
              <FieldContent>
                <FieldTitle id={`${id}-${permission}`}>{permissionLabel(permission)}</FieldTitle>
                {PERMISSION[permission] && (
                  <FieldDescription id={`${id}-${permission}-detail`} className="text-xs">{PERMISSION[permission].detail}</FieldDescription>
                )}
              </FieldContent>
            </Field>
          </FieldLabel>
        ))}
      </FieldSet>
      <FieldSet className="gap-2">
        <FieldLegend variant="label" className="mb-0">Workspaces</FieldLegend>
        <FieldDescription id={`${id}-workspaces-help`} className={cn("text-xs", noWorkspace && "text-destructive")}>
          {noWorkspace ? "Choose at least one workspace." : "It reaches sessions in these workspaces only."}
        </FieldDescription>
        <div className="grid max-h-44 gap-1 overflow-y-auto rounded-lg border border-border p-1 sm:grid-cols-2">
          {workspaces.map((workspace) => (
            <label key={workspace}
              className="flex min-w-0 cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-muted has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50">
              <Checkbox checked={choices.workspaces.includes(workspace)} aria-describedby={`${id}-workspaces-help`}
                onCheckedChange={(on) => onChange({ ...choices, workspaces: ordered(toggle(choices.workspaces, workspace, on), workspaces) })} />
              <span className="min-w-0 wrap-anywhere font-mono">{workspace}</span>
              {workspace === active && <span className="text-xs text-muted-foreground">(active)</span>}
            </label>
          ))}
        </div>
      </FieldSet>
    </>
  );
}

// ── Adding a controller ────────────────────────────────────────

function AddControllerDialog({ list, onClose, onPaired }: {
  list: ControllerList;
  onClose: () => void;
  onPaired: (controller: RemoteController | null) => void;
}) {
  const [pairing, setPairing] = useState<NewPairing | null>(null);
  const [startError, setStartError] = useState("");
  const [pollError, setPollError] = useState("");
  const [now, setNow] = useState(() => Date.now() / 1000);
  const fresh = (): ControllerChoices => ({
    name: "", permissions: ordered(list.defaults, list.permissions),
    workspaces: list.active && list.workspaces.includes(list.active) ? [list.active] : list.workspaces.slice(0, 1),
  });
  const [choices, setChoices] = useState<ControllerChoices>(fresh);
  const [matches, setMatches] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [confirmError, setConfirmError] = useState("");
  const mounted = useRef(true);
  const attempt = useRef(0);
  // The pairing still open on the server, cancelled when the dialog closes before it is confirmed.
  const open = useRef<string | null>(null);
  const done = useRef(false);
  // While the confirmation is on its way, its answer, not the next read, says how it ended.
  const confirming = useRef(false);

  const live = pairing?.state === "waiting" || pairing?.state === "arrived";
  const pairingId = pairing?.id ?? null;

  const begin = useCallback(() => {
    const mine = ++attempt.current;
    startPairing().then((next) => {
      if (!mounted.current || attempt.current !== mine) {
        // Closed, or started again, before it arrived: its token must open nothing.
        cancelPairing(next.id).catch(() => { /* It expires by itself within 10 minutes. */ });
        return;
      }
      setNow(Date.now() / 1000);
      setPairing(next);
    }, (error) => { if (mounted.current && attempt.current === mine) setStartError(message(error)); });
  }, []);

  useEffect(() => {
    mounted.current = true;
    begin();
    return () => {
      mounted.current = false;
      const id = open.current;
      open.current = null;
      if (id) {
        cancelPairing(id).catch((error) => toast.error("Could not cancel the pairing", {
          description: `${message(error)}. Its code stops working within 10 minutes.`,
        }));
      }
    };
  }, [begin]);

  useEffect(() => { open.current = live && !done.current ? pairingId : null; }, [live, pairingId]);

  const finish = useCallback((controller: RemoteController | null) => {
    if (done.current) return;
    done.current = true;
    open.current = null;
    onPaired(controller);
  }, [onPaired]);

  // About every second while it waits for a browser or for the person.
  useEffect(() => {
    if (!pairingId || !live) return;
    let stopped = false;
    let asking = false;
    const timer = setInterval(() => {
      setNow(Date.now() / 1000);
      if (asking) return;
      asking = true;
      getPairing(pairingId).then((next) => {
        if (stopped || confirming.current) return;
        setPollError("");
        setPairing((shown) => (shown && shown.id === next.id ? { ...shown, ...next } : shown));
        const suggested = next.suggested_name;
        if (next.state === "arrived" && suggested) setChoices((current) => (current.name ? current : { ...current, name: suggested }));
        if (next.state === "paired") finish(null);
      }, (error) => { if (!stopped) setPollError(message(error)); }).finally(() => { asking = false; });
    }, 1000);
    return () => { stopped = true; clearInterval(timer); };
  }, [pairingId, live, finish]);

  function again() {
    setPairing(null);
    setStartError("");
    setPollError("");
    setConfirmError("");
    setMatches(false);
    setChoices(fresh());
    begin();
  }

  async function confirm() {
    if (!pairing || pairing.state !== "arrived" || !pairing.code || !matches || submitting) return;
    if (!choices.name.trim() || !choices.workspaces.length) return;
    setSubmitting(true);
    setConfirmError("");
    confirming.current = true;
    try {
      // The code this device showed, sent only once the person saw it on the phone too.
      const controller = await confirmPairing(pairing.id, {
        code: pairing.code, name: choices.name.trim(), permissions: choices.permissions, workspaces: choices.workspaces,
      });
      finish(controller);
    } catch (error) {
      confirming.current = false;
      setConfirmError(message(error));
      setSubmitting(false);
    }
  }

  async function copyLink() {
    if (!pairing) return;
    try {
      await navigator.clipboard.writeText(pairing.url);
      toast.success("Link copied: it works once, for one browser");
    } catch {
      toast.error("Could not copy the link: scan the code instead.");
    }
  }

  const left = pairing ? pairing.expires_at - now : 0;
  const arrived = pairing?.state === "arrived" && !!pairing.code;
  const ready = arrived && matches && !!choices.name.trim() && choices.workspaces.length > 0 && !submitting;

  return (
    <Dialog open onOpenChange={(next) => { if (!next && !submitting) onClose(); }}>
      <DialogContent showCloseButton={!submitting} aria-busy={submitting || (!pairing && !startError)}
        className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-md [&>*]:min-w-0">
        <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); if (ready) void confirm(); }}>
          <DialogHeader>
            <DialogTitle>Add a controller</DialogTitle>
            <DialogDescription>
              Scan the code with your phone&apos;s camera. Both screens then show the same code: compare them and confirm here.
            </DialogDescription>
          </DialogHeader>

          {!pairing && !startError && (
            <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              <Spinner className="size-3.5" /> Making a QR code…
            </p>
          )}
          {startError && <p role="alert" className="text-sm text-destructive">{startError}</p>}

          {pairing?.state === "waiting" && (
            <div className="grid justify-items-center gap-3">
              {/* The SVG comes from this device's server; as an image it runs nothing. */}
              <img src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(pairing.qr)}`} alt="QR code that pairs a controller"
                width={256} height={256} className="aspect-square h-auto w-64 max-w-full rounded-lg border border-border" />
              <p role="status" className="flex items-center gap-2 text-sm">
                <Spinner className="size-3.5" /> Scan with your phone&apos;s camera
              </p>
              <p className="text-xs text-muted-foreground tabular-nums">Expires in {countdown(left)}</p>
              <div className="flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                <span>Pairing a browser on this computer?</span>
                <Button type="button" variant="outline" size="xs" onClick={() => void copyLink()}>
                  <Copy aria-hidden /> Copy link
                </Button>
              </div>
            </div>
          )}

          {arrived && (
            <>
              <div className="grid justify-items-center gap-1 rounded-xl border border-border bg-muted/40 p-4 text-center">
                <div role="status" className="grid justify-items-center gap-1">
                  <p className="text-sm">A browser scanned the code. This device shows:</p>
                  <p className="font-mono text-3xl font-semibold tracking-[0.25em] sm:text-4xl">{pairing.code}</p>
                </div>
                {/* Outside the live region, which would otherwise read it out every second. */}
                <p className="text-xs text-muted-foreground tabular-nums">Confirm within {countdown(left)}</p>
              </div>
              <FieldLabel className="w-full">
                <Field orientation="horizontal">
                  <Checkbox checked={matches} onCheckedChange={(on) => setMatches(on === true)} />
                  <FieldContent>
                    <FieldTitle>My phone shows the same code</FieldTitle>
                    <FieldDescription className="text-xs">
                      If it shows another code, or none, cancel: another browser may have scanned it.
                    </FieldDescription>
                  </FieldContent>
                </Field>
              </FieldLabel>
              <ChoiceFields choices={choices} onChange={setChoices} permissions={list.permissions}
                workspaces={list.workspaces} active={list.active} />
              {confirmError && <p role="alert" className="text-sm text-destructive">{confirmError}</p>}
            </>
          )}

          {(pairing?.state === "expired" || pairing?.state === "cancelled") && (
            <p role="status" className="text-sm">
              {pairing.state === "expired" ? "The code expired before it was confirmed." : "This pairing was cancelled."}
              {" "}Start again for a new code.
            </p>
          )}

          {pollError && live && <p role="alert" className="text-xs text-destructive">Could not read the pairing: {pollError}</p>}

          <DialogFooter>
            {/* An ended pairing has nothing to cancel: the dialog's own Close button closes it. */}
            {(live || !pairing) && (
              <Button type="button" variant="outline" onClick={onClose} disabled={submitting}>Cancel</Button>
            )}
            {(startError || pairing?.state === "expired" || pairing?.state === "cancelled") && (
              <Button type="button" onClick={again}><RefreshCw aria-hidden /> Start again</Button>
            )}
            {arrived && (
              <Button type="submit" disabled={!ready}>{submitting && <Spinner />} Pair controller</Button>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// ── Changing one ───────────────────────────────────────────────

function EditControllerDialog({ controller, list, onClose, onSaved }: {
  controller: RemoteController;
  list: ControllerList;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [choices, setChoices] = useState<ControllerChoices>({
    name: controller.name, permissions: controller.permissions, workspaces: controller.workspaces,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // A workspace it holds that this device no longer knows stays listed, so it can be taken away.
  const workspaces = [...list.workspaces, ...controller.workspaces.filter((w) => !list.workspaces.includes(w))];
  const name = choices.name.trim();
  const changes: Partial<ControllerChoices> = {
    ...(name !== controller.name ? { name } : {}),
    ...(!sameSet(choices.permissions, controller.permissions) ? { permissions: choices.permissions } : {}),
    ...(!sameSet(choices.workspaces, controller.workspaces) ? { workspaces: choices.workspaces } : {}),
  };
  const changed = Object.keys(changes).length > 0;
  const valid = !!name && choices.workspaces.length > 0;

  async function save() {
    if (!changed || !valid || busy) return;
    setBusy(true);
    setError("");
    try {
      const saved = await changeController(controller.id, changes);
      toast.success(`Saved ${saved.name}`);
      onSaved();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
      <DialogContent showCloseButton={!busy} aria-busy={busy} className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-md [&>*]:min-w-0">
        <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); void save(); }}>
          <DialogHeader>
            <DialogTitle className="wrap-anywhere">Edit {controller.name}</DialogTitle>
            <DialogDescription>Changes apply to its next request.</DialogDescription>
          </DialogHeader>
          <ChoiceFields choices={choices} onChange={setChoices} permissions={list.permissions} workspaces={workspaces} active={list.active} />
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={!changed || !valid || busy}>{busy && <Spinner />} Save</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// ── The list ───────────────────────────────────────────────────

/** Devices → Controllers: the browsers paired with this device to reach its agents (ADR 0510). */
export function RemoteControllers() {
  // Controllers belong to this device, not to a workspace.
  const list = useCached("remote-controllers", getControllers, { global: true, revalidateOnJobs: false, refreshInterval: 10_000 });
  const loaded = list.data !== undefined;
  const controllers = list.data?.controllers ?? [];
  // Usable ones first; the API lists the newest first.
  const shown = [...controllers.filter((c) => c.usable), ...controllers.filter((c) => !c.usable)];
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<RemoteController | null>(null);
  const [revoking, setRevoking] = useState<RemoteController | null>(null);
  const [revokeOpen, setRevokeOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [revokeError, setRevokeError] = useState("");
  const { refresh } = list;
  const error = list.error ? list.error.message : "";

  const paired = useCallback((controller: RemoteController | null) => {
    setAdding(false);
    toast.success(controller ? `Paired ${controller.name}` : "Controller paired");
    void refresh();
  }, [refresh]);

  function askRevoke(controller: RemoteController) {
    setRevoking(controller);
    setRevokeError("");
    setRevokeOpen(true);
  }

  async function revoke() {
    if (!revoking || busy) return;
    setBusy(true);
    setRevokeError("");
    try {
      await revokeController(revoking.id);
      setRevokeOpen(false);
      toast.success(`Revoked ${revoking.name}`);
      await refresh();
    } catch (e) {
      setRevokeError(message(e));
    } finally {
      setBusy(false);
    }
  }

  const add = (
    <Button variant="outline" size="sm" onClick={() => setAdding(true)}><QrCode aria-hidden /> Add a controller</Button>
  );

  return (
    <section aria-labelledby="controllers-title" className="@container/page overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2 border-b border-border px-4 py-4 sm:px-6">
        <div className="w-full min-w-0 sm:w-auto sm:flex-1">
          <h3 id="controllers-title" className="font-semibold">Controllers</h3>
          <p className="mt-0.5 max-w-2xl text-xs text-muted-foreground">
            A controller is a browser, on your phone say, that sees and acts on the agent sessions whose remote control is
            on, within its permissions. To allow a command it also needs its passkey.
          </p>
        </div>
        {loaded && controllers.length > 0 && add}
      </div>
      {error && <p role="alert" className="px-4 pt-4 text-sm text-destructive sm:px-6">{error}</p>}
      {!loaded ? (
        !error && (
          <p className="flex items-center gap-2 px-4 py-8 text-sm text-muted-foreground sm:px-6" role="status">
            <Spinner /> Loading controllers…
          </p>
        )
      ) : !controllers.length ? (
        <Empty className="px-4 py-8 sm:px-6">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <Smartphone className="text-muted-foreground" aria-hidden />
            </EmptyMedia>
            <EmptyTitle>No controllers yet</EmptyTitle>
            <EmptyDescription>
              Add one to reach your agents from your phone&apos;s browser. The phone needs no Istaryo.
            </EmptyDescription>
          </EmptyHeader>
          <EmptyContent>{add}</EmptyContent>
        </Empty>
      ) : (
        <ul className="divide-y divide-border" aria-label="Controllers">
          {shown.map((controller) => (
            <li key={controller.id} className="flex items-start gap-3 px-4 py-4 sm:gap-4 sm:px-6">
              <span className="hidden size-9 shrink-0 place-items-center rounded-lg bg-muted sm:grid">
                <Smartphone className={cn("size-4", !controller.usable && "text-muted-foreground")} aria-hidden />
              </span>
              <div className={cn("min-w-0 flex-1 space-y-1.5", !controller.usable && "text-muted-foreground")}>
                <p className="flex flex-wrap items-center gap-2">
                  <span className="min-w-0 wrap-anywhere font-semibold">{controller.name}</span>
                  <State controller={controller} />
                  {controller.usable && (controller.passkey ? (
                    <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                      <KeyRound className="size-3" aria-hidden /> Passkey
                    </span>
                  ) : (
                    <span className={`${PILL} ${WARN}`}>
                      <AlertTriangle className="size-3" aria-hidden /> No passkey: it cannot allow
                    </span>
                  ))}
                </p>
                <p className="flex flex-wrap items-center gap-1">
                  <span className="sr-only">Permissions: </span>
                  {controller.permissions.length ? controller.permissions.map((permission) => (
                    <span key={permission}
                      className={cn("rounded-md border border-border px-1.5 py-0.5 text-[11px] font-medium", controller.usable ? "bg-background" : "bg-muted")}>
                      {permissionLabel(permission)}
                    </span>
                  )) : <span className="text-xs">No permissions</span>}
                </p>
                <p className="text-xs text-muted-foreground">
                  <span className="sr-only">Workspaces: </span>
                  <span className="wrap-anywhere font-mono">{controller.workspaces.join(", ")}</span>
                  {" · "}{seenLine(controller)}
                </p>
              </div>
              {controller.usable && (
                <DropdownMenu>
                  <DropdownMenuTrigger render={<Button variant="ghost" size="icon" disabled={busy} aria-label={`Actions for ${controller.name}`} />}>
                    {busy && revoking?.id === controller.id ? <Spinner className="size-3.5" /> : <MoreHorizontal />}
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-56">
                    <DropdownMenuItem onClick={() => setEditing(controller)}>
                      <Pencil /> Edit permissions…
                    </DropdownMenuItem>
                    <DropdownMenuItem variant="destructive" onClick={() => askRevoke(controller)}>
                      <ShieldOff /> Revoke…
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </li>
          ))}
        </ul>
      )}
      {adding && list.data && (
        <AddControllerDialog list={list.data} onClose={() => setAdding(false)} onPaired={paired} />
      )}
      {editing && list.data && (
        <EditControllerDialog controller={editing} list={list.data} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); void refresh(); }} />
      )}
      <AlertDialog open={revokeOpen} onOpenChange={(next) => { if (!next && !busy) setRevokeOpen(false); }}>
        <AlertDialogContent aria-busy={busy}>
          <AlertDialogHeader>
            <AlertDialogTitle className="wrap-anywhere">Revoke {revoking?.name ?? "this controller"}?</AlertDialogTitle>
            <AlertDialogDescription>
              It is revoked at once: this device refuses its next request. To use it again, the browser must pair again.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {revokeError && <p role="alert" className="text-sm text-destructive">{revokeError}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
            <Button variant="destructive" disabled={busy} onClick={() => void revoke()}>
              {busy && <Spinner />} Revoke
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
