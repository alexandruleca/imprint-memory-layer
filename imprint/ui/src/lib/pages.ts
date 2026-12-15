/** The dashboard's pages (ADR 0182). A page with a `simple` name is part of
 * the simple dashboard, under that name; the others show in the advanced
 * dashboard only and stay reachable by their address in both. This file
 * imports nothing, so tests read it too. */
/** Istaryo's five umbrellas, as the site and docs/README.md group the
 * product. Both dashboards list pages under them, in this order. */
export const UMBRELLAS = ["Imprint", "Echo", "Forge", "Mesh", "Core"] as const;
export type Umbrella = (typeof UMBRELLAS)[number];
export type Page = {
  href: string;
  /** Its name in the advanced dashboard. */
  label: string;
  /** Its name in the simple dashboard; absent when it is advanced only. */
  simple?: string;
  /** The umbrella it is listed under; Home has none and comes first. */
  umbrella?: Umbrella;
};

// Within an umbrella, in the advanced dashboard's order.
export const PAGES: Page[] = [
  { href: "/", label: "Dashboard", simple: "Home" },
  { href: "/search", label: "Search", simple: "Search", umbrella: "Imprint" },
  { href: "/projects", label: "Projects", simple: "Library", umbrella: "Imprint" },
  { href: "/sources", label: "Sources", umbrella: "Imprint" },
  { href: "/recordings", label: "Recordings", simple: "Recordings", umbrella: "Imprint" },
  { href: "/core", label: "Core memories", simple: "About you", umbrella: "Imprint" },
  { href: "/organize", label: "Organize", umbrella: "Imprint" },
  { href: "/topics", label: "Topics", umbrella: "Imprint" },
  { href: "/graph", label: "Graph", umbrella: "Imprint" },
  { href: "/chat", label: "Chat", simple: "Chat", umbrella: "Echo" },
  { href: "/voice", label: "Voice", simple: "Echo", umbrella: "Echo" },
  { href: "/reminders", label: "Reminders", simple: "Reminders", umbrella: "Echo" },
  { href: "/agents", label: "Agents", simple: "Tasks", umbrella: "Forge" },
  { href: "/skills", label: "Skills", simple: "Skills", umbrella: "Forge" },
  { href: "/artifacts", label: "Artifacts", simple: "Artifacts", umbrella: "Mesh" },
  { href: "/sync", label: "Sync", simple: "Devices", umbrella: "Mesh" },
  { href: "/settings", label: "Settings", simple: "Settings", umbrella: "Core" },
  { href: "/queue", label: "Queue", umbrella: "Core" },
  { href: "/commands", label: "Commands", umbrella: "Core" },
];

/** The page a path belongs to: "/projects/" and "/projects" are Projects. */
export function pageAt(pathname: string): Page | undefined {
  const path = pathname.replace(/\/+$/, "") || "/";
  return PAGES.find((page) => (page.href === "/" ? path === "/" : path === page.href || path.startsWith(`${page.href}/`)));
}

/** A page's name in a mode: its simple name there, when it has one. */
export function pageName(page: Page, simple: boolean): string {
  return simple && page.simple ? page.simple : page.label;
}
