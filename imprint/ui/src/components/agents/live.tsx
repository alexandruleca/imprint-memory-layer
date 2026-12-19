"use client";

import { useId, useState, type ReactNode } from "react";
import {
  Bot, BookOpen, Brain, Check, Clock, Eye, FlaskConical, Globe, Hammer, Hourglass, KanbanSquare, LayoutGrid, Library, List,
  MessageCircleQuestion, MessageSquare, MessagesSquare, Monitor, Moon, MoreHorizontal, PencilLine, RotateCw, Send, Split, Square,
  Terminal, type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";
import { Alert, AlertAction, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList } from "@/components/ui/tabs";
import { Hint } from "@/components/hint";
import { CountTab } from "@/components/review/review-header";
import { AgentAccessSwitch } from "@/components/agent-access-switch";
import { openAgentsTab } from "@/lib/agents-tab";
import { getPairedDevices } from "@/lib/sync-api";
import { useNow } from "@/components/timestamp";
import {
  getLive, sendAgentMessage, type AgentMessage, type LiveAgent, type LiveDevice, type LiveReport, type LiveTokens,
} from "@/lib/api";
import { useUiMode } from "@/lib/ui-mode";
import { useStoredString } from "@/lib/use-stored";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { ConversationPanel, type RemoteDevice } from "./conversation";
import { HostedPanel, HostedSessions } from "./hosted";
import { PromptAnswer } from "./prompt-answer";
import { useRemoteControls } from "./remote-control";
import { StopDialog } from "./stop-dialog";
import { clientName, folderName, isHosted, messageState } from "./format";
import { ago } from "./board/format";
import { TaskLink } from "./board/links";

const POLL_MS = 3000;
/** An idle agent is dimmed after this long. */
const DIM_AFTER = 30 * 60;

const ACTIVITY_ICONS: Record<string, LucideIcon> = {
  editing: PencilLine, building: Hammer, testing: FlaskConical, running: Terminal, reading: BookOpen, web: Globe,
  imprint: Library, board: KanbanSquare, delegating: Split, asking: MessageCircleQuestion, thinking: Brain,
  waiting: Hourglass, idle: Moon, other: Bot,
};
const STATE_TONE: Record<LiveAgent["state"], string> = {
  needs_answer: "bg-rose-500", waiting: "bg-amber-500", working: "bg-emerald-500", idle: "bg-muted-foreground/40",
};
/** Agents that need your answer first, then those waiting for you, then working, then idle (ADR 0246). */
const STATE_ORDER: Record<LiveAgent["state"], number> = { needs_answer: 0, waiting: 1, working: 2, idle: 3 };
const ROLE_LABELS: Record<NonNullable<LiveAgent["task"]>["role"], string> = {
  working: "Working on", reviewing: "Reviewing", "taking-over": "Taking over", refining: "Refining",
};
/** Last actions a card shows; the conversation holds the rest. */
const ACTIONS_SHOWN = 3;
/** What the summary's chips narrow Live to. */
type LiveFilter = LiveAgent["state"] | "others";
/** The linked device a remote agent runs on; none for this device's own (ADR 0251). */
type Remote = Pick<LiveDevice, "fingerprint" | "name" | "online" | "answer_workspaces">;
/** Which conversation panel is open: this device's agent, or a linked device's, with the card it was opened from so
 * the panel keeps a remote agent as last seen while its device is offline (ADR 0251). */
type Talking = { id: string; remote?: Remote; seen: LiveAgent };
type LiveLayout = "cards" | "list";
const LAYOUT_KEY = "imprint.live.layout";

/** Cards or one row per agent, kept in this browser. */
function useLayout(): [LiveLayout, (next: LiveLayout) => void] {
  const [stored, store] = useStoredString(LAYOUT_KEY);
  return [stored === "list" ? "list" : "cards", store];
}

/** Each client's rate-limit window as its agents last reported it: the account's, not one agent's. */
function rateLimits(agents: LiveAgent[]): Map<string, NonNullable<LiveTokens["rate_limit"]>> {
  const found = new Map<string, NonNullable<LiveTokens["rate_limit"]>>();
  for (const agent of agents) {
    const limit = agent.tokens?.rate_limit;
    if (!limit) continue;
    const known = found.get(agent.client);
    if (!known || limit.used_percent > known.used_percent) found.set(agent.client, limit);
  }
  return found;
}

/** 1234 → "1.2k", 48_300_000 → "48.3M". */
export function tokens(value: number): string {
  if (value < 1000) return String(value);
  if (value < 1_000_000) return `${(value / 1000).toFixed(value < 10_000 ? 1 : 0)}k`;
  return `${(value / 1_000_000).toFixed(value < 10_000_000 ? 2 : 1)}M`;
}

/** "45 s", "3 min", "2 h 5 min". */
function lasting(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s} s`;
  const minutes = Math.floor(s / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

/** A rate-limit window in words: "weekly window", "5-hour window". */
function windowName(minutes: number | null): string {
  if (!minutes) return "window";
  if (minutes % 10080 === 0) return minutes === 10080 ? "weekly window" : `${minutes / 10080}-week window`;
  if (minutes % 1440 === 0) return minutes === 1440 ? "daily window" : `${minutes / 1440}-day window`;
  return minutes % 60 === 0 ? `${minutes / 60}-hour window` : `${minutes}-minute window`;
}

/** Idle for over :data:`DIM_AFTER`: a client left open. */
function quietFor(agent: LiveAgent, now: Date): boolean {
  return agent.state === "idle" && now.getTime() / 1000 - agent.activity.since > DIM_AFTER;
}

/** Which projects Live lists: those being worked on, or those with only idle agents. The address keeps the second
 * (/agents/?projects=idle#live), so a reload and a link open it. */
type LiveProjects = "active" | "idle";
const PROJECTS_PARAM = "projects";

/** The projects someone works on: with an agent that works, waits for you or needs your answer, or that holds a Task,
 * on any device shown. The others' agents are only left open. */
function activeProjects(agents: LiveAgent[]): Set<string> {
  return new Set(agents.filter((a) => a.state !== "idle" || a.task).map((a) => a.project || ""));
}

function useLiveProjects(): [LiveProjects, (next: LiveProjects) => void] {
  // Live shows once its report is read, in the browser, so the first render can read the address.
  const [shown, setShown] = useState<LiveProjects>(() => typeof window !== "undefined"
    && new URLSearchParams(window.location.search).get(PROJECTS_PARAM) === "idle" ? "idle" : "active");
  return [shown, (next) => {
    setShown(next);
    openAgentsTab("live", (search) => { if (next === "idle") search.set(PROJECTS_PARAM, next); else search.delete(PROJECTS_PARAM); });
  }];
}

/** Open a Task in the Board's drawer, from any tab of the page. */
export function openTask(id: string) {
  openAgentsTab("board", (search) => search.set("task", id));
  window.dispatchEvent(new Event("imprint:board-task"));
}

/** Open a session's entry in History. */
function openHistory(id: string) {
  openAgentsTab("history", (search) => { search.set("session", id); search.delete("task"); });
  window.dispatchEvent(new Event("imprint:agents-session"));
}

/** A linked device's agent whose conversation is open: as its device last reported it, so the panel follows its name
 * and state. A device that reported in full without it means the agent ended, and the panel closes as a local one's
 * does; offline, not heard from yet, unlinked or with agents left out of its report, the panel keeps the agent as last
 * seen with what it loaded, and says the device is offline (ADR 0251). */
function remoteOpen(talking: Talking, devices: LiveDevice[]): LiveAgent | undefined {
  const device = devices.find((d) => d.fingerprint === talking.remote!.fingerprint);
  const reported = device?.online && device.report_at !== null ? device : null;
  const found = reported?.agents.find((a) => a.id === talking.id);
  if (found) return found;
  return reported && !reported.truncated ? undefined : talking.seen;
}

/** Live: who is working on what on this device right now, from local
 * records and the agents' own transcripts, without any model (ADR 0233). */
export function LiveView() {
  const { simple } = useUiMode();
  const now = useNow(1000);
  const live = useCached<LiveReport>("agents-live", getLive, { refreshInterval: POLL_MS, persist: false });
  const controls = useRemoteControls(live, now);
  // The session whose conversation is open in the side panel (ADR 0244); a remote
  // one carries its device so the panel asks over the live link (ADR 0251).
  const [talking, setTalking] = useState<Talking | null>(null);
  const [filter, setFilter] = useState<LiveFilter | null>(null);
  const [layout, setLayout] = useLayout();
  const [projects, setProjects] = useLiveProjects();
  if (!live.data) {
    return (
      <div className="space-y-4 px-4 sm:px-8" aria-busy={!live.error}>
        {live.error ? (
          <Alert variant="destructive">
            <AlertTitle>Could not read the running agents</AlertTitle>
            <AlertDescription>{live.error.message}. The dashboard keeps trying every few seconds.</AlertDescription>
            <AlertAction><Button variant="outline" size="sm" onClick={() => void live.refresh()}><RotateCw aria-hidden /> Retry</Button></AlertAction>
          </Alert>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-56 rounded-xl" />)}</div>
        )}
      </div>
    );
  }
  // A partial answer (an older server, a proxy) shows as nothing running rather than failing the page.
  const data: LiveReport = { ...live.data, agents: live.data.agents ?? [], others: live.data.others ?? [], today: live.data.today ?? [],
    counts: { working: 0, waiting: 0, idle: 0, others: 0, ...(live.data.counts as Partial<LiveReport["counts"]> | undefined) } };
  // Linked devices (ADR 0251): one online with a report shows its agents as this device's are shown; one offline or
  // not heard from yet keeps its Board holders in `others`, which the server leaves there.
  const devices = live.data.devices ?? [];
  const reporting = devices.filter((d) => d.online && d.report_at !== null);
  const remoteAgents = reporting.flatMap((d) => d.agents);
  const everyone = [...data.agents, ...remoteAgents];
  const counts: Record<LiveFilter, number> = {
    needs_answer: 0, waiting: 0, working: 0, idle: 0, others: remoteAgents.length + data.others.length,
  };
  for (const agent of everyone) counts[agent.state] += 1;
  // A chip's filter whose count went to nothing lets go, so the page never shows an empty filter it cannot explain.
  const shownFilter = filter && counts[filter] > 0 ? filter : null;
  const pick = (agents: LiveAgent[], elsewhere: boolean) => shownFilter === "others" ? (elsewhere ? agents : [])
    : shownFilter ? agents.filter((a) => a.state === shownFilter) : agents;
  const active = activeProjects(everyone);
  // Without an agent there is nothing to split: the page then says so whatever the address asks for.
  const tab = everyone.length > 0 ? projects : "active";
  const tabbed = everyone.length > 0 && !shownFilter;
  const idleProjects = new Set(everyone.map((a) => a.project || "").filter((project) => !active.has(project))).size;
  // A chip counts and shows its agents in every project; without one, the tab says which projects show.
  const listed = (agents: LiveAgent[]) => shownFilter ? agents : agents.filter((a) => active.has(a.project || "") === (tab === "active"));
  const agentsShown = listed(pick(data.agents, false));
  // What was asked for shows open: the idle projects, or the idle agents alone.
  const unfolded = shownFilter ? shownFilter === "idle" : tab === "idle";
  const conversationDevice = talking?.remote && (devices.find((d) => d.fingerprint === talking.remote?.fingerprint)
    ?? { ...talking.remote, online: false });
  const open = talking ? (talking.remote ? remoteOpen(talking, devices) : data.agents.find((a) => a.id === talking.id)) ?? null : null;
  const remoteControl = open && !talking?.remote ? controls.get(open.id) : null;
  const groups = { now, simple, layout, onChanged: () => void live.refresh(),
    onConversation: (agent: LiveAgent, remote?: Remote) => setTalking({ id: agent.id, remote, seen: agent }) };
  return (
    <div className="space-y-5 px-4 pb-10 sm:px-8">
      <Summary data={data} counts={counts} shown={everyone} simple={simple} filter={shownFilter} onFilter={setFilter} layout={layout}
        onLayout={setLayout} />
      {/* Sessions Istaryo hosts: started, talked to and stopped here (ADR 0278), in the simple dashboard's Tasks too (ADR 0297). */}
      <HostedSessions now={now} controls={controls} />
      <AgentAccess />
      <Tabs value={tab} onValueChange={(next) => setProjects(next as LiveProjects)} className="gap-5">
        {tabbed && (
          <div className="border-b border-border">
            <TabsList variant="line" aria-label="Projects" className="h-9 justify-start">
              <CountTab value="active" name="Active projects" count={active.size} />
              <CountTab value="idle" name="Idle projects" count={idleProjects} />
            </TabsList>
          </div>
        )}
        {/* One panel for both tabs, and for a chip, which hides them: an agent's card keeps what is typed in it. */}
        <TabsContent value={tab} className="space-y-5" {...(tabbed ? {} : { role: "presentation", tabIndex: undefined, "aria-labelledby": undefined })}>
          {tabbed && (tab === "active" ? active.size === 0 : idleProjects === 0) && (
            <Empty className="border border-border bg-card">
              <EmptyHeader>
                <EmptyMedia variant="icon"><Moon aria-hidden /></EmptyMedia>
                <EmptyTitle>{tab === "active" ? "No project is being worked on right now." : "No project is idle."}</EmptyTitle>
                <EmptyDescription>
                  {tab === "active"
                    ? "Every running agent is idle and none holds a Task. A project comes back here when one of its agents starts."
                    : "Each project with a running agent is being worked on."}
                </EmptyDescription>
              </EmptyHeader>
              <Button variant="outline" size="sm" onClick={() => setProjects(tab === "active" ? "idle" : "active")}>
                {tab === "active" ? `Show ${idleProjects} idle ${idleProjects === 1 ? "project" : "projects"}` : "Show active projects"}
              </Button>
            </Empty>
          )}
          {data.agents.length === 0 ? shownFilter !== "others" && (shownFilter || tab === "active") && (
            <Empty className="border border-border bg-card">
              <EmptyHeader>
                <EmptyMedia variant="icon"><Bot aria-hidden /></EmptyMedia>
                <EmptyTitle>No agents are running on this device.</EmptyTitle>
                <EmptyDescription>
                  An agent shows here while its client is open with Istaryo connected: what it is doing, its Task and its tokens, read from
                  its own transcript. Nothing here asks a model.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          ) : <AgentGroups agents={agentsShown} controls={controls} unfolded={unfolded} {...groups} />}
          {reporting.map((device) => {
            const agents = listed(pick(device.agents, true));
            // A device with nothing to list is named among the active projects only, where Live opens.
            return (agents.length > 0 || (!shownFilter && tab === "active"))
              && <DeviceAgents key={device.fingerprint} device={device} agents={agents} unfolded={unfolded} {...groups} />;
          })}
          {(data.others.length > 0 || devices.some((d) => !d.online)) && (shownFilter ? shownFilter === "others" : tab === "active") && (
            <Others data={data} devices={devices} now={now} />
          )}
        </TabsContent>
      </Tabs>
      <Sheet open={!!open} onOpenChange={(o) => { if (!o) setTalking(null); }}>
        <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
          {open && (isHosted(open) && !talking?.remote
            ? <HostedPanel key={open.id} id={open.id} now={now} remoteControl={remoteControl} onChanged={groups.onChanged} />
            : <ConversationPanel key={`${talking?.remote?.fingerprint ?? "local"}:${open.id}`}
              agent={open} now={now} remote={remoteFor(conversationDevice, open)} remoteControl={remoteControl} onChanged={groups.onChanged} />)}
        </SheetContent>
      </Sheet>
      <p className="text-xs text-muted-foreground">
        {devices.length > 0 ? (
          <>
            Read from each agent&apos;s own transcript on its own device while this page is open; linked devices send what they share over
            their end-to-end encrypted link, and no model is asked.
          </>
        ) : <>Read from each agent&apos;s own transcript while this page is open; nothing is sent anywhere, and no model is asked.</>}
        {" "}Commands and files are shortened and redacted.
      </p>
    </div>
  );
}

type GroupProps = {
  now: Date; simple: boolean; layout: LiveLayout; onChanged: () => void;
  onConversation: (agent: LiveAgent, remote?: Remote) => void;
};

function agentCount(n: number): string {
  return `${n} ${n === 1 ? "agent" : "agents"}`;
}

/** Agents grouped by project, those that need your answer first; those idle for over 30 minutes fold away, unless
 * `unfolded`: the idle projects hold little else. */
function AgentGroups({ agents, remote, controls, unfolded = false, now, simple, layout, onChanged, onConversation }: GroupProps & {
  agents: LiveAgent[]; remote?: Remote; controls?: ReadonlyMap<string, ReactNode>; unfolded?: boolean;
}) {
  const projects = [...new Set(agents.map((a) => a.project || ""))];
  const Heading = remote ? "h3" : "h2";
  return projects.map((project) => {
    const mine = agents.filter((a) => (a.project || "") === project)
      .sort((a, b) => STATE_ORDER[a.state] - STATE_ORDER[b.state] || b.activity.since - a.activity.since);
    // Agents idle for over 30 minutes (a client left open) fold away, so those at work come first.
    const folds = (agent: LiveAgent) => !unfolded && quietFor(agent, now);
    const quiet = mine.filter(folds);
    const active = mine.filter((a) => !folds(a));
    const card = (agent: LiveAgent) => layout === "list"
      ? <AgentRow key={agent.id} agent={agent} now={now} remote={remoteFor(remote, agent)} onChanged={onChanged}
        onConversation={() => onConversation(agent, remote)} />
      : <AgentCard key={agent.id} agent={agent} now={now} simple={simple} remote={remoteFor(remote, agent)} onChanged={onChanged}
        remoteControl={controls?.get(agent.id)} onConversation={() => onConversation(agent, remote)} />;
    const listClass = layout === "list"
      ? "divide-y divide-border overflow-hidden rounded-xl border border-border bg-card"
      : "grid gap-3 sm:grid-cols-2 xl:grid-cols-3";
    const name = project || "No project";
    return (
      <section key={project || "none"} aria-label={`${name}${remote ? ` on ${remote.name}` : ""}, ${agentCount(mine.length)}`} className="space-y-2">
        <Heading className={cn("flex items-baseline gap-2 font-semibold", remote ? "text-xs text-muted-foreground" : "text-sm")}>
          {name}
          <span className="text-xs font-normal text-muted-foreground tabular-nums">{mine.length}</span>
        </Heading>
        {active.length > 0 && <ul className={listClass}>{active.map(card)}</ul>}
        {quiet.length > 0 && (
          <Collapsible>
            <CollapsibleTrigger render={<Button variant="ghost" size="sm" className="-ml-2 text-muted-foreground" />}>
              <Moon aria-hidden /> {quiet.length} idle for over 30 minutes
            </CollapsibleTrigger>
            <CollapsibleContent><ul className={cn("mt-2", listClass)}>{quiet.map(card)}</ul></CollapsibleContent>
          </Collapsible>
        )}
      </section>
    );
  });
}

function remoteFor(device: Remote | undefined, agent: LiveAgent): RemoteDevice | undefined {
  if (!device) return undefined;
  const refusal = !device.online ? `${device.name} is offline`
    : agent.workspace && device.answer_workspaces?.includes(agent.workspace) ? undefined
      : `${device.name} doesn't let this device answer its agents in this workspace`;
  return { fingerprint: device.fingerprint, name: device.name, refusal };
}

function AgentAccess() {
  const pairs = useCached("paired-devices", getPairedDevices, { global: true, revalidateOnJobs: false });
  const eligible = pairs.data?.filter((p) => p.state === "active") ?? [];
  if (!eligible.length) return null;
  return (
    <section aria-label="Access to this device’s agents" className="grid gap-2 rounded-xl border border-border p-3">
      <p className="text-xs text-muted-foreground">Paired devices you allow can approve commands, answer questions, send messages and stop Dispatched runs.</p>
      {eligible.map((peer) => <AgentAccessSwitch key={peer.id} peer={peer} onChanged={pairs.refresh} />)}
    </section>
  );
}

/** A linked device's agents under its name, with the same cards and rows as this device's, as its last report
 * carried them (ADR 0251), with actions this device was granted (ADR 0252). */
function DeviceAgents({ device, agents, ...props }: GroupProps & { device: LiveDevice; agents: LiveAgent[]; unfolded: boolean }) {
  return (
    <section aria-label={`On ${device.name}, ${agentCount(agents.length)}`} data-device={device.fingerprint} className="space-y-3">
      <h2 className="flex items-baseline gap-2 text-sm font-semibold">
        <Monitor className="size-3.5 shrink-0 self-center text-muted-foreground" aria-hidden />
        <span className="min-w-0 truncate">On {device.name}</span>
        <span className="text-xs font-normal text-muted-foreground tabular-nums">{agents.length}</span>
      </h2>
      {agents.length === 0
        ? <p className="text-xs text-muted-foreground">
            {device.agents.length > 0 ? `Only idle projects on ${device.name}.` : `No agents are running on ${device.name}.`}
          </p>
        : <AgentGroups agents={agents} remote={device} {...props} />}
      {device.truncated > 0 && (
        <p className="text-xs text-muted-foreground">{agentCount(device.truncated)} more did not fit in {device.name}&apos;s report.</p>
      )}
    </section>
  );
}

/** Classes for an action only the agent's own device takes: dimmed, but its reason still shows on hover and focus. */
const ELSEWHERE = "aria-disabled:cursor-not-allowed aria-disabled:opacity-50";

/** The counts, over this device's agents and those of each linked device shown; "on other devices" counts the
 * linked devices' agents and the Board holders of the rest. Today's tokens and rate limits are this device's. */
function Summary({ data, counts, shown, simple, filter, onFilter, layout, onLayout }: {
  data: LiveReport; counts: Record<LiveFilter, number>; shown: LiveAgent[]; simple: boolean; filter: LiveFilter | null;
  onFilter: (next: LiveFilter | null) => void; layout: LiveLayout; onLayout: (next: LiveLayout) => void;
}) {
  const chips: { key: LiveFilter; count: number; label: string; tone: string }[] = [
    { key: "needs_answer", count: counts.needs_answer, label: "need your answer", tone: "text-rose-700 dark:text-rose-300" },
    { key: "waiting", count: counts.waiting, label: "waiting for you", tone: "text-amber-700 dark:text-amber-300" },
    { key: "working", count: counts.working, label: "working", tone: "text-emerald-700 dark:text-emerald-300" },
    { key: "idle", count: counts.idle, label: "idle", tone: "text-muted-foreground" },
    { key: "others", count: counts.others, label: "on other devices", tone: "text-muted-foreground" },
  ];
  // Rate limits belong to the account, so they show once per client here, not on every card.
  const limits = rateLimits(data.agents);
  const clients = [...new Set([...data.today.map((t) => t.client), ...limits.keys()])];
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2" role="group" aria-label="Agents right now" data-tour="live-summary">
      {/* Each count shows only those agents; a count of nothing is left out. */}
      <div className="flex flex-wrap gap-1.5">
        {chips.filter((c) => c.count > 0).map((c) => (
          <Button key={c.key} variant={filter === c.key ? "secondary" : "outline"} size="xs" aria-pressed={filter === c.key}
            className={cn("font-normal", c.tone, filter === c.key && "ring-2 ring-ring/40")} onClick={() => onFilter(filter === c.key ? null : c.key)}>
            <span className="font-semibold tabular-nums">{c.count}</span> {c.label}
          </Button>
        ))}
        {filter && <Button variant="link" size="sm" className="h-auto px-1 text-xs" onClick={() => onFilter(null)}>Show every agent</Button>}
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 sm:ml-auto">
        {!simple && (data.today.length > 0 || limits.size > 0) && (
          <p className="text-xs text-muted-foreground" aria-label="Tokens today on this device">
            Today:{" "}
            {clients.map((client, i) => {
              const t = data.today.find((d) => d.client === client);
              const given = t ? t.new_input + t.cached_input : 0;
              const limit = limits.get(client);
              return (
                <span key={client}>
                  {i > 0 && " · "}
                  {clientName(client)}
                  {t && <> <span className="font-medium text-foreground/80 tabular-nums">{tokens(given + t.output)}</span></>}
                  {t && given > 0 && <span className="tabular-nums"> ({Math.round((100 * t.cached_input) / given)}% cached)</span>}
                  {limit && (
                    <span className={cn("tabular-nums", limit.used_percent >= 85 && "text-amber-700 dark:text-amber-300")}
                      title={limit.resets_at ? `Resets ${new Date(limit.resets_at * 1000).toLocaleString()}` : undefined}>
                      {", "}{Math.round(limit.used_percent)}% of the {windowName(limit.window_minutes)} used
                    </span>
                  )}
                </span>
              );
            })}
          </p>
        )}
        {shown.length > 0 && (
          <ToggleGroup aria-label="Show agents as" size="sm" spacing={0} variant="outline" value={[layout]}
            onValueChange={(v: string[]) => v[0] && onLayout(v[0] as LiveLayout)}>
            <ToggleGroupItem value="cards" aria-label="Cards" title="Cards"><LayoutGrid aria-hidden /></ToggleGroupItem>
            <ToggleGroupItem value="list" aria-label="List" title="One row per agent"><List aria-hidden /></ToggleGroupItem>
          </ToggleGroup>
        )}
      </div>
    </div>
  );
}

function AgentCard({ agent, now, simple, remote, remoteControl, onChanged, onConversation }: {
  agent: LiveAgent; now: Date; simple: boolean; remote?: RemoteDevice; remoteControl?: ReactNode; onChanged: () => void; onConversation: () => void;
}) {
  const seconds = now.getTime() / 1000;
  const Icon = ACTIVITY_ICONS[agent.activity.kind] ?? Bot;
  const name = agent.name || clientName(agent.client);
  const dim = quietFor(agent, now);
  const [messaging, setMessaging] = useState(false);
  const [stopping, setStopping] = useState(false);
  const refusal = remote?.refusal;
  return (
    <li data-agent={agent.id} aria-label={`${name}, ${agent.activity.label}`}
      className={cn("flex min-w-0 flex-col gap-2.5 rounded-xl border border-border bg-card p-3.5 shadow-xs transition-opacity",
        agent.state === "waiting" && "border-amber-500/40", agent.state === "needs_answer" && "border-rose-500/50", dim && "opacity-60")}>
      <div className="flex min-w-0 items-start gap-2">
        <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", STATE_TONE[agent.state], agent.state === "working" && "animate-pulse")} aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{name}</p>
          <p className="truncate text-xs text-muted-foreground" title={agent.directory ?? undefined}>
            {agent.name ? clientName(agent.client) : folderName(agent.directory)}{agent.model ? ` · ${agent.model}` : ""}
          </p>
        </div>
        <span className="shrink-0 text-xs text-muted-foreground tabular-nums" title="Running for">
          <Clock className="mr-0.5 inline size-3" aria-hidden />{lasting(seconds - agent.started_at)}
        </span>
      </div>

      <div className={cn("flex min-w-0 items-start gap-2 rounded-lg px-2.5 py-2 text-sm",
        agent.state === "needs_answer" ? "bg-rose-500/10" : agent.state === "waiting" ? "bg-amber-500/10"
          : agent.state === "working" ? "bg-emerald-500/10" : "bg-muted/60")}>
        <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="font-medium">
            {agent.activity.label}
            <span className="font-normal text-muted-foreground">
              {agent.state === "idle" ? ` ${lasting(seconds - agent.activity.since)}` : ` · ${lasting(seconds - agent.activity.since)}`}
            </span>
          </p>
          {agent.state === "needs_answer" ? <NeedsAnswer agent={agent} remote={remote} onAnswered={onChanged} /> : <>
            {agent.activity.detail && <p className="truncate font-mono text-xs text-muted-foreground" title={agent.activity.detail}>{agent.activity.detail}</p>}
            {agent.activity.long && <p className="text-xs text-amber-800 dark:text-amber-200">No result for a while: it may be waiting for your approval.</p>}
          </>}
        </div>
      </div>

      {agent.task ? (
        <div className="grid min-w-0 gap-1 text-sm">
          <p className="flex min-w-0 items-center gap-1.5">
            <Badge variant="outline" className={cn("h-5 shrink-0 px-1.5 text-[11px]", agent.task.role === "reviewing" && "border-sky-500/40 text-sky-700 dark:text-sky-300")}>
              {agent.task.role === "reviewing" && <Eye aria-hidden />}{ROLE_LABELS[agent.task.role]}
            </Badge>
            <TaskLink id={agent.task.id} onOpen={openTask} className="shrink-0 text-xs" />
            <span className="min-w-0 truncate" title={agent.task.title}>{agent.task.title}</span>
          </p>
          {agent.task.next && <p className="line-clamp-2 text-xs text-muted-foreground">Next: {agent.task.next}</p>}
          {agent.task.stalling && <p className="text-xs text-amber-800 dark:text-amber-200">Stalling: no checkpoint for a while.</p>}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">No Task on the Board.</p>
      )}

      {agent.tokens && (simple ? (
        <Collapsible>
          <CollapsibleTrigger render={<Button variant="ghost" size="xs" className="-ml-2 text-muted-foreground" />}>Details</CollapsibleTrigger>
          <CollapsibleContent><TokenFigures figures={agent.tokens} /></CollapsibleContent>
        </Collapsible>
      ) : <TokenFigures figures={agent.tokens} />)}

      {agent.actions.length > 0 && (
        <ol className="grid gap-0.5 text-xs text-muted-foreground" aria-label="Last actions">
          {agent.actions.slice(0, ACTIONS_SHOWN).map((action, i) => {
            const ActionIcon = ACTIVITY_ICONS[action.kind] ?? Bot;
            return (
              <li key={i} className="flex min-w-0 items-center gap-1.5">
                <ActionIcon className="size-3 shrink-0" aria-hidden />
                <span className={cn("shrink-0", action.running && "text-foreground")}>{action.label}</span>
                {action.detail && <span className="min-w-0 truncate font-mono" title={action.detail}>{action.detail}</span>}
                {action.at && <span className="ml-auto shrink-0 tabular-nums">{action.running ? "now" : ago(action.at, now)}</span>}
              </li>
            );
          })}
        </ol>
      )}
      {!agent.transcript && (
        <p className="text-xs text-muted-foreground">Its transcript is not found yet, so only its Istaryo calls show.</p>
      )}
      {remoteControl}

      {/* One row: talking to it first, the rest in its menu, Stop apart. */}
      <div className="mt-auto flex items-center gap-1 border-t border-border pt-2">
        <Button disabled={!!refusal} focusableWhenDisabled title={refusal ?? "Message"} variant="ghost" size="xs" onClick={() => setMessaging((m) => !m)} aria-expanded={messaging}>
          <MessageSquare aria-hidden /> Message
        </Button>
        <Button variant="ghost" size="xs" onClick={onConversation}><MessagesSquare aria-hidden /> Conversation</Button>
        <MoreActions agent={agent} remote={remote} />
        {agent.dispatched && (
          <Button disabled={!!refusal} focusableWhenDisabled title={refusal ?? "Stop"} variant="ghost" size="xs" className="ml-auto text-destructive hover:text-destructive" onClick={() => setStopping(true)}>
            <Square aria-hidden /> Stop
          </Button>
        )}
      </div>
      {agent.messages && agent.messages.length > 0 && <SentMessages messages={agent.messages} now={now} />}
      {messaging && !refusal && (
        <MessageForm agent={agent} remote={remote} onSent={() => { setMessaging(false); onChanged(); }} onCancel={() => setMessaging(false)} />
      )}
      {agent.dispatched && !refusal && <StopDialog agent={agent} remote={remote} name={name} open={stopping} onOpenChange={setStopping} onChanged={onChanged} />}
    </li>
  );
}

/** The rest of an agent's actions: its Task on the Board and its session in History. Another device's agent has
 * its Task, which the Board syncs, but no History here; the simple dashboard has no History at all (ADR 0217). */
function MoreActions({ agent, remote }: { agent: LiveAgent; remote?: RemoteDevice }) {
  const { simple } = useUiMode();
  const history = !remote && !simple;
  if (!agent.task && !history) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="ghost" size="icon-xs" aria-label={`More for ${agent.name || clientName(agent.client)}`} />}>
        <MoreHorizontal aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-44">
        {agent.task && <DropdownMenuItem onClick={() => openTask(agent.task!.id)}><KanbanSquare aria-hidden /> Open Task</DropdownMenuItem>}
        {history && <DropdownMenuItem onClick={() => openHistory(agent.id)}><Clock aria-hidden /> History</DropdownMenuItem>}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** One agent in a row: for many agents at once. Its question, its message form and its Stop stay with it. */
function AgentRow({ agent, now, remote, onChanged, onConversation }: {
  agent: LiveAgent; now: Date; remote?: RemoteDevice; onChanged: () => void; onConversation: () => void;
}) {
  const seconds = now.getTime() / 1000;
  const Icon = ACTIVITY_ICONS[agent.activity.kind] ?? Bot;
  const name = agent.name || clientName(agent.client);
  const dim = quietFor(agent, now);
  const [messaging, setMessaging] = useState(false);
  const [stopping, setStopping] = useState(false);
  const refusal = remote?.refusal;
  const figures = agent.tokens;
  const share = figures?.window ? Math.min(1, figures.context / figures.window) : null;
  return (
    <li data-agent={agent.id} aria-label={`${name}, ${agent.activity.label}`}
      className={cn("grid gap-x-4 gap-y-1.5 px-3.5 py-2.5 text-sm transition-opacity md:grid-cols-[minmax(9rem,1fr)_minmax(12rem,1.6fr)_minmax(12rem,1.6fr)_7rem_6.5rem] md:items-center",
        agent.state === "needs_answer" && "bg-rose-500/5", agent.state === "waiting" && "bg-amber-500/5", dim && "opacity-60")}>
      <div className="flex min-w-0 items-center gap-2">
        <span className={cn("size-2 shrink-0 rounded-full", STATE_TONE[agent.state], agent.state === "working" && "animate-pulse")} aria-hidden />
        <div className="min-w-0">
          <p className="truncate font-semibold">{name}</p>
          <p className="truncate text-xs text-muted-foreground" title={agent.directory ?? undefined}>
            {agent.name ? clientName(agent.client) : folderName(agent.directory)}{agent.model ? ` · ${agent.model}` : ""}
          </p>
        </div>
      </div>
      <div className="flex min-w-0 items-start gap-1.5">
        <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
        <div className="min-w-0">
          <p className="truncate">
            <span className="font-medium">{agent.activity.label}</span>
            <span className="text-muted-foreground"> · {lasting(seconds - agent.activity.since)}</span>
          </p>
          {agent.state === "needs_answer"
            ? <p className="line-clamp-2 text-xs break-words text-rose-800 dark:text-rose-200">{agent.activity.question || agent.activity.hint || "It waits for your answer in its terminal."}</p>
            : agent.activity.detail && <p className="truncate font-mono text-xs text-muted-foreground" title={agent.activity.detail}>{agent.activity.detail}</p>}
        </div>
      </div>
      <div className="min-w-0 text-xs">
        {agent.task ? (
          <p className="flex min-w-0 items-center gap-1.5">
            <span className={cn("shrink-0 text-muted-foreground", agent.task.role === "reviewing" && "text-sky-700 dark:text-sky-300")}>{ROLE_LABELS[agent.task.role]}</span>
            <TaskLink id={agent.task.id} onOpen={openTask} className="shrink-0" />
            <span className="min-w-0 truncate text-sm" title={agent.task.title}>{agent.task.title}</span>
          </p>
        ) : <p className="text-muted-foreground">No Task on the Board.</p>}
      </div>
      <div className="text-xs text-muted-foreground tabular-nums" title={figures ? `Context ${tokens(figures.context)}${figures.window ? ` of ${tokens(figures.window)}` : ""}` : undefined}>
        {figures ? (
          <>
            <span>{share !== null ? `${Math.round(share * 100)}% context` : `${tokens(figures.context)} context`}</span>
            {share !== null && (
              <div role="meter" aria-label="Context in use" aria-valuemin={0} aria-valuemax={figures.window ?? 0} aria-valuenow={figures.context}
                className="mt-1 h-1 overflow-hidden rounded-full bg-muted">
                <div className={cn("h-full rounded-full", share > 0.85 ? "bg-amber-500" : "bg-primary")} style={{ width: `${share * 100}%` }} />
              </div>
            )}
          </>
        ) : <span title="Running for"><Clock className="mr-0.5 inline size-3" aria-hidden />{lasting(seconds - agent.started_at)}</span>}
      </div>
      <div className="flex items-center gap-0.5 md:justify-end">
        <Button disabled={!!refusal} focusableWhenDisabled title={refusal ?? "Message"} variant="ghost" size="icon-xs" aria-label="Message" aria-expanded={messaging} onClick={() => setMessaging((m) => !m)}>
          <MessageSquare aria-hidden />
        </Button>
        <Button variant="ghost" size="icon-xs" aria-label="Conversation" title="Conversation" onClick={onConversation}><MessagesSquare aria-hidden /></Button>
        <MoreActions agent={agent} remote={remote} />
        {agent.dispatched && (
          <Button disabled={!!refusal} focusableWhenDisabled title={refusal ?? "Stop"} variant="ghost" size="icon-xs" className="text-destructive hover:text-destructive" aria-label="Stop" onClick={() => setStopping(true)}>
            <Square aria-hidden />
          </Button>
        )}
      </div>
      {/* Its client's prompt, answered under the row when this device may answer it. */}
      {agent.state === "needs_answer" && agent.activity.prompt && (
        <div className="md:col-span-5">
          {refusal && !agent.activity.prompt.hosted ? <AnswerElsewhere reason={refusal} />
            : <NeedsAnswer agent={agent} remote={remote} onAnswered={onChanged} />}
        </div>
      )}
      {messaging && !refusal && (
        <div className="md:col-span-5">
          <MessageForm agent={agent} remote={remote} onSent={() => { setMessaging(false); onChanged(); }} onCancel={() => setMessaging(false)} />
        </div>
      )}
      {agent.dispatched && !refusal && <StopDialog agent={agent} remote={remote} name={name} open={stopping} onOpenChange={setStopping} onChanged={onChanged} />}
    </li>
  );
}

/** What an agent asks the person, and where to answer (ADR 0246); a prompt
 * its client shows is answered right here (ADR 0249), on this device's agents. */
function NeedsAnswer({ agent, remote, onAnswered }: { agent: LiveAgent; remote?: RemoteDevice; onAnswered: () => void }) {
  const { activity } = agent;
  if (activity.prompt && (!remote?.refusal || activity.prompt.hosted)) {
    return <PromptAnswer key={activity.prompt.id} prompt={activity.prompt} onAnswered={onAnswered} className="mt-1" refusal={remote?.refusal}
      remote={remote && { fingerprint: remote.fingerprint, agent: agent.id }} />;
  }
  return (
    <div className="grid gap-1" data-testid="needs-answer">
      {activity.question && <p className="text-sm break-words whitespace-pre-wrap">{activity.question}</p>}
      {activity.options && activity.options.length > 0 && (
        <ul className="flex flex-wrap gap-1" aria-label="Its choices">
          {activity.options.map((option) => <li key={option}><Badge variant="outline" className="h-5 font-normal">{option}</Badge></li>)}
        </ul>
      )}
      {remote?.refusal ? <AnswerElsewhere reason={remote.refusal} />
        : activity.rule === "question" ? <p className="text-xs text-muted-foreground">Answer it in its terminal, or send it a message.</p>
          : activity.hint && <p className="text-xs text-rose-800 dark:text-rose-200">{activity.hint}.</p>}
    </div>
  );
}

function AnswerElsewhere({ reason }: { reason: string }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <Hint label={reason}>
        <Button size="xs" variant="outline" disabled focusableWhenDisabled className={ELSEWHERE}><Check aria-hidden /> Answer</Button>
      </Hint>
      <span className="text-xs text-muted-foreground">{reason}</span>
    </div>
  );
}

function TokenFigures({ figures }: { figures: LiveTokens }) {
  const share = figures.window ? Math.min(1, figures.context / figures.window) : null;
  return (
    <div className="grid gap-1.5 text-xs text-muted-foreground">
      <div className="flex items-center justify-between gap-2">
        <span>Context</span>
        <span className="tabular-nums text-foreground/80">
          {tokens(figures.context)}{figures.window ? ` of ${tokens(figures.window)}` : ""}
        </span>
      </div>
      {share !== null && (
        <div role="meter" aria-label="Context in use" aria-valuemin={0} aria-valuemax={figures.window ?? 0} aria-valuenow={figures.context}
          className="h-1.5 overflow-hidden rounded-full bg-muted">
          <div className={cn("h-full rounded-full", share > 0.85 ? "bg-amber-500" : "bg-primary")} style={{ width: `${share * 100}%` }} />
        </div>
      )}
      {/* One line; the split and the thinking share in its tooltip. The rate limit is the account's: in the summary. */}
      <p className="truncate tabular-nums" title={`In ${tokens(figures.new_input)} new and ${tokens(figures.cached_input)} cached · Out ${tokens(figures.output)}`
        + `${figures.thinking > 0 ? ` (${tokens(figures.thinking)} thinking)` : ""}${figures.partial ? " · from the transcript's recent part" : ""}`}>
        {tokens(figures.new_input + figures.cached_input)} in
        {figures.cache_share !== null && ` · ${Math.round(figures.cache_share * 100)}% cached`} · {tokens(figures.output)} out
        {figures.partial && " · recent part"}
      </p>
    </div>
  );
}

/** The person's last messages to this agent, each with how far it got. */
function SentMessages({ messages, now }: { messages: AgentMessage[]; now: Date }) {
  return (
    <ul className="grid gap-1 border-t border-border pt-2 text-xs" aria-label="Your messages">
      {messages.map((m) => (
        <li key={m.id} className="grid gap-0.5">
          <span className="line-clamp-2 break-words" title={m.text}>{m.text}</span>
          <span className={cn("text-[11px] text-muted-foreground", m.state !== "delivered" && m.state !== "waiting" && "text-amber-700 dark:text-amber-300")}>
            {messageState(m)} · {ago(m.delivered_at ?? m.sent_at, now)}{m.task && ` · also on ${m.task}`}
          </span>
        </li>
      ))}
    </ul>
  );
}

function MessageForm({ agent, remote, onSent, onCancel }: { agent: LiveAgent; remote?: RemoteDevice; onSent: () => void; onCancel: () => void }) {
  const id = useId();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const name = agent.name ?? "the agent";
  return (
    <form className="flex gap-2" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      try {
        const { message } = await sendAgentMessage(agent.id, text, remote?.fingerprint);
        toast.success(`Sent to ${name}`, { description: message.task ? `Also on ${message.task}. ${messageState(message)}.` : `${messageState(message)}.` });
        onSent();
      } catch (err) {
        toast.error("Not sent", { description: err instanceof Error ? err.message : String(err) });
      } finally {
        setBusy(false);
      }
    }}>
      <label htmlFor={id} className="sr-only">Message to {name}</label>
      <Input id={id} value={text} onChange={(e) => setText(e.target.value)} placeholder={`To ${name}`} maxLength={4000}
        className="h-8 text-xs" autoFocus onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); onCancel(); } }} />
      <Button type="submit" size="sm" disabled={busy || !text.trim()}><Send aria-hidden /> Send</Button>
    </form>
  );
}

/** Agents on devices whose own report is not here (not linked, offline, not heard from yet, or in a workspace the
 * link does not share), from the Board; and the linked devices that are offline. */
function Others({ data, devices, now }: { data: LiveReport; devices: LiveDevice[]; now: Date }) {
  const names = new Map(devices.map((d) => [d.fingerprint, d.name]));
  const offline = devices.filter((d) => !d.online);
  return (
    <section aria-label="On other devices" className="space-y-2">
      <h2 className="text-sm font-semibold">On other devices <span className="text-xs font-normal text-muted-foreground">from the Board</span></h2>
      {data.others.length > 0 && <ul className="divide-y divide-border rounded-xl border border-border bg-card text-sm">
        {data.others.map((other) => (
          <li key={`${other.device}-${other.task}`} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-3 py-2">
            <span className="font-medium">{other.name || clientName(other.client)}</span>
            <span className="text-xs text-muted-foreground">{clientName(other.client)} · {(other.device && names.get(other.device)) || other.device}</span>
            <TaskLink id={other.task} onOpen={openTask} className="text-xs" />
            <span className="min-w-0 flex-1 truncate" title={other.title}>{other.title}</span>
            {other.progress_at && <span className="text-xs text-muted-foreground tabular-nums">{ago(other.progress_at, now)}</span>}
            {other.next && <p className="basis-full truncate text-xs text-muted-foreground">Next: {other.next}</p>}
          </li>
        ))}
      </ul>}
      {offline.length > 0 && (
        <ul className="grid gap-0.5 text-xs text-muted-foreground" aria-label="Linked devices offline">
          {offline.map((d) => (
            <li key={d.fingerprint} title={d.error ?? undefined}>
              {d.name} is offline{d.seen_at ? ` (last heard ${ago(d.seen_at, now)})` : ""}: its agents show here once it is back.
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
