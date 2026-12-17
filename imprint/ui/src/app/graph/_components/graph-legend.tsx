"use client";

import { Eye, EyeOff } from "lucide-react";
import { Hint } from "@/components/hint";
import { Button } from "@/components/ui/button";
import type { GraphEdgeKind, GraphNodeKind } from "@/lib/types";
import { EDGE_KINDS, KIND_ORDER, KINDS } from "./graph-style";

/** Node swatch: projects in their own colours (a spectrum stands for
 * "each project has its colour"), topics as rings, the rest solid. */
function Swatch({ kind }: { kind: GraphNodeKind }) {
  const color = KINDS[kind].color;
  if (kind === "project") {
    return <span className="size-3 rounded-full bg-[conic-gradient(#ff6b6b,#fbbf24,#34d399,#38bdf8,#a78bfa,#f472b6,#ff6b6b)]" aria-hidden />;
  }
  if (kind === "topic") {
    return <span className="size-3 rounded-full border-[1.5px]" style={{ borderColor: color, background: `color-mix(in oklab, ${color} 10%, transparent)` }} aria-hidden />;
  }
  return <span className="size-2.5 rounded-full" style={{ background: color }} aria-hidden />;
}

function EdgeSample({ kind }: { kind: GraphEdgeKind }) {
  const style = EDGE_KINDS[kind];
  if (style.grouped) {
    // Topic to topic: a heavier line between two rings.
    return (
      <svg width="18" height="8" viewBox="0 0 18 8" aria-hidden className="shrink-0">
        <line x1="5" y1="4" x2="13" y2="4" stroke={style.grouped} strokeWidth="2.5" />
        <circle cx="3" cy="4" r="2.2" fill="none" stroke={style.grouped} strokeWidth="1.3" />
        <circle cx="15" cy="4" r="2.2" fill="none" stroke={style.grouped} strokeWidth="1.3" />
      </svg>
    );
  }
  return (
    <svg width="18" height="8" viewBox="0 0 18 8" aria-hidden className="shrink-0">
      <line x1="1" y1="4" x2={style.arrow ? 13 : 17} y2="4" stroke={style.color ?? "var(--muted-foreground)"} strokeWidth="1.5" strokeDasharray={style.dash?.join(" ")} />
      {style.arrow && <path d="M12 1 L17 4 L12 7 Z" fill={style.color} />}
    </svg>
  );
}

export function GraphLegend({
  counts,
  hidden,
  onToggle,
  edgeKinds,
  shown,
  more = [],
  onMore,
  listed = [],
}: {
  /** Nodes of each kind in this scope, before hiding. */
  counts: Record<GraphNodeKind, number>;
  hidden: Set<GraphNodeKind>;
  onToggle: (kind: GraphNodeKind) => void;
  edgeKinds: GraphEdgeKind[];
  shown: { nodes: number; edges: number };
  /** Kinds the scope lists only the largest of. */
  more?: GraphNodeKind[];
  /** Raise "Items per group", when that would list more. */
  onMore?: () => void;
  /** Kinds listed even without nodes here, so they can be shown again (the
   * topic map leaves projects out while they are hidden). */
  listed?: GraphNodeKind[];
}) {
  const limited = KIND_ORDER.filter((k) => more.includes(k) && counts[k] > 0);
  const kinds = KIND_ORDER.filter((k) => counts[k] > 0 || listed.includes(k));
  return (
    <div className="max-w-[calc(100vw-1.5rem)] rounded-2xl border border-border bg-card/95 p-2 text-xs shadow-lg sm:w-56">
      <ul aria-label="Node kinds" className="flex flex-wrap sm:block sm:space-y-0.5">
        {kinds.map((kind) => {
          const visible = !hidden.has(kind);
          const Toggle = visible ? Eye : EyeOff;
          return (
            <li key={kind}>
              <Hint label={`${visible ? "Hide" : "Show"} ${KINDS[kind].plural.toLowerCase()}`} side="right">
                <Button
                  variant="ghost"
                  aria-pressed={visible}
                  onClick={() => onToggle(kind)}
                  className="group h-auto w-full justify-start gap-2 px-1.5 py-1 text-left text-xs font-normal"
                >
                  <span className={`grid size-3 place-items-center ${visible ? "" : "opacity-40"}`}><Swatch kind={kind} /></span>
                  <span className={`flex-1 ${visible ? "text-foreground" : "text-muted-foreground line-through"}`}>{KINDS[kind].plural}</span>
                  {counts[kind] > 0 && <span className="tabular-nums text-muted-foreground">{counts[kind]}</span>}
                  <Toggle className="size-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden />
                </Button>
              </Hint>
            </li>
          );
        })}
      </ul>
      {edgeKinds.length > 0 && (
        <ul aria-label="Connections" className="mt-1.5 hidden space-y-1 border-t border-border px-1.5 pt-2 sm:block">
          {edgeKinds.map((kind) => (
            <li key={kind} className="flex items-center gap-2 text-muted-foreground">
              <EdgeSample kind={kind} />
              {EDGE_KINDS[kind].label}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 border-t border-border px-1.5 pt-1.5 text-[11px] text-muted-foreground">
        {shown.nodes} {shown.nodes === 1 ? "node" : "nodes"} · {shown.edges} {shown.edges === 1 ? "connection" : "connections"}
      </p>
      {limited.length > 0 && (
        <p className="mt-1 px-1.5 text-[11px] text-muted-foreground">
          Largest {limited.map((k) => KINDS[k].plural.toLowerCase()).join(" and ")} only.
          {onMore && (
            <Button variant="link" size="xs" onClick={onMore} className="ml-1 h-auto px-0 text-[11px]">Show more</Button>
          )}
        </p>
      )}
    </div>
  );
}
