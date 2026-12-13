"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties, type RefObject } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp, EyeOff, Hand, LocateFixed, Megaphone } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { presenceColour, type LocateSpot } from "@/lib/present-protocol";
import {
  drawnOn, targetOf, visitorName, wantedSpots, type DrawnTag, type PresenceStore, type Target,
} from "@/lib/presence-store";
import { cn } from "@/lib/utils";

const usePresenceState = (store: PresenceStore) => useSyncExternalStore(store.subscribe, store.snapshot, store.snapshot);

/** Visitors' pointers, names and pings (ADR 0425) in the dashboard's own layer
 * over the presented frame, never inside the page: the Artifact's scripts
 * share the page and must not learn who is there, and the recorder must not
 * take them. Followers' pointers are where they see them in the person's
 * view, which is the frame's, one CSS pixel for one; the rest are found by
 * their spot, which the page's bridge locates (`locate`, spots and numbers
 * only), and past an edge of the view are a name tag there. Nothing is drawn
 * while the frame shows no page of the Version (`showing`). `canAsk` says
 * whether the page in the frame is the page shown and answered the
 * dashboard's latest ask, so spots go only to a page of the Version;
 * `confirmed` changes with each answer, and the bridge's new page is asked
 * again. */
export function PresenceLayer({ store, frame, page, confirmed, showing, canAsk, locate }: {
  store: PresenceStore; frame: RefObject<HTMLIFrameElement | null>; page: string; confirmed: unknown; showing: boolean;
  canAsk: () => boolean; locate: (ask: { seq: number; spots: LocateSpot[] }) => void;
}) {
  const state = usePresenceState(store);
  const wanted = useMemo(() => JSON.stringify(wantedSpots(state, page)), [state, page]);
  useEffect(() => {
    if (!canAsk()) return;
    const ask = store.locate(page, JSON.parse(wanted));
    if (ask) locate(ask);
    // Asked again whenever the spots change or the page in the frame answers anew; canAsk and locate read refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, page, wanted, confirmed]);
  const drawn = useMemo(() => drawnOn(state, page), [state, page]);

  // Over the frame's own box: its view's top left corner is the layer's.
  const [box, setBox] = useState<{ left: number; top: number; width: number; height: number } | null>(null);
  useEffect(() => {
    const iframe = frame.current;
    if (!iframe) return;
    const observer = new ResizeObserver(() => setBox({
      left: iframe.offsetLeft, top: iframe.offsetTop, width: iframe.clientWidth, height: iframe.clientHeight,
    }));
    observer.observe(iframe);
    return () => observer.disconnect();
  }, [frame]);
  if (!box || !showing) return null;

  return (
    <div aria-hidden data-presence-layer="" className="pointer-events-none absolute overflow-hidden"
      style={{ left: box.left, top: box.top, width: box.width, height: box.height }}>
      {drawn.pings.map((ping) => (
        <span key={ping.key} data-presence-ping={ping.id} className="absolute size-0" style={{ left: ping.x, top: ping.y }}>
          <span className="absolute -top-5 -left-5 size-10 rounded-full opacity-25" style={{ background: ping.colour }} />
          <span className="absolute -top-5 -left-5 size-10 animate-ping rounded-full border-[3px]" style={{ borderColor: ping.colour }} />
          <span className="absolute -top-2 -left-2 size-4 rounded-full border-2 border-white shadow-md" style={{ background: ping.colour }} />
        </span>
      ))}
      {drawn.pointers.map((pointer) => (
        // Smoothed between updates: the browser eases each move over 100 ms.
        <span key={pointer.id} data-presence-pointer={pointer.id} className="absolute top-0 left-0 size-0 transition-transform duration-100 ease-linear"
          style={{ transform: `translate(${pointer.x}px, ${pointer.y}px)` }}>
          <svg width="14" height="18" viewBox="0 0 14 18" className="absolute top-0 left-0 overflow-visible drop-shadow-sm">
            <path d="M0 0 L0 14.5 L3.8 11 L6.4 17 L8.8 16 L6.3 10.2 L11.5 10.2 Z" fill={pointer.colour} stroke="#fff" strokeWidth="1.2"
              strokeLinejoin="round" />
          </svg>
          <span className="absolute top-3.5 left-3 max-w-48 truncate rounded-full px-1.5 text-[11px] leading-4 font-medium whitespace-nowrap text-white shadow-sm"
            style={{ background: pointer.colour }}>
            {pointer.name}
          </span>
        </span>
      ))}
      {drawn.tags.map((tag) => <EdgeTag key={tag.id} tag={tag} width={box.width} height={box.height} />)}
    </div>
  );
}

const EDGE_ICONS = { above: ChevronUp, below: ChevronDown, left: ChevronLeft, right: ChevronRight };

/** A visitor whose spot is on the page shown but outside the view: their name at the edge nearest it. */
function EdgeTag({ tag, width, height }: { tag: DrawnTag; width: number; height: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  // The tag's own size, so it is centred on the spot but kept whole inside the layer, which clips what overflows.
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (element && (element.offsetWidth !== size.width || element.offsetHeight !== size.height)) {
      setSize({ width: element.offsetWidth, height: element.offsetHeight });
    }
  }, [tag.name, tag.edge, size.width, size.height]);
  const inset = 4;
  const within = (n: number, half: number, room: number) => Math.min(Math.max(n, inset + half), Math.max(inset + half, room - inset - half));
  const across = tag.edge === "above" || tag.edge === "below";
  const style: CSSProperties = across
    ? { left: within(tag.x, size.width / 2, width), [tag.edge === "above" ? "top" : "bottom"]: inset, transform: "translateX(-50%)" }
    : { top: within(tag.y, size.height / 2, height), [tag.edge === "left" ? "left" : "right"]: inset, transform: "translateY(-50%)" };
  const Icon = EDGE_ICONS[tag.edge];
  return (
    <span ref={ref} data-presence-tag={tag.id} data-edge={tag.edge}
      className={cn("absolute flex max-w-48 items-center gap-0.5 rounded-full py-px pr-2 pl-1 text-[11px] leading-4 font-medium whitespace-nowrap text-white shadow-md",
        tag.ping && "animate-pulse ring-2 ring-white")}
      style={{ background: tag.colour, ...style }}>
      <Icon className="size-3 shrink-0" aria-hidden /> <span className="truncate">{tag.name}</span>
    </span>
  );
}

/** Opens and closes the Visitors list, beside how many follow. */
export function VisitorsToggle({ store, open, onToggle }: { store: PresenceStore; open: boolean; onToggle: () => void }) {
  const { visitors } = usePresenceState(store);
  return (
    <Button size="xs" variant={open ? "secondary" : "ghost"} aria-expanded={open} aria-controls="presentation-visitors" onClick={onToggle}>
      {open ? <ChevronUp /> : <ChevronDown />} Visitors
      {visitors.length > 0 && <span className="tabular-nums text-muted-foreground">{visitors.length}</span>}
    </Button>
  );
}

/** Everyone at the Presentation (ADR 0425), for the person: each visitor's
 * name in their colour, whether they follow, hid their pointer or use a
 * touch screen, and, for those who do not follow, the page and heading they
 * are at, with Go to. The switch for visitors' pointers, and Ask everyone to
 * follow. */
export function VisitorsPanel({ store, page, files, asking, onGoTo, onAsk }: {
  store: PresenceStore; page: string; files: ReadonlySet<string>; asking: boolean;
  onGoTo: (target: Target) => void; onAsk: () => void;
}) {
  const state = usePresenceState(store);
  const { visitors, showPointers } = state;
  const lookingAround = visitors.filter((visitor) => !visitor.following).length;
  return (
    <div id="presentation-visitors" className="space-y-2 rounded-md border border-border bg-background px-2.5 py-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs">
        <span className="text-muted-foreground">
          {visitors.length === 0 ? "No visitor is here yet."
            : `${visitors.length} ${visitors.length === 1 ? "visitor" : "visitors"}, ${lookingAround} not following`}
        </span>
        <label className="flex items-center gap-1.5">
          <Switch checked={showPointers} onCheckedChange={(on) => store.setShowPointers(on)} aria-label="Show visitors' pointers" />
          Visitors&apos; pointers
        </label>
        <Button size="xs" variant="outline" className="ml-auto" disabled={asking || lookingAround === 0} onClick={onAsk}
          title={lookingAround === 0 ? "Everyone follows you" : "Visitors who do not follow see a banner with a one-click Follow"}>
          <Megaphone /> {asking ? "Asking…" : "Ask everyone to follow"}
        </Button>
      </div>
      {visitors.length > 0 && (
        <ul aria-label="Visitors" className="max-h-48 space-y-0.5 overflow-y-auto">
          {visitors.map((visitor) => {
            const name = visitorName(visitor);
            const target = targetOf(state, visitor, files);
            // Another page, or a spot on this one: Go to has somewhere to take the person.
            const goes = target && (target.page !== page || target.pin);
            return (
              <li key={visitor.id} aria-label={name} className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md px-1 py-0.5 text-xs hover:bg-muted/50">
                <span className="size-2.5 shrink-0 rounded-full" style={{ background: presenceColour(visitor.id) }} aria-hidden />
                <span className="max-w-44 truncate text-sm font-medium">{name}</span>
                <Badge variant={visitor.following ? "secondary" : "outline"}>{visitor.following ? "Following" : "Not following"}</Badge>
                {visitor.hidden && <Badge variant="outline"><EyeOff aria-hidden /> Pointer hidden</Badge>}
                {visitor.touch && <Badge variant="outline"><Hand aria-hidden /> Touch screen</Badge>}
                {!visitor.following && visitor.where && (
                  <span className="min-w-0 flex-1 truncate text-muted-foreground" aria-label="Where">
                    {visitor.where.page === page ? "This page" : visitor.where.page}
                    {visitor.where.heading && <> · <span className="text-foreground">{visitor.where.heading}</span></>}
                  </span>
                )}
                {goes && (
                  <Button size="xs" variant="ghost" className="ml-auto" aria-label={`Go to ${name}`} onClick={() => onGoTo(target)}>
                    <LocateFixed /> Go to
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
