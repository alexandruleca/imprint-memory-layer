"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Check, MessagesSquare, Plus, Send, ShieldAlert, Square, X, Zap } from "lucide-react";
import { toast } from "sonner";
import { Spinner } from "@/components/loaders";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  answerHostedPrompt, getHostedConversation, getHostedModels, getHostedOptions, getHostedSessions, sendHostedMessage, startHosted,
  stopHosted, type HostedEntry, type HostedList, type HostedModel, type HostedOptions, type HostedPrompt, type HostedSession,
} from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { EntryRow, rows } from "./conversation";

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
  starting: "Starting", working: "Working", waiting: "Waiting for you", stopping: "Stopping", ended: "Ended",
};
const STATE_TONE: Record<HostedSession["state"], string> = {
  starting: "bg-sky-500", working: "bg-emerald-500", waiting: "bg-amber-500", stopping: "bg-muted-foreground/60",
  ended: "bg-muted-foreground/30",
};
const ENDED_SHOWN = 3;

const where = (s: { distro: string | null }) => (s.distro ? `in WSL ${s.distro}` : "on this device");

/** Cursor sessions the person starts here and Imprint hosts over ACP
 * (ADR 0278): the New Cursor session form, the ones running, and their
 * conversation panel. They belong to the dashboard server, so a reload
 * finds them running. */
export function HostedSessions({ now }: { now: Date }) {
  const list = useCached<HostedList>("agents-hosted", getHostedSessions, { refreshInterval: LIST_MS, persist: false, global: true });
  const [starting, setStarting] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [stopping, setStopping] = useState<HostedSession | null>(null);
  const sessions = list.data?.sessions ?? [];
  const running = sessions.filter((s) => s.state !== "ended");
  const ended = sessions.filter((s) => s.state === "ended").slice(0, ENDED_SHOWN);
  const shown = [...running, ...ended];
  // A partial answer (an older server) shows no count rather than failing.
  const counted = typeof list.data?.max === "number" && typeof list.data?.running === "number";
  const full = counted && list.data!.running >= list.data!.max;
  return (
    <section aria-label="Hosted Cursor sessions" className="space-y-2" data-testid="hosted-sessions">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="text-sm font-semibold">Cursor sessions you started here</h2>
        {counted && (
          <span className={cn("text-xs text-muted-foreground tabular-nums", full && "text-amber-700 dark:text-amber-300")}>
            {list.data!.running} of {list.data!.max} running
          </span>
        )}
        <Button size="sm" className="ml-auto" onClick={() => setStarting(true)}><Plus aria-hidden /> New Cursor session</Button>
      </div>
      {shown.length > 0 && (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
          {shown.map((session) => (
            <li key={session.id} data-hosted={session.id} aria-label={`${session.title || session.project}, ${STATE_LABELS[session.state]}`}
              className={cn("flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3.5 py-2.5 text-sm", session.state === "ended" && "opacity-60")}>
              <span className={cn("size-2 shrink-0 rounded-full", STATE_TONE[session.state], session.state === "working" && "animate-pulse")} aria-hidden />
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{session.title || session.project}</p>
                <p className="truncate text-xs text-muted-foreground">
                  {session.label} · {session.project} {where(session)}{session.model ? ` · ${session.model}` : ""}
                  {session.mode !== "agent" ? ` · ${session.mode}` : ""}
                </p>
              </div>
              <span className="text-xs text-muted-foreground">{STATE_LABELS[session.state]}</span>
              {session.prompts.length > 0 && (
                <Badge variant="outline" className="border-rose-500/50 text-rose-700 dark:text-rose-300">Asks your permission</Badge>
              )}
              <div className="flex items-center gap-1">
                <Button variant="ghost" size="xs" onClick={() => setOpenId(session.id)}><MessagesSquare aria-hidden /> Open</Button>
                {session.state !== "ended" && session.state !== "stopping" && (
                  <Button variant="ghost" size="xs" className="text-destructive hover:text-destructive" onClick={() => setStopping(session)}>
                    <Square aria-hidden /> Stop
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      <NewHostedSession open={starting} onOpenChange={setStarting}
        onStarted={(session) => { setOpenId(session.id); void list.refresh(); }} />
      <StopHosted session={stopping} onOpenChange={(o) => { if (!o) setStopping(null); }} onStopped={() => void list.refresh()} />
      <Sheet open={!!openId} onOpenChange={(o) => { if (!o) setOpenId(null); }}>
        <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
          {openId && <HostedPanel key={openId} id={openId} now={now} onChanged={() => void list.refresh()} />}
        </SheetContent>
      </Sheet>
    </section>
  );
}

/** Ask before stopping: it ends Cursor and everything it started. */
function StopHosted({ session, onOpenChange, onStopped }: {
  session: HostedSession | null; onOpenChange: (open: boolean) => void; onStopped: () => void;
}) {
  return (
    <AlertDialog open={!!session} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Stop this Cursor session?</AlertDialogTitle>
          <AlertDialogDescription>
            Cursor and everything it started end now, its turn included. Its conversation stays in Imprint&apos;s record.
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

/** The start form: a project this device knows, optionally a model and a
 * mode, and the first message. Says when the cap is reached. */
function NewHostedSession({ open, onOpenChange, onStarted }: {
  open: boolean; onOpenChange: (open: boolean) => void; onStarted: (session: HostedSession) => void;
}) {
  const [options, setOptions] = useState<HostedOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [project, setProject] = useState<string | null>(null);
  const [models, setModels] = useState<{ project: string; list: HostedModel[] | null; error: string | null } | null>(null);
  const [model, setModel] = useState(DEFAULT_MODEL);
  const [mode, setMode] = useState("agent");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const textId = useId();

  useEffect(() => {
    if (!open) return;
    let alive = true;
    getHostedOptions()
      .then((answer) => {
        if (!alive) return;
        const found = { ...answer, projects: answer.projects ?? [], max: answer.max ?? 0, running: answer.running ?? 0,
          notice: answer.notice ?? "No sandbox: commands outside your allowlist ask you" };
        setOptions(found);
        setError(null);
        setProject((current) => current && found.projects.some((p) => p.project === current && p.available)
          ? current : found.projects.find((p) => p.available)?.project ?? null);
      })
      .catch((e) => { if (alive) setError(e instanceof Error ? e.message : String(e)); });
    return () => { alive = false; };
  }, [open]);

  useEffect(() => {
    if (!open || !project) return;
    let alive = true;
    getHostedModels(project)
      .then(({ models: list }) => { if (alive) setModels({ project, list, error: null }); })
      .catch((e) => { if (alive) setModels({ project, list: null, error: e instanceof Error ? e.message : String(e) }); });
    return () => { alive = false; };
  }, [open, project]);

  const chosen = options?.projects.find((p) => p.project === project) ?? null;
  const full = options ? options.running >= options.max : false;
  const modelsHere = models && models.project === project ? models : null;
  const modelItems = [{ value: DEFAULT_MODEL, label: "Cursor's default" },
    ...(modelsHere?.list ?? []).map((m) => ({ value: m.id, label: m.current ? `${m.name} (your default)` : m.name }))];

  async function start() {
    if (!project || !text.trim() || busy || full) return;
    setBusy(true);
    try {
      const { session } = await startHosted({ project, text, model: model === DEFAULT_MODEL ? null : model, mode });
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
          <DialogTitle>New Cursor session</DialogTitle>
          <DialogDescription>
            Imprint starts Cursor CLI in the project&apos;s folder and you talk to it here. It keeps running while this page is closed, until you
            stop it. It runs only here: a terminal cannot continue it.
          </DialogDescription>
        </DialogHeader>
        <form className="grid gap-3.5" aria-label="New Cursor session" onSubmit={(e) => { e.preventDefault(); void start(); }}>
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
              <div className="grid gap-1.5">
                <Label>Project</Label>
                {options.projects.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    No project has a folder on this device yet. Map one with <code>imprint workspace map &lt;project&gt; &lt;dir&gt;</code>.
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
                  <p className="truncate text-[11px] text-muted-foreground" title={chosen.reason ?? chosen.cwd}>
                    {chosen.reason ?? `Runs ${where(chosen)}, in ${chosen.cwd}`}
                  </p>
                )}
              </div>
              <div className="grid gap-3.5 sm:grid-cols-[minmax(0,1fr)_auto]">
                <div className="grid min-w-0 gap-1.5">
                  <Label>Model</Label>
                  <Select items={modelItems} value={model} onValueChange={(next) => setModel(next ? String(next) : DEFAULT_MODEL)}>
                    <SelectTrigger aria-label="Model" className="w-full min-w-0"><SelectValue className="truncate" /></SelectTrigger>
                    <SelectContent>{modelItems.map((m) => <SelectItem key={m.value} value={m.value}>{m.label}</SelectItem>)}</SelectContent>
                  </Select>
                  {project && !modelsHere && <p className="text-[11px] text-muted-foreground">Asking Cursor for its models…</p>}
                  {modelsHere?.error && <p className="text-[11px] text-muted-foreground">Its models could not be listed, so it uses its default: {modelsHere.error}</p>}
                </div>
                <div className="grid gap-1.5">
                  <Label>Mode</Label>
                  <ToggleGroup aria-label="Mode" size="sm" spacing={0} variant="outline" value={[mode]}
                    onValueChange={(v: string[]) => v[0] && setMode(v[0])}>
                    {MODES.map((m) => <ToggleGroupItem key={m.value} value={m.value}>{m.label}</ToggleGroupItem>)}
                  </ToggleGroup>
                </div>
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor={textId}>First message</Label>
                <Textarea id={textId} value={text} onChange={(e) => setText(e.target.value)} rows={4} maxLength={20000}
                  placeholder="What should it do?"
                  onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void start(); } }} />
              </div>
              <NoSandbox text={options.notice} />
            </>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={busy || !options || full || !project || !chosen?.available || !text.trim()}>
              {busy ? <Spinner /> : <Send aria-hidden />} Start
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function NoSandbox({ text }: { text: string }) {
  return (
    <p className="flex items-start gap-1.5 text-xs text-amber-800 dark:text-amber-200" data-testid="no-sandbox">
      <ShieldAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden /> {text}
    </p>
  );
}

/** A hosted session's conversation from Imprint's own record, its permission
 * requests, the messages waiting for its turn to end, and a message box. */
function HostedPanel({ id, now, onChanged }: { id: string; now: Date; onChanged: () => void }) {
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
      if (alive && state !== "ended") timer = setTimeout(poll, state === "waiting" ? QUIET_MS : BUSY_MS);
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
  const changed = () => { pinned.current = true; poke.current(); onChanged(); };
  return (
    <>
      <SheetHeader className="gap-1 border-b border-border pr-12">
        <SheetTitle className="flex min-w-0 items-center gap-2">
          {session && <span className={cn("size-2 shrink-0 rounded-full", STATE_TONE[session.state], session.state === "working" && "animate-pulse")} aria-hidden />}
          <span className="truncate">{session ? session.title || session.project : "Cursor session"}</span>
        </SheetTitle>
        <SheetDescription className="text-xs">
          {session ? `${session.label} · ${session.project} ${where(session)}${session.model ? ` · ${session.model}` : ""} · ${session.mode}. `
            : ""}Imprint&apos;s own record of this session; thinking is left out and secrets are redacted.
        </SheetDescription>
        {session && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="text-xs font-medium" data-testid="hosted-state">{STATE_LABELS[session.state]}</span>
            <NoSandbox text={session.notice} />
            {session.state !== "ended" && session.state !== "stopping" && (
              <Button variant="ghost" size="xs" className="ml-auto text-destructive hover:text-destructive" onClick={() => setStopping(session)}>
                <Square aria-hidden /> Stop session
              </Button>
            )}
          </div>
        )}
      </SheetHeader>
      <div ref={scroller} className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4" role="log"
        aria-label={`Conversation with ${session?.title || session?.project || "Cursor"}`}
        onScroll={(e) => {
          const box = e.currentTarget;
          pinned.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        }}>
        {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
        {!session && !error && <div className="flex justify-center py-8"><Spinner /></div>}
        {session?.state === "starting" && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground"><Spinner /> Starting Cursor in {session.project}…</p>
        )}
        {shown.map((row) => row.type === "entry"
          ? <EntryRow key={row.entry.id} entry={row.entry} result={row.result} client={session?.label ?? "Cursor CLI"} now={now} />
          : null)}
        {session && session.queue.length > 0 && (
          <ul className="grid gap-2" aria-label="Waiting to be sent">
            {session.queue.map((m) => (
              <li key={m.id} className="ml-6 grid gap-1 self-end rounded-xl border border-dashed border-primary/40 px-3 py-2 sm:ml-16">
                <p className="text-sm break-words whitespace-pre-wrap">{m.text}</p>
                <p className="text-[11px] text-muted-foreground">
                  {session.state === "starting" ? "Sent once Cursor has started" : "Waits for this turn to end"}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
      {session && session.prompts.length > 0 && (
        <section className="grid gap-3 border-t border-rose-500/40 bg-rose-500/5 p-3" aria-label="It asks you">
          <p className="text-xs font-medium text-rose-800 dark:text-rose-200">It asks your permission</p>
          {session.prompts.map((p) => <HostedPromptAnswer key={p.id} session={session.id} prompt={p} onAnswered={changed} />)}
        </section>
      )}
      {session && (session.state === "ended"
        ? <p className="border-t border-border p-3 text-xs text-muted-foreground">This session has ended. Start a new one from Live.</p>
        : <HostedComposer session={session} onSent={changed} />)}
      <StopHosted session={stopping} onOpenChange={(o) => { if (!o) setStopping(null); }} onStopped={changed} />
    </>
  );
}

/** Cursor's own choices for one request; this release offers Allow once and Reject. */
function HostedPromptAnswer({ session, prompt, onAnswered }: { session: string; prompt: HostedPrompt; onAnswered: () => void }) {
  const [busy, setBusy] = useState(false);
  async function answer(option: HostedPrompt["options"][number]) {
    setBusy(true);
    try {
      // The panel shows the answer in the conversation: no toast over its message box on a phone.
      await answerHostedPrompt(session, prompt.id, option.id);
      onAnswered();
    } catch (e) {
      toast.error("Not answered", { description: e instanceof Error ? e.message : String(e) });
      onAnswered();
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="grid gap-2" data-testid="hosted-prompt">
      <p className="text-sm break-words">
        <span className="font-mono font-medium">{prompt.title}</span>
        {prompt.description && <span className="text-muted-foreground"> · {prompt.description}</span>}
      </p>
      {prompt.preview && (
        <pre className="max-h-40 overflow-auto rounded-md bg-muted/70 px-2 py-1.5 font-mono text-xs break-words whitespace-pre-wrap">{prompt.preview}</pre>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        {prompt.options.map((option) => option.kind.startsWith("allow")
          ? <Button key={option.id} size="sm" disabled={busy} onClick={() => void answer(option)}><Check aria-hidden /> {option.name}</Button>
          : <Button key={option.id} size="sm" variant="ghost" className="text-destructive hover:text-destructive" disabled={busy}
            onClick={() => void answer(option)}><X aria-hidden /> {option.name}</Button>)}
      </div>
    </div>
  );
}

function HostedComposer({ session, onSent }: { session: HostedSession; onSent: () => void }) {
  const id = useId();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const working = session.state === "working";
  async function send(now: boolean) {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      // A waiting message shows in the panel until it goes.
      await sendHostedMessage(session.id, text, now);
      setText("");
      onSent();
    } catch (e) {
      toast.error("Not sent", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="grid gap-2 border-t border-border p-3" onSubmit={(e) => { e.preventDefault(); void send(false); }}>
      <label htmlFor={id} className="sr-only">Message to Cursor</label>
      <Textarea id={id} value={text} onChange={(e) => setText(e.target.value)} rows={2} maxLength={20000} placeholder="Message Cursor"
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
