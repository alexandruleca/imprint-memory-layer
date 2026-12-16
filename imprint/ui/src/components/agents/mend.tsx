"use client";

import { useState } from "react";
import { ChevronDown, Undo2, Wrench } from "lucide-react";
import { toast } from "sonner";
import { Alert, AlertAction, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Skeleton } from "@/components/ui/skeleton";
import { Timestamp, useNow } from "@/components/timestamp";
import {
  getMendLog, mendTask, type BoardTask, type MendDigest, type MendFiled, type MendLogEntry, type MendLogPage,
} from "@/lib/api";
import { openAgentsTab } from "@/lib/agents-tab";
import { useCached } from "@/lib/use-cached";
import { useUiMode } from "@/lib/ui-mode";
import { cn } from "@/lib/utils";
import { clientName } from "./format";
import { LoadMore } from "./load-more";
import { TaskLink } from "./board/links";
import { STATUS_LABELS } from "./board/format";
import { openTask } from "./live";
import { DECISIONS } from "./mend-settled";

/** Mend log entries a page asks for. */
const PAGE = 20;
/** A diagnosis this long or longer folds behind "Show all". */
const FOLD_CHARS = 280;

/** The first page plus any older pages already loaded for one workspace. */
type MendLoaded = {
  workspace: string;
  device: string;
  total: number;
  entries: MendLogEntry[];
  next: number | null;
  olderLoaded: boolean;
};

/** A fresh first page over what is loaded: older pages stay, so a poll that
 * shifts the offset window never drops the former boundary row; new entries
 * join at the top (same idea as the Agents History list). */
function mergeMendHead(prev: MendLoaded, head: MendLogPage): MendLoaded {
  if (prev.workspace !== head.workspace || !prev.olderLoaded) {
    return {
      workspace: head.workspace, device: head.device, total: head.total,
      entries: head.entries, next: head.next, olderLoaded: false,
    };
  }
  const seen = new Set(head.entries.map((e) => e.id));
  const rest = prev.entries.filter((e) => !seen.has(e.id));
  return {
    workspace: head.workspace, device: head.device, total: head.total,
    entries: [...head.entries, ...rest], next: prev.next, olderLoaded: true,
  };
}

/** What each outcome of a mending or repair is called (ADRs 0311, 0315; repairs: ADR 0313; decisions: ADR 0491). */
const OUTCOMES: Record<string, { label: string; tone: string }> = {
  mended: { label: "Diagnosed", tone: "border-border text-muted-foreground" },
  failed: { label: "No diagnosis", tone: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300" },
  stopped: { label: "Stopped", tone: "border-border text-muted-foreground" },
  performed: { label: "Repair performed", tone: "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" },
  refused: { label: "Repair refused", tone: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300" },
};
/** What started a mending: a symptom's kind (ADR 0299), or the person (ADR 0314). */
const KINDS: Record<string, string> = {
  asked: "Asked by you", pass_over: "Passed over", failures: "Failed runs", switch_off: "Switched off",
  not_landed: "Not landed", deploy_conflicts: "Deploy conflicts", ci_failed: "CI failed on the base",
  pr_ci_failed: "Pull request checks failed", base_flake: "Same failure on several pull requests",
  base_moved_broke: "Broke when its base moved", release_due: "Waits for a release", waiting: "Waited for you",
};

const count = (n: number, one: string, many: string) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

function outcome(entry: Pick<MendLogEntry, "outcome" | "decision">) {
  if (entry.decision === "leave_with_person" && entry.outcome === "performed") return { ...OUTCOMES.mended, label: "Left with you" };
  if (entry.decision && entry.outcome === "performed") return { ...OUTCOMES.performed, label: "Decided for you" };
  if (entry.decision && entry.outcome === "refused") return { ...OUTCOMES.refused, label: "Decision refused" };
  return OUTCOMES[entry.outcome ?? ""] ?? { label: entry.outcome ?? "Running", tone: "border-border text-muted-foreground" };
}

/** Whether the person can ask for a mending of this Task: not a Feature (its Tasks are), not Cancelled. */
export function canMend(task: Pick<BoardTask, "kind" | "status">): boolean {
  return task.kind !== "feature" && task.status !== "cancelled";
}

/** "Mend this Task" (ADR 0314): a mending on this device now, saying what started or why not. */
export async function mendThisTask(id: string): Promise<boolean> {
  try {
    const { run } = await mendTask(id);
    toast.success(`Mending ${id} on this device`, {
      description: `${clientName(run.client)} reads a throwaway copy, comments its diagnosis on the task and writes it in the Mend log.`,
    });
    return true;
  } catch (e) {
    toast.error("Mending not started", { description: e instanceof Error ? e.message : String(e) });
    return false;
  }
}

/** Open the Agents page's Mend tab, in place when the page is already open. */
export function openMendLog() {
  if (window.location.pathname.replace(/\/$/, "") === "/agents") {
    openAgentsTab("mend");
  } else {
    window.location.assign("/agents/#mend");
  }
}

/** Open what Mend settled, on the Needs-you tab (ADR 0497). */
export function openSettled() {
  if (window.location.pathname.replace(/\/$/, "") === "/agents") {
    openAgentsTab("needs-you", (search) => search.set("show", "settled"));
  } else {
    window.location.assign("/agents/?show=settled#needs-you");
  }
}

function FiledTasks({ filed, onOpen }: { filed: MendFiled[]; onOpen: (id: string) => void }) {
  if (!filed.length) return null;
  return (
    <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
      <span>Filed</span>
      {filed.map((made) => (
        <span key={made.id} className="min-w-0 break-words">
          <TaskLink id={made.id} onOpen={onOpen} />
          {made.title && <span> {made.title}</span>}
          {made.status && <span> · {STATUS_LABELS[made.status] ?? made.status}</span>}
        </span>
      ))}
    </p>
  );
}

/** One entry of the Mend log: when, what started it, its Task, its outcome and diagnosis, what it filed. */
function MendEntry({ entry, now }: { entry: MendLogEntry; now: Date }) {
  const [open, setOpen] = useState(false);
  const shown = outcome(entry);
  const long = entry.diagnosis.length >= FOLD_CHARS;
  return (
    <li className="grid gap-1 px-3 py-2.5 text-sm" data-mend={entry.id}>
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <Badge variant="outline" className={cn("h-5 px-1.5 text-[11px]", shown.tone)}>{shown.label}</Badge>
        <span className="text-xs text-muted-foreground">{KINDS[entry.kind] ?? entry.kind}</span>
        {entry.task && (
          <span className="flex min-w-0 items-baseline gap-1.5">
            <TaskLink id={entry.task} onOpen={openTask} />
            {entry.title && <span className="min-w-0 truncate font-medium" title={entry.title}>{entry.title}</span>}
          </span>
        )}
        <Timestamp seconds={entry.at} now={now} className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums" />
      </div>
      <p className={cn("text-sm break-words whitespace-pre-wrap", long && !open && "line-clamp-3")}>{entry.diagnosis}</p>
      {long && (
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
          className="inline-flex w-fit items-center gap-0.5 rounded text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50">
          <ChevronDown aria-hidden className={cn("size-3 transition-transform", !open && "-rotate-90")} />
          {open ? "Show less" : "Show all"}
        </button>
      )}
      {entry.detail && entry.outcome !== "mended" && entry.detail !== entry.diagnosis && (
        <p className="text-xs break-words text-muted-foreground">{entry.detail}</p>
      )}
      {entry.live_holder && <p className="text-xs text-muted-foreground">Written to the session that holds the task.</p>}
      <FiledTasks filed={entry.filed} onOpen={openTask} />
    </li>
  );
}

/**
 * The Agents page's Mend tab (ADR 0315): this device's Mend log for the
 * workspace on show, newest first: each mending's diagnosis, each repair
 * Imprint performed or refused, each decision Mend made for the person, and
 * the tasks a mending filed. The newest
 * page refreshes by itself; older pages load as the list scrolls.
 */
export function MendLogView() {
  const first = useCached<MendLogPage>("mend-log", () => getMendLog(0, PAGE), { refreshInterval: 15_000, persist: false });
  // Merged window for the workspace on show: a poll replaces only the head.
  const [data, setData] = useState<MendLoaded | null>(null);
  const [mergedHead, setMergedHead] = useState<MendLogPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const now = useNow(30_000);

  // Each new first page merges into what is loaded (workspace change replaces it).
  if (first.data && mergedHead !== first.data) {
    const head = first.data;
    setMergedHead(head);
    setData((prev) => (prev ? mergeMendHead(prev, head) : {
      workspace: head.workspace, device: head.device, total: head.total,
      entries: head.entries, next: head.next, olderLoaded: false,
    }));
  }

  if (!data && !first.error) {
    return (
      <div className="px-4 sm:px-8" aria-busy>
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }
  if (!data) {
    return (
      <div className="px-4 sm:px-8">
        <Alert variant="destructive">
          <AlertDescription>The Mend log could not be read: {first.error!.message}</AlertDescription>
          <AlertAction><Button variant="outline" size="xs" onClick={() => void first.refresh()}>Retry</Button></AlertAction>
        </Alert>
      </div>
    );
  }

  const { entries, next: more, total, device } = data;

  async function loadOlder() {
    if (more === null || more === undefined || loading) return;
    setLoading(true);
    try {
      const got = await getMendLog(more, PAGE);
      setData((prev) => {
        if (!prev || prev.workspace !== got.workspace) {
          return {
            workspace: got.workspace, device: got.device, total: got.total,
            entries: got.entries, next: got.next, olderLoaded: false,
          };
        }
        const have = new Set(prev.entries.map((e) => e.id));
        return {
          ...prev, device: got.device, total: got.total,
          entries: [...prev.entries, ...got.entries.filter((e) => !have.has(e.id))],
          next: got.next, olderLoaded: true,
        };
      });
      setFailed(false);
    } catch (e) {
      setFailed(true);
      toast.error("Older entries could not be loaded", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setLoading(false);
    }
  }

  return (
    <section aria-labelledby="mend-log-title" className="space-y-3 px-4 sm:px-8">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <h2 id="mend-log-title" className="text-sm font-semibold">Mend log</h2>
        <span className="text-xs text-muted-foreground">
          {device ? `on ${device}` : "on this device"} · {count(total, "entry", "entries")}
        </span>
      </div>
      {entries.length === 0 ? (
        <Empty className="border border-dashed border-border">
          <EmptyHeader>
            <EmptyMedia variant="icon"><Wrench aria-hidden /></EmptyMedia>
            <EmptyTitle>No mendings on this device yet</EmptyTitle>
            <EmptyDescription>
              Mend diagnoses work the flow stopped moving. Switch Mend on in the Board&apos;s Dispatcher strip, or choose
              Mend this task in a task&apos;s menu.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : (
        <>
          <ul aria-label="Mend log" className="divide-y divide-border overflow-hidden rounded-xl bg-card ring-1 ring-foreground/10">
            {entries.map((entry) => <MendEntry key={entry.id} entry={entry} now={now} />)}
          </ul>
          <LoadMore hasMore={more !== null && more !== undefined} loading={loading} failed={failed} onLoad={() => void loadOlder()}
            label="Load older entries"
            status={more !== null && more !== undefined
              ? `Showing ${entries.length.toLocaleString()} of ${total.toLocaleString()}`
              : "That is every entry on this device."} />
        </>
      )}
    </section>
  );
}

/** A day's Mend digest in Needs you (ADR 0315): its first entries, the tasks Mend filed, and the way to the whole log. */
export function MendDigestLines({ digest, title, onOpenTask }: {
  digest: MendDigest; title: string; onOpenTask: (id: string) => void;
}) {
  // The Mend tab is the advanced dashboard's (ADR 0217): the simple one shows the digest alone.
  const { simple } = useUiMode();
  return (
    <div className="mt-1.5 grid gap-1">
      {!!digest.decisions?.length && (
        <ul aria-label={`${title}: decided for you`} className="grid gap-1 border-l-2 border-emerald-500/50 pl-2.5">
          {digest.decisions.map((made) => (
            <li key={`${made.task}-${made.at}`} className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 text-xs text-muted-foreground">
              <span className="shrink-0 font-medium text-foreground">{DECISIONS[made.decision] ?? made.decision}</span>
              {made.task && <TaskLink id={made.task} onOpen={onOpenTask} />}
              {made.title && <span className="min-w-0 break-words text-foreground/80">{made.title}</span>}
              {made.why && <span className="w-full min-w-0 break-words">{made.why}</span>}
            </li>
          ))}
        </ul>
      )}
      <ul aria-label={title} className="grid gap-1 border-l border-border pl-2.5">
        {digest.entries.map((entry) => (
          <li key={entry.id} className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 text-xs text-muted-foreground">
            <span className="shrink-0 tabular-nums">
              {new Date(entry.at * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}
            </span>
            <span className="shrink-0 font-medium text-foreground/80">{outcome(entry).label}</span>
            {entry.task && <TaskLink id={entry.task} onOpen={onOpenTask} />}
            <span className="min-w-0 break-words">{entry.diagnosis}</span>
          </li>
        ))}
      </ul>
      {digest.more > 0 && <p className="pl-2.5 text-xs text-muted-foreground">and {count(digest.more, "more entry", "more entries")}</p>}
      <FiledTasks filed={digest.filed} onOpen={onOpenTask} />
      <div className="-ml-2 flex flex-wrap">
        {!!digest.decisions?.length && <Button variant="ghost" size="xs" onClick={openSettled}><Undo2 aria-hidden /> See or change its decisions</Button>}
        {!simple && <Button variant="ghost" size="xs" onClick={openMendLog}><Wrench aria-hidden /> Open the Mend log</Button>}
      </div>
    </div>
  );
}
