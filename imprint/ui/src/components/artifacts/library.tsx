"use client";

import { useEffect, useState } from "react";
import { Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useNow } from "@/components/timestamp";
import { getArtifacts, type ArtifactFilters, type ArtifactLibrary } from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { ArtifactCardLink, kindOf } from "./artifact-card";

type Filter = "project" | "kind" | "agent" | "device" | "tag";
const ALL = "";

function FilterSelect({ label, value, options, onChange }: {
  label: string; value: string; options: { value: string; label: string }[]; onChange: (value: string) => void;
}) {
  const items = [{ value: ALL, label: `Any ${label.toLowerCase()}` }, ...options];
  return (
    <Select items={items} value={value} onValueChange={(next) => onChange((next as string | null) ?? ALL)}>
      <SelectTrigger aria-label={label} size="sm" className="w-40"><SelectValue /></SelectTrigger>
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

/** The library: every Artifact of the workspace as a card, pinned first and
 * then the newest, narrowed by the filters and the search box. */
export function ArtifactLibraryView({ onCount }: { onCount?: (count: number | undefined, updating: boolean) => void }) {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Record<Filter, string>>({ project: ALL, kind: ALL, agent: ALL, device: ALL, tag: ALL });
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

  return (
    <div className="space-y-4">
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
      </div>

      {data?.origin?.error && (
        <p role="alert" className="text-sm text-destructive">Artifacts cannot be shown on this device: {data.origin.error}</p>
      )}
      {list.error && !data && <p role="alert" className="text-sm text-destructive">Could not load Artifacts: {list.error.message}</p>}
      {data?.search === "text" && q && (
        <p className="text-xs text-muted-foreground">Matched by title, description, project and tags: searching their contents needs the memory search, which is not ready on this device yet.</p>
      )}

      {!data && !list.error && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="aspect-[4/3] rounded-xl" />)}
        </div>
      )}
      {data && (data.artifacts.length ? (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4" aria-label="Artifacts" data-tour="artifacts-list">
          {data.artifacts.map((card) => (
            <li key={card.id} className="flex"><ArtifactCardLink card={card} now={now} workspace={data.workspace} className="w-full" /></li>
          ))}
        </ul>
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

