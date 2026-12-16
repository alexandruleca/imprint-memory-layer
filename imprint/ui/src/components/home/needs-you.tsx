"use client";

import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";
import { toast } from "sonner";
import { ArrowRight, Bot, ChevronDown, CircleAlert, CircleHelp, Clock, ExternalLink, Eye, FolderCheck, Forward, GitMerge, Hand, MessageSquare, MessagesSquare, RotateCw, UserRound, Wrench, X, type LucideIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Timestamp } from "@/components/timestamp";
import { useNow } from "@/components/home/activity";
import { dismissNeedsYou, dismissNeedsYouRows, getNeedsYou, readyForPickup, type NeedsYouList, type NeedsYouRow } from "@/lib/api";
import { PromptAnswer } from "@/components/agents/prompt-answer";
import { QuestionAnswer } from "@/components/agents/question-answer";
import { WorkspaceApproval } from "@/components/agents/workspace-approval";
import { MendDigestLines, openMendLog } from "@/components/agents/mend";
import { WhyYou } from "@/components/agents/mend-settled";
import { useUiMode } from "@/lib/ui-mode";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";

const FOLD_KEY = "imprint.board.needs-you-folded";
// The Board list's fold, kept in this browser, and in memory when storage is unavailable.
const foldListeners = new Set<() => void>();
let foldedInMemory = false;
function readFolded(): boolean {
  try { return window.localStorage.getItem(FOLD_KEY) === "1"; } catch { return foldedInMemory; }
}
function subscribeFolded(notify: () => void) {
  foldListeners.add(notify);
  return () => { foldListeners.delete(notify); };
}
function writeFolded(next: boolean) {
  foldedInMemory = next;
  try { window.localStorage.setItem(FOLD_KEY, next ? "1" : "0"); } catch { /* kept in memory */ }
  foldListeners.forEach((notify) => notify());
}

type Kind = NeedsYouRow["kind"];
/** Each reason: its icon, what one row of it is, and the filter's name for them, in the order the filters show. */
export const KINDS: Record<Kind, { icon: LucideIcon; label: string; plural: string }> = {
  answer: { icon: CircleHelp, label: "Waiting for your answer", plural: "Answers" },
  question: { icon: MessagesSquare, label: "Question for you", plural: "Questions" },
  workspace: { icon: FolderCheck, label: "Workspace to approve", plural: "Workspaces" },
  comment: { icon: MessageSquare, label: "Comment for you", plural: "Comments" },
  assigned: { icon: UserRound, label: "Assigned to you", plural: "Assigned" },
  review: { icon: Eye, label: "To review", plural: "To review" },
  fed: { icon: Hand, label: "Waiting for your move", plural: "Your move" },
  stale: { icon: Clock, label: "Stale", plural: "Stale" },
  blocker: { icon: Hand, label: "Waiting for a blocker to land", plural: "Blockers" },
  blocker_cycle: { icon: CircleAlert, label: "Blocker cycle", plural: "Blocker cycles" },
  merge: { icon: GitMerge, label: "Ready to merge", plural: "To merge" },
  landing: { icon: GitMerge, label: "Waiting to land", plural: "Waiting to land" },
  symptom: { icon: Bot, label: "Symptom", plural: "Symptoms" },
  digest: { icon: Wrench, label: "Mend digest", plural: "Mend digests" },
  dispatcher: { icon: Bot, label: "Dispatcher", plural: "Dispatcher" },
};
export const KIND_ORDER = Object.keys(KINDS) as Kind[];

/** One Task's rows together (or one row without a Task), newest first (ADR 0248). */
export type NeedsYouEntry = {
  key: string; task: string | null; title: string; workspace: string; project: string | null;
  rows: NeedsYouRow[]; since: number | null; kinds: Kind[];
  /** Mend looks at every one of its rows first, so it does not count as waiting yet (ADR 0497). */
  looking: boolean;
  /** One line on why it needs the person, from Mend or the boundary it keeps. */
  why: string | null;
};

/** The rows grouped by Task, so a Task with three comments and an assignment
 * is one entry. Agents waiting for an answer come first, as they are blocked;
 * then the newest. */
export function groupNeedsYou(rows: NeedsYouRow[]): NeedsYouEntry[] {
  const byKey = new Map<string, NeedsYouRow[]>();
  for (const row of rows) {
    const key = `${row.workspace}\u0000${row.task ?? row.id}`;
    byKey.set(key, [...(byKey.get(key) ?? []), row]);
  }
  const entries = [...byKey.entries()].map(([key, list]): NeedsYouEntry => {
    const sorted = [...list].sort((a, b) => (b.since ?? 0) - (a.since ?? 0));
    const first = sorted[0];
    return {
      key, task: first.task, title: first.title, workspace: first.workspace,
      project: sorted.find((r) => r.project)?.project ?? null, rows: sorted, since: first.since,
      kinds: KIND_ORDER.filter((k) => sorted.some((r) => r.kind === k)),
      looking: sorted.every((r) => r.mend?.state === "looking"), why: sorted.find((r) => r.mend?.why)?.mend?.why ?? null,
    };
  });
  // An agent waiting for an answer is blocked now; a Task's Question holds its work (ADR 0256).
  // Waiting-to-land entries older than a day come next (ADR 0288).
  const blocked = (e: NeedsYouEntry) => (
    e.kinds.includes("answer") ? 0
      : e.kinds.includes("question") ? 1
        : e.rows.some((r) => r.kind === "landing" && r.escalated) ? 2
          : 3
  );
  return entries.sort((a, b) => blocked(a) - blocked(b) || (b.since ?? 0) - (a.since ?? 0));
}

/** The reasons Ready for pickup ends (ADR 0266); a Task in Review that no device reviews still waits. */
const PICKUP_CLEARS: Kind[] = ["comment", "assigned", "fed", "stale"];
/** Whether an entry can be handed back to agents from the list: a Task of the workspace on show, waiting for a reason pickup ends. */
export function canPickUp(entry: NeedsYouEntry, here: string | null): boolean {
  return !!entry.task && (!here || entry.workspace === here) && entry.kinds.some((k) => PICKUP_CLEARS.includes(k));
}

/** Open a Task where the person works on it: the desktop app's Agents window, else the Board on this page. */
export function useOpenTask() {
  const router = useRouter();
  return (id: string | null) => {
    if (!id) { router.push("/agents/#board"); return; }
    if (window.electronAPI?.openAgents) window.electronAPI.openAgents(id);
    else router.push(`/agents/?task=${encodeURIComponent(id)}#board`);
  };
}

/**
 * The Needs-you list (ADR 0241), shared by Home, the Board and the Agents
 * page's tab, which each read the same cached answer: its rows without those
 * the person just dismissed, grouped into entries, and a dismissal of one
 * entry or many through one call, whatever workspaces they belong to (ADR 0248).
 * `entries` wait for the person; `looking` are those Mend looks at first (ADR 0497).
 */
export function useNeedsYou() {
  const { board } = useUiMode();
  // A failed or slow answer is tried again at the list's own pace, not every few seconds.
  const list = useCached<NeedsYouList>("tasks-needs-you", () => getNeedsYou(),
    { refreshInterval: 15_000, retryMs: 15_000, persist: false });
  const [gone, setGone] = useState<Set<string>>(new Set());
  // An older API answers without the list: nothing to show.
  const ready = !!list.data && Array.isArray(list.data.rows);
  const rows = ready ? list.data!.rows.filter((row) => !gone.has(row.id) && (board || row.kind === "answer" || row.kind === "workspace")) : [];

  /** Dismiss rows in one call; true once every one is dismissed, false when the call failed and they are back. */
  async function dismiss(dropped: NeedsYouRow[]): Promise<boolean> {
    if (!dropped.length) return false;
    const ids = dropped.map((row) => row.id);
    setGone((before) => new Set([...before, ...ids]));
    try {
      await (dropped.length === 1 ? dismissNeedsYou(dropped[0]) : dismissNeedsYouRows(dropped));
      void list.refresh();
      return true;
    } catch (e) {
      setGone((before) => { const after = new Set(before); ids.forEach((id) => after.delete(id)); return after; });
      toast.error("Not dismissed", { description: e instanceof Error ? e.message : String(e) });
      return false;
    }
  }

  /** Ready for pickup (ADR 0266): the Task goes back to agents, and what it waited for the person for ends. */
  async function pickup(entry: NeedsYouEntry) {
    if (!entry.task) return;
    const ids = entry.rows.filter((row) => PICKUP_CLEARS.includes(row.kind)).map((row) => row.id);
    setGone((before) => new Set([...before, ...ids]));
    try {
      const { task } = await readyForPickup(entry.task);
      toast.success(`${task.id} is ready for pickup`, {
        description: task.status === "review" ? "It stays in Review for an agent to review." : "Agents can take it again.",
      });
      void list.refresh();
    } catch (e) {
      setGone((before) => { const after = new Set(before); ids.forEach((id) => after.delete(id)); return after; });
      toast.error("Not handed back", { description: e instanceof Error ? e.message : String(e) });
    }
  }

  const grouped = groupNeedsYou(rows);
  return {
    ready, rows, entries: grouped.filter((e) => !e.looking), looking: grouped.filter((e) => e.looking), here: list.data?.workspace ?? null, dismiss, pickup, refresh: list.refresh,
    // Why there is nothing to show yet, and whether a new request is on its way.
    error: ready ? undefined : list.error, retrying: list.loading,
  };
}

/** The list could not be read: what went wrong, and a way to try again now. */
export function NeedsYouError({ error, retrying, onRetry, className }: {
  error: Error; retrying: boolean; onRetry: () => void; className?: string;
}) {
  return (
    <div role="alert" className={cn("flex flex-wrap items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm", className)}>
      <CircleAlert aria-hidden className="size-4 shrink-0 text-destructive" />
      <span className="min-w-0 flex-1">
        <span className="font-medium">Needs you could not be loaded.</span>{" "}
        <span className="text-muted-foreground">{error.message}</span>
      </span>
      <Button variant="outline" size="xs" disabled={retrying} onClick={onRetry}>
        <RotateCw aria-hidden className={cn("size-3", retrying && "animate-spin")} />
        {retrying ? "Retrying" : "Retry"}
      </Button>
    </div>
  );
}

/** How many entries hold each reason, for the filters and the preview's summary. */
export function kindCounts(entries: NeedsYouEntry[]): { kind: Kind; count: number }[] {
  return KIND_ORDER.map((kind) => ({ kind, count: entries.filter((e) => e.kinds.includes(kind)).length })).filter((k) => k.count > 0);
}

/** One entry: its Task, its newest reason, the others behind "+N more", one dismissal for all of them, and Ready for pickup. */
export function NeedsYouItem({ entry, here, now, showProject, dense = false, onOpen, onDismiss, onPickup, onAnswered }: {
  entry: NeedsYouEntry; here: string | null; now: Date; showProject: boolean;
  /** One line, its reason cut short after the title: the previews on Home and the Board. */
  dense?: boolean;
  onOpen: (task: string | null) => void; onDismiss: (rows: NeedsYouRow[]) => void;
  /** Hand the Task back to agents (ADR 0266); without it the entry offers no pickup. */
  onPickup?: (entry: NeedsYouEntry) => void;
  /** After a prompt is answered here (ADR 0249). */
  onAnswered?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [first, ...rest] = entry.rows;
  const kind = KINDS[first.kind] ?? KINDS.assigned;
  const Icon = kind.icon;
  const elsewhere = !!entry.workspace && !!here && entry.workspace !== here;
  const count = entry.rows.length;
  // An agent's prompt is answered in the entry itself, in the previews too: it blocks the agent (ADR 0249).
  const prompt = entry.rows.find((row) => row.prompt)?.prompt;
  // A Task's Question is answered in the entry too, so its work can go on (ADR 0256).
  const question = entry.rows.find((row) => row.question);
  // A day's Mend digest is read in the entry; its title opens the Mend log where there is one (ADR 0315).
  const digest = entry.rows.find((row) => row.digest)?.digest;
  // An agent's request to approve a project folder for a workspace is answered in the entry (ADR 0386).
  const approval = entry.rows.find((row) => row.approval)?.approval;
  const { simple } = useUiMode();
  const openEntry = () => (digest && !simple ? openMendLog() : onOpen(entry.task));
  return (
    <li className={cn("flex items-start gap-2.5 px-3 text-sm", dense ? "py-1.5" : "py-2.5")} data-entry={entry.task ?? first.id}>
      <Icon aria-label={kind.label} className={cn("mt-0.5 size-4 shrink-0 text-muted-foreground", first.kind === "answer" && "text-rose-600 dark:text-rose-400")} />
      <div className="min-w-0 flex-1">
        <div className={cn("flex min-w-0 items-baseline gap-x-2 gap-y-0.5", dense ? "flex-nowrap" : "flex-wrap")}>
          {elsewhere || approval ? (
            <span className={cn("min-w-0 font-medium", dense && approval && "max-w-[60%] shrink-0 truncate")}>
              {entry.task && <span className="font-mono text-xs">{entry.task} </span>}{entry.title}{" "}
              {elsewhere && <span className="text-xs font-normal text-muted-foreground">(workspace {entry.workspace})</span>}
            </span>
          ) : (
            <button type="button" onClick={openEntry}
              className={cn("min-w-0 rounded text-left font-medium underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50",
                dense && "max-w-[60%] shrink-0 truncate")}>
              {entry.task && <span className="mr-1.5 font-mono text-xs text-muted-foreground">{entry.task}</span>}{entry.title}
            </button>
          )}
          {showProject && entry.project && (
            <Badge variant="outline" className="h-4 shrink-0 px-1.5 text-[10px] font-normal text-muted-foreground">{entry.project}</Badge>
          )}
          {dense && (
            <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground" title={entry.why ? `${first.reason} ${entry.why}` : first.reason}>
              {entry.why ?? first.reason}
            </span>
          )}
        </div>
        {!dense && <p className="line-clamp-2 text-xs break-words text-muted-foreground">{first.reason}</p>}
        {/* A Question's own line says already that only the person answers its category. */}
        {!dense && entry.why && !(question?.mend?.state === "yours" && !elsewhere) && <WhyYou why={entry.why} className="mt-0.5" />}
        {entry.rows.some((row) => row.links?.length) && (
          <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs">
            {entry.rows.flatMap((row) => row.links ?? []).map((link) => (
              <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded text-primary underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50">
                <ExternalLink aria-hidden className="size-3" />{link.label}
              </a>
            ))}
          </p>
        )}
        {digest && !dense && (
          <MendDigestLines digest={digest} title={entry.title} onOpenTask={(id) => onOpen(id)} />
        )}
        {prompt && !elsewhere && <PromptAnswer key={prompt.id} prompt={prompt} onAnswered={onAnswered} className="mt-2" />}
        {approval && <WorkspaceApproval key={approval.id} request={approval} onAnswered={onAnswered} className="mt-2" />}
        {question?.question && question.task && !elsewhere && (
          <QuestionAnswer key={question.question.id} task={question.task} workspace={question.workspace} question={question.question}
            now={now} onAnswered={onAnswered} className="mt-2" />
        )}
        {rest.length > 0 && (
          <>
            <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
              className={cn("inline-flex items-center gap-0.5 rounded text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50",
                !dense && "mt-0.5")}>
              <ChevronDown aria-hidden className={cn("size-3 transition-transform", !open && "-rotate-90")} />
              {open ? "Show less" : `${rest.length} more`}
            </button>
            {open && (
              <ul className="mt-1 grid gap-1 border-l border-border pl-2.5" aria-label={`More for ${entry.task ?? entry.title}`}>
                {rest.map((row) => {
                  const RowIcon = (KINDS[row.kind] ?? KINDS.assigned).icon;
                  return (
                    <li key={row.id} className="flex items-start gap-1.5 text-xs text-muted-foreground">
                      <RowIcon aria-label={(KINDS[row.kind] ?? KINDS.assigned).label} className="mt-0.5 size-3 shrink-0" />
                      <span className="min-w-0 flex-1 break-words">{row.reason}</span>
                      {row.since !== null && <Timestamp seconds={row.since} now={now} className="shrink-0 tabular-nums" />}
                      <Button variant="ghost" size="icon-xs" className="-my-0.5 size-5" aria-label={`Dismiss this one: ${row.reason.slice(0, 60)}`}
                        title="Dismiss this one" onClick={() => onDismiss([row])}><X aria-hidden /></Button>
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}
      </div>
      {entry.since !== null && <Timestamp seconds={entry.since} now={now} className="mt-0.5 shrink-0 text-xs text-muted-foreground tabular-nums" />}
      {onPickup && canPickUp(entry, here) && (
        <Button variant="ghost" size="icon-xs" aria-label={`Ready for pickup: ${entry.title}`}
          title="Ready for pickup: hand it back to agents and clear what it waits on you for" onClick={() => onPickup(entry)}>
          <Forward aria-hidden />
        </Button>
      )}
      <Button variant="ghost" size="icon-xs" aria-label={count > 1 ? `Dismiss all ${count}: ${entry.title}` : `Dismiss: ${entry.title}`}
        title={count > 1 ? `Dismiss all ${count}` : "Dismiss"} onClick={() => onDismiss(entry.rows)}>
        <X aria-hidden />
      </Button>
    </li>
  );
}

/**
 * What waits for the person, at a glance (ADRs 0241, 0248): how many
 * entries of each reason, the first few, and the way to the whole list on
 * the Agents page's Needs-you tab. Each entry is one Task's reasons: comments
 * written to the person, tasks assigned to them or waiting for their review
 * or move, stale work left elsewhere, Dispatcher Symptoms (including automatic switch-offs),
 * agents waiting for an answer, and Questions agents asked on Tasks (ADR 0256). An entry leaves when its reasons end,
 * or when the person dismisses it.
 */
export function NeedsYou({ className, onOpen, onSeeAll, foldable = false, limit = 5 }: {
  className?: string;
  /** Open a Task in place, as the Board does in its drawer; else on the Board page or the Agents window. */
  onOpen?: (task: string) => void;
  /** Show the whole list, filtered to one reason or not; else the Agents page's tab. */
  onSeeAll?: (kind?: Kind) => void;
  /** The Board's list folds away, remembered in this browser (ADR 0241). */
  foldable?: boolean;
  /** How many entries show here. */
  limit?: number;
}) {
  const { ready, entries, looking, here, dismiss, pickup, refresh, error, retrying } = useNeedsYou();
  const navigate = useOpenTask();
  const router = useRouter();
  const openTask = (id: string | null) => (id && onOpen ? onOpen(id) : navigate(id));
  const seeAll = (kind?: Kind) => (onSeeAll ? onSeeAll(kind)
    : router.push(`/agents/${kind ? `?needs=${kind}` : ""}#needs-you`));
  const now = new Date(useNow(30_000));
  const folded = useSyncExternalStore(subscribeFolded, () => foldable && readFolded(), () => false);
  if (!ready) {
    if (!error) return null;
    return (
      <Card className={cn("gap-3", className)} size="sm" data-tour="home-needs-you" aria-labelledby="needs-you-title">
        <CardHeader><CardTitle className="text-sm"><h2 id="needs-you-title">Needs you</h2></CardTitle></CardHeader>
        <CardContent><NeedsYouError error={error} retrying={retrying} onRetry={() => void refresh()} /></CardContent>
      </Card>
    );
  }
  const shown = entries.slice(0, limit);
  const counts = kindCounts(entries);
  const projects = new Set(entries.map((e) => e.project).filter(Boolean));
  const title = `Needs you${entries.length > 0 ? ` (${entries.length})` : ""}`;

  return (
    <Card className={cn("gap-3", className)} size="sm" data-tour="home-needs-you" aria-labelledby="needs-you-title">
      <CardHeader>
        <CardTitle className="text-sm">
          {foldable ? (
            <h2 id="needs-you-title">
              <Button variant="ghost" size="sm" className="-ml-2 h-auto gap-1 px-2 py-0.5 text-sm font-semibold" aria-expanded={!folded}
                onClick={() => writeFolded(!folded)}>
                <ChevronDown aria-hidden className={cn("size-4 transition-transform", folded && "-rotate-90")} />
                {title}
              </Button>
            </h2>
          ) : <h2 id="needs-you-title">{title}</h2>}
        </CardTitle>
        {entries.length > 0 && (
          <CardDescription>
            <ul className="flex flex-wrap gap-1.5" aria-label="Needs you by reason">
              {counts.map(({ kind, count }) => (
                <li key={kind}>
                  <Button variant="outline" size="xs" className="h-6 gap-1 font-normal" onClick={() => seeAll(kind)}
                    aria-label={`${count} ${KINDS[kind].plural.toLowerCase()}: show them all`}>
                    <span className="font-semibold tabular-nums">{count}</span> {KINDS[kind].plural.toLowerCase()}
                  </Button>
                </li>
              ))}
            </ul>
          </CardDescription>
        )}
        {entries.length > limit && (
          <CardAction>
            <Button variant="ghost" size="sm" className="h-7 gap-1 text-xs" onClick={() => seeAll()}>
              See all {entries.length} <ArrowRight aria-hidden />
            </Button>
          </CardAction>
        )}
      </CardHeader>
      {!folded && (
        <CardContent>
          {entries.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing waits for you.</p>
          ) : (
            <ul className="divide-y divide-border overflow-hidden rounded-lg border bg-card" aria-label="What needs you">
              {shown.map((entry) => (
                <NeedsYouItem key={entry.key} entry={entry} here={here} now={now} showProject={projects.size > 1} dense
                  onOpen={openTask} onDismiss={(rows) => void dismiss(rows)} onPickup={(e) => void pickup(e)}
                  onAnswered={() => void refresh()} />
              ))}
            </ul>
          )}
          {looking.length > 0 && (
            <p className="mt-2 text-xs text-muted-foreground">
              Mend looks at {looking.length === 1 ? "1 more thing" : `${looking.length} more things`} before {looking.length === 1 ? "it reaches" : "they reach"} you.
            </p>
          )}
        </CardContent>
      )}
    </Card>
  );
}
