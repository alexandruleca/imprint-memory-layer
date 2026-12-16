"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { toast } from "sonner";
import {
  ArchiveRestore, ArrowLeft, Copy, Download, Ellipsis, FolderInput, Globe, History, Info, Maximize, MessageSquarePlus, MessageSquareText,
  Pencil, Pin, PinOff, Presentation, Tag, Trash2, type LucideIcon,
} from "lucide-react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useNow } from "@/components/timestamp";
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
import { artifactHref, KindChip } from "./artifact-card";
import { CommentedArtifact, type CommentedParts } from "./comments";
import { CompareDialog } from "./compare";
import { CanvasStage, type CanvasPlace } from "./canvas";
import { CanvasEditor, type Arrangement } from "./canvas-editor";
import { DeckStage } from "./deck";
import { FullscreenBar, fullscreenClass, useFullscreen, type FullscreenMode } from "./fullscreen";
import { AboutPanel, SharePanel, VersionsPanel, type ComparePair, type Editing } from "./panels";
import { LinksDialog, ShareDialog, standing } from "./share";
import {
  FRAME_WIDTHS, Pill, SidePanel, PANEL_ID, useStageLayout, VersionPicker, WidthSwitch, type FrameWidth, type PanelKey,
} from "./stage";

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

/** The Artifact's Version in its sandboxed frame, from the Artifact origin,
 * with the pin tool asked for (ADR 0417); while the person presents it (ADR
 * 0418), under the folder whose every page carries the Presentation bridge.
 * A Demo's player is shown without either (ADR 0419). `overlay` is drawn
 * over the frame's view, beside it in one box, so it follows the frame into
 * full screen; `width` narrows the frame to a tablet's or phone's. */
function Frame({ artifact, version, origin, frame, onLoad, marker, overlay, commenting, width }: {
  artifact: ArtifactDetail; version: ArtifactVersion; origin?: ArtifactDetail["origin"];
  frame: RefObject<HTMLIFrameElement | null>; onLoad: () => void; marker: string | null; overlay?: ReactNode;
  commenting: boolean; width: number | null;
}) {
  const demo = version.kind === "demo";
  /** A deck's keys move its slides (ADR 0457): they reach it from the start, unless the person is already using something else here. */
  const takeKeys = () => {
    if (version.kind === "deck" && document.activeElement === document.body) frame.current?.focus({ preventScroll: true });
  };
  if (!version.view) {
    return (
      <div className="flex size-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
        <p className="max-w-md">
          {version.pruned
            ? `v${version.number} was pruned: only its line in the history is left.`
            : `Artifacts cannot be shown on this device: ${origin?.error || "the Artifact origin is not serving."}`}
        </p>
      </div>
    );
  }
  return (
    <div data-frame-width={width ?? "full"} style={width ? { maxWidth: width } : undefined}
      className={cn("relative mx-auto size-full bg-white transition-[max-width] duration-300 ease-out",
        width && "shadow-[0_0_0_1px_var(--border),0_12px_40px_-12px_rgb(0_0_0/0.3)]")}>
      <iframe key={version.id} ref={frame}
        src={demo ? version.view : (marker && presentedView(withPinTool(version.view), marker)) || withPinTool(version.view)}
        title={`${artifact.title}, v${version.number}`} sandbox={demo ? DEMO_FRAME_SANDBOX : FRAME_SANDBOX} referrerPolicy="no-referrer"
        allow={demo ? "fullscreen" : undefined} className="block size-full" onLoad={() => { takeKeys(); onLoad(); }} />
      {overlay}
      {commenting && <span aria-hidden className="pointer-events-none absolute inset-0 ring-2 ring-sky-500/70 ring-inset" />}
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

/** Keeps whether Comment mode or a Presentation's tool takes Escape first
 * where the page's own Escape handlers read it. */
function EscapeOwner({ taken, escapeRef }: { taken: boolean; escapeRef: RefObject<boolean> }) {
  useEffect(() => { escapeRef.current = taken; }, [taken, escapeRef]);
  return null;
}

/** Pin, copy a link, download, edit and delete: the actions that need no room of their own. */
function MoreMenu({ artifact, shown, workspace, busy, trigger, onPin, onEdit }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; workspace?: string; busy: boolean; trigger: React.ReactElement;
  onPin: () => void; onEdit: (editing: Editing) => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={trigger} aria-label="More actions"><Ellipsis /></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuItem disabled={busy} onClick={onPin}>
          {artifact.pinned ? <PinOff /> : <Pin />} {artifact.pinned ? "Unpin" : "Pin"}
        </DropdownMenuItem>
        {!shown.pruned && (
          <DropdownMenuItem render={<a href={artifactDownloadUrl(artifact.id, shown.id, workspace)} download />}>
            <Download /> Download v{shown.number}
          </DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuLabel>Copy link</DropdownMenuLabel>
          <DropdownMenuItem onClick={() => void copy(artifact.link, "Artifact link")}><Copy /> Artifact link (follows the latest Version)</DropdownMenuItem>
          <DropdownMenuItem onClick={() => void copy(shown.link, "Version link")}><Copy /> Link to v{shown.number} (never changes)</DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => onEdit("rename")}><Pencil /> Rename</DropdownMenuItem>
        <DropdownMenuItem onClick={() => onEdit("describe")}><Pencil /> Edit the description</DropdownMenuItem>
        <DropdownMenuItem onClick={() => onEdit("tags")}><Tag /> Tags</DropdownMenuItem>
        <DropdownMenuItem onClick={() => onEdit("move")}><FolderInput /> Move to a project</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="destructive" onClick={() => onEdit("delete")}><Trash2 /> Delete</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** A button of the toolbar: its label beside the icon when there is room,
 * the icon and count alone when not, its name the same either way. */
function ToolButton({ icon: Icon, label, count, tone, labels, pressed, className, title, ...rest }: Omit<React.ComponentProps<typeof Button>, "children"> & {
  icon: LucideIcon; label: string; count?: number | null; tone?: "amber" | "emerald" | "red"; labels: boolean; pressed?: boolean;
}) {
  return (
    <Button size="sm" variant={pressed ? "secondary" : "ghost"} aria-pressed={pressed} title={title ?? (labels ? undefined : label)}
      className={cn("rounded-full", !labels && "px-2", tone === "red" && "text-red-600 hover:text-red-700 dark:text-red-400", className)}
      {...rest} aria-label={count ? `${label} ${count}` : label}>
      <Icon aria-hidden />
      {labels && <span>{label}</span>}
      {!!count && (
        <span aria-hidden className={cn("min-w-4 rounded-full px-1.5 text-[11px] leading-4 tabular-nums",
          tone === "amber" ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
            : tone === "emerald" ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" : "bg-muted text-muted-foreground")}>
          {count}
        </span>
      )}
    </Button>
  );
}

/** A button of the phone's dock: its icon over a short label. */
function DockButton({ icon: Icon, label, short, count, pressed, ...rest }: Omit<React.ComponentProps<typeof Button>, "children"> & {
  icon: LucideIcon; label: string; short: string; count?: number | null; pressed?: boolean;
}) {
  return (
    <Button size="sm" variant={pressed ? "secondary" : "ghost"} aria-pressed={pressed}
      className="relative h-12 min-w-12 flex-col gap-0.5 rounded-2xl px-2 text-[10px] font-medium" {...rest} aria-label={count ? `${label} ${count}` : label}>
      <Icon className="size-4" aria-hidden />
      <span aria-hidden>{short}</span>
      {!!count && (
        <span aria-hidden className="absolute top-1 right-1 min-w-4 rounded-full bg-foreground px-1 text-[9px] leading-4 tabular-nums text-background">{count}</span>
      )}
    </Button>
  );
}

/** One Artifact on its stage: the chosen Version (the latest by default)
 * filling the page, the controls floating above it, and About, Versions,
 * Comments and Share in a panel beside it (over it on a narrow window, a
 * sheet from a dock at the bottom on a phone). Full screen fills the screen,
 * or the window when the browser will not. */
export function ArtifactViewer({ id, version, workspace, onOpenVersion, onBack }: {
  id: string; version?: string; workspace?: string;
  onOpenVersion: (version?: string) => void; onBack: () => void;
}) {
  const detail = useCached<ArtifactDetail>(`artifact:${workspace ?? ""}:${id}`, () => getArtifact(id, workspace), {
    revalidateOnDataChange: true, persist: false,
  });
  const artifact = detail.data;
  const now = useNow();
  const root = useRef<HTMLDivElement>(null);
  const { layout, labels } = useStageLayout(root);
  // The person's choice of panel; until they make one, Comments where the panel has room beside the Artifact.
  const [chosen, setPanel] = useState<PanelKey | null | undefined>(undefined);
  const selected = artifact?.versions.find((v) => v.id === version || `v${v.number}` === version) ?? artifact?.versions[0];
  const panel = chosen === undefined ? (layout === "wide" && selected?.kind !== "deck" && selected?.kind !== "canvas" ? "comments" : null) : chosen;
  // CommentedArtifact remounts for every Version. A slide's id survives reordering.
  const lastSlide = useRef<string | null>(null);
  const [deckPanels, setDeckPanels] = useState({ list: true, notes: true });
  const [playing, setPlaying] = useState(false);
  const canvasPlace = useRef<CanvasPlace | null>(null);
  const [arranging, setArranging] = useState<Arrangement | null>(null);
  const [frameWidth, setFrameWidth] = useState<FrameWidth>("full");
  const escapeRef = useRef(false);
  // The page, not the box that shows the Artifact: that box is made again when another Version opens (ADR 0428).
  const fullscreen = useFullscreen(root, () => escapeRef.current);
  const [editing, setEditing] = useState<Editing>(null);
  const [comparing, setComparing] = useState<ComparePair | null>(null);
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

  // Escape closes a panel that lies over the Artifact, once Comment mode, a menu or a dialog has had it.
  const overlaid = !!panel && layout !== "wide" && !fullscreen.mode;
  useEffect(() => {
    if (!overlaid) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || escapeRef.current) return;
      if (document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]')) return;
      setPanel(null);
    };
    // Heard before Comment mode's own handler, as full screen's is.
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [overlaid]);

  const frame = (content: ReactNode) => (
    <div ref={root} className="flex h-full min-h-[32rem] flex-col gap-2 bg-muted/40 p-2 sm:gap-3 sm:p-3 dark:bg-black/20">{content}</div>
  );
  if (detail.error && !artifact) {
    return frame(
      <div className="space-y-3 p-2">
        <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft /> All Artifacts</Button>
        <p role="alert" className="text-sm text-destructive">Could not open {id}: {detail.error.message}</p>
      </div>,
    );
  }
  if (!artifact || !selected) {
    return frame(
      <>
        <Skeleton className="h-10 w-72 rounded-full" />
        <Skeleton className="min-h-0 flex-1 rounded-2xl" />
      </>,
    );
  }

  const shown = selected;
  const latest = shown.id === artifact.latest;
  const texts = artifact.versions.filter((v) => !v.pruned);
  const canCompare = shown.kind !== "image" && shown.kind !== "demo" && texts.length > 1;
  const links = artifact.links ?? [];
  const live = links.filter((l) => standing(l, now) === "live");
  const newest = artifact.latest;
  // A Demo replays a Presentation; it is not presented itself (ADR 0419). A Presentation records one page, and a canvas is many.
  const presentsLinks = shown.kind !== "demo" && shown.kind !== "canvas";
  const openVersion = (v: ArtifactVersion) => onOpenVersion(v.id === artifact.latest ? undefined : v.id);

  /** Presents a live link: its Version opens first when another is shown. */
  function present(link: ArtifactLink) {
    setListing(false);
    if (link.version !== shown.id) onOpenVersion(link.version === newest ? undefined : link.version);
    setPresenting(link);
  }
  /** The newest live link of the Version shown, else the only live link, else the person picks one. */
  function presentNow(link?: ArtifactLink) {
    if (link) return present(link);
    const own = live.find((l) => l.version === shown.id);
    if (own) present(own);
    else if (live.length === 1) present(live[0]);
    else setListing(true);
  }

  async function act(action: () => Promise<unknown>, failure: string, success?: string) {
    setBusy(true);
    try {
      if (await attempt(action, failure) && success) toast.success(success);
      await detail.refresh();
    } finally { setBusy(false); }
  }
  const restore = (v: ArtifactVersion) => void act(() => restoreArtifactVersion(artifact.id, v.id, workspace), "Could not restore it",
    `v${v.number} restored as the latest Version`).then(() => onOpenVersion(undefined));
  const pin = () => void act(() => pinArtifact(artifact.id, !artifact.pinned, workspace), "Could not pin it");
  const toggle = (key: PanelKey) => setPanel(panel === key ? null : key);

  const stage = (parts: CommentedParts) => {
    const { comment } = parts;
    const startComment = () => { comment.toggle(); };
    const tabs = [
      { key: "about" as const, label: "About", content: <AboutPanel artifact={artifact} shown={shown} now={now} onEdit={setEditing} /> },
      {
        key: "versions" as const, label: "Versions", count: artifact.versions.length,
        content: (
          <VersionsPanel artifact={artifact} shown={shown} numbers={numbers} workspace={workspace} now={now} busy={busy} canCompare={canCompare}
            onOpen={openVersion} onRestore={restore} onShare={setSharing} onCompare={setComparing}
            onCopy={(v) => void copy(v.link, "Version link")}
            onKeep={(v, kept) => void act(() => keepArtifactVersion(artifact.id, v.id, kept, workspace), "Could not change it",
              kept ? `v${v.number} is kept` : `v${v.number} may be pruned again`)} />
        ),
      },
      { key: "comments" as const, label: "Comments", count: parts.open, content: parts.panel },
      {
        key: "share" as const, label: "Share", count: live.length,
        content: (
          <SharePanel artifact={artifact} shown={shown} workspace={workspace} now={now} presentable={presentsLinks} presenting={!!presenting}
            onShare={() => setSharing(shown)} onList={() => setListing(true)} onPresent={presentNow} />
        ),
      },
    ];
    const sidePanel = panel && layout && !fullscreen.mode && (
      <SidePanel layout={layout} value={panel} tabs={tabs} onChange={setPanel} onClose={() => setPanel(null)} />
    );
    const controls = panel ? PANEL_ID : undefined;
    // While the Artifact fills the screen the keyboard cannot reach the controls the box covers either: they are in
    // the page that is in the browser's full screen with the box (ADR 0428), or under the window-filling view.
    const covered = !!fullscreen.mode;
    const content = (
      <Frame artifact={artifact} version={shown} origin={origin} frame={parts.frame} onLoad={parts.onLoad} marker={parts.marker}
        overlay={parts.overlay} commenting={comment.on} width={covered ? null : FRAME_WIDTHS[frameWidth]} />
    );
    return (
      <>
        <EscapeOwner taken={parts.escapeTaken || playing} escapeRef={escapeRef} />
        <div inert={covered} className="flex min-w-0 shrink-0 flex-wrap items-center gap-2">
          <Pill className="max-w-[min(100%,34rem)] min-w-0 pr-2">
            <Button size="icon-sm" variant="ghost" className="shrink-0 rounded-full" aria-label="All Artifacts" title="All Artifacts" onClick={onBack}>
              <ArrowLeft />
            </Button>
            <span className="mx-1 h-5 w-px shrink-0 bg-border" aria-hidden />
            {layout !== "phone" && <KindChip kind={shown.kind} className="ml-1 border-transparent bg-muted" />}
            {artifact.pinned && <Pin className="ml-1.5 size-3.5 shrink-0 text-muted-foreground" aria-label="Pinned" />}
            <h1 className="mx-1.5 min-w-0 truncate text-sm font-semibold tracking-tight" title={artifact.title}>{artifact.title}</h1>
            <VersionPicker artifact={artifact} shown={shown} now={now} onOpen={openVersion} />
          </Pill>
          {layout && layout !== "phone" && (
            <Pill role="toolbar" aria-label="Artifact" data-tour="artifacts-actions" className="ml-auto shrink-0">
              {comment.can && (
                <ToolButton icon={MessageSquarePlus} label="Comment" labels={labels.actions} pressed={comment.on} disabled={comment.disabled}
                  title={comment.title} data-tour="artifacts-comment" onClick={startComment} />
              )}
              {presentsLinks && live.length > 0 && !presenting && (
                <ToolButton icon={Presentation} label="Present" labels={labels.actions} tone="red" data-tour="artifacts-present"
                  title="Visitors of a live Public link follow you in the page" onClick={() => presentNow()} />
              )}
              <span className="mx-1 h-5 w-px bg-border first:hidden" aria-hidden />
              <ToolButton icon={History} label="Versions" count={artifact.versions.length} labels={labels.panels} pressed={panel === "versions"}
                aria-controls={controls} onClick={() => toggle("versions")} />
              <ToolButton icon={MessageSquareText} label="Comments" count={parts.open} tone="amber" labels={labels.panels} pressed={panel === "comments"}
                aria-controls={controls} onClick={() => toggle("comments")} />
              <ToolButton icon={Globe} label="Share" count={live.length} tone="emerald" labels={labels.panels} pressed={panel === "share"}
                aria-controls={controls} onClick={() => toggle("share")} />
              <ToolButton icon={Info} label="About" labels={false} pressed={panel === "about"} aria-controls={controls} onClick={() => toggle("about")} />
              <span className="mx-1 h-5 w-px bg-border" aria-hidden />
              {shown.kind !== "canvas" && <WidthSwitch value={frameWidth} onChange={setFrameWidth} />}
              <Button size="icon-sm" variant="ghost" className="rounded-full" aria-label="Full screen" title="Full screen" onClick={fullscreen.enter}>
                <Maximize />
              </Button>
              <MoreMenu artifact={artifact} shown={shown} workspace={workspace} busy={busy} onPin={pin} onEdit={setEditing}
                trigger={<Button size="icon-sm" variant="ghost" className="rounded-full" />} />
            </Pill>
          )}
        </div>

        {(!latest || shown.presents) && (
          <div inert={covered} className="flex shrink-0 flex-wrap justify-center gap-2">
            {!latest && (
              <div role="status"
                className="flex flex-wrap items-center justify-center gap-x-2 gap-y-1 rounded-2xl border border-amber-500/30 bg-amber-50 px-3 py-1 text-xs text-amber-950 shadow-sm dark:bg-amber-950/50 dark:text-amber-100">
                <span>You are looking at v{shown.number}. The latest is v{artifact.number}.</span>
                <Button size="xs" variant="outline" className="rounded-full" onClick={() => onOpenVersion(undefined)}>Open the latest</Button>
                {!shown.pruned && (
                  <Button size="xs" variant="ghost" className="rounded-full" disabled={busy} onClick={() => restore(shown)}>
                    <ArchiveRestore /> Restore this Version
                  </Button>
                )}
              </div>
            )}
            {shown.presents && (
              <p className="rounded-2xl border border-border bg-background/80 px-3 py-1 text-xs text-muted-foreground shadow-sm">
                A saved Presentation of{" "}
                <Link className="font-medium text-foreground underline-offset-2 hover:underline"
                  href={artifactHref(shown.presents.artifact, shown.presents.version, workspace)}>
                  {shown.presents.title}, v{shown.presents.number}
                </Link>
                {shown.presents.pruned && " (that Version was pruned)"}
              </p>
            )}
          </div>
        )}

        <div className="relative flex min-h-0 flex-1 gap-3">
          <StageBox mode={fullscreen.mode} presenter={parts.presenter} hint={comment.hint}
            bar={fullscreen.mode && (
              <FullscreenBar title={artifact.title} version={shown.number} mode={fullscreen.mode} open={parts.open ?? 0}
                onComments={() => { fullscreen.exit(); setPanel("comments"); }}
                onPresent={presentsLinks && live.length > 0 && !presenting ? () => presentNow() : undefined} onExit={fullscreen.exit} />
            )}>
            {shown.kind === "deck" && shown.view ? (
              <DeckStage artifact={artifact.id} version={shown} workspace={workspace} frame={parts.frame} lastSlide={lastSlide} presentSlide={parts.presentSlide}
                panels={deckPanels} onPanels={setDeckPanels} sandbox={FRAME_SANDBOX} full={covered} busy={parts.escapeTaken}
                onExit={fullscreen.exit} onCopy={(url) => void copy(url, "Slide link")}>
                {content}
              </DeckStage>
            ) : shown.kind === "canvas" && shown.view ? (
              <CanvasStage artifact={artifact.id} version={shown} workspace={workspace} sandbox={FRAME_SANDBOX} full={covered} placeRef={canvasPlace} onPlaying={setPlaying}
                onArrange={latest && !covered ? setArranging : undefined} />
            ) : content}
          </StageBox>
          {layout !== "phone" && sidePanel}
        </div>

        {layout === "phone" && (
          <>
            <div inert={covered} className="flex shrink-0 justify-center">
              <Pill role="toolbar" aria-label="Artifact" data-tour="artifacts-actions" className="max-w-full overflow-x-auto rounded-3xl">
                {comment.can && (
                  <DockButton icon={MessageSquarePlus} label="Comment" short="Comment" pressed={comment.on} disabled={comment.disabled}
                    onClick={() => { if (!comment.on) setPanel(null); startComment(); }} />
                )}
                <DockButton icon={Info} label="About" short="About" pressed={panel === "about"} aria-controls={controls} onClick={() => toggle("about")} />
                <DockButton icon={History} label="Versions" short="Versions" count={artifact.versions.length} pressed={panel === "versions"}
                  aria-controls={controls} onClick={() => toggle("versions")} />
                <DockButton icon={MessageSquareText} label="Comments" short="Comments" count={parts.open} pressed={panel === "comments"}
                  aria-controls={controls} onClick={() => toggle("comments")} />
                <DockButton icon={Globe} label="Share" short="Share" count={live.length} pressed={panel === "share"}
                  aria-controls={controls} onClick={() => toggle("share")} />
                <DockButton icon={Maximize} label="Full screen" short="Full" onClick={fullscreen.enter} />
                <MoreMenu artifact={artifact} shown={shown} workspace={workspace} busy={busy} onPin={pin} onEdit={setEditing}
                  trigger={<Button size="sm" variant="ghost" className="h-12 min-w-12 rounded-2xl" />} />
              </Pill>
            </div>
            {sidePanel}
          </>
        )}
      </>
    );
  };

  return frame(
    <>
      <CommentedArtifact key={shown.id} artifact={artifact} shown={shown} workspace={workspace} now={now}
        presentable={presentsLinks && live.some((l) => l.version === shown.id)}
        presenting={presenting?.version === shown.id ? presenting : null}
        onPresentEnd={(ran) => {
          setPresenting(null);
          // A Presentation that ran leaves full screen with it; one that never started (no name given) stays.
          if (ran) fullscreen.exit();
        }}
        onReveal={() => setPanel("comments")}
        onCommenting={() => { if (layout !== "wide") setPanel(null); }}>
        {stage}
      </CommentedArtifact>

      {editing && (
        <EditDialog key={editing ?? "closed"} editing={editing} artifact={artifact} workspace={workspace} onClose={() => setEditing(null)}
          onSaved={async () => { await detail.refresh(); }} onDeleted={() => { setEditing(null); onBack(); }} />
      )}
      {arranging && <CanvasEditor {...arranging} artifact={artifact.id} workspace={workspace} sandbox={FRAME_SANDBOX} latest={artifact.latest}
        close={() => setArranging(null)} saved={() => { setArranging(null); void detail.refresh(); if (version) onOpenVersion(undefined); }} />}
      {comparing && <CompareDialog artifact={artifact} shown={shown} pair={comparing} workspace={workspace} onClose={() => setComparing(null)} />}
      {sharing && (
        <ShareDialog key={sharing.id} artifact={artifact} version={sharing} workspace={workspace} now={now} onAnswer={tookLinks}
          onShowLinks={() => { setSharing(null); setListing(true); }} onClose={() => setSharing(null)} />
      )}
      {listing && (
        <LinksDialog artifact={artifact} urls={urls} workspace={workspace} now={now} onAnswer={tookLinks} onClose={() => setListing(false)}
          onPresent={presenting || !presentsLinks ? undefined : present} />
      )}
    </>,
  );
}

/** The box that holds the frame and covers the screen while full: the
 * presenter's bar above the frame, Comment mode's hint, and while full, the
 * bar to leave it. That bar sits over the frame's top, below the presenter's
 * bar so it covers none of its tools, with the hint below it. */
function StageBox({ mode, presenter, hint, bar, children }: {
  mode: FullscreenMode; presenter: ReactNode; hint: string | null; bar: ReactNode; children: ReactNode;
}) {
  return (
    <div data-tour="artifacts-frame" data-fullscreen={mode ?? undefined}
      className={cn("relative flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-border bg-muted/50 shadow-sm",
        mode && "bg-background", fullscreenClass(mode))}>
      <div className="shrink-0 p-2 pb-0 empty:hidden">{presenter}</div>
      <div className={cn("relative flex min-h-0 flex-1 justify-center", mode !== "native" && "overflow-hidden")}>
        {children}
        {hint && (
          <p role="status"
            className={cn("pointer-events-none absolute left-1/2 z-10 w-max max-w-[calc(100%-1.5rem)] -translate-x-1/2 rounded-full bg-sky-600 px-3 py-1 text-center text-xs font-medium text-white shadow-lg",
              bar ? "top-16" : "top-3")}>
            {hint}
          </p>
        )}
        {bar}
      </div>
    </div>
  );
}

