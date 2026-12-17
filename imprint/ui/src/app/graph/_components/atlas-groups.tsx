import { LayoutGrid, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { AtlasGroup } from "./graph-design";

export function AtlasGroups({ groups, total, active, onPick, open, onToggle }: {
  groups: AtlasGroup[];
  total: number;
  active: string | null;
  onPick: (id: string | null) => void;
  open: boolean;
  onToggle: () => void;
}) {
  if (!open) return (
    <Button size="sm" variant="outline" aria-label="Browse groups" onClick={onToggle} className="max-w-48 shadow-sm">
      <PanelLeftOpen aria-hidden />
      <span className="truncate">{groups.find((g) => g.hub.id === active)?.hub.label ?? "Groups"}</span>
    </Button>
  );
  return (
    <section aria-label="Atlas groups" className="flex max-h-full w-56 flex-col gap-1 overflow-hidden rounded-2xl border border-border bg-card/95 p-2 text-sm text-card-foreground shadow-lg">
      <div className="flex items-center justify-between pl-2 font-semibold">
        Groups
        <Button size="icon-sm" variant="ghost" aria-label="Collapse groups" onClick={onToggle}><PanelLeftClose aria-hidden /></Button>
      </div>
      <div className="overflow-y-auto">
        {[null, ...groups].map((group) => {
          const id = group?.hub.id ?? null;
          return (
            <Button key={id ?? "all"} variant="ghost" size="sm" aria-pressed={id === active}
              className="h-9 w-full justify-start gap-2.5 rounded-lg text-xs font-medium aria-pressed:bg-accent"
              onClick={() => onPick(id)} title={group?.hub.label}>
              {group ? <span className="mx-0.5 size-2.5 shrink-0 rounded-full" style={{ backgroundColor: group.hub.color }} /> : <LayoutGrid aria-hidden />}
              <span className="truncate">{group?.hub.label ?? "All groups"}</span>
              <span className="ml-auto text-xs text-muted-foreground tabular-nums">{group?.members.size ?? total}</span>
            </Button>
          );
        })}
      </div>
    </section>
  );
}
