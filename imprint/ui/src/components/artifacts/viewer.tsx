"use client";

import Link from "next/link";
import { useCallback, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { toast } from "sonner";
import {
  ArchiveRestore, ArrowLeft, BookmarkCheck, Bookmark, Copy, Download, Ellipsis, FolderInput, GitCompare, Globe, Link2, Maximize, Pencil,
  Pin, PinOff, Presentation, Share2, Tag, Trash2,
} from "lucide-react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Timestamp, useNow } from "@/components/timestamp";
import {
  artifactDownloadUrl, deleteArtifact, describeArtifact, getArtifact, keepArtifactVersion, moveArtifact, pinArtifact,
  renameArtifact, restoreArtifactVersion, tagArtifact, type ArtifactDetail, type ArtifactLink, type ArtifactLinks, type ArtifactVersion,
} from "@/lib/api";
import { withoutAddresses } from "@/lib/artifact-links";
import { withPinTool } from "@/lib/pin-protocol";
import { presentedView } from "@/lib/present-protocol";
import { useCached } from "@/lib/use-cached";
import { useProjectNames } from "@/lib/use-projects";
import { cn } from "@/lib/utils";
import { artifactHref, authorName, kindOf } from "./artifact-card";
import { CommentedArtifact } from "./comments";
import { CompareDialog } from "./compare";
import { LinksDialog, ShareDialog } from "./share";

/** What an Artifact's frame may do (ADR 0407): run its scripts and open
 * links in a new window, never reach the dashboard. */
export const FRAME_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox";
/** A Demo's frame (ADR 0419) also keeps the Artifact origin's own origin:
 * its player builds the recorded page in an iframe it must reach, and a frame
 * without one gives that iframe an opaque origin. The Artifact origin is
 * another port than the dashboard's, so the dashboard stays out of reach, and
 * the origin's policy confines the page to its own Version. */
export const DEMO_FRAME_SANDBOX = `${FRAME_SANDBOX} allow-same-origin`;

async function attempt<T>(action: () => Promise<T>, failure: string) {
  try { return await action(); }
  catch (e) { toast.error(failure, { description: e instanceof Error ? e.message : String(e) }); return null; }
}

async function copy(text: string, what: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`${what} copied`);
  } catch {
    toast.error(`Could not copy the ${what.toLowerCase()}`, { description: text });
  }
}

const sizeLabel = (bytes: number) => (bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);

type Editing = "rename" | "describe" | "tags" | "move" | "delete" | null;

/** One Version's line in the history. */
function VersionRow({ artifact, version, shown, latest, numbers, workspace, now, busy, onOpen, onKeep, onRestore, onShare }: {
  artifact: ArtifactDetail; version: ArtifactVersion; shown: boolean; latest: boolean; numbers: Map<string, number>;
  workspace?: string; now: Date; busy: boolean;
  onOpen: () => void; onKeep: (kept: boolean) => void; onRestore: () => void; onShare: () => void;
}) {
  const restored = version.restored_from ? numbers.get(version.restored_from) : undefined;
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5 rounded-lg border px-3 py-2.5", shown ? "border-foreground/30 bg-muted/50" : "border-border")}
      aria-label={`Version ${version.number}${version.concurrent ? ` by ${authorName(version.by)}` : ""}`} aria-current={shown ? "true" : undefined}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-medium">v{version.number}</span>
        {latest && <Badge variant="secondary">Latest</Badge>}
        {version.kept && <Badge variant="outline">Kept</Badge>}
        {version.pruned && <Badge variant="outline">Pruned</Badge>}
        {version.shared > 0 && (
          <Badge variant="outline" title={version.shared === 1 ? "A Public link shows it" : `${version.shared} Public links show it`}>
            <Globe /> Shared
          </Badge>
        )}
        <span className="min-w-0 flex-1 truncate text-sm">{version.note || (restored ? `Restored v${restored}` : "")}</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <span>{authorName(version.by)}</span>
        <span aria-hidden>·</span>
        <Timestamp seconds={version.at} now={now} />
        {version.by.device_name && <><span aria-hidden>·</span><span>{version.by.device_name}</span></>}
        {version.task && (
          <><span aria-hidden>·</span><Link className="underline-offset-2 hover:underline" href={`/agents/?task=${encodeURIComponent(version.task)}#board`}>{version.task}</Link></>
        )}
        {!version.pruned && <><span aria-hidden>·</span><span>{version.files.length === 1 ? "1 file" : `${version.files.length} files`}, {sizeLabel(version.size)}</span></>}
      </div>
      {!version.pruned && (
        <div className="flex flex-wrap gap-1">
          {!shown && <Button size="xs" variant="outline" onClick={onOpen}>Open</Button>}
          {!latest && <Button size="xs" variant="ghost" disabled={busy} onClick={onRestore}><ArchiveRestore /> Restore</Button>}
          <Button size="xs" variant="ghost" disabled={busy} aria-pressed={version.kept} onClick={() => onKeep(!version.kept)}
            title="A kept Version is never pruned">
            {version.kept ? <BookmarkCheck /> : <Bookmark />} {version.kept ? "Kept" : "Keep"}
          </Button>
          <a className={buttonVariants({ size: "xs", variant: "ghost" })} href={artifactDownloadUrl(artifact.id, version.id, workspace)} download>
            <Download /> Download
          </a>
          <Button size="xs" variant="ghost" onClick={() => void copy(version.link, "Version link")}><Copy /> Link</Button>
          <Button size="xs" variant="ghost" onClick={onShare}><Share2 /> Share</Button>
        </div>
      )}
    </div>
  );
}

/** Versions newest first, those that share a number side by side. */
function History(props: Omit<Parameters<typeof VersionRow>[0], "version" | "shown" | "latest" | "onOpen" | "onKeep" | "onRestore" | "onShare"> & {
  shownId: string; onOpen: (v: ArtifactVersion) => void; onKeep: (v: ArtifactVersion, kept: boolean) => void; onRestore: (v: ArtifactVersion) => void;
  onShare: (v: ArtifactVersion) => void;
}) {
  const { artifact, shownId, onOpen, onKeep, onRestore, onShare, ...rest } = props;
  const groups: ArtifactVersion[][] = [];
  for (const version of artifact.versions) {
    const last = groups.at(-1);
    if (last && last[0].number === version.number) last.push(version);
    else groups.push([version]);
  }
  return (
    <section aria-labelledby="artifact-history" className="space-y-2" data-tour="artifacts-history">
      <h3 id="artifact-history" className="text-sm font-medium">History <span className="font-normal text-muted-foreground">· {artifact.versions.length} {artifact.versions.length === 1 ? "Version" : "Versions"}</span></h3>
      <ol className="space-y-2">
        {groups.map((group) => (
          <li key={group[0].id} className={cn("grid gap-2", group.length > 1 && "sm:grid-cols-2")}>
            {group.map((version) => (
              <VersionRow key={version.id} artifact={artifact} version={version} shown={version.id === shownId}
                latest={version.id === artifact.latest} onOpen={() => onOpen(version)} onKeep={(kept) => onKeep(version, kept)}
                onRestore={() => onRestore(version)} onShare={() => onShare(version)} {...rest} />
            ))}
          </li>
        ))}
      </ol>
      {artifact.versions.some((v) => v.concurrent) && (
        <p className="text-xs text-muted-foreground">Versions side by side share a number: they were published at the same time on different devices. Both are kept.</p>
      )}
    </section>
  );
}

/** The Artifact's Version in its sandboxed frame, from the Artifact origin,
 * with the pin tool asked for (ADR 0417); while the person presents it (ADR
 * 0418), under the folder whose every page carries the Presentation bridge.
 * A Demo's player is shown without either (ADR 0419). `overlay` is drawn
 * over the frame in the dashboard, in full screen too. */
function Frame({ artifact, version, origin, frame, onLoad, marker, overlay }: {
  artifact: ArtifactDetail; version: ArtifactVersion; origin?: ArtifactDetail["origin"];
  frame: RefObject<HTMLIFrameElement | null>; onLoad: () => void; marker: string | null; overlay?: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const demo = version.kind === "demo";
  if (!version.view) {
    return (
      <div className="flex aspect-[16/10] items-center justify-center rounded-xl border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
        {version.pruned
          ? `v${version.number} was pruned: only its line in the history is left.`
          : `Artifacts cannot be shown on this device: ${origin?.error || "the Artifact origin is not serving."}`}
      </div>
    );
  }
  return (
    <div ref={box} className="group relative overflow-hidden rounded-xl border border-border bg-white" data-tour="artifacts-frame">
      <iframe key={version.id} ref={frame}
        src={demo ? version.view : (marker && presentedView(withPinTool(version.view), marker)) || withPinTool(version.view)}
        title={`${artifact.title}, v${version.number}`} sandbox={demo ? DEMO_FRAME_SANDBOX : FRAME_SANDBOX} referrerPolicy="no-referrer"
        allow={demo ? "fullscreen" : undefined} className="block h-[min(70dvh,56rem)] w-full" onLoad={onLoad} />
      {overlay}
      <Button size="icon-sm" variant="secondary" className="absolute top-2 right-2 opacity-80 hover:opacity-100" aria-label="Full screen"
        onClick={() => void box.current?.requestFullscreen?.().catch(() => toast.error("Full screen is not available here"))}>
        <Maximize />
      </Button>
    </div>
  );
}

function EditDialog({ editing, artifact, workspace, onClose, onSaved, onDeleted }: {
  editing: Editing; artifact: ArtifactDetail; workspace?: string; onClose: () => void;
  onSaved: () => Promise<void>; onDeleted: () => void;
}) {
  // Read once as the dialog opens (its key is what it edits): the detail is
  // fetched again on focus and on every change, and what the person types stays.
  const [value, setValue] = useState(() => editing === "rename" ? artifact.title
    : editing === "describe" ? artifact.description : editing === "tags" ? artifact.tags.join(", ")
    : editing === "move" ? artifact.project ?? "" : "");
  const [saving, setSaving] = useState(false);
  const projects = useProjectNames({ order: "name" }).names;

  async function save() {
    setSaving(true);
    try {
      const id = artifact.id;
      const done = await attempt<unknown>(() => {
        if (editing === "rename") return renameArtifact(id, value.trim(), workspace);
        if (editing === "describe") return describeArtifact(id, value.trim(), workspace);
        if (editing === "tags") return tagArtifact(id, value.split(",").map((t) => t.trim()).filter(Boolean), workspace);
        if (editing === "move") return moveArtifact(id, value.trim() || null, workspace);
        return deleteArtifact(id, workspace);
      }, editing === "delete" ? "Could not delete it" : "Could not save it");
      if (!done) return;
      if (editing === "delete") { toast.success(`Deleted “${artifact.title}”`); onDeleted(); return; }
      onClose();
      await onSaved();
    } finally { setSaving(false); }
  }

  if (editing === "delete") {
    return (
      <AlertDialog open onOpenChange={(open) => { if (!open) onClose(); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete “{artifact.title}”?</AlertDialogTitle>
            <AlertDialogDescription>
              Every Version and its files are removed, here and on your paired devices. Links to it stop working. This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <Button variant="destructive" disabled={saving} onClick={() => void save()}>Delete</Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    );
  }
  const titles: Record<string, [string, string]> = {
    rename: ["Rename", "The title shown in the library and in search."],
    describe: ["Edit the description", "Two to four sentences on what it is and what you do with it."],
    tags: ["Tags", "Separate tags with commas."],
    move: ["Move to a project", "Leave it empty for no project."],
  };
  const [title, help] = titles[editing ?? "rename"];
  return (
    <Dialog open={!!editing} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{help}</DialogDescription>
        </DialogHeader>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          {editing === "describe"
            ? <Textarea aria-label={title} value={value} maxLength={1000} rows={4} onChange={(e) => setValue(e.target.value)} />
            : <Input aria-label={title} value={value} maxLength={editing === "tags" ? 400 : 200} list={editing === "move" ? "artifact-projects" : undefined}
                onChange={(e) => setValue(e.target.value)} autoFocus />}
          {editing === "move" && <datalist id="artifact-projects">{projects.map((p) => <option key={p} value={p} />)}</datalist>}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={saving || (editing === "rename" && !value.trim())}>{saving ? "Saving…" : "Save"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** One Artifact: the chosen Version (the latest by default) in its frame,
 * what the person can do with it, and its history. */
export function ArtifactViewer({ id, version, workspace, onOpenVersion, onBack }: {
  id: string; version?: string; workspace?: string;
  onOpenVersion: (version?: string) => void; onBack: () => void;
}) {
  const detail = useCached<ArtifactDetail>(`artifact:${workspace ?? ""}:${id}`, () => getArtifact(id, workspace), {
    revalidateOnDataChange: true, persist: false,
  });
  const artifact = detail.data;
  const now = useNow();
  const [editing, setEditing] = useState<Editing>(null);
  const [comparing, setComparing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sharing, setSharing] = useState<ArtifactVersion | null>(null);
  const [listing, setListing] = useState(false);
  // The live Public link the person asked to present (ADR 0418).
  const [presenting, setPresenting] = useState<ArtifactLink | null>(null);
  // Public links' addresses by link, from the answers to the person's POSTs:
  // kept in this page's memory only, never in the cached detail (ADR 0412).
  const [urls, setUrls] = useState<Record<string, string>>({});
  const numbers = useMemo(() => new Map((artifact?.versions ?? []).map((v) => [v.id, v.number])), [artifact]);
  const { refresh, mutate } = detail;
  const origin = artifact?.origin;
  const tookLinks = useCallback((answer: ArtifactLinks) => {
    setUrls((known) => ({ ...known, ...Object.fromEntries(answer.links.flatMap((l) => (l.url ? [[l.link, l.url]] : []))) }));
    // The answer is the Artifact after the change: shown at once, whatever the
    // GET after it does, with the addresses left out of the cache.
    mutate(withoutAddresses(answer, origin));
    void refresh();
  }, [mutate, refresh, origin]);

  if (detail.error && !artifact) {
    return (
      <div className="space-y-3">
        <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft /> All Artifacts</Button>
        <p role="alert" className="text-sm text-destructive">Could not open {id}: {detail.error.message}</p>
      </div>
    );
  }
  if (!artifact) return <div className="space-y-3"><Skeleton className="h-8 w-64" /><Skeleton className="aspect-[16/10] w-full rounded-xl" /></div>;

  const shown = artifact.versions.find((v) => v.id === version || `v${v.number}` === version) ?? artifact.versions[0];
  const latest = shown.id === artifact.latest;
  const kind = kindOf(shown.kind);
  const texts = artifact.versions.filter((v) => !v.pruned);
  const canCompare = shown.kind !== "image" && shown.kind !== "demo" && texts.length > 1;
  const links = artifact.links ?? [];
  const live = links.filter((l) => !l.ended && l.live && l.expires_at > now.getTime() / 1000);
  const newest = artifact.latest;
  const liveLinks = live.length;
  // A Demo replays a Presentation; it is not presented itself (ADR 0419).
  const presentsLinks = shown.kind !== "demo";

  /** Presents a live link: its Version opens first when another is shown. */
  function present(link: ArtifactLink) {
    setListing(false);
    if (link.version !== shown.id) onOpenVersion(link.version === newest ? undefined : link.version);
    setPresenting(link);
  }

  async function act(action: () => Promise<unknown>, failure: string, success?: string) {
    setBusy(true);
    try {
      if (await attempt(action, failure) && success) toast.success(success);
      await detail.refresh();
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start gap-3">
        <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft /> All Artifacts</Button>
      </div>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
            {artifact.pinned && <Pin className="size-4 shrink-0" aria-label="Pinned" />}
            <span className="truncate">{artifact.title}</span>
          </h2>
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
            <Badge variant="secondary">{kind.label}</Badge>
            <span className="font-mono">{artifact.id}</span>
            {artifact.project && <><span aria-hidden>·</span><span>{artifact.project}</span></>}
            <span aria-hidden>·</span><span>v{shown.number} by {authorName(shown.by)}</span>
            <span aria-hidden>·</span><Timestamp seconds={shown.at} now={now} />
            {artifact.tags.map((tag) => <Badge key={tag} variant="outline">{tag}</Badge>)}
          </div>
          <p className="max-w-3xl text-sm text-muted-foreground">{artifact.description}</p>
          {shown.presents && (
            <p className="text-sm text-muted-foreground">
              A saved Presentation of{" "}
              <Link className="font-medium text-foreground underline-offset-2 hover:underline"
                href={artifactHref(shown.presents.artifact, shown.presents.version, workspace)}>
                {shown.presents.title}, v{shown.presents.number}
              </Link>
              {shown.presents.pruned && " (that Version was pruned)"}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1" data-tour="artifacts-actions">
          <Button size="sm" variant="outline" disabled={busy} aria-pressed={artifact.pinned}
            onClick={() => void act(() => pinArtifact(artifact.id, !artifact.pinned, workspace), "Could not pin it")}>
            {artifact.pinned ? <PinOff /> : <Pin />} {artifact.pinned ? "Unpin" : "Pin"}
          </Button>
          {canCompare && <Button size="sm" variant="outline" onClick={() => setComparing(true)}><GitCompare /> Compare</Button>}
          {!shown.pruned && (
            <a className={buttonVariants({ size: "sm", variant: "outline" })} href={artifactDownloadUrl(artifact.id, shown.id, workspace)} download>
              <Download /> Download
            </a>
          )}
          {!shown.pruned && <Button size="sm" variant="outline" onClick={() => setSharing(shown)}><Share2 /> Share</Button>}
          {presentsLinks && liveLinks > 0 && !presenting && (
            <Button size="sm" variant="outline" data-tour="artifacts-present"
              title="Visitors of a live Public link follow you in the page"
              onClick={() => {
                // The newest live link of the Version shown, else the only live link, else the person picks one.
                const own = live.find((l) => l.version === shown.id);
                if (own) present(own);
                else if (liveLinks === 1) present(live[0]);
                else setListing(true);
              }}>
              <Presentation /> Present
            </Button>
          )}
          {links.length > 0 && (
            <Button size="sm" variant="outline" onClick={() => setListing(true)}>
              <Link2 /> Public links{liveLinks > 0 && <span className="tabular-nums text-muted-foreground">{liveLinks}</span>}
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger render={<Button size="sm" variant="outline" />}><Copy /> Copy link</DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => void copy(artifact.link, "Artifact link")}>Artifact link (follows the latest Version)</DropdownMenuItem>
              <DropdownMenuItem onClick={() => void copy(shown.link, "Version link")}>Link to v{shown.number} (never changes)</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <DropdownMenu>
            <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" />} aria-label="More actions"><Ellipsis /></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => setEditing("rename")}><Pencil /> Rename</DropdownMenuItem>
              <DropdownMenuItem onClick={() => setEditing("describe")}><Pencil /> Edit the description</DropdownMenuItem>
              <DropdownMenuItem onClick={() => setEditing("tags")}><Tag /> Tags</DropdownMenuItem>
              <DropdownMenuItem onClick={() => setEditing("move")}><FolderInput /> Move to a project</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onClick={() => setEditing("delete")}><Trash2 /> Delete</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {!latest && (
        <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/50 px-3 py-2 text-sm">
          <span>You are looking at v{shown.number}. The latest is v{artifact.number}.</span>
          <Button size="xs" variant="outline" onClick={() => onOpenVersion(undefined)}>Open the latest</Button>
          {!shown.pruned && (
            <Button size="xs" variant="ghost" disabled={busy}
              onClick={() => void act(() => restoreArtifactVersion(artifact.id, shown.id, workspace), "Could not restore it",
                `v${shown.number} restored as the latest Version`).then(() => onOpenVersion(undefined))}>
              <ArchiveRestore /> Restore this Version
            </Button>
          )}
        </div>
      )}

      <CommentedArtifact key={shown.id} artifact={artifact} shown={shown} workspace={workspace} now={now}
        presentable={presentsLinks && live.some((l) => l.version === shown.id)}
        presenting={presenting?.version === shown.id ? presenting : null} onPresentEnd={() => setPresenting(null)}>
        {(frame, onLoad, marker, overlay) => (
          <Frame artifact={artifact} version={shown} origin={detail.data?.origin} frame={frame} onLoad={onLoad} marker={marker} overlay={overlay} />
        )}
      </CommentedArtifact>

      <History artifact={artifact} shownId={shown.id} numbers={numbers} workspace={workspace} now={now} busy={busy}
        onOpen={(v) => onOpenVersion(v.id === artifact.latest ? undefined : v.id)}
        onKeep={(v, kept) => void act(() => keepArtifactVersion(artifact.id, v.id, kept, workspace), "Could not change it",
          kept ? `v${v.number} is kept` : `v${v.number} may be pruned again`)}
        onRestore={(v) => void act(() => restoreArtifactVersion(artifact.id, v.id, workspace), "Could not restore it",
          `v${v.number} restored as the latest Version`).then(() => onOpenVersion(undefined))}
        onShare={setSharing} />

      {editing && (
        <EditDialog key={editing ?? "closed"} editing={editing} artifact={artifact} workspace={workspace} onClose={() => setEditing(null)}
          onSaved={async () => { await detail.refresh(); }} onDeleted={() => { setEditing(null); onBack(); }} />
      )}
      {comparing && <CompareDialog artifact={artifact} shown={shown} workspace={workspace} onClose={() => setComparing(false)} />}
      {sharing && (
        <ShareDialog key={sharing.id} artifact={artifact} version={sharing} workspace={workspace} now={now} onAnswer={tookLinks}
          onShowLinks={() => { setSharing(null); setListing(true); }} onClose={() => setSharing(null)} />
      )}
      {listing && (
        <LinksDialog artifact={artifact} urls={urls} workspace={workspace} now={now} onAnswer={tookLinks} onClose={() => setListing(false)}
          onPresent={presenting || !presentsLinks ? undefined : present} />
      )}
    </div>
  );
}

