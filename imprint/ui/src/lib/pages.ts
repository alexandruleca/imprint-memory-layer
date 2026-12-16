import {
  Activity, AlarmClock, AudioLines, Bot, Disc3, FileCode, FolderOpen, History, Inbox, Layers, LayoutDashboard, ListOrdered,
  MessageSquare, Network, NotebookPen, Puzzle, RefreshCw, Search, Settings, Shapes, Sparkles, SquareKanban, Tags, Terminal, WandSparkles,
  Wrench, type LucideIcon,
} from "lucide-react";

/** Where a page is reached from (ADR 0442): the top row's three tabs, its Echo
 * button, or its gear (Settings). The pages of one area are each other's
 * siblings, listed in the row below the top row. */
export const AREAS = ["Imprint", "Forge", "Artifacts", "Echo", "Settings"] as const;
export type Area = (typeof AREAS)[number];
/** The areas that are tabs; Echo is a button with its ask box, Settings the gear. */
export const TAB_AREAS = ["Imprint", "Forge", "Artifacts"] as const satisfies readonly Area[];

type Names = {
  /** Its name in the advanced dashboard. */
  label: string;
  /** Its name in the simple dashboard; absent when it is advanced only. */
  simple?: string;
  icon: LucideIcon;
  /** Home's row lists it too, under this name when one is given. */
  home?: true | string;
};
/** A part of a page with an address of its own (/agents/#board), which the navigation lists as a page. */
export type PageTab = Names & { hash: string };
export type Page = Names & {
  href: string;
  /** The area it is listed in; Home has none: the logo opens it. */
  area?: Area;
  /** Listed in the page's place, each opened by its hash. */
  tabs?: readonly PageTab[];
};

/** The Agents page's tabs. The simple dashboard has no session history (ADR 0217) and no Mend log (ADR 0315). */
export const AGENTS_TABS = [
  { hash: "live", label: "Live", simple: "Live", icon: Activity, home: "Live agents" },
  { hash: "needs-you", label: "Needs you", simple: "Needs you", icon: Inbox, home: true },
  { hash: "board", label: "Board", simple: "Board", icon: SquareKanban, home: true },
  { hash: "features", label: "Features", simple: "Features", icon: Layers },
  { hash: "history", label: "History", icon: History },
  { hash: "mend", label: "Mend", icon: Wrench },
] as const satisfies readonly PageTab[];
export type AgentsTab = (typeof AGENTS_TABS)[number]["hash"];

/** The dashboard's pages (ADR 0182), in the order their area and Home's row
 * list them: one line adds a page to the navigation. A page with a `simple`
 * name is part of the simple dashboard, under that name; the others show in
 * the advanced dashboard only and stay reachable by their address in both. */
export const PAGES: readonly Page[] = [
  { href: "/", label: "Dashboard", simple: "Home", icon: LayoutDashboard },
  { href: "/search", label: "Search", simple: "Search", area: "Imprint", icon: Search, home: true },
  { href: "/notes", label: "Notes", simple: "Notes", area: "Imprint", icon: NotebookPen, home: true },
  { href: "/projects", label: "Projects", simple: "Library", area: "Imprint", icon: FolderOpen, home: true },
  { href: "/sources", label: "Sources", area: "Imprint", icon: FileCode },
  { href: "/core", label: "Core memories", simple: "About you", area: "Imprint", icon: Sparkles },
  { href: "/organize", label: "Organize", area: "Imprint", icon: WandSparkles },
  { href: "/topics", label: "Topics", area: "Imprint", icon: Tags },
  { href: "/graph", label: "Graph", area: "Imprint", icon: Network },
  { href: "/chat", label: "Chat", simple: "Chat", area: "Echo", icon: MessageSquare, home: true },
  { href: "/voice", label: "Voice", simple: "Voice", area: "Echo", icon: AudioLines },
  { href: "/reminders", label: "Reminders", simple: "Reminders", area: "Echo", icon: AlarmClock },
  { href: "/recordings", label: "Recordings", simple: "Recordings", area: "Echo", icon: Disc3 },
  { href: "/agents", label: "Agents", simple: "Tasks", area: "Forge", icon: Bot, tabs: AGENTS_TABS },
  { href: "/skills", label: "Skills", simple: "Skills", area: "Forge", icon: Puzzle },
  { href: "/artifacts", label: "Artifacts", simple: "Artifacts", area: "Artifacts", icon: Shapes, home: true },
  { href: "/settings", label: "Settings", simple: "Settings", area: "Settings", icon: Settings },
  { href: "/sync", label: "Devices and sync", simple: "Devices", area: "Settings", icon: RefreshCw },
  { href: "/queue", label: "Queue", area: "Settings", icon: ListOrdered },
  { href: "/commands", label: "Commands", area: "Settings", icon: Terminal },
];

/** The page a path belongs to: "/projects/" and "/projects" are Projects. */
export function pageAt(pathname: string): Page | undefined {
  const path = pathname.replace(/\/+$/, "") || "/";
  return PAGES.find((page) => (page.href === "/" ? path === "/" : path === page.href || path.startsWith(`${page.href}/`)));
}

/** A page's or a tab's name in a mode: its simple name there, when it has one. */
export function pageName(page: Names, simple: boolean): string {
  return simple && page.simple ? page.simple : page.label;
}

/** One link of the navigation: a page, or one tab of a page that has tabs. */
export type NavEntry = { href: string; name: string; icon: LucideIcon; page: Page; tab?: string };

/** A page's links in a mode, none when the mode does not list it. */
export function boardTab(hash: string) {
  return hash === "board" || hash === "features" || hash === "mend";
}

export function pageEntries(page: Page, simple: boolean, board = true): NavEntry[] {
  if (simple && !page.simple) return [];
  if (!page.tabs) return [{ href: page.href, name: pageName(page, simple), icon: page.icon, page }];
  return page.tabs.filter((tab) => (!simple || tab.simple) && (board || !boardTab(tab.hash)))
    .map((tab) => ({ href: `${page.href}/#${tab.hash}`, name: pageName(tab, simple), icon: tab.icon, page, tab: tab.hash }));
}

/** An area's links in a mode: what the row below the top row lists on each of its pages. */
export function areaEntries(area: Area, simple: boolean, board = true): NavEntry[] {
  return PAGES.filter((page) => page.area === area).flatMap((page) => pageEntries(page, simple, board));
}

/** Home's links: the daily pages of every area. */
export function homeEntries(simple: boolean, board = true): NavEntry[] {
  return PAGES.flatMap((page) => pageEntries(page, simple, board).flatMap((entry) => {
    const home = (page.tabs?.find((tab) => tab.hash === entry.tab) ?? page).home;
    return home ? [{ ...entry, name: typeof home === "string" ? home : entry.name }] : [];
  }));
}
