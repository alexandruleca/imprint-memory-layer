"use client";

import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Inbox, Search, X } from "lucide-react";
import { toast } from "sonner";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useNow } from "@/components/timestamp";
import { KINDS, NeedsYouError, NeedsYouItem, kindCounts, useNeedsYou } from "@/components/home/needs-you";
import type { NeedsYouRow } from "@/lib/api";
import { cn } from "@/lib/utils";
import { openTask } from "./live";
import { MendDecisionsList, useMendDecisions } from "./mend-settled";

/** Entries on one page of the tab. */
export const PAGE_SIZE = 10;
type Kind = NeedsYouRow["kind"];

/** The reason the address asks for (`?needs=comment`), from Home's or the Board's summary. */
function linkedKind(): Kind | null {
  const asked = new URLSearchParams(window.location.search).get("needs");
  return asked && asked in KINDS ? (asked as Kind) : null;
}

/** Keep the reason in the address, so a reload or a shared link shows the same list. */
function rememberKind(kind: Kind | null) {
  const url = new URL(window.location.href);
  if (kind) url.searchParams.set("needs", kind); else url.searchParams.delete("needs");
  window.history.replaceState(null, "", url);
}

/** What the tab shows: what waits for the person, what Mend looks at before it does, or what Mend settled (ADR 0497). */
const SHOWS = ["you", "looking", "settled"] as const;
type Show = (typeof SHOWS)[number];

function linkedShow(): Show {
  const asked = new URLSearchParams(window.location.search).get("show");
  return SHOWS.find((show) => show === asked) ?? "you";
}

function rememberShow(show: Show) {
  const url = new URL(window.location.href);
  if (show === "you") url.searchParams.delete("show"); else url.searchParams.set("show", show);
  window.history.replaceState(null, "", url);
}

/**
 * The Needs-you tab. Once Mend has a part in it, three lists behind one
 * switch: what needs the person, what Mend looks at first and what Mend
 * settled for them (ADR 0497); until then the first alone.
 */
export function NeedsYouView() {
  const list = useNeedsYou();
  const settled = useMendDecisions();
  const now = useNow(30_000);
  const [show, setShowState] = useState<Show>("you");
  useEffect(() => {
    const read = () => setShowState(linkedShow());
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const setShow = (next: Show) => { setShowState(next); rememberShow(next); };
  const total = settled.data?.total ?? 0;
  if (!list.ready || (!total && !list.looking.length && show === "you")) return <NeedsYouEntries list={list} />;
  const counts: Record<Show, number> = { you: list.entries.length, looking: list.looking.length, settled: total };
  return (
    <div className="space-y-3">
      <div className="mx-auto max-w-5xl px-4 sm:px-8">
        <div role="group" aria-label="What to show" className="inline-flex max-w-full flex-wrap rounded-lg border bg-muted/50 p-0.5">
          {SHOWS.map((name) => (
            <button key={name} type="button" aria-pressed={show === name} onClick={() => setShow(name)}
              className={cn("rounded-md px-2 py-1 text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 sm:px-3 sm:text-sm",
                show === name && "bg-background text-foreground shadow-sm")}>
              {SHOW_NAMES[name]} <span className="tabular-nums opacity-70">{counts[name]}</span>
            </button>
          ))}
        </div>
      </div>
      {show === "you" ? <NeedsYouEntries list={list} /> : (
        <div className="mx-auto max-w-5xl space-y-3 px-4 pb-10 sm:px-8">
          {show === "settled" ? <MendDecisionsList now={now} onOpen={openTask} onChanged={() => { void settled.refresh(); void list.refresh(); }} />
            : <Looking list={list} now={now} />}
        </div>
      )}
    </div>
  );
}

const SHOW_NAMES: Record<Show, string> = { you: "For you", looking: "Mend looks first", settled: "Settled by Mend" };
type List = ReturnType<typeof useNeedsYou>;

/** What Mend looks at before it waits for the person: theirs to settle at once all the same. */
function Looking({ list, now }: { list: List; now: Date }) {
  if (!list.looking.length) {
    return (
      <Empty className="border border-dashed border-border py-8">
        <EmptyHeader><EmptyTitle>Mend has nothing left to look at.</EmptyTitle></EmptyHeader>
      </Empty>
    );
  }
  return (
    <>
      <ul className="divide-y divide-border overflow-hidden rounded-xl border border-dashed bg-card" aria-label="What Mend looks at first">
        {list.looking.map((entry) => (
          <NeedsYouItem key={entry.key} entry={entry} here={list.here} now={now} showProject={false}
            onOpen={(task) => task && openTask(task)} onDismiss={(rows) => void list.dismiss(rows)} onPickup={(e) => void list.pickup(e)}
            onAnswered={() => void list.refresh()} />
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">
        Mend settles what it can and leaves you the rest with its reason. After a day without Mend, an entry counts as yours. You can
        settle any of them now.
      </p>
    </>
  );
}

/**
 * The whole Needs-you list (ADR 0248): entries grouped by
 * Task, filtered by reason, project and text, ten to a page, and a dismissal
 * of everything the filters show after the person confirms it.
 */
function NeedsYouEntries({ list }: { list: List }) {
  const { ready, entries, here, dismiss, pickup, refresh, error, retrying } = list;
  const now = useNow(30_000);
  const [kind, setKindState] = useState<Kind | null>(null);
  const [project, setProject] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [page, setPage] = useState(0);
  const [confirming, setConfirming] = useState(false);
  // The static page renders without the address; the browser then applies it.
  useEffect(() => {
    const read = () => { setKindState(linkedKind()); setPage(0); };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const setKind = (next: Kind | null) => { setKindState(next); rememberKind(next); setPage(0); };

  if (!ready && error) {
    return (
      <div className="mx-auto max-w-5xl px-4 sm:px-8">
        <NeedsYouError error={error} retrying={retrying} onRetry={() => void refresh()} />
      </div>
    );
  }
  if (!ready) {
    return (
      <div className="mx-auto max-w-5xl space-y-3 px-4 sm:px-8" aria-busy>
        <Skeleton className="h-8 w-96 max-w-full rounded-lg" />
        {[0, 1, 2].map((i) => <Skeleton key={i} className="h-14 w-full rounded-lg" />)}
      </div>
    );
  }

  const projects = [...new Set(entries.map((e) => e.project).filter((p): p is string => !!p))].sort();
  const needle = text.trim().toLowerCase();
  const inProject = entries.filter((e) => !project || e.project === project);
  const matching = inProject.filter((e) => !needle
    || [e.task ?? "", e.title, e.project ?? "", e.why ?? "", ...e.rows.map((r) => r.reason)].join(" ").toLowerCase().includes(needle));
  const counts = kindCounts(matching);
  // A filter on a reason keeps only that reason's rows of each entry, so "Dismiss all" takes only those.
  const shown = kind
    ? matching.filter((e) => e.kinds.includes(kind)).map((e) => {
      const rows = e.rows.filter((r) => r.kind === kind);
      return { ...e, rows, since: rows[0]?.since ?? e.since, kinds: [kind], why: rows.find((r) => r.mend?.why)?.mend?.why ?? null };
    })
    : matching;
  const pages = Math.max(1, Math.ceil(shown.length / PAGE_SIZE));
  const at = Math.min(page, pages - 1);
  const visible = shown.slice(at * PAGE_SIZE, (at + 1) * PAGE_SIZE);
  const filtered = !!kind || !!project || !!needle;
  const rowsShown = shown.flatMap((e) => e.rows);
  const clear = () => { setKind(null); setProject(null); setText(""); };

  if (entries.length === 0) {
    return (
      <div className="mx-auto max-w-5xl px-4 pb-10 sm:px-8">
        <Empty className="border border-border bg-card">
          <EmptyHeader>
            <EmptyMedia variant="icon"><Inbox aria-hidden /></EmptyMedia>
            <EmptyTitle>Nothing waits for you.</EmptyTitle>
            <EmptyDescription>
              Comments agents write to you, tasks assigned to you or waiting for your review or move, stale work and agents waiting for an
              answer show here until they are dealt with.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl space-y-3 px-4 pb-10 sm:px-8">
      <div className="flex flex-wrap items-center gap-2" role="toolbar" aria-label="Needs-you filters">
        <div role="group" aria-label="Reason" className="flex flex-wrap gap-1.5">
          <Button size="xs" variant={kind === null ? "secondary" : "outline"} aria-pressed={kind === null}
            className={cn(kind === null && "ring-2 ring-ring/40")} onClick={() => setKind(null)}>
            All <span className="tabular-nums">{matching.length}</span>
          </Button>
          {counts.map(({ kind: k, count }) => (
            <Button key={k} size="xs" variant={kind === k ? "secondary" : "outline"} aria-pressed={kind === k}
              className={cn(kind === k && "ring-2 ring-ring/40")} onClick={() => setKind(kind === k ? null : k)}>
              {KINDS[k].plural} <span className="tabular-nums">{count}</span>
            </Button>
          ))}
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <InputGroup className="w-56 max-w-full bg-card">
            <InputGroupAddon><Search aria-hidden /></InputGroupAddon>
            <InputGroupInput aria-label="Find in what needs you" placeholder="Find" value={text}
              onChange={(e) => { setText(e.target.value); setPage(0); }}
              onKeyDown={(e) => { if (e.key === "Escape" && text) { e.preventDefault(); setText(""); } }} />
            {text && <InputGroupAddon align="inline-end"><InputGroupButton size="icon-xs" aria-label="Clear the search" onClick={() => setText("")}><X aria-hidden /></InputGroupButton></InputGroupAddon>}
          </InputGroup>
          {projects.length > 1 && (
            <Select items={[{ value: "", label: "All projects" }, ...projects.map((p) => ({ value: p, label: p }))]} value={project ?? ""}
              onValueChange={(next) => { setProject(next ? String(next) : null); setPage(0); }}>
              <SelectTrigger size="sm" aria-label="Project" className={cn("max-w-48 text-xs", project && "border-primary/50")}><SelectValue className="truncate" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="">All projects</SelectItem>
                {projects.map((p) => <SelectItem key={p} value={p}>{p}</SelectItem>)}
              </SelectContent>
            </Select>
          )}
          {shown.length > 0 && (
            <Button variant="outline" size="sm" onClick={() => setConfirming(true)}>
              Dismiss {shown.length === 1 ? "it" : `all ${shown.length}`}
            </Button>
          )}
        </div>
      </div>

      {shown.length === 0 ? (
        <Empty className="border border-dashed border-border py-8">
          <EmptyHeader>
            <EmptyTitle>Nothing matches</EmptyTitle>
            <EmptyDescription>{entries.length} {entries.length === 1 ? "thing waits" : "things wait"} for you outside these filters.</EmptyDescription>
          </EmptyHeader>
          <EmptyContent><Button variant="outline" size="sm" onClick={clear}>Clear filters</Button></EmptyContent>
        </Empty>
      ) : (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border bg-card" aria-label="What needs you">
          {visible.map((entry) => (
            <NeedsYouItem key={entry.key} entry={entry} here={here} now={now} showProject={projects.length > 1 && !project}
              onOpen={(task) => task && openTask(task)} onDismiss={(rows) => void dismiss(rows)} onPickup={(e) => void pickup(e)}
              onAnswered={() => void refresh()} />
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        {shown.length > PAGE_SIZE && (
          <nav aria-label="Needs-you pages" className="flex items-center gap-1">
            <Button variant="outline" size="icon-xs" aria-label="Previous page" disabled={at === 0} onClick={() => setPage(at - 1)}>
              <ChevronLeft aria-hidden />
            </Button>
            <span className="min-w-24 text-center tabular-nums" aria-live="polite">
              {at * PAGE_SIZE + 1}–{Math.min(shown.length, (at + 1) * PAGE_SIZE)} of {shown.length}
            </span>
            <Button variant="outline" size="icon-xs" aria-label="Next page" disabled={at >= pages - 1} onClick={() => setPage(at + 1)}>
              <ChevronRight aria-hidden />
            </Button>
          </nav>
        )}
        <p className="min-w-0 flex-1">
          Those that block an agent come first, then the newest. Each stays until it is dealt with or you dismiss it: a dismissed comment
          is read, and anything else comes back only when its reason starts again. Nothing of a Done or Cancelled task waits. Ready for
          pickup hands a task back to agents and clears what it waits on you for.
          {filtered && <> <Button variant="link" size="sm" className="h-auto px-0 text-xs" onClick={clear}>Clear filters</Button></>}
        </p>
      </div>

      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Dismiss {shown.length === 1 ? "this entry" : `these ${shown.length} entries`}?</AlertDialogTitle>
            <AlertDialogDescription>
              {rowsShown.length === shown.length ? "" : `They hold ${rowsShown.length} reasons. `}
              {filtered ? "Only what the filters show is dismissed. " : ""}
              Comments are marked read; the rest come back only when their reason starts again, such as being assigned to you again.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep them</AlertDialogCancel>
            <AlertDialogAction onClick={() => {
              setConfirming(false);
              const count = shown.length;
              void dismiss(rowsShown).then((done) => { if (done) toast.success(`Dismissed ${count === 1 ? "1 entry" : `${count} entries`}`); });
              setPage(0);
            }}>Dismiss</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
