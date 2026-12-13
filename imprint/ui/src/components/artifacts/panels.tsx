"use client";

import Link from "next/link";
import { useState } from "react";
import {
  ArchiveRestore, Bookmark, BookmarkCheck, Copy, Download, FolderInput, GitCompare, Globe, Link2, MonitorPlay, Pencil, Presentation,
  Share2, Tag,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Skeleton } from "@/components/ui/skeleton";
import { Timestamp } from "@/components/timestamp";
import {
  artifactDownloadUrl, getArtifactDemos, type ArtifactDemo, type ArtifactDetail, type ArtifactLink, type ArtifactVersion,
} from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { ArtifactThumb, artifactHref, authorName, kindOf, ProjectDot } from "./artifact-card";
import { standing, untilLabel } from "./share";

// What the Artifact page's panel shows besides the Comments: About,
// Versions (with picking two to compare) and Share (Public links,
// presenting, and the Demos saved from Presentations).

export const sizeLabel = (bytes: number) => (bytes < 1024 ? `${bytes} B`
  : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);

export type Editing = "rename" | "describe" | "tags" | "move" | "delete" | null;

/** What the Artifact is, where it belongs, who made it and the shown Version's files. */
export function AboutPanel({ artifact, shown, now, onEdit }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; now: Date; onEdit: (editing: Editing) => void;
}) {
  return (
    <section aria-labelledby="artifact-about" className="space-y-5 text-sm">
      <div className="space-y-2">
        <h3 id="artifact-about" className="text-base leading-snug font-semibold tracking-tight">{artifact.title}</h3>
        <p className="leading-relaxed text-muted-foreground">{artifact.description || "No description yet."}</p>
      </div>
      <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-2.5 text-[13px]">
        <dt className="text-muted-foreground">Kind</dt>
        <dd>{kindOf(shown.kind).label}</dd>
        <dt className="text-muted-foreground">Project</dt>
        <dd className="flex min-w-0 items-center gap-1.5"><ProjectDot name={artifact.project} /><span className="truncate">{artifact.project ?? "None"}</span></dd>
        <dt className="text-muted-foreground">Tags</dt>
        <dd className="flex flex-wrap gap-1">
          {artifact.tags.length ? artifact.tags.map((tag) => <Badge key={tag} variant="outline">{tag}</Badge>) : <span className="text-muted-foreground">None</span>}
        </dd>
        <dt className="text-muted-foreground">Made by</dt>
        <dd>{authorName(artifact.created_by)}, <Timestamp seconds={artifact.created_at} now={now} /></dd>
        <dt className="text-muted-foreground">This Version</dt>
        <dd>
          v{shown.number} by {authorName(shown.by)}{shown.by.device_name ? ` on ${shown.by.device_name}` : ""},{" "}
          <Timestamp seconds={shown.at} now={now} />
          {shown.task && (
            <> for <Link className="underline-offset-2 hover:underline" href={`/agents/?task=${encodeURIComponent(shown.task)}#board`}>{shown.task}</Link></>
          )}
        </dd>
        {!shown.pruned && (
          <>
            <dt className="text-muted-foreground">Files</dt>
            <dd>{shown.files.length === 1 ? "1 file" : `${shown.files.length} files`}, {sizeLabel(shown.size)}</dd>
          </>
        )}
        <dt className="text-muted-foreground">ID</dt>
        <dd className="font-mono text-xs">{artifact.id}</dd>
      </dl>
      <div className="flex flex-wrap gap-1.5">
        <Button size="xs" variant="outline" onClick={() => onEdit("rename")}><Pencil /> Rename</Button>
        <Button size="xs" variant="outline" onClick={() => onEdit("describe")}><Pencil /> Description</Button>
        <Button size="xs" variant="outline" onClick={() => onEdit("tags")}><Tag /> Tags</Button>
        <Button size="xs" variant="outline" onClick={() => onEdit("move")}><FolderInput /> Project</Button>
      </div>
    </section>
  );
}

/** One Version's line: its number, note, who made it when, and what the person can do with it. */
function VersionRow({ artifact, version, shown, latest, numbers, workspace, now, busy, picking, picked, onPick, onOpen, onKeep, onRestore,
  onCopy, onShare }: {
  artifact: ArtifactDetail; version: ArtifactVersion; shown: boolean; latest: boolean; numbers: Map<string, number>;
  workspace?: string; now: Date; busy: boolean; picking: boolean; picked: boolean; onPick: () => void;
  onOpen: () => void; onKeep: (kept: boolean) => void; onRestore: () => void; onCopy: () => void; onShare: () => void;
}) {
  const restored = version.restored_from ? numbers.get(version.restored_from) : undefined;
  const name = `Version ${version.number}${version.concurrent ? ` by ${authorName(version.by)}` : ""}`;
  return (
    <div aria-label={name} aria-current={shown ? "true" : undefined}
      className={cn("flex min-w-0 gap-3 rounded-xl border p-2.5 transition-colors", shown ? "border-foreground/30 bg-muted/60" : "border-border",
        picking && picked && "border-primary/60 ring-2 ring-primary/20")}>
      {picking && !version.pruned && (
        <Checkbox className="mt-1" checked={picked} onCheckedChange={onPick} aria-label={`Compare v${version.number}${version.concurrent ? ` by ${authorName(version.by)}` : ""}`} />
      )}
      <button type="button" tabIndex={-1} aria-hidden onClick={onOpen} disabled={shown || version.pruned}
        className="relative hidden aspect-[16/10] w-20 shrink-0 self-start overflow-hidden rounded-md border border-border bg-muted/40 min-[420px]:block">
        <ArtifactThumb id={artifact.id} version={version.id} kind={version.kind} has={version.thumbnail && !version.pruned} workspace={workspace} compact />
      </button>
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-mono text-sm font-semibold">v{version.number}</span>
          {latest && <Badge variant="secondary">Latest</Badge>}
          {version.kept && <Badge variant="outline">Kept</Badge>}
          {version.pruned && <Badge variant="outline">Pruned</Badge>}
          {version.shared > 0 && (
            <Badge variant="outline" className="text-emerald-700 dark:text-emerald-300"
              title={version.shared === 1 ? "A Public link shows it" : `${version.shared} Public links show it`}>
              <Globe /> Shared
            </Badge>
          )}
          {shown && <span className="ml-auto text-[11px] text-muted-foreground">Showing</span>}
        </div>
        {(version.note || restored) && <p className="line-clamp-2 text-[13px] leading-snug">{version.note || `Restored v${restored}`}</p>}
        <p className="flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
          <span>{authorName(version.by)}</span>
          <span aria-hidden>·</span>
          <Timestamp seconds={version.at} now={now} />
          {version.by.device_name && <><span aria-hidden>·</span><span>{version.by.device_name}</span></>}
          {version.task && (
            <><span aria-hidden>·</span><Link className="underline-offset-2 hover:underline" href={`/agents/?task=${encodeURIComponent(version.task)}#board`}>{version.task}</Link></>
          )}
          {!version.pruned && <><span aria-hidden>·</span><span>{version.files.length === 1 ? "1 file" : `${version.files.length} files`}, {sizeLabel(version.size)}</span></>}
        </p>
        {!version.pruned && !picking && (
          <div className="-ml-2 flex flex-wrap gap-0.5">
            {!shown && <Button size="xs" variant="ghost" onClick={onOpen}>Open</Button>}
            {!latest && <Button size="xs" variant="ghost" disabled={busy} onClick={onRestore}><ArchiveRestore /> Restore</Button>}
            <Button size="xs" variant="ghost" disabled={busy} aria-pressed={version.kept} onClick={() => onKeep(!version.kept)}
              title="A kept Version is never pruned">
              {version.kept ? <BookmarkCheck /> : <Bookmark />} {version.kept ? "Kept" : "Keep"}
            </Button>
            <a className={buttonVariants({ size: "xs", variant: "ghost" })} href={artifactDownloadUrl(artifact.id, version.id, workspace)} download>
              <Download /> Download
            </a>
            <Button size="xs" variant="ghost" onClick={onCopy}><Copy /> Link</Button>
            <Button size="xs" variant="ghost" onClick={onShare}><Share2 /> Share</Button>
          </div>
        )}
      </div>
    </div>
  );
}

/** Two Versions picked to compare, the earlier first. */
export type ComparePair = { before: string; after: string };

/** Every Version, newest first, those that share a number together; Compare
 * picks two of them. */
export function VersionsPanel({ artifact, shown, numbers, workspace, now, busy, canCompare, onOpen, onKeep, onRestore, onCopy, onShare,
  onCompare }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; numbers: Map<string, number>; workspace?: string; now: Date; busy: boolean;
  canCompare: boolean;
  onOpen: (version: ArtifactVersion) => void; onKeep: (version: ArtifactVersion, kept: boolean) => void;
  onRestore: (version: ArtifactVersion) => void; onCopy: (version: ArtifactVersion) => void; onShare: (version: ArtifactVersion) => void;
  onCompare: (pair: ComparePair) => void;
}) {
  const [picked, setPicked] = useState<string[] | null>(null);
  const order = artifact.versions.map((version) => version.id);
  const groups: ArtifactVersion[][] = [];
  for (const version of artifact.versions) {
    const last = groups.at(-1);
    if (last && last[0].number === version.number) last.push(version);
    else groups.push([version]);
  }
  const startPicking = () => {
    // The shown Version and the one before it, as Compare offered before.
    const texts = artifact.versions.filter((version) => !version.pruned);
    const at = Math.max(texts.findIndex((version) => version.id === shown.id), 0);
    const after = texts[at];
    const before = texts[Math.min(at + 1, texts.length - 1)];
    setPicked(after.id === before.id ? [after.id] : [before.id, after.id]);
  };
  // A third pick replaces the earliest of the two.
  const pick = (id: string) => setPicked((now) => (!now ? now : now.includes(id) ? now.filter((p) => p !== id) : [...now, id].slice(-2)));
  const pair = picked?.length === 2
    ? [...picked].sort((a, b) => order.indexOf(b) - order.indexOf(a)) : null;
  const label = (id: string) => {
    const version = artifact.versions.find((v) => v.id === id)!;
    return `v${version.number}${version.concurrent ? ` by ${authorName(version.by)}` : ""}`;
  };

  return (
    <section aria-labelledby="artifact-versions" className="space-y-3" data-tour="artifacts-history">
      <div className="flex min-h-7 items-center justify-between gap-2">
        <h3 id="artifact-versions" className="text-sm font-medium">
          Versions <span className="font-normal text-muted-foreground">· {artifact.versions.length}</span>
        </h3>
        {canCompare && (
          <Button size="sm" variant={picked ? "secondary" : "outline"} aria-pressed={!!picked}
            onClick={() => (picked ? setPicked(null) : startPicking())}>
            <GitCompare /> Compare
          </Button>
        )}
      </div>
      {picked && (
        <div role="group" aria-label="Compare two Versions"
          className="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-xl border border-primary/30 bg-popover/95 p-2 text-xs shadow-sm backdrop-blur">
          <span className="min-w-0 flex-1 text-muted-foreground">
            {pair ? <>Lines of <span className="font-medium text-foreground">{label(pair[0])}</span> against <span className="font-medium text-foreground">{label(pair[1])}</span></>
              : "Pick two Versions to compare."}
          </span>
          <Button size="xs" variant="ghost" onClick={() => setPicked(null)}>Cancel</Button>
          <Button size="xs" disabled={!pair} onClick={() => { if (pair) { onCompare({ before: pair[0], after: pair[1] }); setPicked(null); } }}>
            Compare {pair ? `${label(pair[0])} with ${label(pair[1])}` : ""}
          </Button>
        </div>
      )}
      <ol className="space-y-2">
        {groups.map((group) => (
          <li key={group[0].id} className="space-y-2">
            {group.map((version) => (
              <VersionRow key={version.id} artifact={artifact} version={version} shown={version.id === shown.id}
                latest={version.id === artifact.latest} numbers={numbers} workspace={workspace} now={now} busy={busy}
                picking={!!picked} picked={!!picked?.includes(version.id)} onPick={() => pick(version.id)}
                onOpen={() => onOpen(version)} onKeep={(kept) => onKeep(version, kept)} onRestore={() => onRestore(version)}
                onCopy={() => onCopy(version)} onShare={() => onShare(version)} />
            ))}
          </li>
        ))}
      </ol>
      {artifact.versions.some((version) => version.concurrent) && (
        <p className="text-xs text-muted-foreground">
          Versions that share a number were published at the same time on different devices. Both are kept.
        </p>
      )}
    </section>
  );
}

/** The Demos saved from Presentations of this Artifact on this device, newest first. */
function Demos({ artifact, workspace, now }: { artifact: ArtifactDetail; workspace?: string; now: Date }) {
  const cached = useCached<{ demos: ArtifactDemo[] }>(`artifact-demos:${workspace ?? ""}:${artifact.id}`,
    () => getArtifactDemos(artifact.id, workspace), { revalidateOnDataChange: true, persist: false });
  const demos = Array.isArray(cached.data?.demos) ? cached.data.demos : [];
  const numbers = new Map(artifact.versions.map((version) => [version.id, version.number]));
  return (
    <section aria-labelledby="artifact-demos" className="space-y-2">
      <h4 id="artifact-demos" className="text-sm font-semibold">
        Demos <span className="font-normal text-muted-foreground">· saved Presentations</span>
      </h4>
      {!cached.data && !cached.error && <Skeleton className="h-12 w-full rounded-xl" />}
      {cached.error && !cached.data && <p role="alert" className="text-xs text-destructive">Could not read the Demos: {cached.error.message}</p>}
      {cached.data && !demos.length && (
        <p className="text-xs text-muted-foreground">None yet: end a Presentation and save it as a Demo.</p>
      )}
      {demos.length > 0 && (
        <ul aria-label="Demos" className="space-y-1.5">
          {demos.map((demo) => {
            const of = demo.presents.map((id) => numbers.get(id)).filter((n): n is number => n !== undefined);
            return (
              <li key={demo.id}>
                <Link href={artifactHref(demo.id, undefined, workspace)}
                  className="flex min-w-0 items-center gap-3 rounded-xl border border-border p-2.5 outline-none transition-colors hover:bg-muted/60 focus-visible:ring-3 focus-visible:ring-ring/50">
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground"><MonitorPlay className="size-4" aria-hidden /></span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-medium">{demo.title}</span>
                    <span className="block truncate text-xs text-muted-foreground">
                      v{demo.number}{of.length ? ` · of ${of.map((n) => `v${n}`).join(", ")}` : ""} · <Timestamp seconds={demo.updated_at} now={now} />
                    </span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Public links of the Artifact at a glance, a new one for the shown
 * Version, presenting, and the Demos saved from Presentations. Copying and
 * revoking happen in the Public links list, where the addresses are read. */
export function SharePanel({ artifact, shown, workspace, now, presentable, presenting, onShare, onList, onPresent }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; workspace?: string; now: Date;
  /** Whether the shown Version is presented by a link: false for a Demo (ADR 0419). */
  presentable: boolean; presenting: boolean;
  onShare: () => void; onList: () => void; onPresent: (link?: ArtifactLink) => void;
}) {
  const links = artifact.links ?? [];
  const live = links.filter((link) => standing(link, now) === "live");
  const demo = shown.kind === "demo";
  return (
    <section aria-labelledby="artifact-share" className="space-y-5 text-sm">
      <h3 id="artifact-share" className="sr-only">Share</h3>
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <h4 className="text-sm font-semibold">Public links</h4>
          {!shown.pruned && <Button size="sm" onClick={onShare}><Share2 /> New link to v{shown.number}</Button>}
        </div>
        <p className="text-xs text-muted-foreground">
          Anyone with a link opens its Version, without signing in, until it expires or you revoke it.
        </p>
        {links.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border p-4 text-center text-xs text-muted-foreground">Not shared yet.</p>
        ) : (
          <ul aria-label="Links at a glance" className="space-y-1.5">
            {links.map((link) => {
              const state = standing(link, now);
              return (
                <li key={link.link} className={cn("flex items-center gap-2 rounded-xl border border-border px-3 py-2", state !== "live" && "opacity-60")}>
                  <span className={cn("size-2 shrink-0 rounded-full", state === "live" ? "bg-emerald-500" : "bg-muted-foreground/40")} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[13px]">
                      <span className="font-medium">{state === "live" ? "Live" : state === "revoked" ? "Revoked" : "Expired"}</span>
                      <span className="font-mono text-muted-foreground"> · v{link.number}</span>
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {state === "live" ? `Expires ${untilLabel(link.expires_at, now)}` : link.host}
                      {" · "}{link.views === 1 ? "1 view" : `${link.views} views`}
                    </span>
                  </span>
                  {state === "live" && presentable && !presenting && !demo && (
                    <Button size="xs" variant="outline" aria-label={`Present the link to v${link.number}`} onClick={() => onPresent(link)}>
                      <Presentation /> Present
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {links.length > 0 && (
          <Button size="sm" variant="outline" className="w-full" onClick={onList}>
            <Link2 /> Public links{live.length > 0 && <span className="tabular-nums text-muted-foreground">{live.length}</span>}
          </Button>
        )}
      </div>
      {!demo && (
        <div className="space-y-2 rounded-xl border border-border bg-muted/30 p-3">
          <h4 className="flex items-center gap-2 text-sm font-semibold"><Presentation className="size-4" aria-hidden /> Present</h4>
          <p className="text-xs text-muted-foreground">
            {presenting ? "You are presenting: the bar over the Artifact has your tools and Stop."
              : live.length ? "Everyone on a live link follows you in the page, and sees what you point out."
              : "Make a Public link first: while you present, its visitors follow you."}
          </p>
          {!presenting && (
            <Button size="sm" variant="outline" disabled={!live.length || !presentable} onClick={() => onPresent()}>
              Present v{shown.number}
            </Button>
          )}
        </div>
      )}
      {!demo && <Demos artifact={artifact} workspace={workspace} now={now} />}
    </section>
  );
}
