"use client";

import { useState } from "react";
import { Check, ChevronLeft, ChevronRight, CircleAlert, Undo2, UserRound, Wrench } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Timestamp } from "@/components/timestamp";
import { changeMendDecision, getMendDecisions, type MendDecision, type MendDecisions } from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";

/** What each of Mend's decisions is called (ADRs 0491, 0496). */
export const DECISIONS: Record<string, string> = {
  settle_question: "Answered a question", hand_back: "Handed it back", correct_task: "Corrected the task",
  correct_blockers: "Changed its blockers", clear_block: "Took off the block", release_follow_up: "Let agents take it",
  settle_comments: "Settled comments", start_work: "Sent it to a work session",
};
/** How the person changed a decision (ADR 0497). */
const CHANGED: Record<string, string> = {
  answer: "You answered differently", kept: "You kept this answer", undo: "You undid this", take: "You took the task",
  follow_up: "You asked for a change",
};
const PAGE = 20;

/** Mend's one line on why an entry needs the person. */
export function WhyYou({ why, className }: { why: string; className?: string }) {
  return (
    <p className={cn("flex items-start gap-1.5 text-xs text-foreground", className)} data-testid="why-you">
      <Wrench aria-hidden className="mt-0.5 size-3 shrink-0 text-amber-600 dark:text-amber-400" />
      <span className="min-w-0 break-words"><span className="font-medium">Why you:</span> {why}</span>
    </p>
  );
}

/** What Mend settled for the person, newest first, a page at a time; the first page also says how many there are. */
export function useMendDecisions(offset = 0) {
  return useCached<MendDecisions>(`mend-decisions-${offset}`, () => getMendDecisions(offset, PAGE), { refreshInterval: 30_000, persist: false });
}

/** What the person may do about one decision now: the API says which ways are open (ADR 0497). */
function ChangeDecision({ entry, onDone, onClose }: { entry: MendDecision; onDone: () => void; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [typed, setTyped] = useState("");
  const { question, ways } = entry;

  async function change(body: Parameters<typeof changeMendDecision>[2], said: string) {
    setBusy(true);
    try {
      const { reopened, follow_up } = await changeMendDecision(entry.task, entry.id, body);
      toast.success(said, {
        description: follow_up ? `${follow_up} changes what was done.` : reopened ? `${entry.task} is in Ready again.` : "Whoever works on it is told.",
      });
      onDone();
    } catch (e) {
      toast.error("Not changed", { description: e instanceof Error ? e.message : String(e) });
      setBusy(false);
    }
  }
  const words = ways.includes("answer") ? "answer" : ways.includes("follow_up") ? "follow_up" : null;
  return (
    <form className="mt-2 grid gap-2 rounded-lg border border-border bg-background p-2.5 text-xs" aria-label={`Change what Mend decided on ${entry.task}`}
      onSubmit={(e) => {
        e.preventDefault();
        if (words && typed.trim()) void change({ how: words, text: typed.trim() }, words === "answer" ? "Answered" : "Task created");
      }}>
      <p className="text-muted-foreground">
        {words === "answer" ? "Give another answer. Work that has begun goes back to Ready, and finished work gets a new task."
          : words === "follow_up" ? "The work is done. Say what you want instead, and it becomes a new task."
          : entry.kept ? `${entry.kept}. You can still take the task yourself.`
          : ways.includes("undo") ? "Undo puts it back as it was. Either way, Mend leaves this to you from now on."
          : "The task becomes yours, and a session working on it stops."}
      </p>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="What to do instead">
        {ways.includes("answer") && question?.options.map((option, i) => i === question.picked ? null : (
          <Button key={option} type="button" size="xs" variant="outline" disabled={busy}
            onClick={() => void change({ how: "answer", option: i + 1 }, `Answered: ${option}`)}>{option}</Button>
        ))}
        {ways.includes("undo") && (
          <Button type="button" size="xs" variant="outline" disabled={busy} onClick={() => void change({ how: "undo" }, "Undone")}>
            <Undo2 aria-hidden />Undo it
          </Button>
        )}
        {ways.includes("take") && (
          <Button type="button" size="xs" variant="outline" disabled={busy} onClick={() => void change({ how: "take" }, `${entry.task} is yours`)}>
            <UserRound aria-hidden />Give me the task
          </Button>
        )}
        <Button type="button" size="xs" variant="ghost" disabled={busy} onClick={onClose}>Leave it</Button>
      </div>
      {words && (
        <div className="flex gap-1.5">
          <Input value={typed} onChange={(e) => setTyped(e.target.value)} maxLength={2000} className="h-7 text-xs"
            placeholder={words === "answer" ? "Or write your own answer" : "What you want instead"}
            aria-label={words === "answer" ? `Your own answer to: ${question?.text ?? entry.title}` : `What you want instead on ${entry.task}`} />
          <Button type="submit" size="xs" variant="outline" disabled={busy || !typed.trim()}>{words === "answer" ? "Answer" : "Create the task"}</Button>
        </div>
      )}
    </form>
  );
}

/** One decision: what Mend did, what that changed and why, and Change while the person still can. */
function DecisionItem({ entry, now, onOpen, onChanged }: {
  entry: MendDecision; now: Date; onOpen: (task: string) => void; onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const changed = entry.changed;
  return (
    <li className="px-3 py-2.5 text-sm" data-decision={entry.id}>
      <div className="flex items-start gap-2.5">
        <div className="min-w-0 flex-1 space-y-0.5">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <Badge variant="outline" className={cn("h-5 px-1.5 text-[11px]", changed && changed.how !== "kept" && "text-muted-foreground line-through")}>
              {DECISIONS[entry.decision] ?? entry.decision}
            </Badge>
            <button type="button" onClick={() => onOpen(entry.task)}
              className="min-w-0 rounded text-left font-medium underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50">
              <span className="mr-1.5 font-mono text-xs text-muted-foreground">{entry.task}</span>{entry.title}
            </button>
          </div>
          {entry.did && <p className="text-xs break-words">{entry.did}</p>}
          <p className="text-xs break-words text-muted-foreground">{entry.why}</p>
          {changed && (
            <p className="flex flex-wrap items-center gap-x-1 text-xs font-medium">
              <Check aria-hidden className="size-3" />{CHANGED[changed.how] ?? "You changed this"}{" "}
              <Timestamp seconds={changed.at} now={now} className="font-normal text-muted-foreground" />
              {changed.follow_up && (
                <button type="button" className="rounded font-mono underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50"
                  onClick={() => onOpen(changed.follow_up!)}>{changed.follow_up}</button>
              )}
            </p>
          )}
          {!changed && entry.ways.length === 0 && entry.kept && <p className="text-xs text-muted-foreground">{entry.kept}.</p>}
        </div>
        <Timestamp seconds={entry.at} now={now} className="mt-0.5 shrink-0 text-xs text-muted-foreground tabular-nums" />
        {entry.ways.length > 0 && (
          <Button size="xs" variant="outline" aria-expanded={open} aria-label={`Change: ${DECISIONS[entry.decision] ?? entry.decision}, ${entry.task}`}
            onClick={() => setOpen(!open)}>Change</Button>
        )}
      </div>
      {open && entry.ways.length > 0 && (
        <ChangeDecision entry={entry} onClose={() => setOpen(false)} onDone={() => { setOpen(false); onChanged(); }} />
      )}
    </li>
  );
}

/** The list of what Mend settled for the person, on any of their devices (ADR 0497). */
export function MendDecisionsList({ now, onOpen, onChanged }: {
  now: Date; onOpen: (task: string) => void;
  /** After a change here: the Needs-you list may have gained an entry. */
  onChanged?: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const page = useMendDecisions(offset);
  if (!page.data) {
    return page.error ? (
      <p role="alert" className="flex items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm">
        <CircleAlert aria-hidden className="size-4 shrink-0 text-destructive" />
        <span className="min-w-0 flex-1">What Mend settled could not be loaded. {page.error.message}</span>
        <Button variant="outline" size="xs" disabled={page.loading} onClick={() => void page.refresh()}>Retry</Button>
      </p>
    ) : <Skeleton className="h-40 w-full rounded-xl" />;
  }
  const { entries, total, next } = page.data;
  if (!total) {
    return (
      <Empty className="border border-dashed border-border py-8">
        <EmptyHeader>
          <EmptyMedia variant="icon"><Wrench aria-hidden /></EmptyMedia>
          <EmptyTitle>Mend has settled nothing yet.</EmptyTitle>
          <EmptyDescription>Each decision it makes for you shows here with its reason, and you can change it.</EmptyDescription>
        </EmptyHeader>
      </Empty>
    );
  }
  return (
    <div className="space-y-3">
      <ul className="divide-y divide-border overflow-hidden rounded-xl border bg-card" aria-label="What Mend settled for you">
        {entries.map((entry) => (
          <DecisionItem key={entry.id} entry={entry} now={now} onOpen={onOpen} onChanged={() => { void page.refresh(); onChanged?.(); }} />
        ))}
      </ul>
      {total > PAGE && (
        <nav aria-label="Pages of what Mend settled" className="flex items-center gap-1 text-xs text-muted-foreground">
          <Button variant="outline" size="icon-xs" aria-label="Previous page" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
            <ChevronLeft aria-hidden />
          </Button>
          <span className="min-w-24 text-center tabular-nums" aria-live="polite">{offset + 1}–{Math.min(total, offset + PAGE)} of {total}</span>
          <Button variant="outline" size="icon-xs" aria-label="Next page" disabled={next === null} onClick={() => setOffset(offset + PAGE)}>
            <ChevronRight aria-hidden />
          </Button>
        </nav>
      )}
    </div>
  );
}
