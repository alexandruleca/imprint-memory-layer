"use client";

import { useId, useLayoutEffect, useRef, useState } from "react";
import { ArrowLeft, RotateCcw, X } from "lucide-react";
import { useScreenPins } from "./canvas-pins";
import { Button } from "@/components/ui/button";
import { screenUrl, type Board, type Screen } from "@/lib/canvas-board";

type Check = (screen: Screen, missing: number[]) => void;
type FrameProps = {
  screen: Screen; src: string; sandbox: string; onCheck: Check; onFollow?: (id: string) => void; onExit?: () => void;
};

/** A board preview only checks selectors. Only the current Play frame can request a transition. */
export function LinkedFrame({ screen, src, sandbox, onCheck, onFollow, onExit }: FrameProps) {
  const frame = useRef<HTMLIFrameElement>(null);
  useScreenPins(frame, screen.id);
  const play = !!onFollow;
  useLayoutEffect(() => {
    function receive(event: MessageEvent) {
      if (!frame.current || event.source !== frame.current.contentWindow || event.origin !== "null") return;
      const data = event.data;
      if (data?.type === "imprint:canvas:checked" && Array.isArray(data.missing)) {
        const missing = new Set(data.missing);
        onCheck(screen, (screen.links ?? []).flatMap((_, i) => missing.has(i) ? [i] : []));
      }
      if (data?.type === "imprint:canvas:exit") onExit?.();
      if (data?.type === "imprint:canvas:open" && screen.links?.some((link) => link.to === data.to)) onFollow?.(data.to);
    }
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [screen, onCheck, onFollow, onExit]);
  return (
    <iframe ref={frame} title={screen.title} width={screen.width} height={screen.height} sandbox={sandbox}
      src={src + "?prototype&pin"} referrerPolicy="no-referrer" tabIndex={play ? undefined : -1}
      onLoad={() => frame.current?.contentWindow?.postMessage({ type: "imprint:canvas:configure", links: screen.links ?? [], play }, "*")}
      className={play ? "m-auto block max-w-none shrink-0 bg-white shadow-xl ring-1 ring-border" : "block size-full"} />
  );
}

type PlayerProps = {
  onScreen: (id: string) => void; board: Board; first: Screen; view: string; sandbox: string; onExit: () => void; onCheck: Check; full: boolean;
};

export function Prototype({ onScreen, board, first, view, sandbox, onExit, onCheck, full }: PlayerProps) {
  const [history, setHistory] = useState([first]);
  const current = history[history.length - 1];
  useLayoutEffect(() => onScreen(current.id), [onScreen, current.id]);
  const [restart, setRestart] = useState(0);
  const follow = (id: string) => {
    const next = board.screens.find((s) => s.id === id);
    if (next) setHistory([...history, next]);
  };
  const exit = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => { exit.current?.focus({ preventScroll: true }); }, []);
  return (
    <section aria-label="Prototype" className="absolute inset-0 flex flex-col bg-background">
      <div key={restart + "-" + history.length} className="flex min-h-0 flex-1 overflow-auto" style={{ paddingTop: full ? 64 : 0 }}>
        <LinkedFrame screen={current} src={screenUrl(view, current.file)} sandbox={sandbox} onCheck={onCheck} onFollow={follow} onExit={onExit} />
      </div>
      <div className="flex shrink-0 items-center gap-1 border-t p-1.5 @3xl:px-4">
        <Button variant="ghost" disabled={history.length === 1} onClick={() => setHistory(history.slice(0, -1))}><ArrowLeft /> Back</Button>
        <Button variant="ghost" onClick={() => { setHistory([first]); setRestart(restart + 1); }}><RotateCcw /> Restart</Button>
        <span aria-live="polite" className="min-w-0 flex-1 truncate text-center text-sm font-medium">{current.title}</span>
        <Button ref={exit} variant="outline" aria-label="Exit prototype" onClick={onExit}><X /> Exit</Button>
      </div>
    </section>
  );
}

export type Missing = Map<string, number[]>;

/** Clip each end to a facing edge. A short outgoing arrow leads to another page. */
function path(from: Screen, to: Screen) {
  const x = from.x + from.width / 2, y = from.y + from.height / 2;
  if (from.page !== to.page) return `M${from.x + from.width},${y} h48`;
  if (from === to) return `M${from.x + from.width},${y} c64,-48 64,80 0,32`;
  const dx = to.x + to.width / 2 - x, dy = to.y + to.height / 2 - y;
  if (Math.abs(dx) - (from.width + to.width) / 2 >= Math.abs(dy) - (from.height + to.height) / 2) {
    const a = x + Math.sign(dx) * from.width / 2, b = x + dx - Math.sign(dx) * to.width / 2;
    return `M${a},${y} C${(a+b)/2},${y} ${(a+b)/2},${y+dy} ${b},${y+dy}`;
  }
  const a = y + Math.sign(dy) * from.height / 2, b = y + dy - Math.sign(dy) * to.height / 2;
  return `M${x},${a} C${x},${(a+b)/2} ${x+dx},${(a+b)/2} ${x+dx},${b}`;
}

export function LinkArrows({ board, page, missing }: { board: Board; page: string; missing: Missing }) {
  const id = useId();
  const byId = new Map(board.screens.map((s) => [s.id, s]));
  return (
    <svg aria-hidden className="pointer-events-none absolute overflow-visible" width="1" height="1" data-links="">
      <defs>
        <marker id={id} viewBox="0 0 10 10" refX="10" refY="5" markerWidth="5" markerHeight="5" orient="auto">
          <path d="M0 0L10 5L0 10Z" fill="context-stroke" />
        </marker>
      </defs>
      {board.screens.filter((s) => s.page === page).map((s) => s.links?.map((link, i) => {
        const broken = missing.get(s.id)?.includes(i);
        return <path key={s.id + "-" + i} d={path(s, byId.get(link.to)!)} fill="none" stroke={broken ? "#dc2626" : "#0284c7"}
          strokeDasharray={broken ? "6 4" : undefined} style={{ strokeWidth: "clamp(2px, calc(2px / var(--k)), 6px)" }} markerEnd={`url(#${id})`} />;
      }))}
    </svg>
  );
}
