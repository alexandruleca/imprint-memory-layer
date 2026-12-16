"use client";

import Link from "next/link";
import { useState } from "react";
import {
  FileCode, FileText, Frame, Globe, Image as ImageIcon, LayoutTemplate, MessageSquareText, MonitorPlay, Pin, Presentation, Shapes, Workflow, type LucideIcon,
} from "lucide-react";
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
  deck: { label: "Deck", icon: Presentation },
  canvas: { label: "Canvas", icon: Frame },
};

export const kindOf = (kind: string) => KINDS[kind as ArtifactKind] ?? { label: kind, icon: Shapes };

/** Who made it, as the person knows them: "You", or the agent and its client. */
export function authorName(by: ArtifactAuthor): string {
  if (by.kind === "user") return "You";
  if (by.kind === "system") return "Istaryo";
  return [by.name, by.client && by.name ? `(${by.client})` : by.client].filter(Boolean).join(" ") || "An agent";
}

/** Where the dashboard opens an Artifact, or one of its Versions. */
export function artifactHref(id: string, version?: string, workspace?: string) {
  const qs = new URLSearchParams({ id });
  if (version) qs.set("v", version);
  if (workspace && workspace !== "default") qs.set("workspace", workspace);
  return `/artifacts/?${qs}`;
}

/** An Artifact's Kind as a small chip: its icon and name. */
export function KindChip({ kind, className }: { kind: string; className?: string }) {
  const { icon: Icon, label } = kindOf(kind);
  return (
    <span className={cn("inline-flex shrink-0 items-center gap-1 rounded-md border border-border bg-background/80 px-1.5 py-0.5 text-[11px] leading-4 font-medium text-muted-foreground", className)}>
      <Icon className="size-3" aria-hidden /> {label}
    </span>
  );
}

/** A project's dot: one hue per name, the same wherever it shows. */
export function ProjectDot({ name, className }: { name: string | null; className?: string }) {
  let hue = 0;
  for (const ch of name ?? "") hue = (hue * 31 + ch.charCodeAt(0)) % 360;
  return (
    <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full", className)}
      style={{ background: name ? `oklch(0.68 0.14 ${hue})` : "var(--muted-foreground)" }} />
  );
}

/** A Version's thumbnail, or a quiet poster of its Kind with the
 * description while it has none (or it would not load). */
export function ArtifactThumb({ id, version, kind, has, description, workspace, compact = false }: {
  id: string; version: string; kind: string; has: boolean; description?: string; workspace?: string; compact?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  const { icon: Icon } = kindOf(kind);
  if (has && !failed) {
    return (
      <img src={artifactThumbnailUrl(id, version, workspace)} alt="" loading="lazy" onError={() => setFailed(true)}
        className="size-full object-cover object-top" />
    );
  }
  return (
    <div className="relative flex size-full flex-col justify-end overflow-hidden bg-gradient-to-br from-muted to-transparent p-3 text-left">
      <Icon className={cn("absolute text-foreground/[0.07]", compact ? "-right-2 -bottom-3 size-14" : "-right-4 -bottom-6 size-32")} aria-hidden />
      {!compact && description && (
        <p className="relative line-clamp-3 max-w-[88%] text-xs leading-relaxed text-muted-foreground">{description}</p>
      )}
    </div>
  );
}

type Signal = { key: string; icon: LucideIcon; count: number; label: string; className?: string };

/** What waits on an Artifact: its open Comments, live Public links and
 * Demos, each with its count; nothing when none does. */
export function signalsOf(card: Pick<Card, "comments_open" | "links_live" | "demos">): Signal[] {
  const open = card.comments_open ?? 0;
  const live = card.links_live ?? 0;
  const demos = card.demos ?? 0;
  return [
    open ? { key: "comments", icon: MessageSquareText, count: open, label: open === 1 ? "1 open Comment" : `${open} open Comments`,
      className: "text-amber-700 dark:text-amber-300" } : null,
    live ? { key: "links", icon: Globe, count: live, label: live === 1 ? "1 live Public link" : `${live} live Public links`,
      className: "text-emerald-700 dark:text-emerald-300" } : null,
    demos ? { key: "demos", icon: MonitorPlay, count: demos, label: demos === 1 ? "1 Demo" : `${demos} Demos` } : null,
  ].filter((signal): signal is Signal => signal !== null);
}

/** The pin and the signals of a card, each said in words to assistive technology. */
export function Signals({ card, className }: { card: Card; className?: string }) {
  const signals = signalsOf(card);
  if (!signals.length && !card.pinned) return null;
  return (
    <span className={cn("inline-flex items-center gap-2 text-xs", className)}>
      {card.pinned && <Pin className="size-3.5" aria-label="Pinned" />}
      {signals.map(({ key, icon: Icon, count, label, className: tone }) => (
        <span key={key} title={label} data-signal={key} className={cn("inline-flex items-center gap-1 font-medium tabular-nums", tone)}>
          <Icon className="size-3.5" aria-hidden /><span aria-hidden>{count}</span><span className="sr-only">{label}</span>
        </span>
      ))}
    </span>
  );
}

/** A card link's name: its title, then whether it is pinned and what waits on
 * it, since a link's label is all assistive technology says of it. */
function cardName(card: Card) {
  return [card.title, card.pinned ? "Pinned" : null, ...signalsOf(card).map((signal) => signal.label)]
    .filter(Boolean).join(", ");
}

/** "v3 · Darker header": the latest Version and its note, or the Version alone. */
function latestLine(card: Card) {
  return card.latest_note ? `v${card.number} · ${card.latest_note}` : `v${card.number}`;
}

/** A library card: the latest Version's picture large, then what it is,
 * where it belongs, its latest Version and who changed it when. */
export function ArtifactCardLink({ card, now, workspace, className }: { card: Card; now: Date; workspace?: string; className?: string }) {
  const overlay = "border-black/5 bg-white/90 text-zinc-700 shadow-xs backdrop-blur dark:border-white/10 dark:bg-zinc-900/85 dark:text-zinc-200";
  return (
    <Link href={artifactHref(card.id, undefined, workspace)} aria-label={cardName(card)}
      className={cn("group flex min-w-0 flex-col gap-3 rounded-2xl p-1.5 outline-none transition-colors hover:bg-muted/50 focus-visible:ring-3 focus-visible:ring-ring/50", className)}>
      <div className="relative aspect-[16/10] overflow-hidden rounded-xl border border-border bg-muted/40 shadow-xs transition-[box-shadow,translate] duration-200 group-hover:-translate-y-0.5 group-hover:shadow-md">
        <ArtifactThumb id={card.id} version={card.latest} kind={card.kind} has={card.thumbnail} description={card.description} workspace={workspace} />
        <div className="pointer-events-none absolute inset-x-0 top-0 flex items-start justify-between gap-2 p-2">
          <KindChip kind={card.kind} className={overlay} />
          <Signals card={card} className={cn("rounded-md border px-1.5 py-0.5", overlay)} />
        </div>
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-1 px-1 pb-1">
        <span className="line-clamp-2 text-sm leading-snug font-medium tracking-tight group-hover:underline group-hover:underline-offset-2">{card.title}</span>
        <span className="truncate text-xs text-muted-foreground" title={card.latest_note || undefined}>{latestLine(card)}</span>
        <span className="mt-auto flex min-w-0 items-center gap-1.5 pt-1 text-xs text-muted-foreground">
          <ProjectDot name={card.project} />
          <span className="min-w-0 truncate">{card.project ?? "No project"}</span>
          <span aria-hidden>·</span>
          <span className="min-w-0 truncate">{authorName(card.by)}</span>
          <Timestamp seconds={card.updated_at} now={now} className="ml-auto shrink-0 pl-1 tabular-nums" />
        </span>
      </div>
    </Link>
  );
}

/** A library row: the same facts, dense, for scanning many at once. */
export function ArtifactRowLink({ card, now, workspace }: { card: Card; now: Date; workspace?: string }) {
  const { icon: Icon, label } = kindOf(card.kind);
  return (
    <Link href={artifactHref(card.id, undefined, workspace)} aria-label={cardName(card)}
      className="group grid min-w-0 grid-cols-[4.5rem_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-xl px-2 py-2 outline-none transition-colors hover:bg-muted/60 focus-visible:ring-3 focus-visible:ring-ring/50 sm:grid-cols-[5.5rem_minmax(0,1fr)_auto_10rem] sm:gap-x-4">
      <span className="relative row-span-2 aspect-[16/10] overflow-hidden rounded-md border border-border bg-muted/40 sm:row-span-1">
        <ArtifactThumb id={card.id} version={card.latest} kind={card.kind} has={card.thumbnail} workspace={workspace} compact />
      </span>
      <span className="min-w-0">
        <span className="flex min-w-0 items-center gap-1.5">
          <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-label={label} />
          <span className="truncate text-sm font-medium group-hover:underline group-hover:underline-offset-2">{card.title}</span>
        </span>
        <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
          <ProjectDot name={card.project} />
          <span className="shrink-0">{card.project ?? "No project"}</span>
          <span aria-hidden>·</span>
          <span className="min-w-0 truncate">{latestLine(card)}</span>
        </span>
      </span>
      <span className="col-start-2 min-w-0 sm:col-start-auto sm:justify-self-end">
        <Signals card={card} className="text-muted-foreground" />
      </span>
      <span className="col-start-3 row-start-1 flex flex-col items-end text-right text-xs text-muted-foreground sm:col-start-auto sm:row-start-auto">
        <Timestamp seconds={card.updated_at} now={now} className="tabular-nums" />
        <span className="hidden max-w-40 truncate sm:block">{authorName(card.by)}</span>
      </span>
    </Link>
  );
}
