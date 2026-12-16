"use client";

import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { BookmarkPlus, Highlighter, MessageSquareQuote, MonitorPlay, MoveUpRight, Radio, Square, Users, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  askToFollow, followPresentation, getArtifactDemos, getConfigValue, postPresentFrames, PresentationRefused, saveDemo, setConfigValue,
  startPresentation, stopPresentation, type ArtifactComment, type ArtifactDemo, type ArtifactDetail, type ArtifactLink, type ArtifactVersion,
} from "@/lib/api";
import { DemoRecording, type DemoBatch, type DemoUsage } from "@/lib/demo-recording";
import { withPinTool, type PinSpot } from "@/lib/pin-protocol";
import {
  ANNOTATION_TEXT_CHARS, CHAPTER_CHARS, endedNotice, presentedOrigin, presentedPage, presentKey, readBridgeMessage, readStreamEvent, toBridge, versionFolder,
  type Annotation, type AnnotationShape, type FrameOrigin, type LocateSpot, type ShownComment, type StreamEvent,
} from "@/lib/present-protocol";
import { annotationId, PresentSession } from "@/lib/present-session";
import { PresenceStore, visitorName, type Target } from "@/lib/presence-store";
import { cn } from "@/lib/utils";
import { artifactHref } from "./artifact-card";
import { VisitorsPanel, VisitorsToggle } from "./presence";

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
/** How long Go to waits for the visitor's page to open in the frame before it no longer scrolls there. */
const GOTO_WAIT_MS = 15_000;

type Phase = "idle" | "naming" | "starting" | "live" | "stopping";
type Draft = { shape: AnnotationShape; pin: PinSpot };
type Running = { link: string; abort: AbortController; ticker: number };
/** A bridge's answer to the latest `hello`: the page in the frame now is this page of the Version. */
export type Confirmed = { seq: number; page: string };
/** A stopped Presentation the person may save as a Demo (ADR 0419): what the dashboard posted, and for which link and Version. */
export type Unsaved = { recording: DemoRecording; link: string; version: string; number: number; usage: DemoUsage };
/** A Demo the person just saved, for the bar to link to. */
type Saved = { id: string; title: string; leftOut: string[] };
/** A Demo's title, as an Artifact's (imprint/artifacts/changes.py TITLE_CHARS). */
const TITLE_CHARS = 120;

const SHAPES: { shape: AnnotationShape; label: string; icon: typeof Highlighter; hint: string; next?: string }[] = [
  { shape: "callout", label: "Callout", icon: MessageSquareQuote, hint: "Click the spot the callout points at, then write it." },
  { shape: "highlight", label: "Highlight", icon: Highlighter, hint: "Click an element, or select a passage, to highlight it." },
  { shape: "arrow", label: "Arrow", icon: MoveUpRight, hint: "Click where the arrow starts.", next: "Now click where it points." },
];

const shapeLabel = (shape: AnnotationShape) => SHAPES.find((item) => item.shape === shape)?.label ?? shape;
const message = (error: unknown) => (error instanceof Error ? error.message : String(error));
const percentOf = (usage: DemoUsage) => Math.min(100, Math.floor(usage.share * 100));

/** A length in milliseconds as the Demo player shows it: m:ss, or h:mm:ss. */
function clock(ms: number) {
  const seconds = Math.floor(ms / 1000);
  const two = (n: number) => String(n).padStart(2, "0");
  return seconds >= 3600 ? `${Math.floor(seconds / 3600)}:${two(Math.floor(seconds / 60) % 60)}:${two(seconds % 60)}`
    : `${Math.floor(seconds / 60)}:${two(seconds % 60)}`;
}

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
 * the Version's pages (`confirmed`), and asks again after each load. It
 * keeps every batch it posts (`DemoRecording`), measured against what a Demo
 * holds, so that when the Presentation ends the person can save it as a Demo
 * (ADR 0419). `link` is the link the person asked to present, null
 * otherwise; `onEnd` tells the page it is over, and whether a Presentation
 * ran (rather than one that never started: a name not given, a refused start).
 *
 * Visitors' presence (ADR 0425) comes on the same stream and stays in the
 * dashboard (`PresenceStore`): drawn above the frame, listed in the bar, and
 * never in a batch. Go to opens a visitor's page of the Version under the
 * presented folder, as the person's own moves do, and once that page's
 * bridge answered, asks it to scroll their spot into view. */
export function usePresentation({ artifact, shown, link, workspace, frame, comments, labels, refreshComments, onEnd }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; link: ArtifactLink | null; workspace?: string;
  frame: RefObject<HTMLIFrameElement | null>; comments: ArtifactComment[]; labels: Map<string, number>;
  refreshComments: () => void; onEnd: (ran: boolean) => void;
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
  /** How much of a Demo the Presentation fills, while presenting. */
  const [usage, setUsage] = useState<DemoUsage | null>(null);
  /** The last Presentation, until the person saves it as a Demo or discards it, and the Demo it became. */
  const [unsaved, setUnsaved] = useState<Unsaved | null>(null);
  const [saved, setSaved] = useState<Saved | null>(null);
  const session = useRef<PresentSession | null>(null);
  const recorder = useRef<DemoRecording | null>(null);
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
  /** The presented folder's addresses, for Go to's pages. */
  const presentedAt = useRef<FrameOrigin | null>(null);
  /** Where Go to takes the person once the page there answers. */
  const going = useRef<{ target: Target; until: number } | null>(null);
  /** The page shown, for Go to from a ping's notice, which may be clicked a while after it came. */
  const shownNow = useRef({ page, away });
  useEffect(() => { shownNow.current = { page, away }; });
  const [asking, setAsking] = useState(false);
  const files = useMemo(() => new Set(shown.files.map((file) => file.path)), [shown.files]);
  const [presence] = useState(() => new PresenceStore());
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
    if (shown.kind === "canvas" && payload.type === "snapshot") {
      session.current?.takeSnapshot([]);
      return;
    }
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

  /** Leaves presenting mode: nothing more is posted, the frame goes back to the Version alone, and what was
   * posted waits to be saved as a Demo. */
  function finish(reason: string | null) {
    const run = running.current;
    running.current = null;
    if (run) {
      run.abort.abort();
      window.clearInterval(run.ticker);
    }
    const recording = recorder.current;
    recorder.current = null;
    setUsage(null);
    if (run && recording?.replayable) {
      setUnsaved({ recording, link: run.link, version: shown.id, number: shown.number, usage: recording.usage() });
      setSaved(null);
    }
    session.current?.close();
    session.current = null;
    toFrame({ type: "stop" });
    keyed.current = null;
    folder.current = null;
    presentedAt.current = null;
    going.current = null;
    presence.reset();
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
    latest.current.onEnd(!!run);
  }

  const onStream = useRef<(event: StreamEvent) => void>(() => {});
  useEffect(() => {
    onStream.current = (event) => {
      if (!session.current) return;
      if (event.type === "snapshot") toFrame({ type: "snapshot" });
      else if (event.type === "visitors") setVisitors(event.count);
      else if (presence.take(event)) return;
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
      latest.current.onEnd(false);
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
      latest.current.onEnd(false);
      return;
    }
    if (!alive.current || latest.current.requested !== asked.link) {
      // The person left, or dropped the request, while the server started it: it ends there at once.
      void stopPresentation(artifact.id, asked.link, workspace).catch(() => {});
      if (alive.current) setPhase("idle");
      return;
    }
    // Every batch posted is kept for a Demo, beside the presented Version's files, which the Demo carries.
    const recording = shown.kind === "canvas" ? null : new DemoRecording(shown.size);
    recorder.current = recording;
    setUsage(recording?.usage() ?? null);
    const created = new PresentSession({
      name: person, version: shown.id, entry: shown.entry, origin,
      send: (batch) => {
        if (recording) keep(recording, batch);
        return postPresentFrames(artifact.id, asked.link, batch, workspace);
      },
      askSnapshot: () => toFrame({ type: "snapshot" }),
      onEnded: () => finish("not-presented"),
    });
    session.current = created;
    keyed.current = fresh;
    folder.current = versionFolder(origin);
    presentedAt.current = origin;
    accepting.current = false;
    setKey(fresh);
    setPage(shown.entry);
    const abort = new AbortController();
    running.current = { link: asked.link, abort, ticker: window.setInterval(() => created.tick(), TICK_MS) };
    setPhase("live");
    void follow(asked.link, abort.signal);
  }

  /** Keeps a batch for the Demo; the meter moves by whole percents, and when it warns or fills. */
  function keep(recording: DemoRecording, batch: DemoBatch) {
    const before = recording.usage();
    const after = recording.add(batch);
    if (!alive.current || recorder.current !== recording) return;
    if (percentOf(after) !== percentOf(before) || after.warn !== before.warn || after.full !== before.full) setUsage(after);
  }

  /** Saves the last Presentation as a new Demo, or as a new Version of `into`. */
  async function saveAsDemo(title: string, into: string | null) {
    const waiting = unsaved;
    if (!waiting) return false;
    try {
      const made = await saveDemo(artifact.id, {
        batches: waiting.recording.batches, link: waiting.link, version: waiting.version,
        title: into ? "" : title.trim().slice(0, TITLE_CHARS), ...(into ? { demo: into } : {}),
      }, latest.current.workspace);
      if (!alive.current) return true;
      setUnsaved(null);
      setSaved({ id: made.id, title: made.title, leftOut: made.saved.left_out ?? [] });
      toast.success(into ? `Saved as v${made.number} of ${made.title}` : `Saved as the Demo ${made.title}`);
      return true;
    } catch (error) {
      toast.error("Could not save the Demo", { description: message(error) });
      return false;
    }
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
    latest.current.onEnd(false);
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
      ended(true);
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
      // The person's place and pointer, for visitors who follow in their own copy (ADR 0426).
      else if (received.type === "place") live.setPlace(received.spot);
      else if (received.type === "pointer") live.setPointer(received.spot);
      // Where visitors' spots are: drawn by the dashboard, never posted.
      else if (received.type === "located") presence.located(received);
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
    if (phase === "live" && shown.kind !== "canvas") session.current?.showComments(shownComments);
  }, [phase, shownComments, shown.kind]);

  /** Opens a page of the Version in the frame under the presented folder, as the Version's own links do. */
  function openPage(target: string) {
    const at = presentedAt.current;
    const iframe = frame.current;
    if (!at?.presented || !iframe) return false;
    iframe.setAttribute("src", presentedPage({ ...at, presented: at.presented }, target, shown.entry, withPinTool(shown.view ?? "")));
    return true;
  }

  /** Go to (ADR 0425): the visitor's page of the Version, opened when the frame shows another, and their spot
   * scrolled into view once the page there answered the latest ask, so it goes to no other page. */
  function goTo(target: Target) {
    if (!running.current || !files.has(target.page)) return;
    going.current = { target, until: Date.now() + GOTO_WAIT_MS };
    if (shownNow.current.away || target.page !== shownNow.current.page) {
      if (!openPage(target.page)) going.current = null;
    } else {
      probe();
    }
  }
  useEffect(() => {
    const waiting = going.current;
    const key = keyed.current;
    if (!waiting || !key || phase !== "live" || confirmed?.page !== waiting.target.page || confirmed.seq !== probed.current) return;
    going.current = null;
    if (waiting.target.pin && Date.now() <= waiting.until) toFrame({ type: "goto", key, page: waiting.target.page, pin: waiting.target.pin });
    // toFrame reads the frame's ref only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [confirmed, phase]);

  // A ping shows as a ripple where it is; the person may go there from anywhere.
  useEffect(() => presence.onPing((ping, visitor) => {
    toast(`${visitorName(visitor)} pinged`, {
      id: `presence-ping-${ping.id}`, duration: 6_000,
      description: ping.at.page === page && !away ? "On the page you show." : `On ${ping.at.page}.`,
      ...(files.has(ping.at.page) ? { action: { label: "Go to", onClick: () => goTo({ page: ping.at.page, pin: ping.at.spot }) } } : {}),
    });
  }));

  /** Asks every visitor who does not follow to follow: a banner with a one-click Follow, never forced. */
  async function askEveryone() {
    const run = running.current;
    if (!run || asking) return;
    setAsking(true);
    try {
      const answer = await askToFollow(artifact.id, run.link, workspace);
      if (answer === "asked") toast.success("Asked everyone to follow", { description: "Visitors who do not follow see a banner with a one-click Follow." });
      else if (answer === "too-soon") toast.info("You asked a moment ago", { description: "Visitors still see that request. Ask again in a few seconds." });
      else toast.error("Could not ask everyone to follow", { description: "Your server no longer presents this link." });
    } catch (error) {
      toast.error("Could not ask everyone to follow", { description: message(error) });
    } finally {
      if (alive.current) setAsking(false);
    }
  }

  function add(shape: AnnotationShape, pin: PinSpot, to: PinSpot | null, text: string) {
    const made: Annotation = { id: annotationId(), shape, pin, to: shape === "arrow" ? to : null, text, t: Date.now(), page };
    session.current?.addAnnotation(made);
    setAnnotations((list) => [...list, made]);
  }

  const recording = phase === "live" || phase === "stopping";
  return {
    phase, name, visitors, tool, draft, annotations, chapter, notice, hidden, page, away, confirmed, probe, usage, unsaved, saved,
    canvas: shown.kind === "canvas",
    presentCanvas: phase === "live" && shown.kind === "canvas" ? (view: import("@/lib/present-protocol").CanvasView) => session.current?.showCanvas(view) : undefined,
    /** Who is at the Presentation (ADR 0425): the store the layer above the frame and the Visitors list read. */
    presence, files, goTo, asking, askEveryone,
    /** Whether the page in the frame is the page shown and answered the latest ask: visitors' spots go only there. */
    canLocate: () => phase === "live" && !away && confirmed?.page === page && confirmed.seq === probed.current,
    /** Asks the page's bridge where these spots are. */
    locate: (ask: { seq: number; spots: LocateSpot[] }) => {
      const key = keyed.current;
      if (key) toFrame({ type: "locate", key, ...ask });
    },
    /** The Artifact presented, for the Demo's default title and the Demos that replay it. */
    artifact: { id: artifact.id, title: artifact.title, workspace },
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
    named, cancelNaming, stop, saveAsDemo,
    dismissNotice: () => setNotice(null),
    discardDemo: () => setUnsaved(null),
    dismissSaved: () => setSaved(null),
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
    presentSlide: phase === "live" ? (id: string, title: string) => {
      if (session.current?.showSlide(id, title)) setChapter(title);
    } : undefined,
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
            Everyone following the Presentation sees it beside your pointer. Istaryo keeps it for next time; you can change it in Settings.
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

/** How much of a Demo the Presentation fills (ADR 0419): a meter in the bar while presenting. */
function DemoMeter({ usage }: { usage: DemoUsage }) {
  const percent = percentOf(usage);
  return (
    <span className="flex items-center gap-1.5 text-xs text-muted-foreground"
      title="How much of a Demo this Presentation fills: when you stop, you can save it as a Demo">
      <MonitorPlay className="size-3.5" aria-hidden /> Demo
      <span role="meter" aria-label="Demo recording" aria-valuemin={0} aria-valuemax={100} aria-valuenow={usage.full ? 100 : percent}
        aria-valuetext={usage.full ? "Full" : `${percent}%`} className="h-1.5 w-16 overflow-hidden rounded-full bg-muted">
        <span className={cn("block h-full rounded-full", usage.full ? "bg-destructive" : usage.warn ? "bg-amber-500" : "bg-primary")}
          style={{ width: `${usage.full ? 100 : percent}%` }} />
      </span>
      <span className={cn("tabular-nums", (usage.warn || usage.full) && "font-medium text-amber-700 dark:text-amber-400")}>
        {usage.full ? "Full" : `${percent}%`}
      </span>
    </span>
  );
}

/** Offered when a Presentation ends, above the frame until the person answers: save it as a new Demo, as a
 * new Version of a Demo that replays this Artifact, or discard it. */
function SaveDemo({ presentation, waiting }: { presentation: Presentation; waiting: Unsaved }) {
  const { artifact } = presentation;
  const [title, setTitle] = useState(`Demo of ${artifact.title}`.slice(0, TITLE_CHARS));
  const [into, setInto] = useState("");
  const [demos, setDemos] = useState<ArtifactDemo[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    // Without the list, the Presentation is still saved as a new Demo.
    void getArtifactDemos(artifact.id, artifact.workspace).then((answer) => {
      if (live) setDemos(Array.isArray(answer?.demos) ? answer.demos : []);
    }, () => {});
    return () => { live = false; };
  }, [artifact.id, artifact.workspace]);
  const { usage, recording } = waiting;
  const clean = title.trim();
  async function save() {
    setBusy(true);
    try { await presentation.saveAsDemo(clean, into || null); } finally { setBusy(false); }
  }
  return (
    <form aria-label="Save as a Demo" className="space-y-2 rounded-lg border border-border bg-muted/50 px-3 py-2 text-sm"
      onSubmit={(event) => { event.preventDefault(); if (!busy && (into || clean)) void save(); }}>
      <p className="flex flex-wrap items-center gap-1.5">
        <MonitorPlay className="size-4" aria-hidden />
        <span className="font-medium">Save this Presentation of v{waiting.number} as a Demo?</span>
        <span className="text-muted-foreground">
          {clock(recording.length)} long; it replays with your Annotations, Chapters and the Comments shown, and carries the Version&apos;s files.
        </span>
      </p>
      {usage.full ? (
        <p role="status" className="text-amber-700 dark:text-amber-400">
          The Demo filled before you stopped: it keeps the first {clock(recording.length)}, not what you showed after that.
        </p>
      ) : (
        <p className="text-muted-foreground">It fills {percentOf(usage)}% of what a Demo holds.</p>
      )}
      {demos.length > 0 && (
        <fieldset className="space-y-1">
          <legend className="sr-only">Save into</legend>
          <label className="flex items-center gap-2">
            <input type="radio" name="demo-into" checked={!into} onChange={() => setInto("")} /> A new Demo
          </label>
          {demos.map((demo) => (
            <label key={demo.id} className="flex items-center gap-2">
              <input type="radio" name="demo-into" checked={into === demo.id} onChange={() => setInto(demo.id)} />
              <span>A new Version of {demo.title} <span className="font-mono text-xs text-muted-foreground">{demo.id} v{demo.number}</span></span>
            </label>
          ))}
        </fieldset>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {!into && (
          <Input aria-label="Demo title" value={title} maxLength={TITLE_CHARS} className="h-8 min-w-0 flex-1"
            onChange={(event) => setTitle(event.target.value)} />
        )}
        <Button type="submit" size="sm" disabled={busy || (!into && !clean)}>{busy ? "Saving…" : "Save Demo"}</Button>
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={presentation.discardDemo}>Discard</Button>
      </div>
    </form>
  );
}

/** What the bar shows between Presentations: why the last one ended, the Demo it may become, the Demo it became. */
function AfterPresenting({ presentation }: { presentation: Presentation }) {
  const { notice, unsaved, saved, artifact } = presentation;
  if (!notice && !unsaved && !saved) return null;
  return (
    <div className="space-y-2">
      {notice && (
        <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/50 px-3 py-2 text-sm">
          <span>{notice}</span>
          <Button size="xs" variant="ghost" className="ml-auto" onClick={presentation.dismissNotice}>Dismiss</Button>
        </div>
      )}
      {unsaved && <SaveDemo presentation={presentation} waiting={unsaved} />}
      {saved && (
        <div role="status" aria-label="Saved Demo"
          className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/50 px-3 py-2 text-sm">
          <MonitorPlay className="size-4" aria-hidden />
          <span>
            Saved as the Demo{" "}
            <Link className="font-medium underline-offset-2 hover:underline" href={artifactHref(saved.id, undefined, artifact.workspace)}>
              {saved.title}
            </Link>
            {saved.leftOut.length > 0 && `. Too large to carry beside it: ${saved.leftOut.slice(0, 3).join(", ")}${saved.leftOut.length > 3 ? "…" : ""}`}
          </span>
          <Button size="xs" variant="ghost" className="ml-auto" onClick={presentation.dismissSaved}>Dismiss</Button>
        </div>
      )}
    </div>
  );
}

/** The presenter's controls above the frame while presenting: Stop, how many
 * follow and the Visitors list, how much of a Demo it fills, the Annotation
 * tools, the Chapter, and the Annotations shown. Between Presentations, what
 * the last one left. */
export function PresenterBar({ presentation, version }: { presentation: Presentation; version: number }) {
  const [chaptering, setChaptering] = useState(false);
  const [listing, setListing] = useState(false);
  const { phase, tool, draft, annotations, chapter, visitors, page, away, onEntry, usage } = presentation;

  if (phase === "naming") return <NameDialog onSave={(name) => void presentation.named(name)} onCancel={presentation.cancelNaming} />;
  if (phase === "idle") return <AfterPresenting presentation={presentation} />;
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
        {phase !== "starting" && <VisitorsToggle store={presentation.presence} open={listing} onToggle={() => setListing((on) => !on)} />}
        {usage && phase !== "starting" && <DemoMeter usage={usage} />}
        {!onEntry && !away && <span className="truncate text-xs text-muted-foreground" aria-label="Page">{page}</span>}
        <span className="mx-1 hidden h-5 w-px bg-border sm:block" aria-hidden />
        {!presentation.canvas && SHAPES.map(({ shape, label, icon: Icon }) => (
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
      {listing && phase !== "starting" && (
        <VisitorsPanel store={presentation.presence} page={page} files={presentation.files} asking={presentation.asking}
          onGoTo={presentation.goTo} onAsk={() => void presentation.askEveryone()} />
      )}
      {hint && <p role="status" className="text-sm text-muted-foreground">{hint}</p>}
      {usage?.full ? (
        <p role="status" className="text-sm text-amber-700 dark:text-amber-400">
          The Demo is full: the rest of this Presentation reaches visitors but is not kept for the Demo.
        </p>
      ) : usage?.warn ? (
        <p role="status" className="text-sm text-amber-700 dark:text-amber-400">
          The Demo is {percentOf(usage)}% full. Past its limit, what you show still reaches visitors but is not kept for the Demo.
        </p>
      ) : null}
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
