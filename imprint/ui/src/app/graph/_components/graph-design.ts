import type { GraphEdge, GraphNode } from "@/lib/types";

export type GraphDesign = "atlas" | "iris";

export interface AtlasGroup {
  hub: GraphNode;
  members: Set<string>;
}

export interface GraphLayout {
  design: GraphDesign;
  groups: AtlasGroup[];
}

/** Use the topic map's actual groups. In the overview each topic belongs
 * visually to its strongest hub project, with size breaking ties. Other links
 * still show, so a shared topic can bridge two islands. */
export function atlasGroups(nodes: GraphNode[], edges: GraphEdge[]): AtlasGroup[] {
  const hubs = new Map<string, AtlasGroup>();
  for (const n of nodes) {
    if (n.hub) hubs.set(n.id, { hub: n, members: new Set([n.id]) });
  }
  if (hubs.size) {
    for (const n of nodes) if (n.group) hubs.get(n.group)?.members.add(n.id);
  } else {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    // Give the seven projects with the widest topic coverage room for a
    // centre and one surrounding ring. Unassigned nodes stay on the map.
    const coverage = new Map<string, number>();
    for (const edge of edges) {
      if (byId.get(edge.source)?.kind === "project" && byId.get(edge.target)?.kind === "topic") {
        coverage.set(edge.source, (coverage.get(edge.source) ?? 0) + 1);
      }
    }
    const leaders = nodes.filter((n) => coverage.has(n.id))
      .sort((a, b) => coverage.get(b.id)! - coverage.get(a.id)! || b.count - a.count)
      .slice(0, 7);
    const candidates = new Set(leaders.map((n) => n.id));
    const owners = new Map<string, GraphEdge>();
    for (const edge of edges) {
      const project = byId.get(edge.source);
      if (!project || !candidates.has(edge.source) || byId.get(edge.target)?.kind !== "topic") continue;
      const best = owners.get(edge.target);
      if (!best || edge.weight > best.weight ||
        (edge.weight === best.weight && project.count > byId.get(best.source)!.count)) {
        owners.set(edge.target, edge);
      }
    }
    for (const { source, target } of owners.values()) {
      if (!hubs.has(source)) hubs.set(source, { hub: byId.get(source)!, members: new Set([source]) });
      hubs.get(source)!.members.add(target);
    }
    // A project with no topics of its own can join a shared topic's island.
    const shared = new Map<string, GraphEdge>();
    for (const edge of edges) {
      if (hubs.has(edge.source) || !owners.has(edge.target) || byId.get(edge.source)?.kind !== "project") continue;
      const best = shared.get(edge.source);
      if (!best || edge.weight > best.weight) shared.set(edge.source, edge);
    }
    for (const edge of shared.values()) hubs.get(owners.get(edge.target)!.source)!.members.add(edge.source);
  }
  return [...hubs.values()].sort((a, b) => b.members.size - a.members.size || b.hub.count - a.hub.count);
}
