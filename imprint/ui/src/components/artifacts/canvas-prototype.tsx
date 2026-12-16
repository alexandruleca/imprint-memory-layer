"use client";
// PROTOTYPE (T-59vka), throwaway: three layouts of a canvas on the Artifacts page, by `?variant=A|B|C`. Never merged.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, ChevronLeft, ChevronRight, Map as MapIcon, Maximize2, Minus, PanelLeft, Plus, Scan, StickyNote } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getArtifactText, type ArtifactVersion } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Pill } from "./stage";

type Placed = { id: string; page: string; x: number; y: number };
type Screen = Placed & { title: string; file: string; width: number; height: number };
type Note = Placed & { text: string };
type Board = { start?: string; screens: Screen[]; notes?: Note[] };
type View = { x: number; y: number; k: number };
const NOTE_W = 300;
type Props = { board: Board; pages: string[]; page: string; setPage: (p: string) => void; src: (s: Screen) => string; picked: string | null; pick: (id: string | null) => void; opened: boolean; open: (on: boolean) => void };

function bounds(board: Board, page: string) {
  const screens = board.screens.filter((s) => s.page === page), notes = (board.notes ?? []).filter((n) => n.page === page);
  const x = Math.min(...screens.map((s) => s.x), ...notes.map((n) => n.x)), y = Math.min(...screens.map((s) => s.y), ...notes.map((n) => n.y)) - 40;
  return { x, y, w: Math.max(...screens.map((s) => s.x + s.width), ...notes.map((n) => n.x + NOTE_W)) - x, h: Math.max(...screens.map((s) => s.y + s.height), ...notes.map((n) => n.y + 150)) - y };
}

function useBoardView(board: Board, page: string, pad: { x: number; top: number; bottom: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<View | null>(null);
  const { x: px, top, bottom } = pad;
  const fit = useCallback(() => {
    const el = box.current; if (!el) return;
    const b = bounds(board, page), k = Math.min((el.clientWidth - px * 2) / b.w, (el.clientHeight - top - bottom) / b.h, 1);
    setView({ k, x: (el.clientWidth - b.w * k) / 2 - b.x * k, y: top + (el.clientHeight - top - bottom - b.h * k) / 2 - b.y * k });
  }, [board, page, px, top, bottom]);
  useLayoutEffect(() => {
    const o = new ResizeObserver(fit); if (box.current) o.observe(box.current);
    return () => o.disconnect();
  }, [fit]);
  const zoom = (by: number, at?: { x: number; y: number }) => setView((v) => {
    const el = box.current; if (!v || !el) return v;
    const c = at ?? { x: el.clientWidth / 2, y: el.clientHeight / 2 }, k = Math.min(2, Math.max(0.05, v.k * by));
    return { k, x: c.x - (c.x - v.x) * (k / v.k), y: c.y - (c.y - v.y) * (k / v.k) };
  });
  useEffect(() => {
    const el = box.current; if (!el) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY / 300), { x: e.clientX - r.left, y: e.clientY - r.top });
      else setView((v) => v && { ...v, x: v.x - e.deltaX, y: v.y - e.deltaY });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);
  return { box, view, fit, zoom, setView };
}

/** The board itself: screens and notes at their places. `map` draws it small, without titles. */
function BoardView({ p, pad, map, api }: { p: Props; pad: { x: number; top: number; bottom: number }; map?: boolean; api?: (a: { fit: () => void; zoom: (by: number) => void; k: number }) => void }) {
  const { box, view, fit, zoom, setView } = useBoardView(p.board, p.page, pad);
  const k = view?.k ?? 0;
  useEffect(() => { api?.({ fit, zoom, k }); }, [k]); // eslint-disable-line react-hooks/exhaustive-deps
  const drag = useRef<{ x: number; y: number } | null>(null);
  return (
    <div ref={box} className="relative size-full cursor-grab touch-none overflow-hidden bg-[radial-gradient(circle,var(--border)_1px,transparent_1px)] active:cursor-grabbing"
      style={view && !map ? { backgroundSize: "24px 24px", backgroundPosition: `${view.x}px ${view.y}px` } : { backgroundImage: "none" }}
      onPointerDown={(e) => { drag.current = { x: e.clientX, y: e.clientY }; if (e.target === e.currentTarget && !map) p.pick(null); }}
      onPointerMove={(e) => { const d = drag.current; if (!d) return; drag.current = { x: e.clientX, y: e.clientY }; setView((v) => v && { ...v, x: v.x + e.clientX - d.x, y: v.y + e.clientY - d.y }); }}
      onPointerUp={() => { drag.current = null; }}>
      {view && (
        <div className="absolute top-0 left-0 origin-top-left" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${k})` }}>
          {p.board.screens.filter((s) => s.page === p.page).map((s) => (
            <div key={s.id} className="absolute" style={{ left: s.x, top: s.y, width: s.width, height: s.height }}>
              {!map && (
                <p className={cn("absolute bottom-full left-0 origin-bottom-left truncate pb-1.5 text-xs font-medium whitespace-nowrap", p.picked === s.id ? "text-sky-600 dark:text-sky-400" : "text-muted-foreground")}
                  style={{ transform: `scale(${1 / k})`, maxWidth: s.width * k }}>{s.title}</p>
              )}
              <iframe title={s.title} tabIndex={-1} sandbox="allow-scripts" src={p.src(s)} className="pointer-events-none block size-full bg-white" style={{ borderRadius: 8 / k, boxShadow: `0 0 0 ${1 / k}px var(--border), 0 ${6 / k}px ${22 / k}px -${6 / k}px rgb(0 0 0 / .25)` }} />
              <button type="button" aria-label={s.title} className="absolute inset-0 cursor-pointer" onClick={() => p.pick(s.id)} onDoubleClick={() => { p.pick(s.id); p.open(true); }}
                style={p.picked === s.id ? { outline: `${2.5 / k}px solid #0284c7`, outlineOffset: 4 / k, borderRadius: 8 / k } : undefined} />
              {p.picked === s.id && !map && (
                <div className="absolute top-full left-1/2 z-10 origin-top" style={{ transform: `translateX(-50%) scale(${1 / k}) translateY(12px)` }}>
                  <Pill className="whitespace-nowrap">{s.width * k > 120 && <span className="pr-2 pl-2 text-xs text-muted-foreground tabular-nums">{s.width} × {s.height}</span>}<Button size="xs" className="rounded-full" onClick={() => p.open(true)}><Maximize2 /> Open</Button></Pill>
                </div>
              )}
            </div>
          ))}
          {(p.board.notes ?? []).filter((n) => n.page === p.page).map((n) => (
            <div key={n.id} style={{ left: n.x, top: n.y, width: NOTE_W, fontSize: Math.min(24, Math.max(15, 11 / k)) }}
              className="absolute rounded-lg border border-amber-300/70 bg-amber-100 p-4 leading-snug text-amber-950 shadow-sm dark:border-amber-500/30 dark:bg-amber-950 dark:text-amber-100">{map ? " " : n.text}</div>
          ))}
        </div>
      )}
    </div>
  );
}

/** One screen alone at its real size, scrolled when it is larger than the space. */
function Alone({ p, s, className }: { p: Props; s: Screen; className?: string }) {
  return (
    <div className={cn("flex size-full overflow-auto", className)}>
      <div className="m-auto shrink-0 sm:p-4"><iframe title={s.title} sandbox="allow-scripts" src={p.src(s)} width={s.width} height={s.height} className="block rounded-lg bg-white shadow-xl ring-1 ring-border" /></div>
    </div>
  );
}
const Zoom = ({ a }: { a: { fit: () => void; zoom: (by: number) => void; k: number } | null }) => (
  <>
    <Button size="icon-sm" variant="ghost" className="rounded-full" aria-label="Zoom out" onClick={() => a?.zoom(1 / 1.25)}><Minus /></Button>
    <span className="w-10 text-center text-xs text-muted-foreground tabular-nums">{Math.round((a?.k ?? 1) * 100)}%</span>
    <Button size="icon-sm" variant="ghost" className="rounded-full" aria-label="Zoom in" onClick={() => a?.zoom(1.25)}><Plus /></Button>
    <Button size="sm" variant="ghost" className="rounded-full" onClick={() => a?.fit()}><Scan /> Fit</Button>
  </>
);
const step = (p: Props, by: number) => { const all = p.board.screens.filter((s) => s.page === p.page), i = all.findIndex((s) => s.id === p.picked); p.pick(all[(i + by + all.length) % all.length].id); };
function Tabs({ p, className }: { p: Props; className?: string }) {
  return (
    <div role="tablist" aria-label="Pages" className={cn("flex min-w-0 items-center gap-0.5 overflow-x-auto", className)}>
      {p.pages.map((page) => (
        <Button key={page} role="tab" aria-selected={page === p.page} size="sm" variant={page === p.page ? "secondary" : "ghost"} className="rounded-full" onClick={() => { p.setPage(page); p.pick(null); }}>
          {page} <span className="text-xs text-muted-foreground tabular-nums">{p.board.screens.filter((s) => s.page === page).length}</span>
        </Button>
      ))}
    </div>
  );
}
function OpenedBar({ p, s }: { p: Props; s: Screen }) {
  return (
    <Pill className="max-w-full">
      <Button size="sm" variant="ghost" className="rounded-full" onClick={() => p.open(false)}><ArrowLeft /> Board</Button>
      <span className="mx-1 h-5 w-px bg-border" />
      <Button size="icon-sm" variant="ghost" className="rounded-full" aria-label="Previous screen" onClick={() => step(p, -1)}><ChevronLeft /></Button>
      <span className="min-w-0 truncate px-1 text-sm font-medium">{s.title}</span><span className="pr-1 text-xs whitespace-nowrap text-muted-foreground tabular-nums">{s.width} × {s.height}</span>
      <Button size="icon-sm" variant="ghost" className="rounded-full" aria-label="Next screen" onClick={() => step(p, 1)}><ChevronRight /></Button>
    </Pill>
  );
}

/** A: the board is the page. Everything else floats. */
function VariantA(p: Props) {
  const [a, setA] = useState<{ fit: () => void; zoom: (by: number) => void; k: number } | null>(null);
  const s = p.board.screens.find((x) => x.id === p.picked);
  return (
    <div className="relative size-full">
      {p.opened && s ? <Alone p={p} s={s} className="pb-16" /> : <BoardView p={p} pad={{ x: 36, top: 36, bottom: 76 }} api={setA} />}
      <div className="pointer-events-none absolute inset-x-2 bottom-3 flex justify-center *:pointer-events-auto">
        {p.opened && s ? <OpenedBar p={p} s={s} /> : <Pill className="max-w-full"><Tabs p={p} /><span className="mx-1 h-5 w-px shrink-0 bg-border" /><div className="flex shrink-0 items-center"><Zoom a={a} /></div></Pill>}
      </div>
    </div>
  );
}

/** B: an index of pages and screens beside the board, as a deck's slides are. */
function VariantB(p: Props) {
  const [a, setA] = useState<{ fit: () => void; zoom: (by: number) => void; k: number } | null>(null);
  const [list, setList] = useState(true);
  const s = p.board.screens.find((x) => x.id === p.picked);
  const index = (
    <nav aria-label="Screens" className="order-last flex min-h-0 shrink-0 flex-col border-t bg-background @3xl:order-first @3xl:w-60 @3xl:border-t-0 @3xl:border-r">
      <h2 className="hidden h-12 shrink-0 items-center gap-2 border-b px-4 text-sm font-semibold @3xl:flex"><PanelLeft className="size-4" /> Screens</h2>
      <div className="flex min-h-0 gap-4 overflow-auto p-3 @3xl:flex-col @3xl:gap-3">
        {p.pages.map((page) => (
          <section key={page} className="shrink-0">
            <button type="button" onClick={() => { p.setPage(page); p.pick(null); p.open(false); }} className={cn("mb-1 flex w-full items-center justify-between gap-2 px-2 text-xs font-semibold", page === p.page ? "text-foreground" : "text-muted-foreground")}>{page}</button>
            <ol className="flex gap-1 @3xl:flex-col">
              {p.board.screens.filter((x) => x.page === page).map((x) => (
                <li key={x.id}><button type="button" aria-current={x.id === p.picked || undefined} onClick={() => { p.setPage(page); p.pick(x.id); }}
                  className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[13px] whitespace-nowrap hover:bg-muted aria-[current]:bg-muted aria-[current]:font-semibold">
                  <span className="relative hidden h-11 w-14 shrink-0 items-center justify-center overflow-hidden rounded bg-muted ring-1 ring-border @3xl:flex">
                    <iframe title="" aria-hidden tabIndex={-1} sandbox="" src={p.src(x)} width={x.width} height={x.height} className="pointer-events-none absolute top-0 left-1/2 max-w-none origin-top bg-white" style={{ transform: `translateX(-50%) scale(${Math.min(56 / x.width, 44 / x.height)})` }} />
                  </span>
                  <span className="min-w-0 truncate">{x.title}</span></button></li>
              ))}
            </ol>
          </section>
        ))}
      </div>
    </nav>
  );
  return (
    <div className="@container size-full"><div className="flex size-full flex-col @3xl:flex-row">
      {list && index}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="relative min-h-0 flex-1">{p.opened && s ? <Alone p={p} s={s} /> : <BoardView p={p} pad={{ x: 36, top: 36, bottom: 28 }} api={setA} />}</div>
        <div className="grid shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-1 border-t bg-background p-1.5 @3xl:px-4 @3xl:py-2">
          <Button variant={list ? "secondary" : "ghost"} size="sm" className="justify-self-start" onClick={() => setList(!list)}><PanelLeft /><span className="hidden @3xl:inline">Screens</span></Button>
          <div className="flex items-center">{p.opened && s ? <><Button size="icon-sm" variant="outline" aria-label="Previous screen" onClick={() => step(p, -1)}><ChevronLeft /></Button><span className="px-3 text-sm">{s.title} <span className="text-xs text-muted-foreground tabular-nums">{s.width} × {s.height}</span></span><Button size="icon-sm" variant="outline" aria-label="Next screen" onClick={() => step(p, 1)}><ChevronRight /></Button></> : <Zoom a={a} />}</div>
          <div className="flex justify-self-end"><Button size="sm" variant={p.opened ? "secondary" : "ghost"} disabled={!s} onClick={() => p.open(!p.opened)}>{p.opened ? <><ArrowLeft /> Board</> : <><Maximize2 /><span className="hidden @3xl:inline">Open screen</span></>}</Button></div>
        </div>
      </div>
    </div></div>
  );
}

/** C: one screen at its real size first; the board is the map that moves between them. */
function VariantC(p: Props) {
  const on = p.board.screens.filter((s) => s.page === p.page);
  const s = on.find((x) => x.id === p.picked) ?? on[0];
  const notes = (p.board.notes ?? []).filter((n) => n.page === p.page);
  const picked = { ...p, picked: s.id };
  return (
    <div className="@container size-full"><div className="flex size-full flex-col @4xl:flex-row">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center gap-1 border-b bg-background px-3">
          <span className="min-w-0 truncate text-sm font-semibold">{s.title}</span><span className="ml-1 text-xs whitespace-nowrap text-muted-foreground tabular-nums">{s.width} × {s.height}, real size</span>
          <span className="ml-auto flex items-center gap-1"><Button size="icon-sm" variant="outline" aria-label="Previous screen" onClick={() => step(picked, -1)}><ChevronLeft /></Button><span className="px-1 text-xs whitespace-nowrap text-muted-foreground tabular-nums"><b className="text-foreground">{on.indexOf(s) + 1}</b> of {on.length}</span><Button size="icon-sm" variant="outline" aria-label="Next screen" onClick={() => step(picked, 1)}><ChevronRight /></Button></span>
        </div>
        <div className="min-h-0 flex-1"><Alone p={p} s={s} /></div>
      </div>
      <aside aria-label="Board" className="flex h-56 shrink-0 flex-col border-t bg-background @4xl:h-auto @4xl:w-[25rem] @4xl:border-t-0 @4xl:border-l">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b px-3"><MapIcon className="size-4 shrink-0" /><Tabs p={p} /></div>
        <div className="min-h-0 flex-1 @4xl:h-64 @4xl:flex-none"><BoardView p={picked} map pad={{ x: 16, top: 12, bottom: 12 }} /></div>
        <div className="hidden min-h-0 flex-1 overflow-auto border-t p-4 @4xl:block">
          <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold"><StickyNote className="size-4" /> Notes on this page</h3>
          {notes.map((n) => <p key={n.id} className="mb-2 rounded-lg border border-amber-300/70 bg-amber-100 p-3 text-[13px] leading-snug text-amber-950 dark:border-amber-500/30 dark:bg-amber-950 dark:text-amber-100">{n.text}</p>)}
        </div>
      </aside>
    </div></div>
  );
}

export function CanvasPrototype({ artifact, version, workspace }: { artifact: string; version: ArtifactVersion; workspace?: string }): ReactNode {
  const params = useSearchParams();
  const variant = params.get("variant") ?? "A";
  const [board, setBoard] = useState<Board | null>(null);
  const [page, setPage] = useState(""), [picked, pick] = useState<string | null>(params.get("screen")), [opened, open] = useState(params.has("open"));
  useEffect(() => { void getArtifactText(artifact, version.id, "board.json", workspace).then((t) => { const b = JSON.parse(t ?? "") as Board; setBoard(b); setPage(params.get("page") ?? b.screens[0].page); }); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!board || !page) return null;
  const props: Props = { board, pages: [...new Set(board.screens.map((s) => s.page))], page, setPage, src: (s) => version.view!.replace(/board\.json.*$/, s.file), picked, pick, opened, open };
  return variant === "C" ? <VariantC {...props} /> : variant === "B" ? <VariantB {...props} /> : <VariantA {...props} />;
}
