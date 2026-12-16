"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { toast } from "sonner";
import { CheckCheck, Crosshair, Eye, EyeOff, RotateCcw, Trash2 } from "lucide-react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Timestamp } from "@/components/timestamp";
import {
  addArtifactComment, changeArtifactComment, getArtifactComments,
  type ArtifactComment, type ArtifactComments, type ArtifactDetail, type ArtifactLink, type ArtifactVersion,
} from "@/lib/api";
import { readFrameMessage, toFrame, type DrawnPin, type PinSpot } from "@/lib/pin-protocol";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { authorName } from "./artifact-card";
import { PresenterBar, usePresentation } from "./present";
import { PresenceLayer } from "./presence";

/** A Comment's text, as imprint/artifacts/comments.py takes it. */
const TEXT_CHARS = 2000;
/** The id of the spot being written about, among the drawn pins. */
const DRAFT = "new";

type Draft = { pin: PinSpot | null };

/** Where a Comment is, said for the Version shown; null when it is simply here. */
function whereText(comment: ArtifactComment, shown: number, missing: boolean): string | null {
  const gone = "its spot is not on the page as it shows now";
  switch (comment.where) {
    case "whole": return "On the whole Artifact";
    case "own": return missing ? `${gone[0].toUpperCase()}${gone.slice(1)}` : null;
    case "carried": return missing ? `From v${comment.number}; ${gone}` : `From v${comment.number}, its spot found again here`;
    case "elsewhere": return `On v${comment.number}; its spot is not in v${shown}`;
    case "later": return `On v${comment.number}, a later Version`;
  }
}

function Author({ comment }: { comment: ArtifactComment }) {
  if (comment.author.kind !== "visitor") return <span>You</span>;
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-1">
      <Badge variant="outline" className="border-violet-500/50 text-violet-700 dark:text-violet-300">Visitor via a Public link</Badge>
      <span className="truncate" title="The name the visitor gave; nobody checked it">“{comment.author.name}” (unverified)</span>
    </span>
  );
}

function CommentItem({ comment, label, shown, missing, selected, now, busy, visitors, onShow, onChange, onDelete, onVisitors }: {
  comment: ArtifactComment; label: number; shown: ArtifactVersion; missing: boolean; selected: boolean; now: Date; busy: boolean;
  /** While the Version can be presented, or is, whether visitors see its pin ("shown"), the person hid it ("hidden"); null otherwise. */
  visitors: "shown" | "hidden" | null;
  onShow: () => void; onChange: (action: "resolve" | "reopen") => void; onDelete: () => void; onVisitors: () => void;
}) {
  const item = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (selected) item.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selected]);
  const where = whereText(comment, shown.number, missing);
  const onPage = !!comment.here && !missing;
  const resolved = comment.state === "resolved";
  return (
    <li ref={item} aria-label={`Comment ${label}`} aria-current={selected ? "true" : undefined}
      className={cn("space-y-1.5 rounded-xl border bg-card px-3 py-2.5 shadow-xs transition-colors", selected ? "border-foreground/40 bg-muted/60" : "border-border",
        resolved && "opacity-75")}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        {onPage
          ? (
            <button type="button" onClick={onShow} aria-label={`Show Comment ${label} on the page`}
              className={cn("inline-flex h-5 min-w-5 items-center justify-center rounded-full rounded-bl-sm px-1.5 text-[11px] font-semibold text-white outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                resolved ? "bg-gray-500" : comment.author.kind === "visitor" ? "bg-violet-600" : "bg-amber-600")}>
              {label}
            </button>
          )
          : <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-border px-1.5 text-[11px] font-semibold">{label}</span>}
        <Author comment={comment} />
        <span aria-hidden>·</span>
        <span>v{comment.number}</span>
        <span aria-hidden>·</span>
        <Timestamp seconds={comment.at} now={now} />
      </div>
      {where && <p className="text-xs text-muted-foreground">{where}</p>}
      <p className="whitespace-pre-wrap break-words text-sm">{comment.text}</p>
      {(resolved || comment.addressed.length > 0) && (
        <div className="flex flex-wrap gap-1">
          {resolved && comment.resolved && (
            <Badge variant="secondary" title={`Resolved by ${authorName(comment.resolved.by)}`}>
              Resolved <Timestamp seconds={comment.resolved.at} now={now} />
            </Badge>
          )}
          {comment.addressed.map((item) => (
            <Badge key={item.version} variant="outline" title={`${authorName(item.by)} says v${item.number} addresses it`}>
              Addressed in v{item.number}
            </Badge>
          ))}
        </div>
      )}
      <div className="flex flex-wrap gap-1">
        {resolved
          ? <Button size="xs" variant="outline" disabled={busy} onClick={() => onChange("reopen")}><RotateCcw /> Reopen</Button>
          : <Button size="xs" variant="outline" disabled={busy} onClick={() => onChange("resolve")}><CheckCheck /> Resolve</Button>}
        <Button size="xs" variant="ghost" disabled={busy} onClick={onDelete}><Trash2 /> Delete</Button>
        {visitors && (
          <Button size="xs" variant="ghost" onClick={onVisitors} aria-pressed={visitors === "hidden"}
            title={visitors === "shown" ? "Visitors following a Presentation of this Version see its pin" : "Hidden from visitors while you present this Version"}>
            {visitors === "shown" ? <><EyeOff /> Hide from visitors</> : <><Eye /> Show to visitors</>}
          </Button>
        )}
      </div>
    </li>
  );
}

function Composer({ draft, shown, text, saving, onText, onSave, onCancel }: {
  draft: Draft; shown: ArtifactVersion; text: string; saving: boolean;
  onText: (text: string) => void; onSave: () => void; onCancel: () => void;
}) {
  return (
    <form aria-label="New Comment" className="space-y-2 rounded-lg border border-blue-500/40 bg-blue-500/5 p-3"
      onSubmit={(event) => { event.preventDefault(); onSave(); }}>
      <p className="text-xs text-muted-foreground">
        {draft.pin ? `At the spot you picked on v${shown.number}` : `On the whole Artifact, from v${shown.number}`}
      </p>
      <Textarea aria-label="Your Comment" value={text} maxLength={TEXT_CHARS} rows={4} autoFocus
        placeholder="What should change here?" onChange={(event) => onText(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); onSave(); } }} />
      <div className="flex items-center gap-2">
        <Button type="submit" size="sm" disabled={saving || !text.trim()}>{saving ? "Saving…" : "Save"}</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
        <span className="ml-auto text-xs tabular-nums text-muted-foreground">{text.length} / {TEXT_CHARS}</span>
      </div>
    </form>
  );
}

/** What the page lays out around the open Version: the frame's ref and load
 * handler, the presented folder's key while presenting (`marker`), what is
 * drawn over the frame's view outside the page (`overlay`, visitors'
 * pointers while presenting, ADR 0425), the presenter's bar, Comment mode,
 * and the Comments `panel`. */
export type CommentedParts = {
  frame: RefObject<HTMLIFrameElement | null>; onLoad: () => void; marker: string | null; overlay: ReactNode;
  presenter: ReactNode;
  presentSlide?: (id: string, title: string) => void;
  canvas: import("./canvas-pins").CanvasTools;
  comment: {
    /** Comment mode takes spots; a Demo's player has none (ADR 0419). */
    can: boolean; on: boolean; disabled: boolean; title?: string; toggle: () => void;
    /** What to do while it is on. */
    hint: string | null;
  };
  /** The open Comments, null until they are read. */
  open: number | null;
  /** Escape belongs to Comment mode or a Presentation's tool first. */
  escapeTaken: boolean;
  panel: ReactNode;
};

/** The open Version in its frame with the person's Comments (ADR 0417): a
 * **Comment** mode that takes a spot from the frame's pin tool, the pins
 * drawn there, and the Comments panel. The page places each part
 * (`children`). Mounted per Version. */
export function CommentedArtifact({ artifact, shown, workspace, now, presenting = null, presentable = false, onPresentEnd, onReveal, onCommenting,
  children }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; workspace?: string; now: Date;
  /** The live Public link of this Version the person asked to present (ADR 0418). */
  presenting?: ArtifactLink | null; onPresentEnd?: (ran: boolean) => void;
  /** Whether a live Public link shows this Version: the person may hide Comments from visitors before presenting it. */
  presentable?: boolean;
  /** The Comments panel should show: a spot was taken for a new Comment, or a pin in the page was opened. */
  onReveal?: () => void;
  /** Comment mode started: the frame should be in sight to take a spot. */
  onCommenting?: () => void;
  children: (parts: CommentedParts) => ReactNode;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const cached = useCached<ArtifactComments>(`artifact-comments:${workspace ?? ""}:${artifact.id}:${shown.id}`,
    () => getArtifactComments(artifact.id, shown.id, workspace), { revalidateOnDataChange: true, persist: false });
  const { mutate, refresh } = cached;
  const comments = useMemo(() => cached.data?.comments ?? [], [cached.data]);
  const [commenting, setCommenting] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  /** The number of the pin tool's answer to the latest `hello`, while not presenting. */
  const [answered, setAnswered] = useState(0);
  const asked = useRef(0);
  /** The Comment whose pin waits to be shown once the page in the frame answers. */
  const focusing = useRef<string | null>(null);
  const [filter, setFilter] = useState("all");
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<ArtifactComment | null>(null);
  const viewable = !!shown.view;
  const pinnable = shown.kind !== "demo";
  const [canvasFocus, focusCanvas] = useState<DrawnPin | null>(null);

  // Numbered in the order they were made, as their pins show.
  const labels = useMemo(() => new Map(comments.map((comment, index) => [comment.id, index + 1])), [comments]);
  const presentation = usePresentation({
    artifact, shown, link: presenting, workspace, frame, comments, labels,
    refreshComments: () => void refresh(), onEnd: (ran) => onPresentEnd?.(ran),
  });
  const annotating = presentation.tool !== null;
  // Comments are pinned to the entry page: while presenting another page, the frame shows none and takes none.
  const { onEntry } = presentation;
  const listed = useMemo(() => comments
    .filter((comment) => filter === "all" || comment.version === filter)
    .sort((a, b) => Number(a.state === "resolved") - Number(b.state === "resolved")), [comments, filter]);
  const drawn = useMemo(() => {
    if (!onEntry) return [];
    const pins: DrawnPin[] = listed.flatMap((comment) => (comment.here
      ? [{ id: comment.id, label: String(labels.get(comment.id) ?? ""), pin: comment.here, state: comment.state,
          visitor: comment.author.kind === "visitor" }]
      : []));
    if (draft?.pin) pins.push({ id: DRAFT, label: "+", pin: draft.pin, state: "new", visitor: false });
    return pins;
  }, [listed, labels, draft, onEntry]);

  const post = useCallback((message: Parameters<typeof toFrame>[0]) => {
    // The frame's origin is opaque, so no target origin names it; it is only
    // ever sent pins and the mode, never a Comment's text.
    frame.current?.contentWindow?.postMessage(toFrame(message), "*");
  }, []);

  // The page in the frame may be another site the person followed a link to, so it is asked first: the pin
  // tool answers while not presenting, the presented page's bridge while presenting (for one of the
  // Version's pages only). The pins, the mode and a pin to show go only in reply to the latest ask.
  const { recording, probe } = presentation;
  const asking = useRef({ recording, probe });
  useEffect(() => { asking.current = { recording, probe }; });
  const ask = useCallback(() => {
    if (asking.current.recording) {
      asking.current.probe();
      return;
    }
    asked.current += 1;
    post({ type: "hello", seq: asked.current });
  }, [post]);
  const answer = recording ? presentation.confirmed : answered || null;
  const pinsKey = JSON.stringify(drawn);
  const mode = commenting || annotating;
  const shownNow = useRef({ pinsKey, mode });
  useEffect(() => { shownNow.current = { pinsKey, mode }; });
  // Declared before the effect that posts, so an answer from before a change (the end of a Presentation
  // included) is no longer the latest ask's when that effect reads it.
  useEffect(() => { ask(); }, [pinsKey, mode, recording, ask]);
  useEffect(() => {
    if (!answer || (typeof answer === "number" && answer !== asked.current)) return;
    // Comments are pinned to the entry page: another page of the Version gets none, but takes spots for Annotations.
    const entry = typeof answer === "number" || answer.page === shown.entry;
    post({ type: "pins", pins: entry ? JSON.parse(shownNow.current.pinsKey) as DrawnPin[] : [] });
    // The pin tool takes spots for Comments and, while presenting, for Annotations.
    post({ type: "mode", on: shownNow.current.mode });
    if (focusing.current && entry) post({ type: "focus", id: focusing.current });
    focusing.current = null;
  }, [answer, shown.entry, post]);
  const show = (id: string) => {
    if (shown.kind === "canvas") {
      const pin = drawn.find((entry) => entry.id === id);
      if (pin) focusCanvas({ ...pin });
      return;
    }
    focusing.current = id;
    ask();
  };
  // Each load of the frame: the page there is asked (while presenting, with the bridge's own check).
  const [loads, setLoads] = useState(0);
  const onFrameLoad = useCallback(() => setLoads((n) => n + 1), []);
  const { loaded } = presentation;
  const loading = useRef(loaded);
  useEffect(() => { loading.current = loaded; });
  useEffect(() => {
    if (!loads) return;
    if (asking.current.recording) loading.current();
    else ask();
  }, [loads, ask]);

  // The frame's messages: only from its own window, and only in the
  // protocol's shapes. A spot counts only in Comment mode.
  const handle = useRef<(data: unknown) => void>(() => {});
  useEffect(() => {
    handle.current = (data: unknown) => {
      const message = readFrameMessage(data);
      if (!message) return;
      if (message.type === "ready") {
        // The pin tool just started in a page (asked at once), or answers the latest ask.
        if (message.seq === undefined) ask();
        else if (message.seq === asked.current && !asking.current.recording) setAnswered(message.seq);
      } else if (message.type === "spot" && annotating) presentation.takeSpot(message.pin);
      else if (message.type === "spot" && commenting) {
        setDraft({ pin: message.pin });
        setCommenting(false);
        onReveal?.();
      } else if (message.type === "placed") setMissing(message.missing);
      else if (message.type === "open" && labels.has(message.id)) {
        setSelected(message.id);
        show(message.id);
        onReveal?.();
      } else if (message.type === "escape") {
        setCommenting(false);
        presentation.cancelTool();
      }
    };
  });
  useEffect(() => {
    function onMessage(event: MessageEvent) {
      const source = frame.current?.contentWindow;
      if (!source || event.source !== source) return;
      handle.current(event.data);
    }
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);
  const { cancelTool } = presentation;
  const cancelling = useRef(cancelTool);
  useEffect(() => { cancelling.current = cancelTool; });
  useEffect(() => {
    if (!commenting && !annotating) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setCommenting(false);
      cancelling.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [commenting, annotating]);

  async function change(action: () => Promise<ArtifactComments>, failure: string, success?: string) {
    setBusy(true);
    try {
      const answer = await action();
      mutate(answer);
      if (success) toast.success(success);
      return answer;
    } catch (error) {
      toast.error(failure, { description: error instanceof Error ? error.message : String(error) });
      return null;
    } finally { setBusy(false); }
  }

  async function save() {
    if (!draft || !text.trim()) return;
    const answer = await change(() => addArtifactComment(artifact.id, { version: shown.id, text, pin: draft.pin }, workspace),
      "Could not save the Comment", "Comment saved");
    if (!answer) return;
    setDraft(null);
    setText("");
    if (answer.created) setSelected(answer.created);
  }

  const act = (comment: ArtifactComment, action: "resolve" | "reopen" | "delete") => change(
    () => changeArtifactComment(artifact.id, comment.id, action, shown.id, workspace), "Could not change the Comment",
    action === "delete" ? "Comment deleted" : action === "resolve" ? "Comment resolved" : "Comment reopened");

  const withComments = [...new Set(comments.map((comment) => comment.version))];
  const filters = [{ value: "all", label: "All Versions" }, ...artifact.versions
    .filter((version) => withComments.includes(version.id))
    .map((version) => ({ value: version.id, label: `v${version.number}${version.concurrent ? ` by ${authorName(version.by)}` : ""}` }))];
  const open = comments.filter((comment) => comment.state === "open").length;

  const resolvedCount = comments.length - open;
  const toggle = () => {
    presentation.pick(null);
    setCommenting(!commenting);
    if (!commenting) onCommenting?.();
  };
  const disabled = !viewable || !onEntry;
  const title = onEntry ? undefined : "Comments are pinned to the Version's first page";

  const panel = (
    <section aria-labelledby="artifact-comments" data-tour="artifacts-comments" className="space-y-3">
      <h3 id="artifact-comments" className="sr-only">Comments</h3>
      <div className="flex min-h-7 flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          {cached.data ? <>{open} open · {resolvedCount} resolved · the agent that made it reads the open ones</> : "Reading the Comments…"}
        </p>
        {filters.length > 2 && (
          <Select items={filters} value={filter} onValueChange={(next) => next && setFilter(next as string)}>
            <SelectTrigger aria-label="Version" size="sm" className="w-36"><SelectValue /></SelectTrigger>
            <SelectContent>{filters.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
          </Select>
        )}
      </div>

      {draft
        ? <Composer draft={draft} shown={shown} text={text} saving={busy} onText={setText} onSave={() => void save()}
            onCancel={() => { setDraft(null); setText(""); }} />
        : (
          <div className={cn("grid gap-2", pinnable && "grid-cols-2")}>
            {pinnable && (
              <Button size="sm" variant={commenting ? "default" : "outline"} aria-pressed={commenting} disabled={disabled} title={title}
                onClick={toggle}>
                <Crosshair /> On a spot
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={() => { setCommenting(false); setDraft({ pin: null }); }}>
              On the whole Artifact
            </Button>
          </div>
        )}

      {cached.error && !cached.data && <p role="alert" className="text-sm text-destructive">Could not read the Comments: {cached.error.message}</p>}
      {!cached.data && !cached.error && <Skeleton className="h-24 w-full" />}
      {cached.data && comments.length === 0 && (
        <p className="rounded-xl border border-dashed border-border p-4 text-sm text-muted-foreground">
          No Comments yet. {pinnable
            ? <>Press <span className="font-medium text-foreground">Comment</span>, click a spot and write</> : "Write"} what should change: the
          agent that made it reads them.
        </p>
      )}
      {listed.length > 0 && (
        <ol aria-label="Comments" className="space-y-2">
          {listed.map((comment) => (
            <CommentItem key={comment.id} comment={comment} label={labels.get(comment.id) ?? 0} shown={shown} now={now} busy={busy}
              missing={missing.includes(comment.id)} selected={selected === comment.id}
              visitors={shown.kind === "canvas" || !(presentation.recording || presentable) || comment.state !== "open" || !comment.here ? null
                : presentation.hidden.includes(comment.id) ? "hidden" : "shown"}
              onVisitors={() => presentation.toggleHidden(comment.id)}
              onShow={() => { setSelected(comment.id); show(comment.id); }}
              onChange={(action) => void act(comment, action)} onDelete={() => setDeleting(comment)} />
          ))}
        </ol>
      )}
    </section>
  );

  return (
    <>
      {children({
        frame, onLoad: onFrameLoad, marker: presentation.marker,
        overlay: presentation.recording && (
          <PresenceLayer store={presentation.presence} frame={frame} page={presentation.page} confirmed={presentation.confirmed}
            showing={presentation.phase === "live" && !presentation.away} canAsk={presentation.canLocate} locate={presentation.locate} />
        ),
        presentSlide: presentation.presentSlide,
        canvas: {
          pins: drawn, commenting, focus: canvasFocus, present: presentation.presentCanvas,
          take: (pin) => { if (commenting) { setCommenting(false); setDraft({ pin }); onReveal?.(); } },
          open: (id) => { if (labels.has(id)) { setSelected(id); onReveal?.(); } },
          cancel: () => setCommenting(false),
        },
        presenter: (
          <PresenterBar version={shown.number}
            presentation={{ ...presentation, pick: (shape) => { setCommenting(false); presentation.pick(shape); } }} />
        ),
        comment: {
          can: pinnable, on: commenting, disabled, title, toggle,
          hint: !commenting ? null : shown.kind === "document" || shown.kind === "code"
            ? "Select a passage or click a word to pin a Comment. Escape leaves Comment mode."
            : "Click a spot in the Artifact to pin a Comment. Escape leaves Comment mode.",
        },
        open: cached.data ? open : null,
        escapeTaken: commenting || annotating,
        panel,
      })}

      {deleting && (
        <AlertDialog open onOpenChange={(isOpen) => { if (!isOpen) setDeleting(null); }}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Delete Comment {labels.get(deleting.id)}?</AlertDialogTitle>
              <AlertDialogDescription>
                It is removed here and on your paired devices, and agents no longer read it. This cannot be undone.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <Button variant="destructive" disabled={busy}
                onClick={() => void act(deleting, "delete").then((answer) => { if (answer) setDeleting(null); })}>Delete</Button>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </>
  );
}
