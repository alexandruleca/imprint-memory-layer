"use client";
// PROTOTYPE (T-t2tb5), throwaway: three layouts of Needs you once Mend decides. ?variant=A|B|C
import { useState, type ReactNode } from "react";
import { ChevronDown, CircleHelp, Clock, Forward, MessageSquare, Search, Undo2, UserRound, Wrench, X, GitMerge, Hand, type LucideIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { cn } from "@/lib/utils";

type Left = { id: string; title: string; icon: LucideIcon; kind: string; reason: string; why: string; ago: string; options?: string[]; pick?: string; pickup?: boolean };
const LEFT: Left[] = [
  { id: "T-4c8re", title: "Relay accounts: sign in from a visitor's browser", icon: CircleHelp, kind: "Question", ago: "38 min ago",
    reason: "May the relay keep a visitor's address for 30 days to slow down password guessing?",
    why: "It is a security question: only you answer those.", options: ["Keep it 30 days", "Keep it 24 hours", "Keep nothing"], pick: "Keep it 24 hours" },
  { id: "T-xm481", title: "Feature branches 10: prove it end to end on a throwaway repository", icon: UserRound, kind: "Assigned", ago: "2 h ago",
    reason: "Waits for the Dispatcher to be switched on in the workspace feature-trial.",
    why: "The trial spends real agent usage, and only you switch roles on.", pickup: true },
  { id: "T-ps0py", title: "Notes and dictation: Echo's own voice", icon: MessageSquare, kind: "Comment", ago: "5 h ago",
    reason: "Runemark-2 wrote to you: the 40-line script is ready to record.",
    why: "Only you can record your voice.", pickup: true },
  { id: "T-7wq2d", title: "Release v0.79.0", icon: GitMerge, kind: "To merge", ago: "7 h ago",
    reason: "Pull request 412 into main passed its checks.",
    why: "It merges into the default branch, which stays your decision." },
];
const LOOKING: { id: string; title: string; icon: LucideIcon; reason: string; ago: string }[] = [
  { id: "T-ngmpw", title: "Artifacts 2.9: teach agents decks and canvases", icon: MessageSquare, reason: "Runemark-2 wrote to you: which of the two decks should the site show?", ago: "4 min ago" },
  { id: "T-svbq0", title: "Board replies repeat the whole Task", icon: Hand, reason: "A follow-up of a follow-up waits for your move.", ago: "6 min ago" },
  { id: "T-g8f1n", title: "Grok forgets its folder after a restart", icon: Clock, reason: "Stale: its work is on bedrock.", ago: "9 min ago" },
];
type Done = { id: string; title: string; did: string; why: string; changed: string; ago: string; day: string; changedBack?: boolean };
const DONE: Done[] = [
  { id: "T-59vka", title: "Show a canvas on the Artifacts page", did: "Answered a question", changed: "Where does the list of screens go? → Beside the board", why: "You chose the same layout for the deck viewer on 14 December.", ago: "21 min ago", day: "Today" },
  { id: "T-35t0p", title: "Learn Cursor's agent transcripts", did: "Sent it to a work session", changed: "Ready, with 3 steps for the worker", why: "The review found one failing test and says how to fix it.", ago: "1 h ago", day: "Today" },
  { id: "T-mefdy", title: "Keep a shared link when its Artifact moves", did: "Removed a blocker", changed: "No longer waits on T-byg45", why: "T-byg45 was squashed into dev as 41c9e02, so its link was out of date.", ago: "2 h ago", day: "Today" },
  { id: "T-arrw6", title: "Windows setup asks twice for the model", did: "Corrected the task", changed: "One acceptance criterion now names the installer, not the old script", why: "The script was removed in v0.76.0; nobody could meet the criterion.", ago: "3 h ago", day: "Today" },
  { id: "T-90023", title: "Say which folder a session may write", did: "Handed it back", changed: "Ready again, off your list", why: "Its question was answered in your comment at 14:02.", ago: "4 h ago", day: "Today" },
  { id: "T-vd7q4", title: "Comment on a screen of a canvas", did: "Settled 2 comments", changed: "Marked read, with a reply to Copperwren", why: "Both only reported that the work had landed.", ago: "16:40", day: "Yesterday" },
  { id: "T-s3jkd", title: "Present a deck to visitors", did: "Released a follow-up", changed: "Ready for the Dispatcher", why: "It fixes a defect in work you approved and adds nothing new.", ago: "15:12", day: "Yesterday" },
];

const DID: Record<string, string> = { "Answered a question": "border-violet-500/40 text-violet-700 dark:text-violet-300" };
function Task({ id, title, quiet }: { id: string; title: string; quiet?: boolean }) {
  return <button type="button" className={cn("min-w-0 text-left underline-offset-2 hover:underline", quiet ? "text-muted-foreground" : "font-medium")}><span className="mr-1.5 font-mono text-xs text-muted-foreground">{id}</span>{title}</button>;
}
/** Mend's one line on why an entry needs the person. */
function Why({ children, strong }: { children: ReactNode; strong?: boolean }) {
  return <p className={cn("flex items-start gap-1.5 text-xs", strong ? "rounded-md bg-amber-500/10 px-2 py-1.5 text-amber-900 dark:text-amber-200" : "text-foreground")}><Wrench aria-hidden className="mt-0.5 size-3 shrink-0 text-amber-600 dark:text-amber-400" /><span><span className="font-medium">Why you:</span> {children}</span></p>;
}
function Options({ row }: { row: Left }) {
  if (!row.options) return null;
  return <div className="mt-2 flex flex-wrap gap-1.5">{row.options.map((o) => <Button key={o} size="xs" variant={o === row.pick ? "default" : "outline"}>{o}{o === row.pick && <span className="opacity-70">recommended</span>}</Button>)}<Button size="xs" variant="ghost">Write an answer</Button></div>;
}
/** What Change offers, opened on one row so the pictures show it. */
function Change({ row, onClose }: { row: Done; onClose: () => void }) {
  return <div className="mt-2 rounded-lg border bg-background p-2.5 text-xs shadow-sm">
    <p className="font-medium">Change what Mend decided on {row.id}</p>
    <p className="mt-0.5 text-muted-foreground">{row.did === "Answered a question" ? "Pick another answer: work that has started gets your answer as a comment, finished work gets a new task." : "The task goes back to how it was. Work that has started is told."}</p>
    <div className="mt-2 flex flex-wrap gap-1.5">
      {row.did === "Answered a question" ? <><Button size="xs" variant="outline">Above the board</Button><Button size="xs" variant="outline">In a menu</Button></> : <Button size="xs" variant="outline"><Undo2 aria-hidden />Undo it</Button>}
      <Button size="xs" variant="outline"><UserRound aria-hidden />Give me the task</Button>
      <Button size="xs" variant="ghost" onClick={onClose}>Leave it</Button>
    </div></div>;
}
const useChange = () => useState<string | null>(typeof window !== "undefined" && new URLSearchParams(window.location.search).has("change") ? "T-59vka" : null);
function Find() {
  return <InputGroup className="w-56 max-w-full bg-card"><InputGroupAddon><Search aria-hidden /></InputGroupAddon><InputGroupInput aria-label="Find" placeholder="Find" /></InputGroup>;
}
function Acts({ row }: { row: Left }) {
  return <>{row.pickup && <Button variant="ghost" size="icon-xs" aria-label="Ready for pickup"><Forward aria-hidden /></Button>}<Button variant="ghost" size="icon-xs" aria-label="Dismiss"><X aria-hidden /></Button></>;
}

/** A: one list at a time, three tabs. */
function Tabs() {
  const asked = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("tab") : null;
  const [tab, setTab] = useState(asked ?? "left");
  const [change, setChange] = useChange();
  return <div className="mx-auto max-w-5xl space-y-3 px-4 pb-10 sm:px-8">
    <div className="flex flex-wrap items-center gap-2">
      <div className="inline-flex max-w-full flex-wrap rounded-lg border bg-muted/50 p-0.5">
        {([["left", "For you", LEFT.length], ["looking", "Mend looks first", LOOKING.length], ["done", "Settled by Mend", DONE.length]] as const).map(([k, label, n]) =>
          <button key={k} type="button" onClick={() => setTab(k)} className={cn("rounded-md px-2.5 py-1 text-xs font-medium text-muted-foreground sm:px-3 sm:text-sm", tab === k && "bg-background text-foreground shadow-sm")}>{label} <span className="tabular-nums opacity-70">{n}</span></button>)}
      </div><div className="ml-auto"><Find /></div>
    </div>
    {tab === "left" && <ul className="divide-y overflow-hidden rounded-xl border bg-card">{LEFT.map((r) => <li key={r.id} className="flex items-start gap-2.5 px-3 py-3 text-sm">
      <r.icon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
      <div className="min-w-0 flex-1 space-y-1"><Task {...r} /><p className="text-xs text-muted-foreground">{r.reason}</p><Why>{r.why}</Why><Options row={r} /></div>
      <span className="shrink-0 text-xs text-muted-foreground">{r.ago}</span><Acts row={r} /></li>)}</ul>}
    {tab === "looking" && <ul className="divide-y overflow-hidden rounded-xl border border-dashed bg-card">{LOOKING.map((r) => <li key={r.id} className="flex items-start gap-2.5 px-3 py-2.5 text-sm"><r.icon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" /><div className="min-w-0 flex-1"><Task {...r} /><p className="text-xs text-muted-foreground">{r.reason}</p></div><span className="shrink-0 text-xs text-muted-foreground">{r.ago}</span></li>)}</ul>}
    {tab === "done" && <ul className="divide-y overflow-hidden rounded-xl border bg-card">{DONE.map((r) => <li key={r.id} className="px-3 py-2.5 text-sm">
      <div className="flex items-start gap-2.5"><div className="min-w-0 flex-1 space-y-0.5"><div className="flex flex-wrap items-baseline gap-x-2 gap-y-1"><Badge variant="outline" className={cn("h-5 px-1.5 text-[11px]", DID[r.did])}>{r.did}</Badge><Task {...r} /></div>
        <p className="text-xs">{r.changed}</p><p className="text-xs text-muted-foreground">{r.why}</p></div>
        <span className="shrink-0 text-xs text-muted-foreground">{r.ago}</span><Button size="xs" variant="outline" onClick={() => setChange(r.id)}>Change</Button></div>
      {change === r.id && <Change row={r} onClose={() => setChange(null)} />}</li>)}</ul>}
  </div>;
}

/** B: yours on the left as cards, what Mend settled beside it as a timeline. */
function Beside() {
  const [change, setChange] = useChange();
  return <div className="mx-auto grid max-w-7xl grid-cols-1 gap-6 px-4 pb-10 sm:px-8 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
    <section className="min-w-0 space-y-3"><div className="flex flex-wrap items-center gap-2"><h2 className="text-sm font-semibold">Only you can settle these <span className="text-muted-foreground">{LEFT.length}</span></h2><div className="ml-auto"><Find /></div></div>
      {LEFT.map((r) => <article key={r.id} className="rounded-xl border bg-card p-3 text-sm shadow-xs">
        <div className="flex items-start gap-2"><div className="min-w-0 flex-1"><Task {...r} /></div><span className="shrink-0 text-xs text-muted-foreground">{r.ago}</span><Acts row={r} /></div>
        <p className="mt-1 text-sm">{r.reason}</p><div className="mt-2"><Why strong>{r.why}</Why></div><Options row={r} /></article>)}
      <details className="rounded-xl border border-dashed p-3 text-sm" open><summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs font-medium text-muted-foreground"><ChevronDown aria-hidden className="size-3" />Mend looks at {LOOKING.length} more first</summary>
        <ul className="mt-2 space-y-1.5">{LOOKING.map((r) => <li key={r.id} className="flex gap-2 text-xs"><span className="min-w-0 flex-1 truncate"><Task {...r} quiet /></span><span className="shrink-0 text-muted-foreground">{r.ago}</span></li>)}</ul></details>
    </section>
    <section className="min-w-0 space-y-3 lg:border-l lg:pl-6"><h2 className="flex h-9 items-center gap-1.5 text-sm font-semibold"><Wrench aria-hidden className="size-4 text-muted-foreground" />Mend settled for you</h2>
      {["Today", "Yesterday"].map((day) => <div key={day}><p className="mb-1.5 text-xs font-medium text-muted-foreground">{day}</p><ol className="space-y-3 border-l pl-4">{DONE.filter((r) => r.day === day).map((r) => <li key={r.id} className="relative text-sm"><span aria-hidden className="absolute top-1.5 -left-[21px] size-2 rounded-full border bg-background" />
        <div className="flex items-start gap-2"><div className="min-w-0 flex-1"><p className="font-medium">{r.did}</p><p className="truncate text-xs"><Task {...r} quiet /></p><p className="mt-0.5 text-xs">{r.changed}</p><p className="text-xs text-muted-foreground">{r.why}</p></div><div className="flex shrink-0 flex-col items-end gap-1"><span className="text-xs text-muted-foreground">{r.ago}</span><Button size="xs" variant="ghost" onClick={() => setChange(r.id)}>Change</Button></div></div>
        {change === r.id && <Change row={r} onClose={() => setChange(null)} />}</li>)}</ol></div>)}
    </section></div>;
}

/** C: a briefing: one page from top to bottom, what Mend settled as a table. */
function Briefing() {
  const [change, setChange] = useChange();
  return <div className="mx-auto max-w-4xl space-y-6 px-4 pb-10 sm:px-8">
    <p className="text-lg leading-snug text-balance"><span className="font-semibold">{LEFT.length} things need you.</span> <span className="text-muted-foreground">Mend settled 5 today and looks at {LOOKING.length} more before they reach you.</span></p>
    <ol className="space-y-5">{LEFT.map((r, i) => <li key={r.id} className="flex gap-3 text-sm"><span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-foreground text-xs font-semibold text-background tabular-nums">{i + 1}</span>
      <div className="min-w-0 flex-1 border-b pb-5"><p className="text-base font-medium">{r.why}</p><p className="mt-1 text-sm text-muted-foreground">{r.reason}</p><Options row={r} />
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs"><Task {...r} quiet /><span className="text-muted-foreground">{r.ago}</span><span className="ml-auto flex gap-1">{r.pickup && <Button size="xs" variant="ghost"><Forward aria-hidden />Ready for pickup</Button>}<Button size="xs" variant="ghost">Dismiss</Button></span></div></div></li>)}</ol>
    <section className="overflow-hidden rounded-xl border bg-card"><h2 className="border-b px-3 py-2 text-sm font-semibold">Settled by Mend</h2>
      <ul className="divide-y">{DONE.map((r) => <li key={r.id} className="px-3 py-2 text-xs"><div className="grid items-baseline gap-x-3 gap-y-0.5 sm:grid-cols-[9rem_minmax(0,1fr)_minmax(0,1.1fr)_auto_auto]"><span className="font-medium">{r.did}</span><span className="min-w-0 sm:truncate"><Task {...r} quiet /></span><span className="min-w-0 text-foreground" title={r.why}>{r.changed}<span className="block text-muted-foreground">{r.why}</span></span><span className="text-muted-foreground">{r.ago}</span><Button size="xs" variant="outline" className="w-fit" onClick={() => setChange(r.id)}>Change</Button></div>{change === r.id && <Change row={r} onClose={() => setChange(null)} />}</li>)}</ul></section>
    <section className="text-xs text-muted-foreground"><h2 className="mb-1.5 font-medium">Mend looks at these first</h2><ul className="space-y-1">{LOOKING.map((r) => <li key={r.id} className="truncate"><Task {...r} quiet /> · {r.ago}</li>)}</ul></section>
  </div>;
}

export function NeedsYouPrototype({ variant }: { variant: string }) {
  return variant === "B" ? <Beside /> : variant === "C" ? <Briefing /> : <Tabs />;
}
