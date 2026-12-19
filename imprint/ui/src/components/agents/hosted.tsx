"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Plus, Send, ShieldAlert, ShieldCheck, Square, SquareTerminal, Zap } from "lucide-react";
import { toast } from "sonner";
import { Spinner } from "@/components/loaders";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { useNow } from "@/components/timestamp";
import {
  getHostedClients, getHostedConversation, getHostedModels, getHostedOptions, getHostedSessions, sendHostedMessage, startHosted,
  stopHosted,
  type BoardTask, type HostedClient, type HostedStartRequest, type HostedEntry, type HostedList, type HostedOffer, type HostedOptions, type HostedSession,
} from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { EntryRow, rows } from "./conversation";
import { clientName, hostedClient } from "./format";
import { PromptAnswer } from "./prompt-answer";

/** How often the list of hosted sessions is read. */
const LIST_MS = 3000;
/** How often an open panel asks for what changed: often while a turn streams in. */
const BUSY_MS = 1000;
const QUIET_MS = 2500;
const DEFAULT_MODEL = "__default";
const MODES = [
  { value: "agent", label: "Agent" }, { value: "plan", label: "Plan" }, { value: "ask", label: "Ask" },
] as const;
const STATE_LABELS: Record<HostedSession["state"], string> = {
  starting: "Starting", working: "Working", waiting: "Waiting for you", idle: "Idle",
  stopping: "Stopping", ended: "Ended",
};
const STATE_TONE: Record<HostedSession["state"], string> = {
  starting: "bg-sky-500", working: "bg-emerald-500", waiting: "bg-amber-500", idle: "bg-muted-foreground/40",
  stopping: "bg-muted-foreground/60", ended: "bg-muted-foreground/30",
};

const where = (s: { distro: string | null }) => (s.distro ? `in WSL ${s.distro}` : "on this device");
/** What a session is called: its client's title, else the Task it works on, else its project. */
const named = (s: HostedSession) => s.title || (s.task ? `${s.task.id}: ${s.task.title}` : s.project);

/** A Task a hosted session can be started on: what the start form shows of it (ADR 0297). */
export type TaskToWork = { id: string; title: string; project: string; acceptance: string[]; mine: boolean; client: HostedClient };
const TASK_EVENT = "imprint:hosted-task";
/** Criteria the start form lists before "and N more". */
const CRITERIA_SHOWN = 4;

/** Whether Work on this is offered: a Task, not a Feature, neither Done nor Cancelled, and held by no
 * live session (a Stale claim is taken over). The server checks the same when it starts. */
export function canWorkOnTask(task: BoardTask): boolean {
  return task.kind !== "feature" && task.status !== "done" && task.status !== "cancelled" && (!task.holder || task.stale);
}

/** Mounted only in an open menu or drawer. Each project can run different clients. */
export function HostedTaskActions({ task, closeDrawer }: { task: BoardTask; closeDrawer?: () => void }) {
  const { data, error } = useCached(`hosted-clients:${task.project}`, () => getHostedClients(task.project),
    { persist: false, revalidateOnJobs: false });
  const found = data?.clients?.filter((item) => !item.missing) ?? [];
  if (!found.length) {
    return <p className="px-2 py-1 text-xs text-muted-foreground" role="status">
      {error?.message ?? (data ? "No hosted clients found for this project" : "Checking hosted clients…")}
    </p>;
  }
  function launch(client: HostedClient) {
    const detail: TaskToWork = { id: task.id, title: task.title, project: task.project, acceptance: task.acceptance,
      mine: task.assignees.includes("user"), client };
    closeDrawer?.();
    window.dispatchEvent(new CustomEvent<TaskToWork>(TASK_EVENT, { detail }));
  }
  return found.map((client) => {
    const label = <><SquareTerminal aria-hidden /> Work on this in {clientName(client.client)}</>;
    const props = { disabled: !client.available, title: client.reason ?? undefined, onClick: () => launch(client) };
    return closeDrawer
      ? <Button key={client.client} variant="outline" size="xs" {...props}>{label}</Button>
      : <DropdownMenuItem key={client.client} {...props}>{label}</DropdownMenuItem>;
  });
}

/** A Task's start form and its new session's panel over the Board. */
export function HostedTaskLauncher() {
  const now = useNow(15_000);
  const [task, setTask] = useState<TaskToWork | null>(null);
  const [asking, setAsking] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  useEffect(() => {
    const asked = (event: Event) => { setTask((event as CustomEvent<TaskToWork>).detail); setAsking(true); };
    window.addEventListener(TASK_EVENT, asked);
    return () => window.removeEventListener(TASK_EVENT, asked);
  }, []);
  return (
    <>
      {/* The Task stays while the form closes, so its title does not change under the closing animation. */}
      <NewHostedSession key={task ? task.id + task.client.client : "none"} open={asking} task={task} onOpenChange={setAsking}
        onStarted={(session) => setOpenId(session.id)} />
      <Sheet open={!!openId} onOpenChange={(o) => { if (!o) setOpenId(null); }}>
        <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
          {openId && <HostedPanel key={openId} id={openId} now={now} onChanged={() => {}} />}
        </SheetContent>
      </Sheet>
    </>
  );
}

/** New session on Live: running hosted sessions are Live cards, ended
 * ones History (ADR 0283). The form starts one; the panel opens for the new id. */
export function HostedSessions({ now, controls }: { now: Date; controls: ReadonlyMap<string, ReactNode> }) {
  const list = useCached<HostedList>("agents-hosted", getHostedSessions, { refreshInterval: LIST_MS, persist: false, global: true });
  const [starting, setStarting] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  // A partial answer (an older server) shows no count rather than failing.
  const counted = typeof list.data?.max === "number" && typeof list.data?.running === "number";
  const full = counted && list.data!.running >= list.data!.max;
  return (
    <section aria-label="Hosted sessions" className="space-y-2" data-testid="hosted-sessions">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="text-sm font-semibold">Sessions you start here</h2>
        {counted && (
          <span className={cn("text-xs text-muted-foreground tabular-nums", full && "text-amber-700 dark:text-amber-300")}>
            {list.data!.running} of {list.data!.max} running
          </span>
        )}
        <Button size="sm" className="ml-auto" onClick={() => setStarting(true)}><Plus aria-hidden /> New session</Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Running ones show as Live cards below. When they end they land on History, where you can reopen one.
        They run only in the dashboard: a terminal cannot continue them.
      </p>
      <NewHostedSession open={starting} onOpenChange={setStarting}
        onStarted={(session) => { setOpenId(session.id); void list.refresh(); }} />
      <Sheet open={!!openId} onOpenChange={(o) => { if (!o) setOpenId(null); }}>
        <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
          {openId && <HostedPanel key={openId} id={openId} now={now} remoteControl={controls.get(openId)} onChanged={() => void list.refresh()} />}
        </SheetContent>
      </Sheet>
    </section>
  );
}

/** New session as `istaryo rc start` filled it in (ADR 0512), for components/agents/hosted-start-requests.tsx. */
export function AskedHostedSession(props: {
  asked: HostedStartRequest; open: boolean; onOpenChange: (open: boolean) => void; onStarted: (session: HostedSession) => void;
}) {
  return <NewHostedSession {...props} />;
}

/** Ask before stopping: it ends the client and everything it started. */
export function StopHosted({ session, onOpenChange, onStopped }: {
  session: HostedSession | null; onOpenChange: (open: boolean) => void; onStopped: () => void;
}) {
  const client = session ? hostedClient(session) : "Its client";
  return (
    <AlertDialog open={!!session} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Stop this {client} session?</AlertDialogTitle>
          <AlertDialogDescription>
            {client} and everything it started end now, its turn included. Its conversation stays in Istaryo&apos;s record.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep it running</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={async () => {
            const target = session;
            onOpenChange(false);
            if (!target) return;
            try { await stopHosted(target.id); onStopped(); }
            catch (e) { toast.error("Not stopped", { description: e instanceof Error ? e.message : String(e) }); }
          }}>Stop</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** The start form: a project this device knows, one of the clients found
 * there, its model and mode, and the first message. Says when the cap is
 * reached. For a Task (ADR 0297) the project is the
 * Task's, the person already chose a client, the Task is the first message and the person
 * may add a note after it. */
function NewHostedSession({ open, onOpenChange, onStarted, task = null, asked = null }: {
  open: boolean; onOpenChange: (open: boolean) => void; onStarted: (session: HostedSession) => void; task?: TaskToWork | null;
  /** What `istaryo rc start` filled in (ADR 0512): the project, the client and remote control. */
  asked?: HostedStartRequest | null;
}) {
  const [options, setOptions] = useState<HostedOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [project, setProject] = useState<string | null>(null);
  const [clients, setClients] = useState<{ project: string; list: HostedClient[]; error: string | null } | null>(null);
  const [wanted, setWanted] = useState<string | null>(asked?.client ?? null);
  const [models, setModels] = useState<{ project: string; client: string; offer: HostedOffer | null; error: string | null } | null>(null);
  const [model, setModel] = useState(DEFAULT_MODEL);
  const [mode, setMode] = useState("agent");
  const [text, setText] = useState("");
  const [remote, setRemote] = useState(asked?.remote_control ?? false);
  const [busy, setBusy] = useState(false);
  const textId = useId();
  const remoteId = useId();

  // A Task's project, or the one a terminal asked for: shown, with the reason, even where it cannot run.
  const taskProject = task?.project ?? asked?.project ?? null;
  useEffect(() => {
    if (!open) return;
    let alive = true;
    getHostedOptions(taskProject ?? undefined)
      .then((answer) => {
        if (!alive) return;
        const found = { ...answer, projects: answer.projects ?? [], max: answer.max ?? 0, running: answer.running ?? 0,
          notice: answer.notice ?? "No sandbox: commands outside your allowlist ask you" };
        setOptions(found);
        setError(null);
        // A Task's session runs in the Task's project, available or not: the form says why not.
        setProject((current) => taskProject ?? (current && found.projects.some((p) => p.project === current && p.available)
          ? current : found.projects.find((p) => p.available)?.project ?? null));
      })
      .catch((e) => { if (alive) setError(e instanceof Error ? e.message : String(e)); });
    return () => { alive = false; };
  }, [open, taskProject]);

  // A project that cannot run here (a Task's, say) has no clients or models to ask for.
  const runnable = !!options?.projects.some((p) => p.project === project && p.available);
  useEffect(() => {
    if (!open || !project || !runnable || task) return;
    let alive = true;
    getHostedClients(project)
      .then(({ clients: list }) => { if (alive) setClients({ project, list, error: null }); })
      .catch((e) => { if (alive) setClients({ project, list: [], error: e instanceof Error ? e.message : String(e) }); });
    return () => { alive = false; };
  }, [open, project, runnable, task]);

  const clientsHere = clients && clients.project === project ? clients : null;
  const found = clientsHere?.list.filter((c) => !c.missing) ?? [];
  // The client a terminal asked for is never swapped for another: where it cannot run, Start waits for the person to choose.
  const chosenClient = task?.client ?? found.find((c) => c.client === wanted && c.available)
    ?? (asked && wanted === asked.client ? null : found.find((c) => c.available)) ?? null;
  const askedRefused = asked && clientsHere && wanted === asked.client && !chosenClient ? {
    client: asked.client,
    reason: clientsHere.list.find((c) => c.client === asked.client)?.reason ?? `${clientName(asked.client)} cannot start for this project`,
  } : null;
  const client = chosenClient?.client ?? null;
  // The client the terminal asked for names the form while it cannot start here, never a fallback.
  const clientLabel = clientName(client ?? askedRefused?.client ?? "cursor");
  const heading = task ? `Work on this in ${clientLabel}` : "New session";
  const modes = MODES.filter((m) => chosenClient?.modes.includes(m.value) ?? true);
  const chosenMode = modes.some((m) => m.value === mode) ? mode : "agent";
  useEffect(() => {
    if (!open || !project || !runnable || !client) return;
    let alive = true;
    getHostedModels(project, client)
      .then((offer) => { if (alive) setModels({ project, client, offer, error: null }); })
      .catch((e) => { if (alive) setModels({ project, client, offer: null, error: e instanceof Error ? e.message : String(e) }); });
    return () => { alive = false; };
  }, [open, project, runnable, client]);

  const chosen = options?.projects.find((p) => p.project === project) ?? null;
  const full = options ? options.running >= options.max : false;
  const modelsHere = models && models.project === project && models.client === client ? models : null;
  const offer = modelsHere?.offer ?? null;
  const mustChoose = !!offer?.choice && model === DEFAULT_MODEL;
  const ready = !!chosen?.available && !!chosenClient?.available && !!modelsHere && !offer?.reason && !mustChoose && (!!task || !!text.trim());
  const modelItems = [{ value: DEFAULT_MODEL, label: offer?.choice ? "Choose a model" : `${clientLabel}'s default` },
    ...(offer?.models ?? []).map((m) => ({ value: m.id, label: m.current ? `${m.name} (your default)` : m.name }))];
  const notice = task && client === "cursor" ? options?.notice : chosenClient?.notice;

  async function start() {
    if (!project || !ready || busy || full) return;
    setBusy(true);
    try {
      const chosenModel = model === DEFAULT_MODEL ? null : model;
      const { session } = await startHosted(task ? { task: task.id, client: task.client.client, text, model: chosenModel, mode: chosenMode }
        : { project, client: client!, text, model: chosenModel, mode: chosenMode, ...(remote ? { remote_control: true } : {}) });
      setText("");
      onOpenChange(false);
      onStarted(session);
    } catch (e) {
      toast.error("Not started", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{heading}</DialogTitle>
          <DialogDescription>
            {task
              ? <>{clientLabel} receives this Task as its first message and claims it on the Board.{" "}
                {task.client.sandbox ? "It works on the Task branch in a linked worktree. Istaryo keeps any unpublished changes there." :
                  "It works in the project folder."} You can return to this session after closing the page.</>
              : <>Istaryo starts an agent in the project&apos;s folder and you talk to it here. It keeps running while this page is closed,
                until you stop it. It runs only here: a terminal cannot continue it.</>}
          </DialogDescription>
        </DialogHeader>
        <form className="grid gap-3.5" aria-label={heading}
          onSubmit={(e) => { e.preventDefault(); void start(); }}>
          {asked && (
            <p className="text-xs text-muted-foreground" data-testid="hosted-asked">
              Filled in from a terminal with <code>istaryo rc start</code>. Nothing starts until you write the first message and press Start.
            </p>
          )}
          {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
          {!options && !error && <div className="flex justify-center py-4"><Spinner /></div>}
          {options && full && (
            <Alert data-testid="hosted-full">
              <AlertTitle>{options.running} of {options.max} hosted sessions are running</AlertTitle>
              <AlertDescription>
                That is the most this device allows (agents.hosted_max). Stop one first, or raise the limit in Settings.
              </AlertDescription>
            </Alert>
          )}
          {options && (
            <>
              {task ? <TaskShown task={task} /> : (
              <div className="grid gap-1.5">
                <Label>Project</Label>
                {options.projects.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    No project has a folder on this device yet. Map one with <code>istaryo workspace map &lt;project&gt; &lt;dir&gt;</code>.
                  </p>
                ) : (
                  <Select items={options.projects.map((p) => ({ value: p.project, label: p.project }))} value={project}
                    onValueChange={(next) => { setProject(next ? String(next) : null); setModel(DEFAULT_MODEL); }}>
                    <SelectTrigger aria-label="Project" className="w-full min-w-0"><SelectValue className="truncate" placeholder="Choose a project" /></SelectTrigger>
                    <SelectContent>
                      {options.projects.map((p) => (
                        <SelectItem key={p.project} value={p.project} disabled={!p.available}>{p.project}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
                {chosen && (
                  <p className="truncate text-[11px] text-muted-foreground" title={chosen.reason ?? chosen.cwd ?? undefined}>
                    {chosen.reason ?? `Runs ${where(chosen)}, in ${chosen.cwd}`}
                  </p>
                )}
              </div>
              )}
              {task && chosen && (
                <p className={cn("text-[11px] break-words", chosen.available ? "text-muted-foreground" : "text-destructive")}
                  data-testid="hosted-task-place">
                  {task.project}: {chosen.reason ?? `runs ${where(chosen)}, in ${chosen.cwd}`}
                </p>
              )}
              {task?.mine && (
                <p className="text-[11px] text-muted-foreground">It is assigned to you: starting takes you off it, so {clientLabel} can claim it.</p>
              )}
              {!task && runnable && (
                <ClientChoice found={found} chosen={chosenClient} looked={clientsHere} project={project!} asked={askedRefused}
                  onChoose={(next) => { setWanted(next); setModel(DEFAULT_MODEL); }} />
              )}
              {offer?.reason && (
                <Alert variant="destructive" data-testid="hosted-cannot"><AlertDescription className="break-words">{offer.reason}</AlertDescription></Alert>
              )}
              {!askedRefused && (
              <div className="grid gap-3.5 sm:grid-cols-[minmax(0,1fr)_auto]">
                <div className="grid min-w-0 gap-1.5">
                  <Label>Model</Label>
                  <Select items={modelItems} value={model} onValueChange={(next) => setModel(next ? String(next) : DEFAULT_MODEL)}>
                    <SelectTrigger aria-label="Model" className="w-full min-w-0"><SelectValue className="truncate" /></SelectTrigger>
                    <SelectContent>{modelItems.map((m) => <SelectItem key={m.value} value={m.value}>{m.label}</SelectItem>)}</SelectContent>
                  </Select>
                  {client && runnable && !modelsHere && <p className="text-[11px] text-muted-foreground">Asking {clientLabel} for its models…</p>}
                  {modelsHere?.error && <p className="text-[11px] text-muted-foreground">Its models could not be listed, so it uses its default: {modelsHere.error}</p>}
                </div>
                <div className="grid gap-1.5">
                  <Label>Mode</Label>
                  <ToggleGroup aria-label="Mode" size="sm" spacing={0} variant="outline" value={[chosenMode]}
                    onValueChange={(v: string[]) => v[0] && setMode(v[0])}>
                    {modes.map((m) => <ToggleGroupItem key={m.value} value={m.value}>{m.label}</ToggleGroupItem>)}
                  </ToggleGroup>
                </div>
              </div>
              )}
              <div className="grid gap-1.5">
                <Label htmlFor={textId}>{task ? "Anything to add" : "First message"}</Label>
                <Textarea id={textId} value={text} onChange={(e) => setText(e.target.value)} rows={task ? 2 : 4}
                  maxLength={task ? 4000 : 20000} placeholder={task ? "Optional: sent after the Task" : "What should it do?"}
                  onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void start(); } }} />
              </div>
              {!task && (
                <div className="grid gap-1">
                  <label className="flex w-fit items-center gap-2 text-sm font-medium">
                    <Switch checked={remote} onCheckedChange={setRemote} aria-describedby={remoteId} />
                    Remote control
                  </label>
                  <p id={remoteId} className="text-[11px] text-muted-foreground">Lets your paired devices and phone drive this session.</p>
                </div>
              )}
              {notice && <Confinement text={notice} sandbox={!!chosenClient?.sandbox} />}
              {busy && chosenClient?.sandbox && (
                <p className="text-xs text-muted-foreground" role="status">Preparing {clientLabel} for this project takes some seconds…</p>
              )}
            </>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={busy || !options || full || !project || !ready}>
              {busy ? <Spinner /> : <Send aria-hidden />} Start
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** The clients found where the project's session would run: one is named, two or more are a choice. Those that were not
 * found are listed only when none was. ``asked``: the client `istaryo rc start` named, when it cannot run here; nothing is
 * chosen for the person then, so the one found is a choice too. */
function ClientChoice({ found, chosen, looked, project, asked = null, onChoose }: {
  found: HostedClient[]; chosen: HostedClient | null; looked: { list: HostedClient[]; error: string | null } | null; project: string;
  asked?: { client: string; reason: string } | null; onChoose: (client: string) => void;
}) {
  if (!looked) return <p className="text-[11px] text-muted-foreground">Looking for the agents installed there…</p>;
  if (!found.length) {
    return (
      <Alert variant="destructive" data-testid="hosted-no-client">
        <AlertTitle>No agent that Istaryo can start was found for {project}</AlertTitle>
        <AlertDescription className="break-words">
          {looked.error ?? looked.list.map((c) => <span key={c.client} className="block">{c.reason}</span>)}
        </AlertDescription>
      </Alert>
    );
  }
  const refused = found.filter((c) => !c.available && c.client !== asked?.client);
  return (
    <div className="grid gap-1.5">
      <Label>Agent</Label>
      {asked && (
        <Alert variant="destructive" data-testid="hosted-asked-client">
          <AlertTitle>{clientName(asked.client)}, which the terminal asked for, cannot start here</AlertTitle>
          <AlertDescription className="break-words">{asked.reason}</AlertDescription>
        </Alert>
      )}
      {found.length === 1 && !asked ? <p className="text-sm" data-testid="hosted-client">{clientName(found[0].client)}</p> : (
        <ToggleGroup aria-label="Agent" size="sm" spacing={0} variant="outline" className="max-w-full" value={chosen ? [chosen.client] : []}
          onValueChange={(v: string[]) => v[0] && onChoose(v[0])}>
          {found.map((c) => <ToggleGroupItem key={c.client} value={c.client} disabled={!c.available}>{clientName(c.client)}</ToggleGroupItem>)}
        </ToggleGroup>
      )}
      {refused.map((c) => <p key={c.client} className="text-[11px] break-words text-muted-foreground">{c.reason}</p>)}
    </div>
  );
}

/** The Task the session starts on, as its first message carries it: id, title and criteria. */
function TaskShown({ task }: { task: TaskToWork }) {
  const more = task.acceptance.length - CRITERIA_SHOWN;
  return (
    <div className="grid gap-1.5">
      <Label>Its first message</Label>
      <div className="grid gap-1 rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm" data-testid="hosted-task">
        <p className="break-words"><span className="font-mono text-xs text-muted-foreground">{task.id}</span> {task.title}</p>
        {task.acceptance.length > 0 ? (
          <ul className="grid list-disc gap-0.5 pl-4 text-xs text-muted-foreground">
            {task.acceptance.slice(0, CRITERIA_SHOWN).map((c, i) => <li key={i} className="break-words">{c}</li>)}
            {more > 0 && <li className="list-none">and {more} more</li>}
          </ul>
        ) : <p className="text-xs text-muted-foreground">No acceptance criteria yet: Cursor reads its description.</p>}
        <p className="text-[11px] text-muted-foreground">Then: claim {task.id}, read its description and comments, and move it to Review when done.</p>
      </div>
    </div>
  );
}

/** What confines a session: a warning where nothing does, else a plain note. */
function Confinement({ text, sandbox }: { text: string; sandbox: boolean }) {
  const Icon = sandbox ? ShieldCheck : ShieldAlert;
  return (
    <p data-testid={sandbox ? "in-sandbox" : "no-sandbox"}
      className={cn("flex items-start gap-1.5 text-xs", sandbox ? "text-muted-foreground" : "text-amber-800 dark:text-amber-200")}>
      <Icon className="mt-0.5 size-3.5 shrink-0" aria-hidden /> <span className="min-w-0 break-words">{text}</span>
    </p>
  );
}

/** A hosted session's conversation from Imprint's own record, its permission
 * requests, the messages waiting for its turn to end, and a message box. */
export function HostedPanel({ id, now, remoteControl, onChanged }: {
  id: string; now: Date; remoteControl?: ReactNode; onChanged?: () => void;
}) {
  const [session, setSession] = useState<HostedSession | null>(null);
  const [entries, setEntries] = useState<HostedEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [stopping, setStopping] = useState<HostedSession | null>(null);
  const version = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const poke = useRef<() => void>(() => {});

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      clearTimeout(timer);
      let state: HostedSession["state"] | null = null;
      try {
        const part = await getHostedConversation(id, version.current);
        if (!alive) return;
        version.current = part.version;
        state = part.session.state;
        setSession(part.session);
        if (part.entries.length) {
          setEntries((current) => {
            const known = new Map(current.map((e) => [e.id, e]));
            for (const entry of part.entries) known.set(entry.id, entry);
            return [...known.values()].sort((a, b) => a.n - b.n);
          });
        }
        setError(null);
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : String(e));
      }
      if (alive && state !== "ended") timer = setTimeout(poll, state === "waiting" || state === "idle" ? QUIET_MS : BUSY_MS);
    }
    poke.current = () => void poll();
    void poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [id]);

  useEffect(() => {
    const box = scroller.current;
    if (box && pinned.current) box.scrollTop = box.scrollHeight;
  }, [entries, session?.queue.length, session?.prompts.length]);

  const shown = rows(entries.filter((e) => e.kind !== "reply" || e.text?.trim() || e.open), []);
  const changed = () => { pinned.current = true; poke.current(); onChanged?.(); };
  return (
    <>
      <SheetHeader className="gap-1 border-b border-border pr-12">
        <SheetTitle className="flex min-w-0 items-center gap-2">
          {session && <span className={cn("size-2 shrink-0 rounded-full", STATE_TONE[session.state], session.state === "working" && "animate-pulse")} aria-hidden />}
          <span className="truncate">{session ? named(session) : "Session"}</span>
        </SheetTitle>
        <SheetDescription className="text-xs">
          {session ? `${session.label} · ${session.task && session.title ? `${session.task.id} · ` : ""}${session.project} ${where(session)}${
            session.model ? ` · ${session.model}` : ""} · ${session.mode}. `
            : ""}Istaryo&apos;s own record of this session; thinking is left out and secrets are redacted.
        </SheetDescription>
        {session && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="text-xs font-medium" data-testid="hosted-state">{STATE_LABELS[session.state]}</span>
            <Confinement text={session.notice} sandbox={session.sandbox} />
            {session.state !== "ended" && session.state !== "stopping" && (
              <Button variant="ghost" size="xs" className="ml-auto text-destructive hover:text-destructive" onClick={() => setStopping(session)}>
                <Square aria-hidden /> Stop session
              </Button>
            )}
          </div>
        )}
        {session?.state !== "ended" && remoteControl}
      </SheetHeader>
      <div ref={scroller} className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4" role="log"
        aria-label={`Conversation with ${session ? named(session) : "the agent"}`}
        onScroll={(e) => {
          const box = e.currentTarget;
          pinned.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        }}>
        {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
        {!session && !error && <div className="flex justify-center py-8"><Spinner /></div>}
        {session?.state === "starting" && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground"><Spinner /> Starting {hostedClient(session)} in {session.project}…</p>
        )}
        {shown.map((row) => row.type === "entry"
          ? <EntryRow key={row.entry.id} entry={row.entry} result={row.result} client={session?.label ?? "Agent"} now={now} />
          : null)}
        {session && session.queue.length > 0 && (
          <ul className="grid gap-2" aria-label="Waiting to be sent">
            {session.queue.map((m) => (
              <li key={m.id} className="ml-6 grid gap-1 self-end rounded-xl border border-dashed border-primary/40 px-3 py-2 sm:ml-16">
                <p className="text-sm break-words whitespace-pre-wrap">{m.text}</p>
                <p className="text-[11px] text-muted-foreground">
                  {session.state === "starting" ? `Sent once ${hostedClient(session)} has started` : "Waits for this turn to end"}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
      {session && session.prompts.length > 0 && (
        // The same prompt Live and Needs you show; the first answer, from any of them, counts (ADR 0281).
        <section className="grid gap-3 border-t border-rose-500/40 bg-rose-500/5 p-3" aria-label="It asks you">
          <p className="text-xs font-medium text-rose-800 dark:text-rose-200">
            {session.prompts[0].kind === "question" ? "It asks you to choose" : "It asks your permission"}
          </p>
          {session.prompts.map((p) => <PromptAnswer key={p.id} prompt={p} onAnswered={changed} quiet />)}
        </section>
      )}
      {session && (session.state === "ended"
        ? <p className="border-t border-border p-3 text-xs text-muted-foreground">This session has ended. Start a new one from Live.</p>
        : <HostedComposer session={session} onSent={changed} />)}
      <StopHosted session={stopping} onOpenChange={(o) => { if (!o) setStopping(null); }} onStopped={changed} />
    </>
  );
}

function HostedComposer({ session, onSent }: { session: HostedSession; onSent: () => void }) {
  const id = useId();
  const [draft, setDraft] = useState({ text: "" });
  const { text } = draft;
  const [busy, setBusy] = useState(false);
  const working = session.state === "working";
  async function send(now: boolean) {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      // A waiting message shows in the panel until it goes.
      await sendHostedMessage(session.id, text, now);
      // Each edit creates a new draft, even if it restores the same text.
      setDraft((current) => current === draft ? { text: "" } : current);
      onSent();
    } catch (e) {
      toast.error("Not sent", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="grid gap-2 border-t border-border p-3" onSubmit={(e) => { e.preventDefault(); void send(false); }}>
      <label htmlFor={id} className="sr-only">Message to {hostedClient(session)}</label>
      <Textarea id={id} value={text} onChange={(e) => setDraft({ text: e.target.value })} rows={2} maxLength={20000} placeholder={`Message ${hostedClient(session)}`}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void send(false); } }} />
      <div className="flex flex-wrap items-center gap-2">
        <p className="min-w-0 flex-1 text-[11px] text-muted-foreground">
          {working ? "A message waits for this turn to end. Stop and send now cancels the turn." : "Ctrl+Enter sends."}
        </p>
        <div className="ml-auto flex flex-wrap gap-1.5">
          {working && (
            <Button type="button" size="sm" variant="outline" disabled={busy || !text.trim()} onClick={() => void send(true)}>
              <Zap aria-hidden /> Stop and send now
            </Button>
          )}
          <Button type="submit" size="sm" disabled={busy || !text.trim()}><Send aria-hidden /> Send</Button>
        </div>
      </div>
    </form>
  );
}
