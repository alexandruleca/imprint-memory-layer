"use client";

import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ChevronsDownUp, Redo2, StickyNote, Trash2, Undo2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { arrangeCanvas, type ArtifactVersion } from "@/lib/api";
import { boundsOf, fit, NOTE_WIDTH, screenUrl, type Board, type Note, type Screen, type View } from "@/lib/canvas-board";
import { differences } from "@/lib/canvas-edits";
import { cn } from "@/lib/utils";

export type Arrangement = { board: Board; version: ArtifactVersion; selected: string };
type Item = Screen | Note;
type Drag = { item: Item; x: number; y: number; resize: boolean; pointer: number };
type Props = Arrangement & { artifact: string; workspace?: string; sandbox: string; latest: string; close: () => void; saved: () => void };

function replace(board: Board, item: Item): Board {
  return "file" in item
    ? { ...board, screens: board.screens.map((s) => s.id === item.id ? item : s) }
    : { ...board, notes: board.notes.map((n) => n.id === item.id ? item : n) };
}

const dimension = (n: number) => Math.min(32768, Math.max(1, Math.round(n)));
function shifted(item: Item, dx: number, dy: number, resize: boolean): Item {
  if (resize && "file" in item) return { ...item, width: dimension(item.width + dx), height: dimension(item.height + dy) };
  return { ...item, x: item.x + dx, y: item.y + dy };
}

const confirmLeave = () => window.confirm("Discard your unsaved canvas changes?");

/** The modal owns in-app exits. Protect a reload and the browser's own history buttons too. */
function useProtectChanges(dirty: boolean) {
  useEffect(() => {
    if (!dirty) return;
    const url = location.href, state = history.state;
    const unload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    const back = (e: PopStateEvent) => {
      if (location.href === url || confirmLeave()) return;
      e.stopImmediatePropagation();
      history.pushState(state, "", url);
    };
    window.addEventListener("beforeunload", unload);
    window.addEventListener("popstate", back, true);
    return () => {
      window.removeEventListener("beforeunload", unload);
      window.removeEventListener("popstate", back, true);
    };
  }, [dirty]);
}

/** A snapshot owned by the viewer, outside the Version that a background refresh can replace. */
export function CanvasEditor({ board: original, version, selected, artifact, workspace, sandbox, latest, close, saved }: Props) {
  const [history, setHistory] = useState([original]);
  const [step, setStep] = useState(0);
  const [selection, select] = useState(selected);
  const [preview, setPreview] = useState<Board>();
  const board = preview ?? history[step];
  const items = [...board.screens, ...board.notes];
  const picked = items.find((item) => item.id === selection) ?? items[0];
  const { page } = picked;
  const changes = differences(original, board);
  const dirty = changes.length > 0;
  useProtectChanges(dirty);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const drag = useRef<Drag | null>(null);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const [fitted, refit] = useState(0);
  const area = boundsOf(board, page);
  const currentArea = useRef(area);
  useLayoutEffect(() => { currentArea.current = area; });
  useLayoutEffect(() => {
    if (!box) return;
    const observer = new ResizeObserver(([{ contentRect }]) => setView(fit(currentArea.current, contentRect)));
    observer.observe(box);
    return () => observer.disconnect();
  }, [box, page, fitted]);

  // One drag or continuous edit of a field is one undo step.
  const field = useRef("");
  const record = (next: Board, key = "") => {
    if (saving || !differences(history[step], next).length) return;
    const append = !key || field.current !== key;
    field.current = key;
    setHistory([...history.slice(0, step + Number(append)), next]);
    if (append) setStep(step + 1);
    setError("");
  };
  const go = (by: number) => {
    if (saving || drag.current || !history[step + by]) return;
    field.current = "";
    setStep(step + by);
  };
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const result = await arrangeCanvas(artifact, version.id, changes, workspace);
      const message = result.saved ? `Saved canvas as v${result.number}` : "No changes left to save";
      if (result.skipped.length) {
        const skipped = result.skipped.map((id) => original.screens.find((s) => s.id === id)?.title ?? id);
        toast.warning(message, { description: "Removed since you started. Skipped " + skipped.join(", "), duration: 12000 });
      } else toast.success(message);
      saved();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save your changes.");
      setSaving(false);
    }
  };

  function start(event: PointerEvent<HTMLDivElement>, item: Item) {
    if (saving || drag.current || event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture(event.pointerId);
    select(item.id);
    drag.current = { item, x: event.clientX, y: event.clientY, pointer: event.pointerId,
      resize: !!(event.target as Element).closest("[data-resize]") };
  }
  function move(event: PointerEvent, end = false) {
    const held = drag.current;
    if (!held || event.pointerId !== held.pointer) return;
    const dx = Math.round((event.clientX - held.x) / view.k), dy = Math.round((event.clientY - held.y) / view.k);
    const next = replace(history[step], shifted(held.item, dx, dy, held.resize));
    if (!end) { setPreview(next); return; }
    drag.current = null;
    setPreview(undefined);
    record(next);
  }
  function key(event: KeyboardEvent, item: Item) {
    const arrow = { ArrowRight: [1, 0], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowUp: [0, -1] }[event.key];
    if (!arrow) return;
    event.preventDefault();
    const by = event.shiftKey ? 10 : 1;
    record(replace(board, shifted(item, arrow[0] * by, arrow[1] * by, event.altKey)));
  }
  const add = () => {
    const note = { id: "n-" + crypto.randomUUID(), page, text: "New note", x: picked.x, y: picked.y + ("height" in picked ? picked.height : 90) + 32 };
    record({ ...board, notes: [...board.notes, note] });
    select(note.id);
    refit(fitted + 1);
  };
  const remove = () => {
    record({ ...board, notes: board.notes.filter((n) => n !== picked) });
    select(board.screens.find((s) => s.page === page)?.id ?? board.screens[0].id);
  };
  const leave = () => { if (!saving && (!dirty || confirmLeave())) close(); };
  return (
    <Dialog open onOpenChange={(open) => { if (!open) leave(); }}>
      <DialogContent showCloseButton={false} className="flex h-[92dvh] w-[96vw] max-w-6xl flex-col gap-3 p-3 sm:max-w-6xl"
        onKeyDown={(e) => {
          if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); go(e.shiftKey ? 1 : -1); }
        }}>
        <div className="flex items-center gap-1">
          <DialogTitle className="mr-auto text-sm sm:text-base">Arrange canvas</DialogTitle>
          <Button size="icon" variant="ghost" aria-label="Undo" disabled={!step || saving} onClick={() => go(-1)}><Undo2 /></Button>
          <Button size="icon" variant="ghost" aria-label="Redo" disabled={!history[step + 1] || saving} onClick={() => go(1)}><Redo2 /></Button>
          <Button size="sm" variant="outline" onClick={leave} disabled={saving}>Cancel</Button>
          <Button size="sm" disabled={!dirty || saving || !!preview || board.notes.some((n) => !n.text.trim())} onClick={save}>Save</Button>
        </div>
        <div className="flex gap-2">
          <select aria-label="Selected item" className="min-w-0 flex-1 truncate rounded-lg border bg-background px-2"
            value={picked.id} onChange={(e) => select(e.target.value)}>
            {items.map((s) => <option key={s.id} value={s.id}>{s.page} · {"title" in s ? s.title : s.text.slice(0, 60)}</option>)}
          </select>
          <Button variant="outline" disabled={saving} onClick={add}><StickyNote /> Add note</Button>
          <Button variant="outline" aria-label="Fit canvas" size="icon" onClick={() => refit(fitted + 1)}><ChevronsDownUp /></Button>
        </div>
        <div ref={setBox} className="relative min-h-20 flex-1 overflow-hidden rounded-lg border bg-muted/50">
          <div className="absolute origin-top-left" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}>
            {items.filter((s) => s.page === page).map((s) => (
              <div key={s.id} tabIndex={0} role="button" aria-pressed={s === picked} data-item={s.id}
                aria-label={"title" in s ? s.title : s.text} onKeyDown={(e) => key(e, s)} onFocus={() => select(s.id)}
                onPointerDown={(e) => start(e, s)} onPointerMove={(e) => move(e)} onPointerUp={(e) => move(e, true)}
                onPointerCancel={() => { drag.current = null; setPreview(undefined); }}
                className={cn("absolute cursor-move touch-none bg-white shadow select-none", s === picked && "z-10")}
                style={{ left: s.x, top: s.y, width: "width" in s ? s.width : NOTE_WIDTH, outline: s === picked ? `${2 / view.k}px solid #0284c7` : undefined }}>
                {"file" in s ? (
                  <>
                    <div inert className="pointer-events-none">
                      <iframe tabIndex={-1} loading="lazy" sandbox={sandbox} title={s.title} src={screenUrl(version.view!, s.file)} referrerPolicy="no-referrer"
                        className="block size-full" style={{ height: s.height }} />
                    </div>
                    {s === picked && <span data-resize="" className="absolute right-0 bottom-0 flex size-8 origin-bottom-right cursor-nwse-resize items-center justify-center rounded-tl-lg bg-sky-700 text-lg text-white"
                      style={{ transform: `scale(${1/view.k})` }}>↘</span>}
                  </>
                ) : <p className="bg-amber-100 p-4 text-2xl break-words whitespace-pre-wrap text-amber-950">{s.text}</p>}
              </div>
            ))}
          </div>
        </div>
        <fieldset disabled={saving} className="grid grid-cols-4 gap-2" onBlur={() => { field.current = ""; }}>
          {(["x", "y", "width", "height"] as const).map((prop) => {
            const size = prop === "width" || prop === "height";
            if (size && !("file" in picked)) return null;
            return (
              <label key={prop} className="min-w-0 text-xs capitalize">{prop}
                <Input type="number" aria-label={prop} min={size ? 1 : -10000000} max={size ? 32768 : 10000000}
                  value={(picked as Screen)[prop]} onChange={(e) => {
                    const value = Number(e.target.value);
                    record(replace(board, { ...picked, [prop]: size ? dimension(value) : value }), prop);
                  }} />
              </label>
            );
          })}
          {"text" in picked && <>
            <Button className="col-span-2 self-end" variant="outline" onClick={remove}><Trash2 /> Delete note</Button>
            <Textarea key={picked.id} className="col-span-4 max-h-24" aria-label="Note text" value={picked.text} maxLength={20000}
              onChange={(e) => record(replace(board, { ...picked, text: e.target.value }), "text")} />
          </>}
        </fieldset>
        <DialogDescription className="text-xs">Drag to move or pull the corner to resize. Use arrows to move, Alt + arrows to resize and Shift for 10 pixels.</DialogDescription>
        {latest !== version.id && <p role="status">A newer Version is here. Save will apply your changes to it.</p>}
        {error && <p role="alert" className="text-destructive">{error}</p>}
      </DialogContent>
    </Dialog>
  );
}
