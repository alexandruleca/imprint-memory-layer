"use client";

import { useEffect, useState } from "react";
import { LayoutGrid, Rows3, Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { useNow } from "@/components/timestamp";
import { getArtifacts, type ArtifactCard, type ArtifactFilters, type ArtifactLibrary } from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { useStoredString } from "@/lib/use-stored";
import { ArtifactCardLink, ArtifactRowLink, kindOf } from "./artifact-card";

/** How the library lays its Artifacts out, kept per browser: large pictures, or dense rows. */
export type LibraryDensity = "gallery" | "list";
export const DENSITY_KEY = "imprint.artifacts.density";

type Filter = "project" | "kind" | "agent" | "device" | "tag";
const ALL = "";

function FilterSelect({ label, value, options, onChange }: {
  label: string; value: string; options: { value: string; label: string }[]; onChange: (value: string) => void;
}) {
  const items = [{ value: ALL, label: `Any ${label.toLowerCase()}` }, ...options];
  return (
    <Select items={items} value={value} onValueChange={(next) => onChange((next as string | null) ?? ALL)}>
      <SelectTrigger aria-label={label} size="sm" className="w-[calc(50%-0.25rem)] sm:w-40"><SelectValue /></SelectTrigger>
      <SelectContent>
        {items.map((item) => <SelectItem key={item.value || "all"} value={item.value}>{item.label}</SelectItem>)}
      </SelectContent>
    </Select>
  );
}

/** An agent filter value: `client:<client>` or `agent:<name>`. */
function agentFilter(value: string): ArtifactFilters {
  const [kind, ...rest] = value.split(":");
  const name = rest.join(":");
  return kind === "client" ? { client: name } : kind === "agent" ? { agent: name } : {};
}

function useDebounced(value: string, ms: number) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** The density switch: Gallery or List, remembered in this browser. */
function DensitySwitch({ value, onChange }: { value: LibraryDensity; onChange: (value: LibraryDensity) => void }) {
  return (
    <ToggleGroup aria-label="Layout" variant="outline" size="sm" spacing={0} value={[value]}
      onValueChange={(next) => { if (next[0]) onChange(next[0] as LibraryDensity); }}>
      <ToggleGroupItem value="gallery" aria-label="Gallery" title="Gallery: large pictures"
        className="text-muted-foreground aria-pressed:text-foreground"><LayoutGrid /></ToggleGroupItem>
      <ToggleGroupItem value="list" aria-label="List" title="List: dense rows"
        className="text-muted-foreground aria-pressed:text-foreground"><Rows3 /></ToggleGroupItem>
    </ToggleGroup>
  );
}

/** The library: every Artifact of the workspace, pinned first and then the
 * newest (or as the search ranks them), narrowed by the filters and the
 * search box, as a gallery of large
 * pictures or as dense rows. */
export function ArtifactLibraryView({ onCount }: { onCount?: (count: number | undefined, updating: boolean) => void }) {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Record<Filter, string>>({ project: ALL, kind: ALL, agent: ALL, device: ALL, tag: ALL });
  const [stored, setDensity] = useStoredString(DENSITY_KEY);
  const density: LibraryDensity = stored === "list" ? "list" : "gallery";
  const q = useDebounced(query.trim(), 250);
  const asked: ArtifactFilters = {
    q, project: filters.project, kind: filters.kind, device: filters.device, tag: filters.tag, ...agentFilter(filters.agent),
  };
  const key = `artifacts:${JSON.stringify(asked)}`;
  const list = useCached<ArtifactLibrary>(key, () => getArtifacts(asked), { revalidateOnDataChange: true, workspaceOf: (d) => d.workspace || null });
  const data = list.data;
  const now = useNow();
  const set = (name: Filter) => (value: string) => setFilters({ ...filters, [name]: value });
  const filtered = !!q || Object.values(filters).some(Boolean);

  useEffect(() => { onCount?.(data?.total, list.refreshing); }, [data?.total, list.refreshing, onCount]);

  const options = data?.options;
  const agents = options ? [
    ...options.agents.map((name) => ({ value: `agent:${name}`, label: name })),
    ...options.clients.map((client) => ({ value: `client:${client}`, label: `Any ${client} agent` })),
  ] : [];
  const workspace = data?.workspace;
  const grid = (cards: ArtifactCard[]) => density === "gallery" ? (
    <ul className="grid grid-cols-1 gap-x-4 gap-y-5 min-[440px]:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4" aria-label="Artifacts" data-density="gallery">
      {cards.map((card) => (
        <li key={card.id} className="flex min-w-0"><ArtifactCardLink card={card} now={now} workspace={workspace} className="w-full" /></li>
      ))}
    </ul>
  ) : (
    <ul className="divide-y divide-border/70 rounded-2xl border border-border bg-card p-1" aria-label="Artifacts" data-density="list">
      {cards.map((card) => <li key={card.id} className="min-w-0 py-0.5"><ArtifactRowLink card={card} now={now} workspace={workspace} /></li>)}
    </ul>
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2" data-tour="artifacts-filters">
        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input aria-label="Search Artifacts" placeholder="Search titles, descriptions and contents" value={query}
            onChange={(e) => setQuery(e.target.value)} className="h-8 pl-8" />
        </div>
        {options && (
          <>
            {options.projects.length > 0 && <FilterSelect label="Project" value={filters.project} onChange={set("project")}
              options={options.projects.map((p) => ({ value: p, label: p }))} />}
            {options.kinds.length > 1 && <FilterSelect label="Kind" value={filters.kind} onChange={set("kind")}
              options={options.kinds.map((k) => ({ value: k, label: kindOf(k).label }))} />}
            {agents.length > 1 && <FilterSelect label="Made by" value={filters.agent} onChange={set("agent")} options={agents} />}
            {options.devices.length > 1 && <FilterSelect label="Device" value={filters.device} onChange={set("device")}
              options={options.devices.map((d) => ({ value: d.id, label: d.name || d.id.slice(0, 8) }))} />}
            {options.tags.length > 0 && <FilterSelect label="Tag" value={filters.tag} onChange={set("tag")}
              options={options.tags.map((t) => ({ value: t, label: t }))} />}
          </>
        )}
        {filtered && (
          <Button variant="ghost" size="sm" onClick={() => { setQuery(""); setFilters({ project: ALL, kind: ALL, agent: ALL, device: ALL, tag: ALL }); }}>
            <X /> Clear
          </Button>
        )}
        <div className="ml-auto flex items-center gap-2">
          {data && filtered && <span className="text-xs text-muted-foreground tabular-nums" role="status">{data.artifacts.length} of {data.total}</span>}
          <DensitySwitch value={density} onChange={setDensity} />
        </div>
      </div>

      {data?.origin?.error && (
        <p role="alert" className="text-sm text-destructive">Artifacts cannot be shown on this device: {data.origin.error}</p>
      )}
      {list.error && !data && <p role="alert" className="text-sm text-destructive">Could not load Artifacts: {list.error.message}</p>}
      {data?.search === "text" && q && (
        <p className="text-xs text-muted-foreground">Matched by title, description, project and tags: searching their contents needs the memory search, which is not ready on this device yet.</p>
      )}

      {!data && !list.error && (density === "gallery" ? (
        <div className="grid grid-cols-1 gap-x-4 gap-y-5 min-[440px]:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
          {Array.from({ length: 8 }, (_, i) => (
            <div key={i} className="space-y-3 p-1.5"><Skeleton className="aspect-[16/10] rounded-xl" /><Skeleton className="h-4 w-3/4" /><Skeleton className="h-3 w-1/2" /></div>
          ))}
        </div>
      ) : (
        <div className="space-y-2">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-14 rounded-xl" />)}</div>
      ))}
      {data && (data.artifacts.length ? (
        <div data-tour="artifacts-list">{grid(data.artifacts)}</div>
      ) : (
        <Empty className="border border-dashed border-border" data-tour="artifacts-list">
          <EmptyHeader>
            <EmptyTitle>{filtered ? "No Artifact matches" : "No Artifacts yet"}</EmptyTitle>
            <EmptyDescription>
              {filtered
                ? "Try other words, or clear the filters."
                : "When an agent makes something for you to look at, such as a page, a report, a diagram or a mockup, it appears here. Ask one: “Make it an Artifact.”"}
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ))}
    </div>
  );
}
