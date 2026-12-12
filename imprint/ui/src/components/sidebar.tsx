"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMemo, useSyncExternalStore } from "react";
import { LogoMark } from "./logo-mark";
import {
  LayoutDashboard,
  Network,
  Search,
  MessageSquare,
  AudioLines,
  Tags,
  FolderOpen,
  FileCode,
  RefreshCw,
  Settings,
  Terminal,
  ListOrdered,
  Power,
  Bot,
  ChevronRight,
  Sparkles,
  Disc3,
  Shapes,
  WandSparkles,
  AlarmClock,
  Puzzle,
} from "lucide-react";
import { getVersion } from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { Button } from "@/components/ui/button";
import { Hint } from "@/components/hint";
import type { HaloLayout, LauncherRecorder, LauncherState } from "@/lib/launcher";
import type { WakeView } from "@/lib/wake";
import type { WakeReport } from "@/lib/wake-listener";
import { PAGES, pageName, type Page } from "@/lib/pages";
import { useUiMode } from "@/lib/ui-mode";

declare global {
  interface Window {
    electronAPI?: {
      isElectron: boolean;
      platform: string;
      requestMicrophoneAccess?: () => Promise<{ status: string }>;
      openMicrophoneSettings?: () => Promise<boolean>;
      close: () => void;
      quit: () => void;
      minimize: () => void;
      maximize: () => void;
      /** Person-acting secret from the launcher after a reload stripped the fragment (ADR 0368). */
      personActingSecret?: () => string | null;
      /** The desktop app follows the dashboard's theme choice (ADR 0154). */
      setTheme?: (choice: "light" | "dark" | "system") => void;
      openCompanion: () => void;
      closeCompanion: () => void;
      pinCompanion: (pinned: boolean) => void;
      recoverCompanion?: () => void;
      beginCompanionDrag?: (point: { x: number; y: number }) => void;
      moveCompanionDrag?: (point: { x: number; y: number }) => void;
      endCompanionDrag?: () => void;
      openDashboard?: () => void;
      /** Open the Agents window (ADR 0232), on a Task's drawer when one is given. */
      openAgents?: (task?: string) => void;
      launcherMenu?: () => void;
      beginLauncherDrag?: (point: { x: number; y: number }) => void;
      moveLauncherDrag?: (point: { x: number; y: number }) => void;
      endLauncherDrag?: () => void;
      reportRecorder?: (state: LauncherRecorder) => void;
      reportRecorderLevels?: (levels: [number, number]) => void;
      onRecorderCommand?: (callback: (command: { type: "start"; title: string; project: string; others: boolean } | { type: "stop" }) => void) => () => void;
      onDashboardGoto?: (callback: (page: string) => void) => () => void;
      getRecorder?: () => Promise<LauncherRecorder | null>;
      startRecording?: (options: { title: string; project: string; others: boolean; consent: true }) => void;
      stopRecording?: () => void;
      onRecorder?: (callback: (update: { state?: LauncherRecorder; levels?: [number, number] }) => void) => () => void;
      collapseCompanion?: () => void;
      toggleLauncherRing?: (focus?: "first" | "last" | null) => void;
      nudgeLauncher?: (delta: { x: number; y: number }) => void;
      getLauncherState?: () => Promise<LauncherState | null>;
      onLauncherState?: (callback: (state: LauncherState) => void) => () => void;
      getHaloLayout?: () => Promise<HaloLayout | null>;
      onHaloLayout?: (callback: (layout: HaloLayout | null) => void) => () => void;
      haloReady?: (seq: number) => void;
      haloAction?: (action: "dashboard" | "echo" | "record" | "agents" | "details" | "stop" | "close" | "microphone-settings") => void;
      haloSize?: (height: number) => void;
      getCompanionState?: () => Promise<{ open: boolean; docked?: boolean; pinned: boolean; shortcutAvailable?: boolean } | null>;
      setCompanionVisible?: (visible: boolean) => Promise<{ open: boolean; pinned: boolean; shortcutAvailable?: boolean } | null>;
      onCompanionState?: (callback: (state: { open: boolean; docked?: boolean; pinned: boolean }) => void) => () => void;
      watchCursor?: (callback: (point: { x: number; y: number }) => void) => () => void;
      /** "Hey Echo" (ADR 0137). */
      getWakeState?: () => Promise<WakeView | null>;
      onWakeState?: (callback: (state: WakeView) => void) => () => void;
      setWake?: (choice: { enabled: boolean; battery?: "listen" | "pause" }) => Promise<WakeView | null>;
      controlWake?: (action: "pause" | "resume" | "off") => void;
      reportMicrophone?: (on: boolean) => void;
      getWakeSession?: () => Promise<{ id: number; text: string | null } | null>;
      onWake?: (callback: (event: { type: "start"; id: number } | { type: "question"; id: number; text: string }) => void) => () => void;
      wakeDone?: (id: number, restore: boolean) => void;
      wakeListenerConfig?: () => Promise<{ battery: boolean } | null>;
      onWakeListenerConfig?: (callback: (config: { battery: boolean }) => void) => () => void;
      reportWakeListener?: (report: WakeReport) => void;
      /** The running job's progress record, which the app reads directly. */
      activity?: () => Promise<{ command: string; phase?: string; processed?: number; total?: number; unit?: string } | null>;
      /** A reminder rang (ADR 0158): a native notification while the dashboard is not in front. */
      notifyReminder?: (alert: { id: string; title: string; body: string }) => void;
      /** The user clicked a reminder's notification: open it on the Reminders page. */
      onReminderOpen?: (callback: (id: string) => void) => () => void;
    };
  }
}

type NavItem = { href: string; label: string; icon: typeof LayoutDashboard };

const ICONS: Record<string, typeof LayoutDashboard> = {
  "/": LayoutDashboard, "/search": Search, "/chat": MessageSquare, "/voice": AudioLines, "/recordings": Disc3,
  "/reminders": AlarmClock, "/artifacts": Shapes, "/core": Sparkles, "/skills": Puzzle, "/organize": WandSparkles, "/graph": Network,
  "/topics": Tags, "/projects": FolderOpen, "/sources": FileCode, "/queue": ListOrdered, "/agents": Bot,
  "/sync": RefreshCw, "/settings": Settings, "/commands": Terminal,
};

function items(pages: Page[], simple: boolean): NavItem[] {
  return pages.map((page) => ({ href: page.href, label: pageName(page, simple), icon: ICONS[page.href] }));
}

// Advanced: everyday pages first, without a heading; the rest in groups that collapse.
const ADVANCED_NAV: { title?: string; items: NavItem[] }[] = [
  { items: items(PAGES.filter((page) => page.group === "everyday"), false) },
  { title: "Memory", items: items(PAGES.filter((page) => page.group === "memory"), false) },
  { title: "Activity", items: items(PAGES.filter((page) => page.group === "activity"), false) },
  { title: "System", items: items(PAGES.filter((page) => page.group === "system"), false) },
];

// Simple (ADR 0182): the pages with a simple name, in three short runs that
// never collapse. Chat comes before Search there: asking is the usual start.
const SIMPLE_ORDER = ["/", "/chat", "/search", "/voice", "/recordings", "/reminders", "/agents", "/artifacts", "/projects", "/core", "/skills", "/sync", "/settings"];
const SIMPLE_PAGES = SIMPLE_ORDER.map((href) => PAGES.find((page) => page.href === href)!);
const SIMPLE_NAV: { title?: string; plain?: boolean; items: NavItem[] }[] = [
  { items: items(SIMPLE_PAGES.filter((page) => page.simpleGroup === "everyday"), true) },
  { title: "Your memory", plain: true, items: items(SIMPLE_PAGES.filter((page) => page.simpleGroup === "memory"), true) },
  { title: "This device", plain: true, items: items(SIMPLE_PAGES.filter((page) => page.simpleGroup === "device"), true) },
];

// Groups the viewer collapsed, remembered per browser; Memory starts open.
const COLLAPSED_KEY = "imprint.sidebar.collapsed";
const DEFAULT_COLLAPSED = ["Activity", "System"];

// What toggling stored, read back on every render; kept in memory too when
// storage is unavailable (private window, blocked site data).
const collapsedListeners = new Set<() => void>();
let collapsedFallback: string | null = null;

function readCollapsed(): string {
  try {
    return localStorage.getItem(COLLAPSED_KEY) ?? collapsedFallback ?? "";
  } catch {
    return collapsedFallback ?? "";
  }
}

function subscribeCollapsed(notify: () => void) {
  collapsedListeners.add(notify);
  window.addEventListener("storage", notify);
  return () => {
    collapsedListeners.delete(notify);
    window.removeEventListener("storage", notify);
  };
}

function parseCollapsed(raw: string): string[] {
  try {
    const saved = JSON.parse(raw);
    if (Array.isArray(saved)) return saved.filter((title) => typeof title === "string");
  } catch {
    // Nothing stored yet, or not ours: the defaults stand.
  }
  return DEFAULT_COLLAPSED;
}

function toggleCollapsed(title: string) {
  const collapsed = parseCollapsed(readCollapsed());
  const next = JSON.stringify(collapsed.includes(title) ? collapsed.filter((t) => t !== title) : [...collapsed, title]);
  collapsedFallback = next;
  try {
    localStorage.setItem(COLLAPSED_KEY, next);
  } catch {
    // Not remembered across reloads; the group still toggles.
  }
  collapsedListeners.forEach((notify) => notify());
}

function isActive(href: string, pathname: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

function NavLink({ href, label, icon: Icon, active }: NavItem & { active: boolean }) {
  return (
    // The hint names the page while the narrow sidebar hides labels.
    <Hint label={label} side="right" className="sm:hidden">
      <Link
        aria-label={label}
        data-tour={`nav-${href === "/" ? "home" : href.slice(1)}`}
        aria-current={active ? "page" : undefined}
        href={href}
        className={`flex items-center gap-2.5 px-3 py-2 rounded-md text-sm transition-colors ${
          active
            ? "bg-accent text-accent-foreground font-medium"
            : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
        }`}
      >
        <Icon className="w-4 h-4" />
        <span className="hidden sm:inline">{label}</span>
      </Link>
    </Hint>
  );
}

/** The frameless window's close, minimize and maximize buttons. The Agents
 * window, which has no sidebar, shows them in its top bar (ADR 0232). */
export function TrafficLights({ closeTitle = "Hide window (keep Imprint running)", className = "mb-3" }: {
  closeTitle?: string; className?: string;
} = {}) {
  const buttons = [
    { color: "#ff5f57", label: "×", title: closeTitle, action: () => window.electronAPI?.close() },
    { color: "#febc2e", label: "−", title: "Minimize", action: () => window.electronAPI?.minimize() },
    { color: "#28c840", label: "+", title: "Maximize", action: () => window.electronAPI?.maximize() },
  ];

  return (
    <div className={`app-no-drag flex gap-1.5 ${className}`}>
      {buttons.map(({ color, label, title, action }) => (
        <Hint key={title} label={title} side="bottom">
          <Button
            aria-label={title}
            onClick={action}
            className="group size-3 rounded-full border-0 p-0 transition-opacity hover:opacity-80"
            style={{ background: color }}
          >
            <span className="text-[7px] font-bold leading-none text-black/0 group-hover:text-black/50 select-none">
              {label}
            </span>
          </Button>
        </Hint>
      ))}
    </div>
  );
}

export function Sidebar() {
  const pathname = usePathname();
  // The same in every workspace; kept across pages and reloads (ADR 0152).
  const version = useCached("version", getVersion, { global: true, revalidateOnFocus: false, revalidateOnJobs: false, dedupeMs: 60_000 }).data?.version ?? "";
  const collapsedRaw = useSyncExternalStore(subscribeCollapsed, readCollapsed, () => "");
  const collapsed = useMemo(() => parseCollapsed(collapsedRaw), [collapsedRaw]);

  const isElectron = useSyncExternalStore(() => () => {}, () => !!window.electronAPI?.isElectron, () => false);
  const ui = useUiMode();
  // Nothing is drawn until the mode is known, so the simple dashboard never
  // flashes the advanced pages (this browser remembers the mode after the
  // first answer).
  const groups = !ui.known ? [] : ui.simple ? SIMPLE_NAV : ADVANCED_NAV;

  return (
    <aside className="w-16 sm:w-56 border-r border-border bg-card flex flex-col shrink-0 overflow-y-auto z-30">
      <div className={`p-4 border-b border-border ${isElectron ? "app-drag" : ""}`}>
        {isElectron && <TrafficLights />}
        <div className="flex items-center gap-2.5">
          <LogoMark className="size-7 shrink-0" />
          <div className="hidden sm:block">
            <h1 className="text-lg font-bold leading-tight tracking-tight">Imprint</h1>
            <p className="text-xs text-muted-foreground">{ui.known && ui.simple ? "Your AI memory" : "AI Memory Dashboard"}</p>
          </div>
        </div>
      </div>
      <nav aria-label="Pages" data-tour="sidebar" className="flex-1 p-2 space-y-0.5">
        {groups.map(({ title, items, ...group }) => {
          const plain = "plain" in group && group.plain === true;
          const current = items.some(({ href }) => isActive(href, pathname));
          // The open page's group stays open; the narrow sidebar shows every icon.
          const open = !title || plain || current || !collapsed.includes(title);
          const id = title ? `nav-${title.toLowerCase().replace(/\s+/g, "-")}` : undefined;
          return (
            <div key={title ?? "main"} className={title ? "pt-2" : undefined}>
              {title && (
                <>
                  <div className="mx-3 mb-1 border-t border-border sm:hidden" aria-hidden="true" />
                  {plain ? (
                    <p id={`${id}-title`} className="hidden px-3 py-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground sm:block">{title}</p>
                  ) : (
                    <button
                      type="button"
                      aria-expanded={open}
                      aria-controls={id}
                      disabled={current}
                      onClick={() => toggleCollapsed(title)}
                      className="hidden w-full items-center gap-1 px-3 py-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground hover:text-foreground disabled:cursor-default disabled:hover:text-muted-foreground sm:flex"
                    >
                      <ChevronRight className={`h-3 w-3 transition-transform ${open ? "rotate-90" : ""}`} aria-hidden="true" />
                      {title}
                    </button>
                  )}
                </>
              )}
              <div id={id} className={`space-y-0.5 ${open ? "" : "sm:hidden"}`}>
                {items.map((item) => (
                  <NavLink key={item.href} {...item} active={isActive(item.href, pathname)} />
                ))}
              </div>
            </div>
          );
        })}
      </nav>
      {isElectron && (
        <div className="p-2 border-t border-border">
          <Hint label="Quit Imprint and stop its background service" side="right">
            <Button
              variant="ghost"
              onClick={() => window.electronAPI?.quit()}
              aria-label="Quit Imprint"
              className="h-auto w-full justify-start gap-2.5 px-3 py-2 font-normal text-muted-foreground"
            >
              <Power className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span className="hidden sm:inline">Quit Imprint</span>
            </Button>
          </Hint>
        </div>
      )}
      <div className="truncate border-t border-border p-3 text-center text-[11px] text-muted-foreground sm:text-left sm:text-xs" title={version ? `Imprint ${version}` : undefined}>
        <span className="hidden sm:inline">Imprint </span>{version || "…"}
      </div>
    </aside>
  );
}
