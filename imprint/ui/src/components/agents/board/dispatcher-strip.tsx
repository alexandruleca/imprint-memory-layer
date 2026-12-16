"use client";

import Link from "next/link";
import { useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { AlertTriangle, Bot, Check, ChevronDown, ChevronUp, History, Monitor, Settings2, Square, TerminalSquare } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { Timestamp } from "@/components/timestamp";
import { GitHubUsage } from "@/components/agents/board/github-usage";
import {
  canActForPerson, getDispatch, refreshDispatch, setConfigValue, setDispatch, stopDispatched,
  type DispatchRole, type DispatchRun, type DispatchStatus,
} from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";

const OUTCOMES: Record<string, { label: string; tone: string }> = {
  review: { label: "reached Review", tone: "text-emerald-700 dark:text-emerald-300" },
  passed: { label: "review passed: Done", tone: "text-emerald-700 dark:text-emerald-300" },
  returned: { label: "review sent it back", tone: "text-amber-700 dark:text-amber-300" },
  refined: { label: "refined: still in Backlog", tone: "text-emerald-700 dark:text-emerald-300" },
  mended: { label: "mended: diagnosis recorded", tone: "text-emerald-700 dark:text-emerald-300" },
  failed: { label: "failed", tone: "text-destructive" },
  stopped: { label: "stopped", tone: "text-muted-foreground" },
  lost: { label: "another device took it", tone: "text-muted-foreground" },
  refused: { label: "not started", tone: "text-muted-foreground" },
  deployed: { label: "deployed", tone: "text-emerald-700 dark:text-emerald-300" },
  "pull-request": { label: "pull request for you to merge", tone: "text-emerald-700 dark:text-emerald-300" },
  conflict: { label: "conflicts: back to Ready", tone: "text-amber-700 dark:text-amber-300" },
  "handed-back": { label: "handed back to agents", tone: "text-emerald-700 dark:text-emerald-300" },
  kept: { label: "needs you", tone: "text-amber-700 dark:text-amber-300" },
};

/** The roles a device's Dispatcher can take on, each switched on its own (ADR 0237), in the order a pass
 * takes them: `short` describes it on the open strip, `hint` in full on hover, `verb` names a running session. */
const ROLES: { role: DispatchRole; label: string; short: string; verb: string; hint: string; client?: boolean }[] = [
  { role: "mend", label: "Mend", short: "Diagnoses symptoms that show the flow has stopped", verb: "Mending", client: true,
    hint: "When a symptom is due, starts a read-only agent first in the pass to diagnose why the flow stopped. It writes a diagnosis and a Mend log entry, and may ask for one of five checked repairs, which Istaryo makes only when its own check holds. One mending at a time, once per symptom until its facts change." },
  { role: "review", label: "Review", short: "Reviews tasks waiting in Review", verb: "Reviewing", client: true,
    hint: "Reviews tasks in Review, with another client than the one that did the work where one is available. It can also hand tasks stopped by the review-round limit back to agents." },
  { role: "work", label: "Work", short: "Starts Ready tasks and takes over Stale ones", verb: "Working on", client: true,
    hint: "Takes over Stale tasks and starts Ready ones while nobody works on them, each in a worktree of its own." },
  { role: "refine", label: "Refine Backlog", short: "Adds detail to Backlog tasks when nothing else waits", verb: "Refining", client: true,
    hint: "When nothing waits for review or work, an agent adds acceptance criteria and detail to Backlog tasks that have none. They stay in Backlog for you to move." },
  { role: "land", label: "Land", short: "Merges reviewed work into its base branch", verb: "Landing", client: true,
    hint: "Merges reviewed work and approved pull requests where this device may push. For a protected base it opens a GitHub pull request when gh is available. The remote’s default branch must be listed in Settings for Land to merge into it. A client pin applies to landing sessions that prepare stacked or conflicting work." },
];

/** "Any client": unassigned Tasks for this role follow default_client then the clients in turn (ADR 0298). */
const ANY_CLIENT = "any";

/** The roles on, from an API that may predate them (ADR 0237): its on switch meant Work and Review. */
function rolesOf(data: DispatchStatus): DispatchRole[] {
  if (data.roles) return data.roles;
  return [...(data.on ? (["work", "review"] as DispatchRole[]) : []), ...(data.refine ? (["refine"] as DispatchRole[]) : [])];
}

function capital(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function clientLabel(data: DispatchStatus, client: string) {
  return data.clients.find((c) => c.client === client)?.label ?? client;
}

// Whether the strip is open is kept in this browser, and in memory when storage is unavailable.
const OPEN_KEY = "imprint.board.dispatcher.open";
const openListeners = new Set<() => void>();
let openInMemory = false;

function readOpen(): boolean {
  try { return window.localStorage.getItem(OPEN_KEY) === "1"; } catch { return openInMemory; }
}

function subscribeOpen(notify: () => void) {
  openListeners.add(notify);
  return () => { openListeners.delete(notify); };
}

function writeOpen(open: boolean) {
  openInMemory = open;
  try { window.localStorage.setItem(OPEN_KEY, open ? "1" : "0"); } catch { /* kept in memory */ }
  openListeners.forEach((notify) => notify());
}

type Symptom = NonNullable<DispatchStatus["symptoms"]>[number];
/** Symptoms of one kind with the same cause and action, such as every Done Task not landed because
 * its branch is not pushed; a symptom without a cause is a group of its own. */
type SymptomGroup = { key: string; kind: string; cause: string | null; action: string | null; items: Symptom[] };

function isUnknownLanding(item: { kind: string; cause?: string | null }): boolean {
  return item.kind === "not_landed" && item.cause === "unknown here";
}

function groupSymptoms(symptoms: Symptom[]): SymptomGroup[] {
  const groups = new Map<string, SymptomGroup>();
  for (const s of symptoms) {
    const key = s.cause ? `${s.kind}\n${s.cause}\n${s.action ?? ""}` : `\n${s.id}`;
    const group = groups.get(key) ?? { key, kind: s.kind, cause: s.cause ?? null, action: s.action ?? null, items: [] };
    group.items.push(s);
    groups.set(key, group);
  }
  // Inconclusive landing answers go last, even when they outnumber actionable symptoms.
  return [...groups.values()].sort((a, b) => Number(isUnknownLanding(a)) - Number(isUnknownLanding(b))
    || b.items.length - a.items.length);
}

/** Groups' Task ids as chips that open the Task, the first few, then "+N more". */
function TaskChips({ items, onOpen, limit = 8 }: { items: Symptom[]; onOpen: (task: string) => void; limit?: number }) {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, limit);
  return (
    <ul className="flex flex-wrap items-center gap-1" aria-label="Tasks">
      {shown.map((s) => s.task && (
        <li key={s.id} className="flex items-center gap-1">
          <button type="button" title={s.title} onClick={() => onOpen(s.task!)}
            className="rounded-md border bg-background px-1.5 py-0.5 font-mono text-[11px] text-foreground transition-colors hover:border-foreground/30 hover:bg-muted">
            {s.task}
          </button>
          {s.links?.map((link) => (
            <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer"
              className="px-1 text-[11px] underline underline-offset-2">{link.label}</a>
          ))}
        </li>
      ))}
      {items.length > limit && (
        <li>
          <button type="button" onClick={() => setAll(!all)} className="px-1 text-[11px] text-muted-foreground underline-offset-2 hover:underline">
            {all ? "fewer" : `+${items.length - limit} more`}
          </button>
        </li>
      )}
    </ul>
  );
}

function Pulse() {
  return (
    <span aria-hidden className="relative flex size-2 shrink-0">
      <span className="absolute inline-flex size-full animate-ping rounded-full bg-emerald-500 opacity-60" />
      <span className="relative inline-flex size-2 rounded-full bg-emerald-500" />
    </span>
  );
}

/** Sessions started today against the daily limit, as a bar and a count. */
function Usage({ data, className }: { data: DispatchStatus; className?: string }) {
  if (!data.limits) return null;
  const { today, daily } = data.limits;
  const share = Math.min(1, daily > 0 ? today / daily : 0);
  return (
    <span className={cn("inline-flex items-center gap-2 whitespace-nowrap", className)} title={`${today} of ${daily} sessions started today`}>
      <span aria-hidden className="h-1.5 w-14 overflow-hidden rounded-full bg-muted">
        <span className={cn("block h-full rounded-full", share >= 0.9 ? "bg-amber-500" : "bg-primary/70")} style={{ width: `${share * 100}%` }} />
      </span>
      <span className="tabular-nums">{today}/{daily} today</span>
    </span>
  );
}

/** Off, Working, Holding or Idle, for the open strip's header. */
function StatusPill({ data, roles }: { data: DispatchStatus; roles: DispatchRole[] }) {
  const [label, dot, text] = roles.length === 0 ? ["Off", "bg-muted-foreground/50", "text-muted-foreground"]
    : data.running.length > 0 ? [`Working · ${data.running.length}`, "", "text-emerald-700 dark:text-emerald-300"]
    : data.held ? ["Holding", "bg-amber-500", "text-amber-700 dark:text-amber-300"]
    : ["Idle", "bg-sky-500", "text-sky-700 dark:text-sky-300"];
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-full border bg-background px-2 py-0.5 text-xs font-medium", text)}>
      {dot ? <span aria-hidden className={cn("size-2 rounded-full", dot)} /> : <Pulse />} {label}
    </span>
  );
}

/** What Stop and its toast name: the Task id, or the symptom title when the run has none. */
function runSubject(run: DispatchRun): string {
  return run.task || run.title;
}

/** A run's Task link, omitted for a device mending that has no Task (ADR 0299 / Mend). */
function RunTask({ run, onOpen }: { run: DispatchRun; onOpen: (task: string) => void }) {
  if (!run.task) return null;
  return (
    <Button variant="link" size="sm" className="h-auto shrink-0 px-0 font-mono text-xs" onClick={() => onOpen(run.task)}>
      {run.task}
    </Button>
  );
}

/** What the Dispatcher would take next, in a sentence, or why it takes nothing. */
function NextLine({ data, roles, onOpen }: { data: DispatchStatus; roles: DispatchRole[]; onOpen: (task: string) => void }) {
  if (roles.length === 0) return <>Off. Switch on a role to let this device take the Board&apos;s tasks while nobody works on them.</>;
  if (data.held) return <span className="text-amber-700 dark:text-amber-300">Starting nothing now: {data.held}.</span>;
  const next = data.next[0];
  if (!next) return <>Nothing to take for its roles right now.</>;
  const client = clientLabel(data, next.client);
  const action = next.role === "land" ? "to land"
    : next.role === "mend" ? `to mend with ${client}`
    : next.role === "refine" ? `to refine with ${client}`
    : next.handback ? `to judge with ${client}`
    : `for ${client}`;
  // A device symptom has no Task id: show its title without a fake link (ADR 0299 / Mend).
  if (!next.id) {
    return <>Next: <span className="font-medium text-foreground">{next.title}</span>, {action}</>;
  }
  return (
    <>
      Next: <Button variant="link" size="sm" className="h-auto px-0 font-mono text-xs" onClick={() => onOpen(next.id)}>{next.id}</Button>{" "}
      {next.title}, {action}
    </>
  );
}

/** A role's client: Any client, or one it is pinned to (ADR 0298). */
function RoleClient({ data, role, label, saving, onPin }: {
  data: DispatchStatus; role: DispatchRole; label: string; saving: boolean; onPin: (role: DispatchRole, next: string) => void;
}) {
  const known = [...new Map(data.clients.map((c) => [c.client, c])).values()];
  const allowed = known.filter((c) => c.allowed);
  const pin = data.role_clients?.[role] ?? "";
  if (allowed.length === 0 && !pin) return null;
  // A pinned client this device cannot start now stays in the list, so the pin still shows.
  const choices = [
    { value: ANY_CLIENT, label: "Any client" },
    ...allowed.map((c) => ({ value: c.client, label: c.label })),
    ...(pin && !allowed.some((c) => c.client === pin) ? [{ value: pin, label: clientLabel(data, pin) }] : []),
  ];
  return (
    <Select items={choices} value={pin || ANY_CLIENT} onValueChange={(next) => { if (next) onPin(role, next); }}>
      <SelectTrigger size="sm" className="h-7 w-32 shrink-0 text-xs" disabled={saving} aria-label={`Client for ${label}`}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>{choices.map((c) => <SelectItem key={c.value} value={c.value}>{c.label}</SelectItem>)}</SelectContent>
    </Select>
  );
}

/** "In turn": unassigned Tasks go to the allowed clients one after another (ADR 0261). */
const IN_TURN = "in-turn";

/** The clients the Dispatcher may start here: tick or untick each, and choose who works unassigned
 * Tasks, the clients in turn or one of them (ADRs 0222, 0261). */
function ClientsPicker({ data, onChanged }: { data: DispatchStatus; onChanged: () => void }) {
  // Ticks and the choice are per client, wherever it was found; the list shows each place.
  const allowed = [...new Map(data.clients.filter((c) => c.allowed).map((c) => [c.client, c])).values()];
  const fixed = data.default_client && allowed.some((c) => c.client === data.default_client) ? data.default_client : null;
  const choice = data.default_client === undefined
    ? (data.clients.find((c) => c.allowed && c.default && !c.where) ?? allowed[0])?.client ?? null  // an older API
    : fixed ?? IN_TURN;
  const choices = [{ value: IN_TURN, label: "In turn" }, ...allowed.map((c) => ({ value: c.client, label: c.label }))];
  const places = [...new Set(data.clients.map((c) => c.where))];
  async function save(key: string, value: string, done: string) {
    try { await setConfigValue(key, value); onChanged(); toast.success(done); }
    catch (e) { toast.error("Not changed", { description: e instanceof Error ? e.message : String(e) }); }
  }
  function tick(client: string, on: boolean) {
    // From the saved list, so unticking one client keeps the exclusion of another this device cannot start right now.
    const off = new Set(data.excluded ?? data.clients.filter((c) => c.available && !c.allowed).map((c) => c.client));
    if (on) off.delete(client); else off.add(client);
    void save("dispatch.excluded_clients", [...off].join(","), on ? "Client allowed" : "Client unticked");
  }
  return (
    <Popover>
      <PopoverTrigger render={<Button variant="outline" size="xs" className="max-w-full" aria-label="Clients the Dispatcher may start" />}>
        <TerminalSquare aria-hidden /> <span className="truncate">{allowed.length ? allowed.map((c) => c.label).join(", ") : "No client"}</span>
      </PopoverTrigger>
      <PopoverContent align="end" className="grid w-96 max-w-[calc(100vw-2rem)] gap-3 text-xs">
        <p className="text-muted-foreground">
          Clients this device can start unattended: each runs in its own sandbox or checks each action, never with its
          safety switched off. A task assigned to a client goes to that client.
        </p>
        {places.map((where) => (
          <div key={where ?? "here"} className="grid gap-2">
            {places.length > 1 && <div className="font-medium text-muted-foreground">{where ? `In WSL: ${where}` : "On this system"}</div>}
            <ul className="grid gap-2" aria-label={where ? `Clients in ${where}` : "Clients on this system"}>
              {data.clients.filter((c) => c.where === where).map((c) => (
                <li key={`${where}:${c.client}`} className="flex items-start gap-2">
                  <Checkbox aria-label={`Allow ${c.label}${where ? ` in ${where}` : ""}`} checked={c.allowed} disabled={!c.available}
                    onCheckedChange={(on) => tick(c.client, on === true)} />
                  <div className="min-w-0">
                    <div className="font-medium">{c.label}{c.version && <span className="ml-1 font-normal text-muted-foreground">{c.version}</span>}
                      {c.allowed && c.next && !fixed && allowed.length > 1 && <span className="ml-1 font-normal text-muted-foreground">· next</span>}</div>
                    {!c.available && c.reason && <div className="text-muted-foreground">{c.reason}</div>}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ))}
        {allowed.length > 1 && (
          <label className="flex flex-wrap items-center gap-2">
            <span>For tasks assigned to no client:</span>
            <Select items={choices} value={choice}
              onValueChange={(next) => {
                if (!next || next === choice) return;
                void save("dispatch.default_client", next === IN_TURN ? "" : next,
                  next === IN_TURN ? "Clients take tasks in turn" : "Default client changed");
              }}>
              <SelectTrigger size="sm" className="h-7 text-xs" aria-label="Client for unassigned tasks"><SelectValue /></SelectTrigger>
              <SelectContent>{choices.map((c) => <SelectItem key={c.value} value={c.value}>{c.label}</SelectItem>)}</SelectContent>
            </Select>
          </label>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** One section of the open strip, with its small heading. */
function Part({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2">
      <h3 id={id} className="flex items-center gap-2 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
        {title}{count !== undefined && <Badge variant="secondary" className="h-4 px-1.5 text-[10px]">{count}</Badge>}
      </h3>
      {children}
    </section>
  );
}

/**
 * This device's Dispatcher for the workspace on show (ADR 0220). Folded, one line: the roles
 * (ADR 0237) as toggles, what runs now with its Stop, today's count and what needs a look.
 * Open, the roles with their clients (ADR 0298), Keep to this device (ADR 0272) and the other
 * devices on one side; what runs, what is next, what needs a look (symptoms grouped by cause,
 * ADR 0299) and the last results on the other. Only the person switches it; agents have no tool for it.
 */
export function DispatcherStrip({ now, onOpen }: { now: Date; onOpen: (task: string) => void }) {
  // The clients are checked again when the strip first opens, then hourly by the server (ADR 0222).
  // The check is the person's POST (ADR 0367): a page that can only read shows the last one.
  const checked = useRef(false);
  const status = useCached<DispatchStatus>("tasks-dispatch", () => {
    const refresh = !checked.current && canActForPerson();
    checked.current = true;
    return refresh ? refreshDispatch() : getDispatch();
  }, { refreshInterval: 5000 });
  const [saving, setSaving] = useState(false);
  // A role switch the person marks temporary: a stopgap with what restores it (ADR 0331).
  const [temporary, setTemporary] = useState(false);
  const [untilTasks, setUntilTasks] = useState("");
  const [untilDate, setUntilDate] = useState("");
  // The static page renders without the browser's storage; the remembered choice applies once it loads.
  const open = useSyncExternalStore(subscribeOpen, readOpen, () => false);
  const panelId = useId();
  const data = status.data;
  if (!data) return null;

  const roles = rolesOf(data);
  const knownClients = [...new Map(data.clients.map((c) => [c.client, c])).values()];

  async function change(request: Parameters<typeof setDispatch>[0], done: string): Promise<boolean> {
    setSaving(true);
    try {
      // The switch answers with its own state at once; the rest of the status, which takes
      // seconds on a busy device, follows in the background (ADR 0337).
      const switched = await setDispatch(request);
      if (data) status.mutate({ ...data, ...switched });
      void status.refresh();
      toast.success(done);
      return true;
    } catch (e) {
      toast.error("Not changed", { description: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      setSaving(false);
    }
  }

  function stopgapUntil(): { until_tasks?: string; until_date?: string } | null {
    if (!temporary) return {};
    if (untilTasks.trim()) return { until_tasks: untilTasks.trim() };
    if (untilDate.trim()) return { until_date: untilDate.trim() };
    return null;
  }

  async function toggleRole(role: DispatchRole, on: boolean) {
    const next = on ? [...roles.filter((r) => r !== role), role] : roles.filter((r) => r !== role);
    const label = ROLES.find((r) => r.role === role)?.label ?? role;
    const until = stopgapUntil();
    if (until === null) {
      toast.error("Not changed", { description: "Give the tasks or the date that end the stopgap." });
      return;
    }
    const temporaryNote = temporary ? " until restored" : "";
    const done = await change({ roles: next, ...until },
      on ? `${label} on for this device${temporaryNote}` : `${label} off${temporaryNote}${role === "refine" ? "" : ": running sessions finish"}`);
    if (done && temporary) {
      setTemporary(false);
      setUntilTasks("");
      setUntilDate("");
    }
  }

  function pinRoleClient(role: DispatchRole, next: string) {
    const pinned = next === ANY_CLIENT ? "" : next;
    if (pinned === (data?.role_clients?.[role] ?? "")) return;
    const label = ROLES.find((r) => r.role === role)?.label ?? role;
    const name = knownClients.find((c) => c.client === pinned)?.label ?? pinned;
    void change({ role_clients: { [role]: pinned } }, pinned ? `${label}: ${name}` : `${label}: any client`);
  }

  /** Keep to this device (ADR 0272): only Tasks made here, and paired devices leave those alone. */
  function toggleKeep(on: boolean) {
    void change({ keep: on }, on ? "This device keeps to itself" : "This device takes any task again");
  }

  /** Whether Mend decides for the person here (ADR 0491), the switch beside Mend. */
  function toggleDecides(on: boolean) {
    void change({ mend_decides: on }, on ? "Mend decides what does not need you" : "Mend only diagnoses and repairs");
  }

  async function stop(run: DispatchRun) {
    try {
      await stopDispatched(run.id);
      void status.refresh();
      toast.success(`Stopped the session on ${runSubject(run)}`);
    } catch (e) {
      toast.error("Not stopped", { description: e instanceof Error ? e.message : String(e) });
    }
  }

  const ended = data.recent.filter((run) => run.ended_at !== null);
  const symptoms = data.symptoms ?? [];
  const groups = groupSymptoms(symptoms);
  const notLanded = symptoms.filter((s) => s.kind === "not_landed" && !isUnknownLanding(s)).length;
  const paused = roles.includes("work") ? data.paused ?? [] : [];
  const notes = data.role_client_notes ?? [];
  const githubNotes = data.github?.notes ?? [];
  const failedSetup = (data.setup ?? []).filter((s) => s.state === "failed");
  const setupShown = (data.setup ?? []).filter((s) => s.state !== "ready" || s.imprint_clone);
  const waiting = roles.length > 0 ? data.waiting ?? [] : [];
  const workIdle = roles.includes("work") && data.autonomy === "off";
  const claimHold = roles.length > 0 ? data.claim_hold : null;
  const attention = symptoms.length + paused.length + notes.length + githubNotes.length + failedSetup.length
    + (workIdle ? 1 : 0) + (claimHold ? 1 : 0);
  const first = data.running[0];

  const toggle = (
    <Button variant="ghost" size="xs" className="text-muted-foreground" aria-expanded={open} aria-controls={panelId}
      onClick={() => writeOpen(!open)}>
      {open ? <><ChevronUp aria-hidden /> Less</> : <><ChevronDown aria-hidden /> More</>}
    </Button>
  );
  const title = (
    <span className="flex shrink-0 items-center gap-1.5">
      <Bot aria-hidden className="size-4 text-muted-foreground" />
      <h2 id="dispatcher-title" className="text-sm font-semibold">Dispatcher</h2>
    </span>
  );

  return (
    <section aria-labelledby="dispatcher-title" data-tour="board-dispatcher"
      className="mx-4 overflow-hidden rounded-lg border bg-card text-sm shadow-xs sm:mx-8">
      {!open ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-1.5 text-xs">
          {title}
          <div role="group" aria-label="Roles on this device" className="flex flex-wrap items-center gap-1">
            {ROLES.map((r) => {
              const on = roles.includes(r.role);
              return (
                <button key={r.role} type="button" aria-pressed={on} disabled={saving} title={r.hint}
                  onClick={() => void toggleRole(r.role, !on)}
                  className={cn("inline-flex h-6 items-center gap-1 rounded-full border px-2.5 font-medium transition-colors disabled:opacity-60",
                    "focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none",
                    on ? "border-primary/30 bg-primary/10 text-primary" : "border-dashed text-muted-foreground hover:bg-muted")}>
                  {on && <Check aria-hidden className="size-3" />}{r.label}
                </button>
              );
            })}
          </div>
          <Separator orientation="vertical" className="hidden h-5 md:block" />
          <div className="flex min-w-0 basis-full items-center gap-2 md:flex-1 md:basis-0" aria-live="polite">
            {first ? <>
              <Pulse />
              <span className="min-w-0 truncate">
                <span className="text-muted-foreground">{ROLES.find((r) => r.role === first.role)?.verb ?? capital(first.role)} </span>
                <RunTask run={first} onOpen={onOpen} />
                {first.task ? " " : null}
                <span className="font-medium">{first.title}</span>
                <span className="text-muted-foreground"> · {clientLabel(data, first.client)} · <Timestamp seconds={first.started_at} now={now} /></span>
              </span>
              {data.running.length > 1 && <Badge variant="secondary" className="shrink-0">+{data.running.length - 1}</Badge>}
              <Button variant="ghost" size="icon-xs" className="shrink-0" onClick={() => void stop(first)} aria-label={`Stop the session on ${runSubject(first)}`} title="Stop">
                <Square aria-hidden />
              </Button>
            </> : (
              <span className="min-w-0 truncate text-muted-foreground"><NextLine data={data} roles={roles} onOpen={onOpen} /></span>
            )}
          </div>
          <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
            <Usage data={data} className="text-muted-foreground" />
            {attention > 0 && (
              <Button variant="outline" size="xs" className="border-amber-500/40 text-amber-700 dark:text-amber-300"
                aria-controls={panelId} onClick={() => writeOpen(true)}>
                <AlertTriangle aria-hidden /> {notLanded === attention ? `${attention} not landed` : `${attention} need a look`}
              </Button>
            )}
            {toggle}
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b bg-muted/30 px-3 py-2">
          <span className="flex items-center gap-2">{title}<StatusPill data={data} roles={roles} /></span>
          <div className="ml-auto flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 text-xs text-muted-foreground">
            <Usage data={data} />
            {data.limits && <span>{data.limits.concurrency === 1 ? "one" : data.limits.concurrency} at a time</span>}
            <GitHubUsage github={data.github} />
            <ClientsPicker data={data} onChanged={() => void status.refresh()} />
            <Button variant="ghost" size="xs" render={<Link href="/settings/#settings-dispatch" />}><Settings2 aria-hidden /> Limits</Button>
            {toggle}
          </div>
        </div>
      )}

      {open && (
        <div id={panelId} className="grid divide-y lg:grid-cols-[minmax(0,28rem)_minmax(0,1fr)] lg:divide-x lg:divide-y-0">
          <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-0.5 p-3">
            <Part title="What this device does">
              <ul className="grid gap-0.5">
                {ROLES.map((r) => {
                  const on = roles.includes(r.role);
                  const stopgap = data.stopgaps?.find((s) => s.role === r.role);
                  return (
                    <li key={r.role} title={r.hint} className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md px-2 py-1.5", on && "bg-muted/40")}>
                      <Switch checked={on} disabled={saving} aria-label={r.label} aria-describedby={`${panelId}-${r.role}`}
                        onCheckedChange={(value) => void toggleRole(r.role, value === true)} />
                      <div className="min-w-0 flex-1 basis-40">
                        <div className={cn("flex flex-wrap items-center gap-1.5 font-medium", !on && "text-muted-foreground")}>
                          {r.label}
                          {stopgap && (
                            <Badge variant="outline" className="text-[10px] font-normal" title={`Back ${stopgap.previous} ${stopgap.condition}`}>
                              Stopgap: back {stopgap.previous} {stopgap.condition}
                            </Badge>
                          )}
                        </div>
                        <div id={`${panelId}-${r.role}`} className="text-xs text-muted-foreground">{r.short}</div>
                      </div>
                      {r.client && <RoleClient data={data} role={r.role} label={r.label} saving={saving} onPin={pinRoleClient} />}
                      {r.role === "mend" && on && data.mend_decides !== undefined && (
                        <label className="flex basis-full items-start gap-2 pl-11 text-xs"
                          title="Mend may answer a plain decision or an access question that has an option needing nothing from you, hand back tasks agents gave you, correct a task's text and blockers, clear a blocked mark, release follow-ups and settle comments. A task that needs work it sends to a work session on this device, at most twice and within your limits, even while Work is off here. It looks at each thing once it has waited 30 minutes, or as long as Settings says, and tells you why it leaves the rest. Security, data loss and spending, tasks you took yourself and tasks in a live session's hands stay with you. Each decision shows its reason, and your later answer or edit wins.">
                          <Checkbox className="mt-0.5" checked={data.mend_decides} disabled={saving} aria-describedby={`${panelId}-decides`}
                            onCheckedChange={(value) => toggleDecides(value === true)} />
                          <span>
                            <span className={cn("font-medium", !data.mend_decides && "text-muted-foreground")}>Decides for you</span>
                            <span id={`${panelId}-decides`} className="block text-muted-foreground">Settles what waits for you but does not need you, and may start work on it here even with Work off</span>
                          </span>
                        </label>
                      )}
                    </li>
                  );
                })}
              </ul>
              <div className="grid gap-1.5 px-2 pt-1.5">
                <label className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Checkbox checked={temporary} disabled={saving} aria-label="Mark the next switch as a temporary stopgap"
                    onCheckedChange={(value) => setTemporary(value === true)} />
                  Mark the next switch as a temporary stopgap
                </label>
                {temporary && (
                  <div className="grid gap-1.5 sm:grid-cols-2">
                    <Input aria-label="Restore when the installed release carries these tasks" placeholder="Until tasks (T-99bj7,T-28cja)"
                      value={untilTasks} onChange={(e) => { setUntilTasks(e.target.value); if (e.target.value) setUntilDate(""); }} />
                    <Input aria-label="Restore on date" type="date" value={untilDate}
                      onChange={(e) => { setUntilDate(e.target.value); if (e.target.value) setUntilTasks(""); }} />
                  </div>
                )}
              </div>
            </Part>
            {data.keep !== undefined && <>
              <Separator className="my-1.5" />
              <div className="flex items-center gap-3 rounded-md px-2 py-1.5"
                title="Takes only tasks made on this device, for every role and for agents taking work unasked here, and paired devices leave this device's tasks alone. An agent you ask can still take any task.">
                <Switch checked={data.keep} disabled={saving} aria-label="Keep to this device" aria-describedby={`${panelId}-keep`}
                  onCheckedChange={(value) => toggleKeep(value === true)} />
                <div className="min-w-0 flex-1">
                  <div className="font-medium">Keep to this device</div>
                  <div id={`${panelId}-keep`} className="text-xs text-muted-foreground">Only tasks made here; other devices leave them alone</div>
                </div>
              </div>
            </>}
            {data.board_off?.map((name) => (
              <p key={name} className="text-xs text-muted-foreground">Board work is off on {name}.</p>
            ))}
            {data.devices.length > 0 && (
              <ul className="flex flex-wrap items-center gap-1.5 px-2 pt-2 text-xs text-muted-foreground" aria-label="Also on">
                <li>Also on</li>
                {data.devices.map((d) => (
                  <li key={d.device} className="inline-flex max-w-full items-center gap-1 rounded-full border bg-background px-2 py-0.5">
                    <Monitor aria-hidden className="size-3 shrink-0" />
                    <span className="truncate">
                      <span className="text-foreground">{d.name}</span>
                      {d.roles?.length ? ` · ${d.roles.map(capital).join(", ")}` : ""}{d.keep ? " · keeps to itself" : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4 p-3">
            <Part title="Now">
              {data.running.map((run) => (
                <div key={run.id} className="flex items-center gap-3 rounded-md border bg-background px-3 py-2">
                  <Pulse />
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 items-center gap-2">
                      <RunTask run={run} onOpen={onOpen} />
                      <span className="truncate font-medium" title={run.title}>{run.title}</span>
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {capital(run.role)} with {clientLabel(data, run.client)} · started <Timestamp seconds={run.started_at} now={now} />
                    </div>
                  </div>
                  <Button variant="outline" size="xs" onClick={() => void stop(run)} aria-label={`Stop the session on ${runSubject(run)}`}>
                    <Square aria-hidden /> Stop
                  </Button>
                </div>
              ))}
              {/* What comes next shows beside running sessions too; only "nothing to take" is left out then. */}
              {(data.running.length === 0 || roles.length === 0 || data.held || data.next.length > 0) && (
                <p className="rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground"><NextLine data={data} roles={roles} onOpen={onOpen} /></p>
              )}
              {waiting.length > 0 && (
                <ul className="grid gap-1 text-xs text-muted-foreground" aria-label="Tasks waiting to land">
                  {waiting.map((s) => (
                    <li key={s.id} className="flex flex-wrap items-center gap-x-2">
                      <Button variant="link" size="sm" className="h-auto px-0 font-mono text-xs" onClick={() => onOpen(s.id)}>{s.id}</Button>
                      <span className="min-w-0 truncate text-foreground">{s.title}</span>
                      <span>{s.waits}</span>
                    </li>
                  ))}
                </ul>
              )}
              {setupShown.length > 0 && (
                <ul className="grid gap-1 text-xs" aria-label="Projects this device sets up">
                  {setupShown.map((s) => (
                    <li key={s.project} className="flex flex-wrap items-center gap-x-2 text-muted-foreground">
                      <span className="font-medium text-foreground">{s.project}</span>
                      {s.state === "cloning" && <span>being cloned from {s.remote}</span>}
                      {s.state === "ready" && <span>set up by Istaryo{s.path ? ` at ${s.path}` : ""}</span>}
                      {s.state === "failed" && (
                        <span className="text-destructive">
                          could not be set up: {s.reason}{s.next_at ? <> · tried again <Timestamp seconds={s.next_at} now={now} /></> : null}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </Part>

            {attention > 0 && (
              <Part title="Needs a look" count={attention}>
                {claimHold && (
                  <p className="text-xs text-amber-700 dark:text-amber-300">Dispatched claims on hold · {claimHold}</p>
                )}
                {workIdle && (
                  <p className="text-xs text-amber-700 dark:text-amber-300">
                    Agents take nothing unasked in this workspace, so Work starts nothing.
                  </p>
                )}
                {paused.length > 0 && (
                  <ul className="grid gap-1 text-xs text-amber-700 dark:text-amber-300" aria-label="Work paused while reviewed Tasks wait to land">
                    {paused.map((p) => (
                      <li key={p.project}>
                        {p.message}.{" "}
                        <Link href="/agents/?needs=landing#needs-you" className="underline underline-offset-2">Waiting to land</Link>
                      </li>
                    ))}
                  </ul>
                )}
                {githubNotes.length > 0 && (
                  <ul className="grid gap-1 text-xs text-amber-700 dark:text-amber-300" aria-label="GitHub budget">
                    {githubNotes.map((note) => <li key={note}>{note}</li>)}
                  </ul>
                )}
                {notes.length > 0 && (
                  <ul className="grid gap-1 text-xs text-amber-700 dark:text-amber-300" aria-label="Role client notes">
                    {notes.map((note) => <li key={`${note.kind}:${note.role}:${note.task ?? ""}`}>{note.text}</li>)}
                  </ul>
                )}
                {groups.length > 0 && (
                  <ul className="grid gap-2" aria-label="Dispatcher symptoms">
                    {groups.map((g) => (
                      <li key={g.key} className="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs">
                        <span className="text-right text-sm font-semibold text-amber-700 tabular-nums dark:text-amber-300">
                          {g.cause ? g.items.length : <AlertTriangle aria-hidden className="ml-auto size-3.5" />}
                        </span>
                        {g.cause ? (
                          <div className="grid min-w-0 gap-1">
                            <div>
                              <span className="font-medium text-foreground">
                                {g.kind === "not_landed" && !isUnknownLanding(g) ? `Not landed: ${g.cause}` : capital(g.cause)}
                              </span>
                              {g.action && <span className="text-muted-foreground"> · {g.action}</span>}
                            </div>
                            <TaskChips items={g.items} onOpen={onOpen} />
                          </div>
                        ) : (
                          <div className="flex min-w-0 flex-wrap items-center gap-x-2">
                            {g.items[0].task ? (
                              <Button variant="link" size="sm" className="h-auto px-0 font-mono text-xs" onClick={() => onOpen(g.items[0].task!)}>{g.items[0].task}</Button>
                            ) : (
                              <span className="font-medium text-foreground">{g.items[0].title}</span>
                            )}
                            <span className="min-w-0">{g.items[0].facts || g.items[0].reason}</span>
                            {g.items[0].since != null && <Timestamp seconds={g.items[0].since} now={now} className="text-muted-foreground" />}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                {notLanded > 0 && (
                  <Link href="/agents/?needs=landing#needs-you" className="justify-self-start text-xs underline underline-offset-2">
                    Waiting to land on Needs you
                  </Link>
                )}
              </Part>
            )}

            {ended.length > 0 && (
              <Collapsible>
                <CollapsibleTrigger render={<Button variant="ghost" size="xs" className="-ml-2 text-muted-foreground" />}>
                  <History aria-hidden /> Recent results ({ended.length})
                </CollapsibleTrigger>
                <CollapsibleContent>
                  <ul className="mt-1 grid gap-1.5 text-xs" aria-label="Recent Dispatched sessions">
                    {ended.map((run) => {
                      const outcome = OUTCOMES[run.outcome ?? ""] ?? { label: run.outcome ?? "ended", tone: "" };
                      return (
                        <li key={run.id} className="flex flex-wrap items-center gap-x-2">
                          <RunTask run={run} onOpen={onOpen} />
                          <span className="min-w-0 flex-1 truncate" title={run.title}>{run.title}</span>
                          <Badge variant="outline" className="font-normal">{run.role === "land" ? "land" : clientLabel(data, run.client)}</Badge>
                          <span className={cn("font-medium", outcome.tone)} title={run.detail ?? undefined}>{outcome.label}</span>
                          <Timestamp seconds={run.ended_at ?? run.started_at} now={now} className="text-muted-foreground" />
                        </li>
                      );
                    })}
                  </ul>
                </CollapsibleContent>
              </Collapsible>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
