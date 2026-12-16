"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import { ArrowLeft, ChevronLeft, ChevronRight, Maximize2, Minus, PanelLeft, Play, Plus, Scan, Waypoints } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getArtifactText, type ArtifactVersion } from "@/lib/api";
import {
  boundsOf, fit, NOTE_WIDTH, pagesOf, readBoard, runningIn, screenAt, screenUrl, zoomed, type Board, type Screen, type Size, type View,
} from "@/lib/canvas-board";
import { useNear } from "@/lib/use-near";
import { cn } from "@/lib/utils";
import { CanvasContext, useScreenPins, type CanvasTools } from "./canvas-pins";
import { LinkedFrame, LinkArrows, Prototype, type Missing } from "./canvas-play";
import { Pill } from "./stage";

/** Where the person is on a canvas. The viewer keeps it, so it outlives the Version shown. */
export type CanvasPlace = { page: string; view: View | null; screen: string | null; alone: boolean; list: boolean };
type Point = { x: number; y: number };
type StageProps = {
  onArrange?: (snapshot: import("./canvas-editor").Arrangement) => void;
  tools: CanvasTools;
  artifact: string; version: ArtifactVersion; workspace?: string; sandbox: string; full: boolean; onPlaying: (active: boolean) => void; placeRef: RefObject<CanvasPlace | null>;
};
/** A screen that stops running has to be this much further away than one that starts, so the edge of the view does not flicker. */
const LINGER = 400;
const STEP = 80;
const ZOOM = 1.25;

const between = (a: Point, b: Point) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
const apart = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

/** The board's view, drawn straight into the page: a pan renders nothing again unless another screen starts or stops. */
function useView(board: Board, page: string, start: View | null, full: boolean, onView: (view: View) => void) {
  const box = useRef<HTMLDivElement>(null);
  const world = useRef<HTMLDivElement>(null);
  const size = useRef<Size>({ width: 0, height: 0 });
  const view = useRef<View | null>(start);
  /** The page is fitted into the view until the person moves it: it is fitted again when its room changes. */
  const fitted = useRef(!start);
  const glide = useRef(0);
  const [running, setRunning] = useState<string[]>([]);
  const [percent, setPercent] = useState(100);

  const draw = useCallback((next: View, settled = true) => {
    view.current = next;
    onView(next);
    const x = Math.round(next.x), y = Math.round(next.y);
    world.current!.style.transform = `translate(${x}px, ${y}px) scale(${next.k})`;
    world.current!.style.setProperty("--k", String(next.k));
    box.current!.style.backgroundPosition = `${x}px ${y}px`;
    setPercent(Math.round(next.k * 100));
    if (!settled) return;
    const screens = board.screens.filter((s) => s.page === page);
    const ids = (near?: number) => runningIn(screens, next, size.current, near).map((s) => s.id);
    setRunning((was) => {
      const keep = new Set([...ids(), ...ids(LINGER).filter((id) => was.includes(id))]);
      return keep.size === was.length && was.every((id) => keep.has(id)) ? was : [...keep];
    });
  }, [board, page, onView]);

  const moveTo = useCallback((next: View) => {
    cancelAnimationFrame(glide.current);
    const from = view.current;
    if (!from || matchMedia("(prefers-reduced-motion: reduce)").matches) return draw(next);
    const began = performance.now();
    const frame = (now: number) => {
      const t = Math.min(1, Math.max(0, (now - began) / 200)), e = t * (2 - t);
      draw({ k: from.k + (next.k - from.k) * e, x: from.x + (next.x - from.x) * e, y: from.y + (next.y - from.y) * e }, t === 1);
      if (t < 1) glide.current = requestAnimationFrame(frame);
    };
    glide.current = requestAnimationFrame(frame);
  }, [draw]);

  const fitPage = useCallback((smooth: boolean) => {
    fitted.current = true;
    const next = fit(boundsOf(board, page), size.current, full);
    if (smooth) moveTo(next); else draw(next);
  }, [board, page, full, draw, moveTo]);

  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (!width || !height) return;  // out of sight behind a screen shown alone
      const was = size.current;
      size.current = { width, height };
      const now = view.current;
      if (fitted.current || !now) fitPage(false);
      else draw(was.width ? { ...now, x: now.x + (width - was.width) / 2, y: now.y + (height - was.height) / 2 } : now);
    });
    observer.observe(box.current!);
    return () => { observer.disconnect(); cancelAnimationFrame(glide.current); };
  }, [draw, fitPage]);

  /** What the person does by hand, at once. */
  const hand = useCallback((change: (view: View) => View) => {
    if (!view.current) return;
    cancelAnimationFrame(glide.current);
    fitted.current = false;
    draw(change(view.current));
  }, [draw]);
  const pan = useCallback((dx: number, dy: number) => hand((v) => ({ ...v, x: v.x + dx, y: v.y + dy })), [hand]);
  const zoom = (by: number) => {
    if (!view.current) return;
    fitted.current = false;
    moveTo(zoomed(view.current, by, { x: size.current.width / 2, y: size.current.height / 2 }));
  };
  const actual = () => zoom(1 / (view.current?.k ?? 1));
  const show = (screen: Screen) => {
    fitted.current = false;
    moveTo(fit(screen, size.current, full));
  };
  const at = (point: Point) => view.current && screenAt(board.screens.filter((s) => s.page === page), view.current, point);

  useEffect(() => {
    const element = box.current!;
    // React listens for wheels passively, and then the page would zoom or go back too.
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      const unit = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16 : 1;
      const dx = event.deltaX * unit, dy = event.deltaY * unit;
      const edge = element.getBoundingClientRect();
      if (event.ctrlKey || event.metaKey) {
        const by = Math.exp(-Math.max(-25, Math.min(25, dy)) / 100);
        hand((v) => zoomed(v, by, { x: event.clientX - edge.left, y: event.clientY - edge.top }));
      } else if (event.shiftKey && !dx) pan(-dy, 0);
      else pan(-dx, -dy);
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, [hand, pan]);

  return { box, world, running, view, percent, fitPage, hand, pan, zoom, actual, show, at };
}

/** Mouse and touch: one pointer drags the board, two also zoom it, and one that does not move picks what is under it. */
function usePointers({ hand, at }: Pick<ReturnType<typeof useView>, "hand" | "at">, onPick: (screen: Screen | null) => void) {
  const down = useRef(new Map<number, Point>());
  const start = useRef<Point | null>(null);
  const point = (event: PointerEvent<HTMLElement> | React.MouseEvent<HTMLElement>): Point => {
    const edge = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - edge.left, y: event.clientY - edge.top };
  };
  const up = (event: PointerEvent<HTMLElement>) => {
    if (!down.current.delete(event.pointerId) || down.current.size) return;
    if (start.current && event.type === "pointerup") onPick(at(point(event)) || null);
  };
  return {
    point,
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      if (event.button) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      down.current.set(event.pointerId, point(event));
      start.current = down.current.size === 1 ? point(event) : null;
    },
    onPointerMove: (event: PointerEvent<HTMLElement>) => {
      const last = down.current.get(event.pointerId);
      if (!last) return;
      const now = point(event);
      if (start.current && apart(start.current, now) < 4) return;
      start.current = null;
      const other = [...down.current].find(([id]) => id !== event.pointerId)?.[1];
      down.current.set(event.pointerId, now);
      const from = other ? between(last, other) : last, to = other ? between(now, other) : now;
      hand((v) => {
        const moved = { ...v, x: v.x + to.x - from.x, y: v.y + to.y - from.y };
        return other ? zoomed(moved, apart(now, other) / Math.max(1, apart(last, other)), to) : moved;
      });
    },
    onPointerUp: up, onPointerCancel: up,
  };
}

/** Keeps the focus where the person has it: a script in a frame can take it, even under `inert`, and the board's keys would stop. */
function useKeptFocus(root: RefObject<HTMLElement | null>) {
  useEffect(() => {
    let last: Element | null = document.activeElement;
    const focused = (event: FocusEvent) => { last = event.target as Element; };
    const left = () => {
      const taken = document.activeElement;
      if (!(taken instanceof HTMLIFrameElement) || !root.current?.contains(taken) || !taken.closest("[inert]")) return;
      taken.blur();
      if (last instanceof HTMLElement) last.focus({ preventScroll: true });
    };
    document.addEventListener("focusin", focused);
    window.addEventListener("blur", left);
    // A second frame that takes it before the page has it back blurs nothing again.
    const again = setInterval(left, 250);
    return () => {
      clearInterval(again);
      document.removeEventListener("focusin", focused);
      window.removeEventListener("blur", left);
    };
  }, [root]);
}

/** A screen in the list: a small live picture while it is near the list's view. */
function Preview({ screen, src, sandbox }: { screen: Screen; src: string; sandbox: string }) {
  const box = useRef<HTMLSpanElement>(null);
  const near = useNear(box);
  return (
    <span ref={box} inert aria-hidden className="relative hidden h-11 w-14 shrink-0 overflow-hidden rounded-md bg-muted ring-1 ring-border @3xl:block">
      {near && <iframe title={screen.title} tabIndex={-1} sandbox={sandbox} referrerPolicy="no-referrer" src={src} width={screen.width} height={screen.height}
        className="absolute top-0 left-1/2 max-w-none origin-top bg-white"
        style={{ transform: `translateX(-50%) scale(${Math.min(56 / screen.width, 44 / screen.height)})` }} />}
    </span>
  );
}

function ScreenList({ board, page, picked, src, sandbox, onPage, onPick }: {
  board: Board; page: string; picked?: Screen; src: (screen: Screen) => string; sandbox: string;
  onPage: (page: string) => void; onPick: (screen: Screen) => void;
}) {
  const current = useRef<HTMLButtonElement>(null);
  useEffect(() => { current.current?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [picked]);
  return (
    <nav aria-label="Screens" className="order-last flex min-h-0 shrink-0 flex-col border-t bg-background @3xl:order-first @3xl:w-60 @3xl:border-t-0 @3xl:border-r">
      <h2 className="hidden h-12 shrink-0 items-center gap-2 border-b px-4 text-sm font-semibold @3xl:flex">
        <PanelLeft className="size-4" aria-hidden /> Screens
      </h2>
      <div className="flex min-h-0 gap-4 overflow-auto overscroll-contain p-3 @3xl:flex-col">
        {pagesOf(board).map((name) => (
          <section key={name} aria-label={name} className="shrink-0">
            <Button size="xs" variant="ghost" aria-current={name === page ? "page" : undefined} onClick={() => onPage(name)}
              className="mb-1 max-w-64 justify-start font-semibold text-muted-foreground aria-[current]:text-foreground @3xl:w-full">
              <span className="truncate">{name}</span>
            </Button>
            <ol className="flex gap-1 @3xl:flex-col">
              {board.screens.filter((s) => s.page === name).map((s) => (
                <li key={s.id}>
                  <button type="button" ref={s === picked ? current : undefined} aria-current={s === picked || undefined} onClick={() => onPick(s)}
                    className="flex w-full max-w-56 items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[13px] outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current]:bg-muted aria-[current]:font-semibold @3xl:max-w-none">
                    <Preview screen={s} src={src(s)} sandbox={sandbox} />
                    <span className="min-w-0 truncate">{s.title}</span>
                  </button>
                </li>
              ))}
            </ol>
          </section>
        ))}
      </div>
    </nav>
  );
}

/** One screen at its real size, scrolled when it is larger than the room. */
function Alone({ screen, src, sandbox }: { screen: Screen; src: string; sandbox: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  useScreenPins(frame, screen.id);
  return (
    <div className="flex size-full overflow-auto">
      <iframe ref={frame} key={screen.id} title={screen.title} sandbox={sandbox} referrerPolicy="no-referrer" src={src + "?pin"} width={screen.width} height={screen.height}
        className="m-auto block max-w-none shrink-0 bg-white shadow-xl ring-1 ring-border" />
    </div>
  );
}

/** Where the person was on the last Version shown, as far as this one's board still has it; its first page otherwise. */
function placeOn(board: Board, last: CanvasPlace | null): CanvasPlace {
  const pages = pagesOf(board);
  const page = last && pages.includes(last.page) ? last.page : pages[0];
  const screen = board.screens.find((s) => s.page === page && s.id === last?.screen);
  return { page, view: last?.page === page ? last.view : null, screen: screen?.id ?? null, alone: !!screen && !!last?.alone, list: last?.list ?? true };
}

function Canvas({ tools, onArrange, board, start, version, sandbox, full, placeRef, onPlaying }: StageProps & { board: Board; start: CanvasPlace }) {
  const pages = pagesOf(board);
  const [at, setAt] = useState(start);
  const { page } = at;
  const [play, setPlay] = useState<Screen | null>(null);
  const [arrows, setArrows] = useState(true);
  const [missing, setMissing] = useState<Missing>(new Map());
  const check = useCallback((screen: Screen, indices: number[]) => {
    setMissing((was) => {
      if (!indices.length && !was.has(screen.id)) return was;
      const next = new Map(was);
      if (indices.length) next.set(screen.id, indices);
      else next.delete(screen.id);
      return next;
    });
  }, []);
  const broken = board.screens.flatMap((s) => (missing.get(s.id) ?? []).map((i) => {
    const link = s.links![i];
    return `${s.title} · ${link.selector} → ${link.to}`;
  }));
  useLayoutEffect(() => {
    if (!play) return;
    onPlaying(true);
    return () => onPlaying(false);
  }, [play, onPlaying]);
  const keepView = useCallback((view: View) => { if (placeRef.current) placeRef.current.view = view; }, [placeRef]);
  // Full screen leaves the room to the board; its list is one press away.
  const [listed, setListed] = useState(false);
  const list = full ? listed : at.list;
  const { box, world, running, view, percent, fitPage, hand, pan, zoom, actual, show, at: under } = useView(board, page, start.view, full, keepView);
  const root = useRef<HTMLDivElement>(null);
  useKeptFocus(root);
  const toggle = useRef<HTMLButtonElement>(null);
  const help = useId();
  const picked = board.screens.find((s) => s.id === at.screen);
  const alone = at.alone && picked;
  const onPage = board.screens.filter((s) => s.page === page);
  const src = (s: Screen) => screenUrl(version.view!, s.file);

  useLayoutEffect(() => { placeRef.current = { ...at, view: placeRef.current?.view ?? null }; }, [at, placeRef]);
  const turned = useRef(page);
  useLayoutEffect(() => {
    if (turned.current === page) return;
    turned.current = page;
    fitPage(false);
  }, [page, fitPage]);
  // Full screen's bar takes the focus as it opens; the board's keys work without a click first.
  const ended = useRef(0);
  useEffect(() => {
    if (!full) return;
    const request = requestAnimationFrame(() => box.current?.focus({ preventScroll: true }));
    return () => {
      cancelAnimationFrame(request);
      ended.current = performance.now();
    };
  }, [full, box]);

  const pick = (screen: Screen | null) => setAt((now) => ({ ...now, screen: screen?.id ?? null }));
  const open = (screen: Screen) => {
    setAt((now) => ({ ...now, screen: screen.id, alone: true }));
    toggle.current?.focus({ preventScroll: true });
  };
  const close = () => {
    setAt((now) => ({ ...now, alone: false }));
    requestAnimationFrame(() => box.current?.focus({ preventScroll: true }));
  };
  const exitPlay = () => {
    setPlay(null);
    requestAnimationFrame(() => box.current?.focus({ preventScroll: true }));
  };
  const turn = (name: string | undefined) => { if (name) setAt((now) => ({ ...now, page: name, screen: null, alone: false })); };
  /** A screen picked in the list comes into view; the board shows its page first when it is on another one. */
  const coming = useRef<Screen | null>(null);
  const choose = (screen: Screen) => {
    setAt((now) => ({ ...now, page: screen.page, screen: screen.id }));
    if (at.alone) return;
    if (screen.page === page) show(screen);
    else coming.current = screen;
  };
  useLayoutEffect(() => {
    if (coming.current) show(coming.current);
    coming.current = null;
  });
  const step = (by: number) => {
    const next = picked && onPage[onPage.indexOf(picked) + by];
    if (next) pick(next);
  };
  const pointers = usePointers({ hand, at: under }, pick);
  const active = useRef<string | null>(null);
  const playing = useCallback((id: string) => { active.current = id; }, []);
  const present = useRef(tools.present);
  useLayoutEffect(() => { present.current = tools.present; });
  const presenting = !!tools.present;
  const firstOnPage = onPage[0].id;
  useEffect(() => {
    if (!presenting) return;
    let last = "";
    const report = () => {
      const room = box.current, v = view.current;
      if (!room || !v) return;
      const screen = play ? active.current : alone ? alone.id : null;
      const snapshot = { screen, page: firstOnPage, x: -v.x / v.k, y: -v.y / v.k,
        width: room.clientWidth / v.k, height: room.clientHeight / v.k };
      const key = JSON.stringify(snapshot);
      if (key !== last) present.current?.(snapshot);
      last = key;
    };
    report();
    const timer = setInterval(report, 100);
    return () => clearInterval(timer);
  }, [presenting, firstOnPage, alone, play, box, view]);

  const focused = useRef(tools.focus);
  useLayoutEffect(() => {
    if (!tools.focus || tools.focus === focused.current) return;
    focused.current = tools.focus;
    const { pin } = tools.focus;
    // Show a pin named by the Comments panel even when its screen had stopped running.
    const screen = pin.type === "element" && board.screens.find((s) => s.id === pin.screen);
    const request = requestAnimationFrame(() => {
      setPlay(null);
      if (screen) setAt((now) => ({ ...now, page: screen.page, alone: true, screen: screen.id }));
      if (pin.type === "board") {
        setAt((now) => ({ ...now, page: pin.page, alone: false, screen: null }));
        requestAnimationFrame(() => hand((v) => ({ k: v.k, x: (box.current?.clientWidth ?? 0) / 2 - pin.x * v.k,
          y: (box.current?.clientHeight ?? 0) / 2 - pin.y * v.k })));
      }
    });
    return () => cancelAnimationFrame(request);
  }, [tools.focus, board, box, hand]);

  const onKeys = (event: KeyboardEvent) => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
    if (play) {
      if (event.key === "Escape") { event.preventDefault(); exitPlay(); }
      return;
    }
    if (event.key === "Escape") {
      // The Escape that left full screen gets here too, once it has.
      if (alone && !full && event.timeStamp > ended.current) close();
      return;
    }
    if (alone || event.target !== box.current) return;
    const act = {
      ArrowLeft: () => pan(STEP, 0), ArrowRight: () => pan(-STEP, 0), ArrowUp: () => pan(0, STEP), ArrowDown: () => pan(0, -STEP),
      "+": () => zoom(ZOOM), "=": () => zoom(ZOOM), "-": () => zoom(1 / ZOOM), "0": () => fitPage(true),
      PageUp: () => turn(pages[pages.indexOf(page) - 1]), PageDown: () => turn(pages[pages.indexOf(page) + 1]),
      Enter: () => { if (picked) open(picked); },
    }[event.key];
    if (!act) return;
    event.preventDefault();
    act();
  };

  return (
    <CanvasContext.Provider value={tools}>
    <div ref={root} className="@container relative size-full" onKeyDown={onKeys}>
      {play && <Prototype onScreen={playing} board={board} first={play} view={version.view!} sandbox={sandbox} full={full} onExit={exitPlay} onCheck={check} />}
      <div inert={!!play} className={cn("flex size-full flex-col @3xl:flex-row", play && "invisible")}>
        {list && <ScreenList board={board} page={page} picked={picked} src={src} sandbox={sandbox} onPage={turn} onPick={choose} />}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="relative min-h-0 flex-1">
            {!alone && (
              <div className={cn("absolute right-2 z-20 flex items-start gap-1", full ? "top-16" : "top-2")}>
                {broken.length > 0 && (
                  <details className="relative rounded-xl border bg-background px-3 py-2 text-xs shadow-sm">
                    <summary className="cursor-pointer text-destructive">{broken.length} broken {broken.length === 1 ? "link" : "links"}</summary>
                    <ul className="absolute top-full left-0 mt-1 max-h-40 w-52 space-y-2 overflow-auto rounded-lg border bg-background p-3 break-words shadow">
                      {broken.map((label, index) => <li key={index}>{label}</li>)}
                    </ul>
                  </details>
                )}
                <Pill>
                  {onArrange && (
                    <Button variant="ghost" size="sm" className="rounded-full"
                      onClick={() => onArrange({ board, version, selected: picked?.id ?? onPage[0].id })}>Arrange</Button>
                  )}
                  {board.screens.some((s) => s.links?.length) && (
                    <Button size="icon-sm" variant={arrows ? "secondary" : "ghost"} aria-label="Link arrows" title="Link arrows" aria-pressed={arrows}
                      className="rounded-full" onClick={() => setArrows(!arrows)}><Waypoints /></Button>
                  )}
                  <Button size="sm" className="rounded-full" onClick={() => setPlay(picked ?? board.screens.find((s) => s.id === board.start) ?? board.screens[0])}>
                    <Play /> Play
                  </Button>
                </Pill>
              </div>
            )}
            {alone && <Alone screen={alone} src={src(alone)} sandbox={sandbox} />}
            <div ref={box} hidden={!!alone} tabIndex={0} role="group" aria-label={`Board: ${page}`} aria-describedby={help}
              onClick={(event) => {
                const v = view.current;
                if (!tools.commenting || !v || (event.target as Element).closest("button")) return;
                const at = pointers.point(event);
                tools.take({ type: "board", page, x: Math.round((at.x - v.x) / v.k), y: Math.round((at.y - v.y) / v.k) });
              }}
              onPointerDown={pointers.onPointerDown} onPointerMove={pointers.onPointerMove} onPointerUp={pointers.onPointerUp} onPointerCancel={pointers.onPointerCancel}
              onDoubleClick={(event) => { const screen = under(pointers.point(event)); if (screen) open(screen); }}
              className="relative size-full cursor-grab touch-none overflow-hidden bg-[radial-gradient(circle,var(--border)_1px,transparent_1px)] bg-size-[24px_24px] outline-none select-none focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset active:cursor-grabbing">
              <p id={help} className="sr-only">
                Arrow keys move the board, plus and minus zoom, 0 shows the whole page, Page Up and Page Down change pages, and Enter opens the picked screen.
              </p>
              <div ref={world} className="absolute top-0 left-0 origin-top-left">
                {arrows && <LinkArrows board={board} page={page} missing={missing} />}
                {onPage.map((s) => {
                  const runs = running.includes(s.id);
                  return (
                    <div key={s.id} data-screen={s.id} data-picked={s === picked || undefined} className="group absolute"
                      style={{ left: s.x, top: s.y, width: s.width, height: s.height }}>
                      {runs && (
                        <p className="absolute bottom-full left-0 origin-bottom-left truncate pb-1.5 text-xs font-medium text-muted-foreground group-data-picked:text-sky-600 dark:group-data-picked:text-sky-400"
                          style={{ transform: "scale(calc(1 / var(--k)))", maxWidth: `calc(${s.width}px * var(--k))` }}>{s.title}</p>
                      )}
                      <div inert={!tools.commenting} className={cn("size-full overflow-hidden", runs ? "bg-white" : "bg-muted")}
                        style={{
                          borderRadius: "calc(8px / var(--k))",
                          boxShadow: "0 0 0 calc(1px / var(--k)) var(--border), 0 calc(6px / var(--k)) calc(22px / var(--k)) calc(-6px / var(--k)) rgb(0 0 0 / .25)",
                          outline: s === picked ? "calc(2.5px / var(--k)) solid #0284c7" : undefined, outlineOffset: "calc(4px / var(--k))",
                        }}>
                        {runs && <LinkedFrame screen={s} src={src(s)} sandbox={sandbox} onCheck={check} />}
                      </div>
                      {s === picked && (
                        <div className="absolute top-full left-1/2 z-10 origin-top" style={{ transform: "translateX(-50%) scale(calc(1 / var(--k))) translateY(12px)" }}
                          onPointerDown={(event) => event.stopPropagation()} onDoubleClick={(event) => event.stopPropagation()}>
                          <Pill className="cursor-default whitespace-nowrap">
                            {s.width * percent > 12_000 && <span className="px-2 text-xs text-muted-foreground tabular-nums">{s.width} × {s.height}</span>}
                            <Button size="xs" className="rounded-full" onClick={() => open(s)}><Maximize2 /> Open</Button>
                          </Pill>
                        </div>
                      )}
                    </div>
                  );
                })}
                {tools.pins.map(({ id, label, pin }) => pin.type === "board" && pin.page === page && (
                  <button key={id} type="button" aria-label={`Open Comment ${label}`} className="absolute z-20 size-7 origin-top-left rounded-full bg-amber-700 text-sm text-white shadow"
                    style={{ left: pin.x, top: pin.y, transform: "scale(calc(1 / var(--k))) translate(-50%, -50%)" }}
                    onPointerDown={(e) => e.stopPropagation()} onClick={() => tools.open(id)}>{label}</button>
                ))}
                {board.notes.filter((n) => n.page === page).map((n) => (
                  <p key={n.id} data-note={n.id} style={{ left: n.x, top: n.y, width: NOTE_WIDTH, fontSize: "clamp(15px, calc(11px / var(--k)), 24px)" }}
                    className="absolute rounded-lg border border-amber-300/70 bg-amber-100 p-4 leading-snug break-words whitespace-pre-wrap text-amber-950 shadow-sm dark:border-amber-500/30 dark:bg-amber-950 dark:text-amber-100">
                    {n.text}
                  </p>
                ))}
              </div>
            </div>
          </div>
          <div role="group" aria-label="Board controls" className="grid shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-1 border-t bg-background p-1.5 @3xl:px-4 @3xl:py-2">
            <Button variant={list ? "secondary" : "ghost"} className="size-10 justify-self-start @3xl:h-9 @3xl:w-auto" aria-label="Screens" aria-pressed={list} title="Screens"
              onClick={() => (full ? setListed(!listed) : setAt({ ...at, list: !at.list }))}>
              <PanelLeft /><span className="hidden @3xl:inline">Screens</span>
            </Button>
            {alone ? (
              <div className="flex min-w-0 items-center gap-2">
                <Button variant="outline" size="icon-lg" aria-label="Previous screen" disabled={alone === onPage[0]} onClick={() => step(-1)}><ChevronLeft /></Button>
                <span aria-live="polite" className="flex min-w-0 items-baseline gap-2 text-sm">
                  <span className="truncate font-medium">{alone.title}</span>
                  <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{alone.width} × {alone.height}</span>
                </span>
                <Button variant="outline" size="icon-lg" aria-label="Next screen" disabled={alone === onPage.at(-1)} onClick={() => step(1)}><ChevronRight /></Button>
              </div>
            ) : (
              <div className="flex items-center">
                <Button variant="ghost" size="icon-lg" aria-label="Zoom out" onClick={() => zoom(1 / ZOOM)}><Minus /></Button>
                <Button variant="ghost" className="w-14 px-0 font-normal text-muted-foreground tabular-nums" title="Show at 100%"
                  onClick={actual}>{percent}%</Button>
                <Button variant="ghost" size="icon-lg" aria-label="Zoom in" onClick={() => zoom(ZOOM)}><Plus /></Button>
                <Button variant="ghost" onClick={() => fitPage(true)}><Scan /> Fit</Button>
              </div>
            )}
            <Button ref={toggle} variant={alone ? "secondary" : "ghost"} className="size-10 justify-self-end @3xl:h-9 @3xl:w-auto" disabled={!picked}
              aria-label={alone ? "Back to the board" : "Open screen"} title={alone ? "Back to the board" : "Open the picked screen at its real size"}
              onClick={() => { if (alone) close(); else if (picked) open(picked); }}>
              {alone ? <ArrowLeft /> : <Maximize2 />}<span className="hidden @3xl:inline">{alone ? "Board" : "Open screen"}</span>
            </Button>
          </div>
        </div>
      </div>
    </div>
    </CanvasContext.Provider>
  );
}

/** A canvas (ADR 0470) in layout B of A-bey5g: the list of pages and screens beside the board. The board is data the
 * dashboard draws; each screen is an agent's page, in a sandboxed frame of its own. */
export function CanvasStage(props: StageProps) {
  const { artifact, version, workspace, placeRef } = props;
  const [opened, setOpened] = useState<{ board: Board; start: CanvasPlace } | null>();
  useEffect(() => {
    let current = true;
    getArtifactText(artifact, version.id, version.entry, workspace).then(readBoard, () => null)
      .then((board) => { if (current) setOpened(board && { board, start: placeOn(board, placeRef.current) }); });
    return () => { current = false; };
  }, [artifact, version.id, version.entry, workspace, placeRef]);
  if (!opened) {
    return (
      <p role={opened === null ? "alert" : "status"} className="m-auto p-6 text-sm text-muted-foreground">
        {opened === null ? "Could not read this canvas’s board." : "Loading the board…"}
      </p>
    );
  }
  return <Canvas {...props} {...opened} />;
}
