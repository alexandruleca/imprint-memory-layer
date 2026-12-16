"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { lineDiff } from "@/lib/line-diff";
import type { NoteVersion } from "@/lib/api";
import { cn } from "@/lib/utils";
import { TOUCH, TOUCH_ICON, TOUCH_ITEM, TOUCH_SELECT, arrowKeys, capital, dayAndTime } from "./shared";

/** Why a version was kept, when it was not typing that replaced it. */
const KEPT: Record<NoteVersion["reason"], string> = {
  edited: "", tidied: "before Tidy up", restored: "before a restore", elsewhere: "from another window or device",
};

type Props = { versions: NoteVersion[]; chosen: NoteVersion; now: Date; onChoose: (number: number) => void };

/** Wide windows: the versions in a column beside the text. */
export function VersionColumn({ versions, chosen, kept, now, onChoose, onClose }: Props & { kept: number; onClose: () => void }) {
  return (
    <aside aria-label="Versions" className="hidden w-64 shrink-0 flex-col border-l border-border lg:flex">
      <div className="flex items-start justify-between gap-2 p-3 pb-2">
        <div><h2 className="text-sm font-semibold">Versions</h2><p className="text-xs text-muted-foreground">The last {kept} are kept.</p></div>
        <Button variant="ghost" size="sm" onClick={onClose}>Close</Button>
      </div>
      <div onKeyDown={arrowKeys} role="group" aria-label="Versions, newest first" className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {versions.map((version) => (
          <button key={version.number} type="button" data-row aria-pressed={version === chosen} onClick={() => onChoose(version.number)}
            className="block w-full rounded-lg px-2.5 py-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset aria-pressed:bg-accent aria-pressed:font-medium">
            <span className="block tabular-nums">{capital(dayAndTime(version.edited_at, now))}</span>
            {KEPT[version.reason] && <span className="block text-xs font-normal text-muted-foreground">{capital(KEPT[version.reason])}</span>}
          </button>
        ))}
      </div>
    </aside>
  );
}

/** Narrow windows: one line to step through them, so the text keeps the screen. */
export function VersionStepper({ versions, chosen, now, onChoose }: Props) {
  const at = versions.indexOf(chosen);
  const go = (step: number) => { const next = versions[at + step]; if (next) onChoose(next.number); };
  const label = (version: NoteVersion) => [capital(dayAndTime(version.edited_at, now)), KEPT[version.reason]].filter(Boolean).join(", ");
  return (
    <div role="group" aria-label="Versions" className="flex shrink-0 items-center gap-1 border-b border-border px-2 py-1.5 lg:hidden">
      <Button variant="ghost" size="icon" className={TOUCH_ICON} aria-label="Earlier version" disabled={at >= versions.length - 1} onClick={() => go(1)}><ChevronLeft /></Button>
      <Select value={String(chosen.number)} onValueChange={(value) => { if (value) onChoose(Number(value)); }}>
        <SelectTrigger id="notes-version" size="sm" aria-label="Version" className={cn("min-w-0 flex-1", TOUCH_SELECT)}>
          <SelectValue>{capital(dayAndTime(chosen.edited_at, now))}</SelectValue>
        </SelectTrigger>
        <SelectContent alignItemWithTrigger={false}>
          {versions.map((version) => <SelectItem key={version.number} value={String(version.number)} className={TOUCH_ITEM}>{label(version)}</SelectItem>)}
        </SelectContent>
      </Select>
      <Button variant="ghost" size="icon" className={TOUCH_ICON} aria-label="Later version" disabled={at <= 0} onClick={() => go(-1)}><ChevronRight /></Button>
    </div>
  );
}

/** An older version's text, with the parts the note no longer has marked. */
export function VersionText({ version, body, busy, now, onRestore, onBack }: {
  version: NoteVersion;
  /** The note's text now. */
  body: string;
  busy: boolean;
  now: Date;
  onRestore: () => void;
  onBack: () => void;
}) {
  const lines = lineDiff(version.body, body);
  const gone = lines?.filter((line) => line.kind === "removed" && line.text).length ?? 0;
  const marks = !lines ? "Too much has changed since to mark the lines."
    : gone === 0 ? "All of it is still in the note." : gone === 1 ? "The marked part is not in it now." : `The ${gone} marked parts are not in it now.`;
  return (
    <>
      <div role="status" className="mb-5 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-muted px-3 py-2.5 text-sm">
        <span className="min-w-0 flex-1 basis-48">This is the note as it was {dayAndTime(version.edited_at, now)}{KEPT[version.reason] && `, ${KEPT[version.reason]}`}. {marks}</span>
        <span className="flex gap-2">
          <Button size="sm" className={TOUCH} disabled={busy} onClick={onRestore}>Restore</Button>
          <Button variant="outline" size="sm" className={cn("lg:hidden", TOUCH)} onClick={onBack}>Back to now</Button>
        </span>
      </div>
      <h2 className="text-2xl font-semibold tracking-tight text-balance break-words">{version.heading || "New note"}</h2>
      <div data-testid="note-version" className="mt-5 text-base/7 break-words whitespace-pre-wrap">
        {(lines ?? version.body.split("\n").map((text) => ({ kind: "same" as const, text }))).filter((line) => line.kind !== "added").map((line, i) => (
          <div key={i}>{line.kind === "removed" && line.text ? <mark className="rounded-sm bg-mark box-decoration-clone text-foreground">{line.text}</mark> : line.text || " "}</div>
        ))}
      </div>
    </>
  );
}
