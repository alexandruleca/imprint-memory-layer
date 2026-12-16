"use client";

import { useEffect, useEffectEvent, useRef, useState, type ReactNode, type RefObject } from "react";
import { ChevronLeft, ChevronRight, Link2, NotebookText, PanelLeft, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getArtifactText, type ArtifactVersion } from "@/lib/api";
import { cn } from "@/lib/utils";

type Slide = { id: string; title: string };
type Deck = { slides: Slide[]; index: number };
type Panels = { list: boolean; notes: boolean };
type StageProps = {
  presentSlide?: (id: string, title: string) => void;
  panels: Panels; onPanels: (panels: Panels) => void;
  artifact: string; version: ArtifactVersion; workspace?: string;
  frame: RefObject<HTMLIFrameElement | null>; lastSlide: RefObject<string | null>;
  full: boolean; busy: boolean; sandbox: string; onExit: () => void; onCopy: (url: string) => void; children: ReactNode;
};

// The sandbox has an opaque origin. Only the main frame supplies the slide list and current position.
// A preview runs the same script, but can never steer the stage.
function send(frame: HTMLIFrameElement | null, message: { type: "hello"; seq: number } | { type: "go"; id: string }) {
  frame?.contentWindow?.postMessage({ imprint: "deck", v: 1, ...message }, "*");
}

function readSlides(value: unknown): Slide[] | null {
  if (!Array.isArray(value) || !value.length) return null;
  const ids = new Set<string>();
  const slides: Slide[] = [];
  for (const slide of value) {
    if (typeof slide?.id !== "string" || !/^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(slide.id)
      || ids.has(slide.id) || typeof slide.title !== "string") return null;
    ids.add(slide.id);
    slides.push({ id: slide.id, title: slide.title.slice(0, 80) || slide.id });
  }
  return slides;
}

function useDeck({ frame, lastSlide, full, busy, onExit }: StageProps) {
  const [deck, setDeck] = useState<Deck>({ slides: [], index: 0 });
  const go = (index: number) => {
    const slide = deck.slides[index];
    if (slide) send(frame.current, { type: "go", id: slide.id });
  };
  const fullScreenAction = useEffectEvent((type: string, delta?: number) => {
    if (!full || busy) return;
    if (type === "escape") onExit();
    if (type === "step" && (delta === -1 || delta === 1)) go(deck.index + delta);
  });

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    let seq = 0;
    let slides: Slide[] = [];
    const ask = () => {
      slides = [];
      send(element, { type: "hello", seq: ++seq });
    };
    const receive = (event: MessageEvent) => {
      const data = event.data;
      if (!element.contentWindow || event.source !== element.contentWindow || data?.imprint !== "deck" || data.v !== 1) return;
      if (data.type === "ready" && data.seq === seq) {
        const list = readSlides(data.slides);
        if (!list || !Number.isInteger(data.index) || !list[data.index]) return;
        slides = list;
        const wanted = lastSlide.current ?? new URL(location.href).searchParams.get("slide");
        const match = list.findIndex((s) => s.id === wanted);
        const index = match < 0 ? data.index : match;
        lastSlide.current = list[index].id;
        setDeck({ slides, index });
        if (index !== data.index) send(element, { type: "go", id: list[index].id });
      } else if (data.type === "slide" && Number.isInteger(data.index) && slides[data.index]?.id === data.id && data.id) {
        lastSlide.current = data.id;
        setDeck({ slides, index: data.index });
      } else {
        fullScreenAction(data.type, data.delta);
      }
    };
    window.addEventListener("message", receive);
    element.addEventListener("load", ask);
    ask();
    return () => {
      window.removeEventListener("message", receive);
      element.removeEventListener("load", ask);
    };
  }, [frame, lastSlide]);

  useEffect(() => {
    if (!full) return;
    // The full-screen bar takes focus on opening. Hand slide keys to the deck.
    const request = requestAnimationFrame(() => frame.current?.focus({ preventScroll: true }));
    const key = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.target instanceof Element && event.target.closest("input,textarea,select,[contenteditable],[role=dialog],[role=menu]")) return;
      if (event.key === "Escape") fullScreenAction("escape");
      if (["ArrowRight", "ArrowDown", "PageDown"].includes(event.key)) fullScreenAction("step", 1);
      if (["ArrowLeft", "ArrowUp", "PageUp"].includes(event.key)) fullScreenAction("step", -1);
    };
    window.addEventListener("keydown", key);
    return () => {
      cancelAnimationFrame(request);
      window.removeEventListener("keydown", key);
    };
  }, [full, frame]);
  return { ...deck, go };
}

/** Keep only nearby previews alive, even for a long deck. They get the entry alone, without pins or notes. */
function Preview({ slide, view, sandbox }: { slide: Slide; view: string; sandbox: string }) {
  const box = useRef<HTMLSpanElement>(null);
  const [near, setNear] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setNear(entry.isIntersecting), { rootMargin: "160px" });
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);
  return (
    <span ref={box} inert aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden rounded-md bg-muted">
      {near && <iframe title={slide.title} tabIndex={-1} sandbox={sandbox} referrerPolicy="no-referrer"
        className="block size-full" src={view} onLoad={(e) => send(e.currentTarget, { type: "go", id: slide.id })} />}
    </span>
  );
}

function SlideList({ slides, index, go, view, sandbox }: Deck & {
  go: (index: number) => void; view: string; sandbox: string;
}) {
  const current = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    current.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [index]);
  return (
    <nav aria-label="Slides" className="order-last flex min-h-0 shrink-0 flex-col border-t bg-background @3xl:order-first @3xl:w-[clamp(9rem,15cqw,12.375rem)] @3xl:border-t-0 @3xl:border-r">
      <h2 className="hidden h-[3.25rem] shrink-0 items-center gap-2 border-b px-4 text-sm font-semibold @3xl:flex">
        <PanelLeft className="size-4" aria-hidden /> Slides
      </h2>
      <ol className="flex min-h-0 gap-2 overflow-auto overscroll-contain p-3 @3xl:flex-col @3xl:gap-3 @3xl:pr-6 @3xl:pl-10">
        {slides.map((slide, i) => (
          <li key={slide.id} className="relative w-[clamp(3.2rem,14cqw,6rem)] shrink-0 @3xl:w-full">
            <div className="relative aspect-video">
              <Preview slide={slide} view={view} sandbox={sandbox} />
            </div>
            <button type="button" ref={index === i ? current : undefined} onClick={() => go(i)}
              aria-label={`Slide ${i + 1}: ${slide.title}`} aria-current={index === i ? "step" : undefined}
              className="group absolute inset-x-0 top-0 aspect-video cursor-pointer rounded-md outline-offset-4 hover:ring-2 hover:ring-muted-foreground focus-visible:outline-2 focus-visible:outline-ring aria-[current=step]:ring-2 aria-[current=step]:ring-foreground aria-[current=step]:ring-offset-2 aria-[current=step]:ring-offset-background">
              <span className="absolute top-1/2 right-full mr-3 hidden -translate-y-1/2 text-xs text-muted-foreground tabular-nums group-aria-[current=step]:font-semibold group-aria-[current=step]:text-foreground @3xl:block">{i + 1}</span>
            </button>
            <span className={cn("mt-1.5 hidden truncate text-xs @3xl:block", index === i ? "font-semibold" : "text-muted-foreground")}>
              {slide.title}
            </span>
          </li>
        ))}
      </ol>
    </nav>
  );
}

function Notes({ artifact, version, workspace, slide, onClose }: Pick<StageProps, "artifact" | "version" | "workspace"> & {
  slide: Slide; onClose: () => void;
}) {
  const [notes, setNotes] = useState<Record<string, string> | null>();
  useEffect(() => {
    let current = true;
    void getArtifactText(artifact, version.id, "notes.json", workspace).then((text) => {
      const parsed = JSON.parse(text ?? "null");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("Invalid notes");
      if (current) setNotes(parsed);
    }).catch(() => { if (current) setNotes(null); });
    return () => { current = false; };
  }, [artifact, version.id, workspace]);
  const text = notes?.[slide.id];
  return (
    <aside aria-label="Speaker notes" className="flex min-h-0 flex-1 flex-col border-t bg-background @3xl:w-[clamp(13rem,23cqw,19.25rem)] @3xl:flex-none @3xl:border-t-0 @3xl:border-l">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b pr-2 pl-4 @3xl:h-[3.25rem]">
        <NotebookText className="size-4" aria-hidden />
        <h2 className="flex-1 text-sm font-semibold">Speaker notes</h2>
        <Button size="icon" variant="ghost" aria-label="Hide speaker notes" onClick={onClose}><X /></Button>
      </div>
      <div key={slide.id} tabIndex={0} className="min-h-0 overflow-y-auto overscroll-contain p-4 [overflow-wrap:anywhere] @3xl:p-5">
        <h3 className="mb-2 text-base font-semibold tracking-tight @3xl:text-lg">{slide.title}</h3>
        {notes === null ? <p role="alert">Could not load speaker notes.</p>
          : notes === undefined ? <p role="status">Loading notes…</p>
            : typeof text === "string" && text ? <p className="leading-relaxed whitespace-pre-wrap">{text}</p>
              : <p className="text-sm text-muted-foreground">No notes for this slide.</p>}
      </div>
    </aside>
  );
}

/** Layout A in A-149k0. The main frame stays mounted as the controls fold away. */
export function DeckStage(props: StageProps) {
  const { artifact, version, workspace, full, sandbox, children, onCopy } = props;
  const { slides, index, go } = useDeck(props);
  const { panels: { list, notes }, onPanels } = props;
  const notesButton = useRef<HTMLButtonElement>(null);
  const slide = slides[index];
  const present = useEffectEvent(() => {
    if (slide) props.presentSlide?.(slide.id, slide.title);
  });
  const presenting = !!props.presentSlide;
  useEffect(() => { if (presenting && slide) present(); }, [presenting, slide]);
  const hasNotes = version.files.some((f) => f.path === "notes.json");
  const showNotes = hasNotes && notes && !full && !!slide;
  const copy = () => {
    const url = new URL(version.link, location.href);
    url.searchParams.set("slide", slide.id);
    onCopy(url.href);
  };
  return (
    <div className="@container size-full">
      <div className="flex size-full flex-col @3xl:flex-row">
        {list && !full && slide && <SlideList slides={slides} index={index} go={go} view={version.view!} sandbox={sandbox} />}
        <div className={cn("flex min-h-0 min-w-0 flex-col", showNotes ? "shrink @3xl:flex-1" : "flex-1")}>
          <div className={cn("flex min-h-0 items-center justify-center", showNotes ? "aspect-video @3xl:aspect-auto @3xl:flex-1" : "flex-1",
            full ? "bg-black" : "@3xl:p-5")}>
            <div className="flex size-full items-center justify-center [container-type:size]">
              <div className={cn("aspect-video w-[min(100%,177.77778cqh)]", !full && "overflow-hidden shadow-lg @3xl:rounded-md")}>
                {children}
              </div>
            </div>
          </div>
          {!full && slide && (
            <div role="group" aria-label="Slide controls" className="grid shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-1 border-t bg-background p-1.5 @3xl:px-4 @3xl:py-3">
              <Button variant={list ? "secondary" : "ghost"} className="size-10 justify-self-start @3xl:h-9 @3xl:w-auto" aria-label="Slides"
                aria-pressed={list} title="Slides" onClick={() => onPanels({ list: !list, notes })}>
                <PanelLeft /><span className="hidden @3xl:inline">Slides</span>
              </Button>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="icon-lg" aria-label="Previous slide" disabled={!index} onClick={() => go(index - 1)}><ChevronLeft /></Button>
                <span aria-live="polite" aria-atomic="true" className="text-sm text-muted-foreground tabular-nums">
                  <strong className="text-foreground">{index + 1}</strong> of {slides.length}
                </span>
                <Button variant="outline" size="icon-lg" aria-label="Next slide" disabled={index === slides.length - 1} onClick={() => go(index + 1)}><ChevronRight /></Button>
              </div>
              <div className="flex justify-self-end">
                <Button variant="ghost" size="icon-lg" title="Copy slide link" aria-label="Copy slide link" onClick={copy}><Link2 /></Button>
                {hasNotes && (
                  <Button ref={notesButton} variant={notes ? "secondary" : "ghost"} className="size-10 @3xl:h-9 @3xl:w-auto" aria-label="Speaker notes"
                    aria-pressed={notes} title="Speaker notes" onClick={() => onPanels({ list, notes: !notes })}>
                    <NotebookText /><span className="hidden @3xl:inline">Notes</span>
                  </Button>
                )}
              </div>
            </div>
          )}
        </div>
        {showNotes && <Notes artifact={artifact} version={version} workspace={workspace} slide={slide} onClose={() => {
          onPanels({ list, notes: false });
          notesButton.current?.focus();
        }} />}
      </div>
    </div>
  );
}
