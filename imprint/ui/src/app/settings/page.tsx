"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { toast } from "sonner";
import {
  AppWindow, ArrowUpCircle, Bot, LayoutDashboard, Boxes, RefreshCw, Cpu, Database, FileInput, FolderTree, Gpu, KeyRound, Layers, MessageSquare, Mic, ScrollText, Search, Server,
  ClipboardList, MoonStar, Scissors, Shapes, ShieldCheck, SquareTerminal, Tags, WandSparkles, Workflow, type LucideIcon,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { getConfig, getDispatchGitHub, getFsRoots, resetConfigValue, setConfigValue, type GitHubBudget } from "@/lib/api";
import { GitHubBudgetDetail } from "@/components/agents/board/github-usage";
import { useCached } from "@/lib/use-cached";
import { refreshUiState, useUiMode } from "@/lib/ui-mode";
import { buttonVariants } from "@/components/ui/button";
import { SimpleSettings } from "./_components/simple-settings";
import { ListSkeleton } from "@/components/loaders";
import { Skeleton } from "@/components/ui/skeleton";
import { PageHeader, PaneHeading, PaneLink, SplitPage } from "@/components/split-page";
import { WorkspaceManager } from "@/components/workspace-manager";
import { WslProfiles } from "@/components/wsl-profiles";
import { ModelConnections } from "@/components/model-connections";
import { SettingRow, settingTitle } from "./_components/setting-row";
import { useWhileWorking } from "./_components/use-while-working";
import type { ConfigSetting } from "@/lib/types";

const GROUPS: Record<string, { title: string; desc: string; icon: LucideIcon }> = {
  model: { title: "Embeddings", desc: "The local model that turns text into the vectors search compares. Changing the model, its file, revision, dimension, token cap, pooling or query instruction needs a new workspace and a reindex; thread and batch settings only change speed. Where it runs is under GPU.", icon: Cpu },
  gpu: { title: "GPU", desc: "Which GPU runs Istaryo's local models, and how much of each model it holds. Every model runs whole on that one GPU, through llama.cpp (Vulkan on Windows and Linux, Metal on macOS). These settings only change speed.", icon: Gpu },
  huggingface: { title: "Hugging Face", desc: "Credentials for downloading models from the Hugging Face Hub, needed only for gated or private models or when anonymous downloads are rate-limited.", icon: KeyRound },
  qdrant: { title: "Vector store", desc: "Where the Qdrant vector database runs and how Istaryo reaches it. By default Istaryo downloads and manages a local Qdrant; these settings point it at your own server instead.", icon: Database },
  chunker: { title: "Chunking", desc: "How files and conversations are split into chunks before they are embedded. Changes apply when sources are next indexed or refreshed and keep existing workspaces working.", icon: Scissors },
  tagger: { title: "Tagging", desc: "How memories are labeled with topics, domains and types for filtering and browsing: cheap built-in zero-shot tagging by default, LLM tagging optionally. The local settings configure the on-device helper model, which local recall, summaries and project analysis use too.", icon: Tags },
  redact: { title: "Redaction", desc: "Removing secrets before anything is stored or sent to a model. Rules for known credential formats always run; this adds optional model-based detection.", icon: ShieldCheck },
  ingest: { title: "Ingestion", desc: "How files, documents, images and web pages become memories: size limits, document types, local OCR, alternative extractors, and how URLs are fetched and crawled.", icon: FileInput },
  voice: { title: "Voice", desc: "Echo, the local voice companion: where its voice runtime is installed and how it looks and sounds.", icon: Mic },
  audio: { title: "Audio ingestion", desc: "Local, on-CPU transcription of audio files during ingestion: the speech model, the language, and limits on size and length. Changes re-transcribe audio when it is next indexed.", icon: Mic },
  associations: { title: "Project associations", desc: "Linking a source to other projects it mentions, so its memories show up in their searches too, and where conversations without a known project folder go.", icon: FolderTree },
  chat: { title: "Chat", desc: "The dashboard's chat, where a model answers questions by searching your memory: which model, where it runs (on this computer or a remote provider), and how long and how much it may research per answer.", icon: MessageSquare },
  summarizer: { title: "Session summaries", desc: "An optional step that, after each agent session, has a model write a recap and save the session's decisions, bug causes, patterns and facts as memories. Off by default, and local unless you choose a remote provider.", icon: ScrollText },
  organize: { title: "Organize", desc: "Sorting memories into projects: whether it runs by itself when the queue is idle, and whether moves with strong evidence apply without review. Its moves and proposals reach paired devices.", icon: WandSparkles },
  upkeep: { title: "Upkeep", desc: "Bringing what is already stored up to date while the queue is idle, a piece at a time at low priority: synced memories keep the date they were first stored, and large data files are kept whole without a refresh.", icon: MoonStar },
  tasks: { title: "Forge", desc: "The Board of Tasks agents share: how long a claim lasts before a Task turns Stale or Stalling, and what agents take without being asked once they finish what you asked.", icon: ClipboardList },
  agents: { title: "Hosted sessions", desc: "Cursor, Grok and OpenCode sessions you start from Live, which Istaryo runs and you talk to there: how many may run at once on this device. Each says what confines it; the Dispatcher's limits do not count them.", icon: SquareTerminal },
  dispatch: { title: "Dispatcher", desc: "The limits of this device's Dispatcher, which starts agent sessions for Tasks with the Mend, Refine, Work, Review and Land roles you tick on the Board. Set how many sessions run at once, how many start a day, how long each may run, Mend's own daily cap, and after how many failures in a row it switches itself off. Changes apply on its next pass. Which clients it may start is set on the Board too.", icon: Workflow },
  instructions: { title: "Client rules", desc: "The rules block setup gives each connected AI client. Clients that load skills get a short block pointing to Istaryo's skill; the clients listed here get the full block.", icon: ScrollText },
  recall: { title: "Recall", desc: "The recall tool lets agents run several memory lookups in one call; optionally, a model on this computer plans those lookups and answers with citations.", icon: Search },
  mcp: { title: "MCP tools", desc: "Which tools coding-client sessions list: the smaller core set by default, or the full list. Desktop app registrations and Dispatched sessions keep the full tools they need.", icon: SquareTerminal },
  workspace: {
    title: "Workspace selection",
    desc: "A project's approved .imprint/workspace.json or roots choose an agent session's workspace; this covers the rest.",
    icon: FolderTree,
  },
  share: { title: "Public links", desc: "The share token the operator of your relay gave you, as <relay host>/<token>, which a relay that lets only token holders share needs before this device answers for your Public links. This device sends it to that relay alone, over TLS, and only when it asks; the token stays on this device.", icon: KeyRound },
  artifacts: { title: "Artifacts", desc: "What agents publish for you to look at: the loopback port that shows Artifacts in a sandbox, the browser that draws their thumbnails, and whether they reach your paired devices.", icon: Shapes },
  sync: { title: "Device sync", desc: "What paired devices exchange beyond memories. Recordings travel only between devices that both turned this on.", icon: RefreshCw },
  desktop: { title: "Desktop app", desc: "How the desktop app behaves on this computer while its dashboard is hidden.", icon: AppWindow },
  ui: { title: "Dashboard", desc: "Which dashboard this device shows, simple or advanced, and whether a page's tutorial starts the first time it opens. Neither changes what Istaryo stores or does.", icon: LayoutDashboard },
  update: { title: "Updates", desc: "Which releases this installation is offered, stable or dev builds as well, and whether it installs them by itself when idle.", icon: ArrowUpCircle },
  collection: { title: "Storage", desc: "The Qdrant collection the default workspace uses; other workspaces get their own automatically.", icon: Layers },
};
const SUBGROUPS: Record<string, string> = {
  "tagger.local": "Local model (llama.cpp)", "dispatch.claude_code": "Claude Code", "dispatch.codex": "Codex",
  "dispatch.github": "GitHub",
};
// The GPU section gathers these from the groups their keys name, in this
// order, each under a heading for the model it is for: the GPU device
// applies to all of them.
const GPU_SETTINGS: Record<string, string> = {
  "model.gpu_device": "",
  "model.device": "Embeddings",
  "tagger.local.n_gpu_layers": "Local helper model (tagging, recall, summaries)",
  "chat.n_gpu_layers": "Chat (local model)",
};
const GPU_ORDER = Object.keys(GPU_SETTINGS);

function groupOf(key: string) {
  return key in GPU_SETTINGS ? "gpu" : key.split(".")[0];
}

/** The section in the URL's hash (#settings-chat, #workspaces). */
function useHash() {
  return useSyncExternalStore(
    (notify) => { window.addEventListener("hashchange", notify); return () => window.removeEventListener("hashchange", notify); },
    () => window.location.hash.slice(1),
    () => "",
  );
}

const DEVICE_SECTIONS = [
  { id: "workspaces", title: "Workspaces", desc: "Isolated memory stores, their roots and sources.", icon: Boxes, words: "workspaces roots sources" },
  { id: "connections", title: "Model connections", desc: "Model servers and company APIs that Chat, Echo and session recaps can use, each with its own address, key and model. Keys stay on this computer.", icon: Server, words: "model connections servers providers api key token url address openai anthropic gemini openrouter vllm ollama" },
  { id: "wsl", title: "WSL profiles", desc: "AI clients inside WSL distributions that use this installation.", icon: SquareTerminal, words: "wsl linux distributions profiles enroll" },
];

function matches(s: ConfigSetting, query: string) {
  const text = `${s.key} ${s.desc} ${s.help ?? ""} ${settingTitle(s.key)} ${GROUPS[groupOf(s.key)]?.title ?? ""}`.toLowerCase();
  return query.split(/\s+/).every((word) => text.includes(word));
}

const NO_SETTINGS: ConfigSetting[] = [];

/** The simple dashboard shows its short list (ADR 0182); an address that
 * names a section, such as #settings-chat or #workspaces, still opens it. */
export default function SettingsPage() {
  const ui = useUiMode();
  const hash = useHash();
  const section = hash.startsWith("settings-") || DEVICE_SECTIONS.some((d) => d.id === hash);
  if (!ui.known) return <div className="px-4 pt-6 sm:px-8"><Skeleton className="h-96 w-full rounded-xl" /></div>;
  if (ui.simple && !section) return <SimpleSettings />;
  return <AdvancedSettings simple={ui.simple} />;
}

function AdvancedSettings({ simple }: { simple: boolean }) {
  // Configuration is the installation's, the same in every workspace. It is
  // kept in memory only and not fetched again on focus, so a row being
  // edited never changes under the cursor (ADR 0152).
  const config = useCached("config", getConfig, { global: true, persist: false, revalidateOnFocus: false, revalidateOnJobs: false });
  const settings = config.data?.settings ?? NO_SETTINGS;
  useWhileWorking(settings.some((s) => s.choices?.some((choice) => choice.working)), config.refresh);
  const loading = config.loading;
  const error = config.error && !config.data ? config.error.message : "";
  const [query, setQuery] = useState("");
  const hash = useHash();
  const [windows, setWindows] = useState(false);
  const deviceSections = DEVICE_SECTIONS.filter((section) => section.id !== "wsl" || windows);

  async function load() {
    config.mutate(await getConfig());
  }

  useEffect(() => {
    getFsRoots().then((roots) => setWindows(roots.platform === "Windows")).catch(() => {});
  }, []);

  // Rows confirm success inline. Secret values never appear in these
  // messages: only the key does.
  async function saveValue(key: string, value: string, stopgap?: { until_tasks?: string; until_date?: string; until_commits?: string }) {
    try {
      await setConfigValue(key, value, stopgap);
      await load();
      if (key.startsWith("ui.") || key === "tasks.enabled") void refreshUiState();
      return true;
    } catch (e) {
      toast.error(`Could not save ${key}`, { description: e instanceof Error ? e.message : String(e) });
      return false;
    }
  }

  async function resetValue(s: ConfigSetting) {
    try {
      await resetConfigValue(s.key);
      await load();
      if (s.key.startsWith("ui.") || s.key === "tasks.enabled") void refreshUiState();
      return true;
    } catch (e) {
      toast.error(`Could not ${s.secret ? "remove" : "reset"} ${s.key}`, { description: e instanceof Error ? e.message : String(e) });
      return false;
    }
  }

  const header = (
    <PageHeader
      title="Settings"
      updating={config.refreshing}
      description={<>Saved to this device&apos;s <code className="rounded bg-muted px-1 text-xs">config.json</code>. Environment variables take precedence. Running servers apply changes when they restart.</>}
      actions={
        <InputGroup className="w-full bg-card sm:w-72">
          <InputGroupAddon><Search /></InputGroupAddon>
          <InputGroupInput aria-label="Filter settings" placeholder="Filter settings" value={query} onChange={(e) => setQuery(e.target.value)} />
        </InputGroup>
      }
    />
  );

  if (loading) return (
    <SplitPage header={header} list={<ListSkeleton count={12} />} listWidth="14rem">
      <Skeleton className="h-96 w-full rounded-xl" />
    </SplitPage>
  );

  const q = query.trim().toLowerCase();
  const groups: [string, ConfigSetting[]][] = [];
  const boardOff = settings.some((s) => s.key === "tasks.enabled" && s.value === false);
  for (const s of settings) {
    const name = groupOf(s.key);
    if (boardOff && (name === "dispatch" || (name === "tasks" && s.key !== "tasks.enabled"))) continue;
    const group = groups.find(([g]) => g === name);
    if (group) group[1].push(s);
    else groups.push([name, [s]]);
  }
  groups.find(([name]) => name === "gpu")?.[1].sort((a, b) => GPU_ORDER.indexOf(a.key) - GPU_ORDER.indexOf(b.key));
  const ids = [...groups.map(([name]) => `settings-${name}`), ...deviceSections.map((d) => d.id)];
  // Filtering searches every section; otherwise one section shows at a time.
  const current = ids.includes(hash) ? hash : ids[0];
  const visible = (id: string) => (q ? true : id === current);
  const found = groups
    .map(([name, items]) => [name, q ? items.filter((s) => matches(s, q)) : items] as [string, ConfigSetting[]])
    .filter(([name, items]) => items.length > 0 && visible(`settings-${name}`));
  const devices = deviceSections.filter((d) => (q ? d.words.includes(q) : d.id === current));

  return (
    <SplitPage
      header={header}
      listWidth="14rem"
      list={
        <nav aria-label="Settings sections" data-tour="settings-sections">
          <PaneHeading>Configuration</PaneHeading>
          <div className="space-y-0.5">
            {groups.map(([name, items]) => {
              const Icon = GROUPS[name]?.icon ?? Bot;
              const changed = items.filter((s) => s.source !== "default").length;
              const hits = q ? items.filter((s) => matches(s, q)).length : 0;
              return (
                <PaneLink key={name} href={`#settings-${name}`} selected={!q && current === `settings-${name}`} onClick={() => setQuery("")}
                  className={q && !hits ? "opacity-50" : undefined}>
                  <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  <span className="min-w-0 flex-1 truncate">{GROUPS[name]?.title ?? name}</span>
                  {(q ? hits : changed) > 0 && (
                    <span className="rounded-full bg-muted px-1.5 text-[10px] font-medium text-muted-foreground tabular-nums"
                      title={q ? `${hits} matching` : `${changed} changed from the default`}>
                      {q ? hits : changed}
                    </span>
                  )}
                </PaneLink>
              );
            })}
          </div>
          <PaneHeading>This device</PaneHeading>
          <div className="space-y-0.5">
            {deviceSections.map(({ id, title, icon: Icon }) => (
              <PaneLink key={id} href={`#${id}`} selected={!q && current === id} onClick={() => setQuery("")}>
                <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                <span className="min-w-0 flex-1 truncate">{title}</span>
              </PaneLink>
            ))}
          </div>
        </nav>
      }
    >
      {simple && (
        <div role="note" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted/50 px-4 py-2.5 text-sm">
          <p>These are the advanced settings: every setting, with its technical name.</p>
          <a href="#" className={buttonVariants({ variant: "outline", size: "sm" })}>Back to the short list</a>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-destructive">Settings could not load: {error}</p>}

      {found.map(([name, items]) => {
        const meta = GROUPS[name] ?? { title: name, desc: "", icon: Bot };
        let subgroup = "";
        return (
          <Card key={name} id={`settings-${name}`} className="gap-0 pb-0">
            <SectionHeader icon={meta.icon} title={meta.title} desc={meta.desc} />
            <CardContent className="@container mt-4 divide-y divide-border border-t border-border px-0">
              {items.map((s) => {
                const prefix = s.key.split(".").slice(0, -1).join(".");
                const heading = name === "gpu" ? GPU_SETTINGS[s.key]
                  : SUBGROUPS[prefix] && prefix !== subgroup ? SUBGROUPS[prefix] : "";
                subgroup = prefix;
                return (
                  <div key={s.key}>
                    {heading && (
                      <p className="bg-muted/40 px-4 py-1.5 text-xs font-medium text-muted-foreground sm:px-6">{heading}</p>
                    )}
                    <SettingRow setting={s} onSave={saveValue} onReset={resetValue} />
                    {s.key === "dispatch.github.floor" && <GitHubBudgetRow />}
                  </div>
                );
              })}
            </CardContent>
          </Card>
        );
      })}

      {devices.map(({ id, title, desc, icon }) => (
        <Card key={id} id={id}>
          <SectionHeader icon={icon} title={title} desc={desc} />
          <CardContent>{id === "connections" ? <ModelConnections onChanged={() => void load()} /> : id === "workspaces" ? <WorkspaceManager /> : <WslProfiles />}</CardContent>
        </Card>
      ))}

      {q && !found.length && !devices.length && (
        <Empty className="border border-dashed border-border">
          <EmptyHeader>
            <EmptyTitle>No matching settings</EmptyTitle>
            <EmptyDescription>Nothing matches &ldquo;{query}&rdquo;.</EmptyDescription>
          </EmptyHeader>
        </Empty>
      )}
    </SplitPage>
  );
}

function SectionHeader({ icon: Icon, title, desc }: { icon: LucideIcon; title: string; desc: string }) {
  return (
    <CardHeader className="flex items-center gap-3">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
        <Icon className="size-4" />
      </span>
      <div className="min-w-0">
        <CardTitle>{title}</CardTitle>
        {desc && <CardDescription className="text-xs">{desc}</CardDescription>}
      </div>
    </CardHeader>
  );
}

/** This device's gh calls in the last hour and the GitHub budget left, under
 * the floor setting (ADR 0326); read once when the section shows. */
function GitHubBudgetRow() {
  const [github, setGitHub] = useState<GitHubBudget | null>(null);
  useEffect(() => {
    let live = true;
    getDispatchGitHub().then((found) => { if (live) setGitHub(found); }).catch(() => {});
    return () => { live = false; };
  }, []);
  if (!github) return null;
  return <div className="px-4 pb-3 sm:px-6"><GitHubBudgetDetail github={github} /></div>;
}
