"use client";

import Link from "next/link";
import { useState } from "react";
import { FileCode, FileText, Image as ImageIcon, LayoutTemplate, MonitorPlay, Pin, Shapes, Workflow, type LucideIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Timestamp } from "@/components/timestamp";
import { artifactThumbnailUrl, type ArtifactAuthor, type ArtifactCard as Card, type ArtifactKind } from "@/lib/api";
import { cn } from "@/lib/utils";

export const KINDS: Record<ArtifactKind, { label: string; icon: LucideIcon }> = {
  page: { label: "Page", icon: LayoutTemplate },
  document: { label: "Document", icon: FileText },
  diagram: { label: "Diagram", icon: Workflow },
  svg: { label: "SVG", icon: Shapes },
  image: { label: "Image", icon: ImageIcon },
  code: { label: "Code", icon: FileCode },
  demo: { label: "Demo", icon: MonitorPlay },
};

export const kindOf = (kind: string) => KINDS[kind as ArtifactKind] ?? { label: kind, icon: Shapes };

/** Who made it, as the person knows them: "You", or the agent and its client. */
export function authorName(by: ArtifactAuthor): string {
  if (by.kind === "user") return "You";
  if (by.kind === "system") return "Imprint";
  return [by.name, by.client && by.name ? `(${by.client})` : by.client].filter(Boolean).join(" ") || "An agent";
}

/** Where the dashboard opens an Artifact, or one of its Versions. */
export function artifactHref(id: string, version?: string, workspace?: string) {
  const qs = new URLSearchParams({ id });
  if (version) qs.set("v", version);
  if (workspace && workspace !== "default") qs.set("workspace", workspace);
  return `/artifacts/?${qs}`;
}

/** Its thumbnail, or its Kind and description while it has none. */
function Preview({ card, workspace }: { card: Card; workspace?: string }) {
  const [failed, setFailed] = useState(false);
  const { icon: Icon } = kindOf(card.kind);
  if (card.thumbnail && !failed) {
    return (
      <img src={artifactThumbnailUrl(card.id, card.latest, workspace)} alt="" loading="lazy" onError={() => setFailed(true)}
        className="size-full object-cover object-top" />
    );
  }
  return (
    <div className="flex size-full flex-col gap-2 p-4 text-left">
      <Icon className="size-5 text-muted-foreground" aria-hidden />
      <p className="line-clamp-4 text-xs leading-relaxed text-muted-foreground">{card.description}</p>
    </div>
  );
}

export function ArtifactCardLink({ card, now, workspace, className }: { card: Card; now: Date; workspace?: string; className?: string }) {
  const kind = kindOf(card.kind);
  return (
    <Link href={artifactHref(card.id, undefined, workspace)} aria-label={card.title}
      className={cn("group flex flex-col overflow-hidden rounded-xl border border-border bg-card text-card-foreground shadow-xs outline-none transition-colors hover:border-foreground/25 focus-visible:ring-2 focus-visible:ring-ring", className)}>
      <div className="relative aspect-[16/10] overflow-hidden border-b border-border bg-muted/40">
        <Preview card={card} workspace={workspace} />
        {card.pinned && (
          <span className="absolute top-2 right-2 rounded-full bg-background/90 p-1 shadow-xs" title="Pinned">
            <Pin className="size-3.5" aria-label="Pinned" />
          </span>
        )}
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5 p-3">
        <span className="truncate font-medium group-hover:underline">{card.title}</span>
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          <Badge variant="secondary">{kind.label}</Badge>
          {card.project && <span className="truncate">{card.project}</span>}
          {card.number > 1 && <span>v{card.number}</span>}
        </div>
        <div className="mt-auto flex items-center justify-between gap-2 pt-1 text-xs text-muted-foreground">
          <span className="truncate">{authorName(card.by)}</span>
          <Timestamp seconds={card.updated_at} now={now} className="shrink-0 tabular-nums" />
        </div>
      </div>
    </Link>
  );
}
