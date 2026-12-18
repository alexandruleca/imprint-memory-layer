"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { Download, Mic, Square, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dictation, type DictationState } from "@/lib/dictation";
import { useRecorder } from "@/lib/recorder";

type Field = RefObject<HTMLTextAreaElement | null>;

/** Use the live selection when the words arrive. The normal input event updates
 * both a controlled Chat draft and the Notes autosave without sending either. */
function insert(field: Field, text: string) {
  const box = field.current;
  if (!box || box.readOnly || box.disabled) return;
  const at = box.selectionEnd;
  const before = box.value.slice(0, at), after = box.value.slice(at);
  const left = /\S$/u.test(before) && !/^[.,?!:;]/u.test(text) ? " " : "";
  const right = /^[^\s.,?!:;]/u.test(after) ? " " : "";
  box.setRangeText(left + text + right, at, at, "end");
  const caret = at + left.length + text.length;
  box.setSelectionRange(caret, caret);
  box.dispatchEvent(new Event("input", { bubbles: true }));
}

export function Dictate({ field, compact = false, onActive }: {
  field: Field; compact?: boolean; onActive?: (active: boolean) => void;
}) {
  const [state, setState] = useState<DictationState>({ phase: "idle" });
  const session = useRef<Dictation | null>(null);
  const recording = useRecorder().phase !== "idle";
  useEffect(() => () => {
    session.current?.dispose();
    onActive?.(false);
  }, [onActive]);

  const { phase, detail, percent, settings } = state;
  const active = phase === "listening" || phase === "finishing" || phase === "loading";
  const busy = active || phase === "installing";
  // The phone's Back button hides the editor without unmounting it. Never
  // keep listening in a hidden editor, tab or minimized desktop window.
  useEffect(() => {
    const box = field.current;
    if (!active || phase === "finishing" || !box) return;
    const visible = () => {
      if (document.hidden || !box.getClientRects().length) session.current?.stop();
    };
    const observer = new ResizeObserver(visible);
    observer.observe(box);
    document.addEventListener("visibilitychange", visible);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", visible);
    };
  }, [active, phase, field]);

  function start(install: boolean) {
    if (!install && recording) {
      setState({ phase: "error", detail: "Stop the recording before dictating." });
      return;
    }
    session.current?.dispose();
    session.current = new Dictation(next => {
      onActive?.(["loading", "listening", "finishing"].includes(next.phase));
      setState(next);
      if (next.phase === "listening") field.current?.focus();
    }, text => insert(field, text));
    session.current.start(install);
  }

  const label = phase === "listening" ? "Stop dictation" : busy ? "Cancel dictation" : "Start dictation";
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-center gap-1.5 text-xs text-muted-foreground">
      {phase === "missing" ? (
        <>
          <Button type="button" size="sm" variant="outline" className="h-auto max-w-full py-2 whitespace-normal" onClick={() => start(true)}>
            <Download /> Download Eek Whisper · 787 MiB
          </Button>
          <Button type="button" size="icon-sm" variant="ghost" aria-label="Dismiss download"
            onClick={() => setState({ phase: "idle" })}><X /></Button>
        </>
      ) : (
        <>
          {phase === "listening" && <span role="status" className="sr-only">Listening for dictation</span>}
          {detail && <span role={phase === "error" ? "alert" : "status"} className="text-balance">{detail}</span>}
          {settings && <Button type="button" size="sm" variant="outline"
            onClick={() => void window.electronAPI?.openMicrophoneSettings?.()}>Open microphone settings</Button>}
          {percent !== undefined && <span role="status">Downloading · {percent}%</span>}
          <Button type="button" aria-label={label} title={label} disabled={phase === "finishing"}
            variant={phase === "listening" ? "destructive" : compact ? "ghost" : "default"}
            size={compact ? "icon" : "icon-lg"}
            className={compact ? "rounded-full" : "size-12 rounded-full shadow-sm"}
            onClick={() => busy ? session.current?.stop() : start(false)}>
            {busy ? <Square className="size-3.5 fill-current" /> : <Mic className={compact ? "size-4" : "size-5"} />}
          </Button>
        </>
      )}
    </div>
  );
}
