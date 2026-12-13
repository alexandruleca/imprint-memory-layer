"use client";

import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { toast } from "sonner";
import { BookmarkPlus, Highlighter, MessageSquareQuote, MoveUpRight, Radio, Square, Users, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  followPresentation, getConfigValue, postPresentFrames, PresentationRefused, setConfigValue, startPresentation, stopPresentation,
  type ArtifactComment, type ArtifactDetail, type ArtifactLink, type ArtifactVersion,
} from "@/lib/api";
import type { PinSpot } from "@/lib/pin-protocol";
import {
  ANNOTATION_TEXT_CHARS, CHAPTER_CHARS, endedNotice, presentedOrigin, presentKey, readBridgeMessage, readStreamEvent, toBridge, versionFolder,
  type Annotation, type AnnotationShape, type ShownComment, type StreamEvent,
} from "@/lib/present-protocol";
import { annotationId, PresentSession } from "@/lib/present-session";
import { cn } from "@/lib/utils";

/** The person's display name for visitors (config_schema.py). */
const NAME_KEY = "share.presenter_name";
const NAME_CHARS = 60;
/** How often what waits is posted. */
const TICK_MS = 250;
/** How long before the events stream is opened again after it closed. */
const REOPEN_MS = 1_000;
/** How long after the frame loaded a page that no bridge of this Presentation answers for (another site, a
 * file that is no page) the bar says it is not presented. */
const AWAY_MS = 1_000;

type Phase = "idle" | "naming" | "starting" | "live" | "stopping";
type Draft = { shape: AnnotationShape; pin: PinSpot };
type Running = { link: string; abort: AbortController; ticker: number };
/** A bridge's answer to the latest `hello`: the page in the frame now is this page of the Version. */
export type Confirmed = { seq: number; page: string };

const SHAPES: { shape: AnnotationShape; label: string; icon: typeof Highlighter; hint: string; next?: string }[] = [
  { shape: "callout", label: "Callout", icon: MessageSquareQuote, hint: "Click the spot the callout points at, then write it." },
  { shape: "highlight", label: "Highlight", icon: Highlighter, hint: "Click an element, or select a passage, to highlight it." },
  { shape: "arrow", label: "Arrow", icon: MoveUpRight, hint: "Click where the arrow starts.", next: "Now click where it points." },
];

const shapeLabel = (shape: AnnotationShape) => SHAPES.find((item) => item.shape === shape)?.label ?? shape;
const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

function wait(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
  });
}

export type Presentation = ReturnType<typeof usePresentation>;

/** A Presentation of a live Public link (ADR 0418) from the frame that shows
 * its Version: asks for the person's name once, starts it on the person's
 * server, takes the bridge's events from the frame and posts them in
 * batches, answers the server's events (a visitor joined, how many follow,
 * a visitor's Comment, the end), and keeps the person's Annotations, Chapter
 * and the Comments shown to visitors. The frame opens the Version under a
 * folder of its own (`presentedView`), so each of the Version's pages the
 * person moves to runs a bridge: its full snapshot starts a key batch for
 * that page, with that page's Annotations, and the entry page's Comments
 * only there. A page outside the Version is not presented. The dashboard
 * sends the page in the frame nothing of the person's (Annotations, and the
 * Comments' pins and mode) before its bridge answered a `hello` for one of
 * the Version's pages (`confirmed`), and asks again after each load. `link`
 * is the link the person asked to present, null otherwise; `onEnd` tells the
 * page it is over. */
export function usePresentation({ artifact, shown, link, workspace, frame, comments, labels, refreshComments, onEnd }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; link: ArtifactLink | null; workspace?: string;
  frame: RefObject<HTMLIFrameElement | null>; comments: ArtifactComment[]; labels: Map<string, number>;
  refreshComments: () => void; onEnd: () => void;
}) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [name, setName] = useState("");
  const [visitors, setVisitors] = useState(0);
  const [tool, setTool] = useState<AnnotationShape | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [chapter, setChapter] = useState<string | null>(null);
  const [hidden, setHidden] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  /** The presented folder's key, which the frame's address and every bridge message carry. */
  const [key, setKey] = useState<string | null>(null);
  /** The Version's page the frame shows, and whether it shows something that is not presented instead. */
  const [page, setPage] = useState(shown.entry);
  const [away, setAway] = useState(false);
  const [confirmed, setConfirmed] = useState<Confirmed | null>(null);
  const session = useRef<PresentSession | null>(null);
  const running = useRef<Running | null>(null);
  const alive = useRef(true);
  const keyed = useRef<string | null>(null);
  /** The presented Version's folder on the origin, which its bridges name in `ready`. */
  const folder = useRef<string | null>(null);
  /** The last `hello`'s number, and that of the one sent when the frame last loaded. */
  const probed = useRef(0);
  const loadProbe = useRef(0);
  /** Whether the bridge's events are taken: not from a page whose `ready` was refused, nor after no bridge answered. */
  const accepting = useRef(false);
  const awayTimer = useRef<number | null>(null);
  const requested = link?.link ?? null;

  // What callbacks started earlier (the stream, the frame's messages, the
  // session's) reach: always this render's.
  const latest = useRef({ onEnd, refreshComments, artifact: artifact.id, workspace, requested: link?.link ?? null });
  useEffect(() => { latest.current = { onEnd, refreshComments, artifact: artifact.id, workspace, requested: link?.link ?? null }; });
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  function toFrame(payload: Parameters<typeof toBridge>[0]) {
    // The frame's origin is opaque, so no target origin names it.
    frame.current?.contentWindow?.postMessage(toBridge(payload), "*");
  }

  /** Asks the page in the frame whether it is one of the Version's pages; its bridge's answer sets `confirmed`. */
  function probe() {
    if (!running.current) return;
    probed.current += 1;
    toFrame({ type: "hello", seq: probed.current });
  }

  function settle() {
    if (awayTimer.current !== null) window.clearTimeout(awayTimer.current);
    awayTimer.current = null;
  }

  /** The page in the frame is not presented: what its bridge sends is dropped until one answers for a page of the Version. */
  function leave() {
    settle();
    accepting.current = false;
    setConfirmed(null);
    setAway(true);
  }

  /** Leaves presenting mode: nothing more is posted, the frame goes back to the Version alone. */
  function finish(reason: string | null) {
    const run = running.current;
    running.current = null;
    if (run) {
      run.abort.abort();
      window.clearInterval(run.ticker);
    }
    session.current?.close();
    session.current = null;
    toFrame({ type: "stop" });
    keyed.current = null;
    folder.current = null;
    accepting.current = false;
    settle();
    setKey(null);
    setPage(shown.entry);
    setAway(false);
    setConfirmed(null);
    setPhase("idle");
    setTool(null);
    setDraft(null);
    setAnnotations([]);
    setChapter(null);
    // The Comments the person hid stay hidden for the next Presentation of this Version.
    setVisitors(0);
    if (reason) setNotice(endedNotice(reason));
    latest.current.onEnd();
  }

  const onStream = useRef<(event: StreamEvent) => void>(() => {});
  useEffect(() => {
    onStream.current = (event) => {
      if (!session.current) return;
      if (event.type === "snapshot") toFrame({ type: "snapshot" });
      else if (event.type === "visitors") setVisitors(event.count);
      else if (event.type === "comment") {
        latest.current.refreshComments();
        toast.info("A visitor commented", { description: "Their Comment shows as a pin for everyone following." });
      } else if (event.type === "end") finish(event.reason);
    };
  });

  async function follow(linkId: string, signal: AbortSignal) {
    while (!signal.aborted) {
      try {
        await followPresentation(latest.current.artifact, linkId, latest.current.workspace, (data) => {
          const event = readStreamEvent(data);
          if (event && !signal.aborted) onStream.current(event);
        }, signal);
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof PresentationRefused && (error.status === 404 || error.status === 409)) {
          finish("not-presented");
          return;
        }
      }
      await wait(REOPEN_MS, signal);
    }
  }

  async function begin(person: string) {
    const asked = link;
    const fresh = presentKey();
    const origin = presentedOrigin(shown.view ?? "", fresh);
    if (!asked) return;
    if (!origin) {
      toast.error("Could not present the link", { description: "This device cannot show the Version: its Artifact origin is not serving." });
      latest.current.onEnd();
      return;
    }
    setName(person);
    setNotice(null);
    setPhase("starting");
    try {
      await startPresentation(artifact.id, asked.link, workspace);
    } catch (error) {
      if (!alive.current) return;
      toast.error("Could not present the link", { description: message(error) });
      setPhase("idle");
      latest.current.onEnd();
      return;
    }
    if (!alive.current || latest.current.requested !== asked.link) {
      // The person left, or dropped the request, while the server started it: it ends there at once.
      void stopPresentation(artifact.id, asked.link, workspace).catch(() => {});
      if (alive.current) setPhase("idle");
      return;
    }
    const created = new PresentSession({
      name: person, version: shown.id, entry: shown.entry, origin,
      send: (batch) => postPresentFrames(artifact.id, asked.link, batch, workspace),
      askSnapshot: () => toFrame({ type: "snapshot" }),
      onEnded: () => finish("not-presented"),
    });
    session.current = created;
    keyed.current = fresh;
    folder.current = versionFolder(origin);
    accepting.current = false;
    setKey(fresh);
    setPage(shown.entry);
    const abort = new AbortController();
    running.current = { link: asked.link, abort, ticker: window.setInterval(() => created.tick(), TICK_MS) };
    setPhase("live");
    void follow(asked.link, abort.signal);
  }

  // The person asked to present: their name first, once.
  const begun = useRef<string | null>(null);
  useEffect(() => {
    if (!requested || begun.current === requested) return;
    begun.current = requested;
    let live = true;
    void getConfigValue(NAME_KEY)
      .then((answer) => (typeof answer.value === "string" ? answer.value.trim() : ""), () => "")
      .then((saved) => {
        if (!live) return;
        if (saved) void begin(saved);
        else setPhase("naming");
      });
    return () => { live = false; begun.current = null; };
    // begin reads this render's props; it runs once per request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requested]);

  async function named(person: string) {
    try {
      await setConfigValue(NAME_KEY, person);
    } catch (error) {
      toast.error("Could not keep your name", { description: message(error) });
    }
    await begin(person);
  }

  function cancelNaming() {
    setPhase("idle");
    latest.current.onEnd();
  }

  async function stop() {
    const run = running.current;
    const live = session.current;
    if (!run || !live || phase === "stopping") return;
    setPhase("stopping");
    await live.stop();
    try { await stopPresentation(artifact.id, run.link, workspace); } catch { /* it ends 30 s after the last post anyway */ }
    finish(null);
    toast.success("You stopped presenting");
  }

  // Leaving the page, or this Version, stops it; a closed tab ends it 30 s after the last post.
  useEffect(() => {
    const away = () => {
      const run = running.current;
      if (run) void stopPresentation(latest.current.artifact, run.link, latest.current.workspace).catch(() => {});
    };
    window.addEventListener("pagehide", away);
    return () => {
      window.removeEventListener("pagehide", away);
      if (awayTimer.current !== null) window.clearTimeout(awayTimer.current);
      const run = running.current;
      if (!run) return;
      running.current = null;
      run.abort.abort();
      window.clearInterval(run.ticker);
      const live = session.current;
      session.current = null;
      const { artifact: id, workspace: ws, onEnd: ended } = latest.current;
      void (live ? live.stop() : Promise.resolve()).finally(() => stopPresentation(id, run.link, ws).catch(() => {}));
      ended();
    };
  }, []);

  // The page dropped the request (another Version opened): it ends.
  useEffect(() => {
    if (!requested && running.current) void stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requested]);

  // The bridge's messages: only from the frame's own window, with this Presentation's key, only in their shapes.
  const onBridge = useRef<(data: unknown) => void>(() => {});
  useEffect(() => {
    onBridge.current = (data) => {
      const received = keyed.current ? readBridgeMessage(data, keyed.current) : null;
      const live = session.current;
      if (!received || !live) return;
      if (received.type === "ready") {
        const answer = received.seq;
        // An answer to a `hello` sent before the frame last loaded is about a page that has gone.
        if (answer !== undefined && answer < loadProbe.current) return;
        const moved = received.page;
        // A bridge under the key in a page that is not one of this Version's (another Artifact's, a file the
        // Version does not list): the page is not presented, and nothing it sends is taken until one is.
        if (!moved || received.version !== folder.current || !shown.files.some((file) => file.path === moved)) {
          leave();
          return;
        }
        settle();
        // The same page answering after its events were dropped: visitors get it again from a full snapshot.
        // A page whose bridge just started sends its first one by itself.
        const resumed = !accepting.current && answer !== undefined;
        accepting.current = true;
        setAway(false);
        // A page of this Version: its full snapshot comes next, as the key batch for it.
        live.setPage(moved);
        if (moved !== page) {
          // A spot taken on the last page is no spot on this one.
          setDraft(null);
          setPage(moved);
        }
        if (resumed) toFrame({ type: "snapshot" });
        // A bridge that just started is asked at once, so what waits for its page goes there.
        if (answer === undefined) probe();
        else if (answer === probed.current) setConfirmed({ seq: answer, page: moved });
        return;
      }
      if (!accepting.current) return;
      if (received.type === "events") live.takeEvents(received.events);
      else if (received.type === "snapshot") live.takeSnapshot(received.events);
      else if (received.type === "where") live.setWhere(received.heading);
    };
  });
  useEffect(() => {
    function onMessage(event: MessageEvent) {
      const source = frame.current?.contentWindow;
      if (!source || event.source !== source) return;
      onBridge.current(event.data);
    }
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [frame]);

  // The person's own frame draws the page's Annotations (and the one being made); visitors get them from the
  // stream. They change: the page in the frame is asked first, and gets them once its bridge answers for this page.
  const drawn = useRef<{ page: string; annotations: Omit<Annotation, "t" | "page">[] }>({ page, annotations: [] });
  const drawnKey = JSON.stringify([annotations.filter((item) => item.page === page)
    .map(({ id, shape, pin, to, text }) => ({ id, shape, pin, to, text })), draft]);
  useEffect(() => {
    const [list, making] = JSON.parse(drawnKey) as [Omit<Annotation, "t" | "page">[], Draft | null];
    if (making) list.push({ id: "draft", shape: making.shape === "callout" ? "callout" : "highlight", pin: making.pin, to: null,
      text: making.shape === "callout" ? "..." : "" });
    drawn.current = { page, annotations: list };
    if (phase === "live") probe();
    // probe reads refs only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, page, drawnKey]);
  useEffect(() => {
    // Only a page whose bridge answered for this page of the Version: another site in the frame gets nothing.
    if (!confirmed || phase !== "live" || drawn.current.page !== confirmed.page) return;
    toFrame({ type: "annotations", annotations: drawn.current.annotations });
    // toFrame reads the frame's ref only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [confirmed, phase]);

  // The Version's open Comments with a spot here, but those the person hid, show to visitors on its entry page.
  const shownComments = useMemo<ShownComment[]>(() => (phase === "live" || phase === "stopping"
    ? comments.filter((comment) => comment.state === "open" && comment.here && !hidden.includes(comment.id)).map((comment) => ({
      id: comment.id, pin: comment.here as PinSpot, label: String(labels.get(comment.id) ?? ""),
      author: comment.author.kind === "visitor" ? "visitor" : "person",
      name: comment.author.kind === "visitor" ? comment.author.name : name, text: comment.text,
    }))
    : []), [phase, comments, hidden, labels, name]);
  useEffect(() => {
    if (phase === "live") session.current?.showComments(shownComments);
  }, [phase, shownComments]);

  function add(shape: AnnotationShape, pin: PinSpot, to: PinSpot | null, text: string) {
    const made: Annotation = { id: annotationId(), shape, pin, to: shape === "arrow" ? to : null, text, t: Date.now(), page };
    session.current?.addAnnotation(made);
    setAnnotations((list) => [...list, made]);
  }

  const recording = phase === "live" || phase === "stopping";
  return {
    phase, name, visitors, tool, draft, annotations, chapter, notice, hidden, page, away, confirmed, probe,
    /** The frame shows the Version with the bridge. */
    recording,
    /** The presented folder's key for the frame's address while presenting, null otherwise. */
    marker: recording ? key : null,
    /** Whether the frame shows the Version's entry page, where its Comments are pinned. */
    onEntry: !recording || (page === shown.entry && !away),
    /** The frame loaded a page: it is asked, and without a bridge of this Presentation answering soon for a page of
     * the Version, it is another site or a file that is no page, which is not presented. */
    loaded: () => {
      if (!running.current) return;
      probe();
      loadProbe.current = probed.current;
      settle();
      awayTimer.current = window.setTimeout(() => {
        awayTimer.current = null;
        if (running.current) leave();
      }, AWAY_MS);
    },
    named, cancelNaming, stop,
    dismissNotice: () => setNotice(null),
    pick: (shape: AnnotationShape | null) => { setDraft(null); setTool((now) => (now === shape ? null : shape)); },
    cancelTool: () => { setTool(null); setDraft((now) => (now?.shape === "callout" ? now : null)); },
    /** A spot the pin tool took while an Annotation tool was on. */
    takeSpot: (pin: PinSpot) => {
      if (tool === "highlight") { add("highlight", pin, null, ""); setTool(null); }
      else if (tool === "arrow" && !draft) setDraft({ shape: "arrow", pin });
      else if (tool === "arrow" && draft) { add("arrow", draft.pin, pin, ""); setDraft(null); setTool(null); }
      else if (tool === "callout") { setDraft({ shape: "callout", pin }); setTool(null); }
    },
    writeCallout: (text: string) => {
      if (draft?.shape !== "callout" || !text.trim()) return;
      add("callout", draft.pin, null, text.trim().slice(0, ANNOTATION_TEXT_CHARS));
      setDraft(null);
    },
    dropDraft: () => setDraft(null),
    remove: (id: string) => { session.current?.removeAnnotation(id); setAnnotations((list) => list.filter((item) => item.id !== id)); },
    clear: () => { annotations.forEach((item) => session.current?.removeAnnotation(item.id)); setAnnotations([]); },
    startChapter: (title: string) => {
      const clean = title.trim().slice(0, CHAPTER_CHARS);
      if (!clean) return;
      session.current?.startChapter(clean);
      setChapter(clean);
    },
    /** The person's choice to hide a Comment's pin from visitors, or show it again. */
    toggleHidden: (id: string) => setHidden((list) => (list.includes(id) ? list.filter((item) => item !== id) : [...list, id])),
  };
}

function NameDialog({ onSave, onCancel }: { onSave: (name: string) => void; onCancel: () => void }) {
  const [value, setValue] = useState("");
  const clean = value.trim();
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Your name for visitors</DialogTitle>
          <DialogDescription>
            Everyone following the Presentation sees it beside your pointer. Imprint keeps it for next time; you can change it in Settings.
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); if (clean) onSave(clean); }}>
          <Input aria-label="Your name" value={value} maxLength={NAME_CHARS} autoFocus placeholder="Alex"
            onChange={(event) => setValue(event.target.value)} />
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
            <Button type="submit" disabled={!clean}>Present</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** One line of text and its buttons, inside the presenter bar. */
function LineForm({ form, label, placeholder, max, action, onSubmit, onCancel }: {
  form: string; label: string; placeholder: string; max: number; action: string; onSubmit: (text: string) => void; onCancel: () => void;
}) {
  const [value, setValue] = useState("");
  return (
    <form aria-label={form} className="flex min-w-0 flex-1 items-center gap-2"
      onSubmit={(event) => { event.preventDefault(); if (value.trim()) onSubmit(value); }}>
      <Input aria-label={label} value={value} maxLength={max} autoFocus placeholder={placeholder} className="h-8 min-w-0 flex-1"
        onChange={(event) => setValue(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") onCancel(); }} />
      <Button type="submit" size="sm" disabled={!value.trim()}>{action}</Button>
      <Button type="button" size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
    </form>
  );
}

/** The presenter's controls above the frame while presenting: Stop, how many
 * follow, the Annotation tools, the Chapter, and the Annotations shown. */
export function PresenterBar({ presentation, version }: { presentation: Presentation; version: number }) {
  const [chaptering, setChaptering] = useState(false);
  const { phase, tool, draft, annotations, chapter, visitors, notice, page, away, onEntry } = presentation;

  if (phase === "naming") return <NameDialog onSave={(name) => void presentation.named(name)} onCancel={presentation.cancelNaming} />;
  if (phase === "idle") {
    return notice ? (
      <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/50 px-3 py-2 text-sm">
        <span>{notice}</span>
        <Button size="xs" variant="ghost" className="ml-auto" onClick={presentation.dismissNotice}>Dismiss</Button>
      </div>
    ) : null;
  }
  const active = SHAPES.find((item) => item.shape === tool);
  const hint = phase === "starting" ? "Starting the Presentation…"
    : active ? (draft?.shape === "arrow" && active.next ? active.next : active.hint) + " Escape cancels." : null;

  return (
    <div role="toolbar" aria-label="Presentation" data-tour="artifacts-presenter"
      className="space-y-2 rounded-lg border border-red-500/40 bg-red-500/5 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex items-center gap-1.5 text-sm font-medium">
          <Radio className="size-4 text-red-600 dark:text-red-400" aria-hidden />
          {phase === "starting" ? "Starting…" : `Presenting v${version}`}
        </span>
        <Badge variant="secondary" aria-label={`${visitors} following`}>
          <Users /> {visitors} following
        </Badge>
        {!onEntry && !away && <span className="truncate text-xs text-muted-foreground" aria-label="Page">{page}</span>}
        <span className="mx-1 hidden h-5 w-px bg-border sm:block" aria-hidden />
        {SHAPES.map(({ shape, label, icon: Icon }) => (
          <Button key={shape} size="sm" variant={tool === shape ? "default" : "outline"} aria-pressed={tool === shape}
            disabled={phase !== "live" || away} onClick={() => { setChaptering(false); presentation.pick(shape); }}>
            <Icon /> {label}
          </Button>
        ))}
        <Button size="sm" variant={chaptering ? "default" : "outline"} aria-pressed={chaptering} disabled={phase !== "live"}
          onClick={() => { presentation.pick(null); setChaptering((on) => !on); }}>
          <BookmarkPlus /> Chapter
        </Button>
        <Button size="sm" variant="destructive" className="ml-auto" disabled={phase === "stopping"} onClick={() => void presentation.stop()}>
          <Square /> {phase === "stopping" ? "Stopping…" : "Stop"}
        </Button>
      </div>
      {hint && <p role="status" className="text-sm text-muted-foreground">{hint}</p>}
      {away && (
        <p role="status" className="text-sm text-amber-700 dark:text-amber-400">
          This page is not presented, as it is not one of the Version&apos;s pages: visitors keep seeing the last page of the Version you showed.
        </p>
      )}
      {draft?.shape === "callout" && (
        <LineForm form="New callout" label="Callout text" placeholder="What visitors should notice here" max={ANNOTATION_TEXT_CHARS} action="Add"
          onSubmit={presentation.writeCallout} onCancel={presentation.dropDraft} />
      )}
      {chaptering && (
        <LineForm form="New chapter" label="Chapter title" placeholder="Pricing" max={CHAPTER_CHARS} action="Start chapter"
          onSubmit={(title) => { presentation.startChapter(title); setChaptering(false); }} onCancel={() => setChaptering(false)} />
      )}
      {(chapter || annotations.length > 0) && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          {chapter && <span className="mr-1">Chapter: <span className="font-medium text-foreground">{chapter}</span></span>}
          {annotations.length > 0 && (
            <ul aria-label="Annotations" className="flex flex-wrap items-center gap-1">
              {annotations.map((item) => (
                <li key={item.id} aria-label={`${shapeLabel(item.shape)}${item.text ? `: ${item.text}` : ""}${item.page !== page ? `, on ${item.page}` : ""}`}
                  className={cn("flex max-w-56 items-center gap-1 rounded-md border border-border bg-background py-0.5 pr-0.5 pl-2",
                    item.page !== page && "opacity-60")}>
                  <span className="truncate">
                    {shapeLabel(item.shape)}{item.text ? `: ${item.text}` : ""}{item.page !== page ? ` (${item.page})` : ""}
                  </span>
                  <Button size="icon-xs" variant="ghost" aria-label={`Remove ${shapeLabel(item.shape).toLowerCase()}`}
                    onClick={() => presentation.remove(item.id)}><X /></Button>
                </li>
              ))}
              <li><Button size="xs" variant="ghost" onClick={presentation.clear}>Clear all</Button></li>
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
