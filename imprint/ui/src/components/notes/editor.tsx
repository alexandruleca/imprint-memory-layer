"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { AlignLeft, ArrowLeft, FolderClosed, History, MoreHorizontal, Sparkles, Trash2, WandSparkles, X } from "lucide-react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Dictate } from "@/components/dictate";
import { Hint } from "@/components/hint";
import { Spinner } from "@/components/loaders";
import { getNoteVersions } from "@/lib/api";
import { NOTES_PROJECT, type DraftView, type NoteDraft } from "@/lib/note-draft";
import { useCached } from "@/lib/use-cached";
import { useProjectNames } from "@/lib/use-projects";
import { cn } from "@/lib/utils";
import { EchoMark } from "./echo-mark";
import { VersionColumn, VersionStepper, VersionText } from "./versions";
import { FADE, NOTE_TEXT, TOUCH, TOUCH_ICON, TOUCH_ITEM, TOUCH_SELECT, attempt, dayAndTime, focusNote, focusOn, timeLeft, useDraft } from "./shared";

/** Summarize needs this much text, as the API does. */
const SUMMARY_MIN = 80;
const MAX_TITLE = 200;
/** Tidy up goes through a text this long in several parts. */
const LONG = 5000;
const COLUMN = "mx-auto w-full max-w-[44rem] px-5 sm:px-8";

/** The local model, or a version, is about to replace the words: what is typed now would be lost or stop it. */
const isLocked = (note: DraftView) => note.busy === "tidy" || note.busy === "restore";

function ProjectPicker({ draft, note }: { draft: NoteDraft; note: DraftView }) {
  const { names } = useProjectNames({ order: "name" });
  const options = [...new Set([NOTES_PROJECT, note.project, ...names])].sort((a, b) => a.localeCompare(b));
  return (
    <Select value={note.project} onValueChange={(value) => {
      if (value && value !== note.project) void attempt(() => draft.pick(value), "The note was not moved");
    }}>
      <SelectTrigger id="notes-project" size="sm" aria-label="Project" data-tour="notes-project" className={cn("max-w-full min-w-0 shrink max-sm:gap-1 max-sm:px-2", TOUCH_SELECT)}>
        <FolderClosed className="hidden size-3.5! text-muted-foreground sm:block" aria-hidden />
        <SelectValue className="min-w-0"><span className="truncate">{note.project}</span></SelectValue>
      </SelectTrigger>
      <SelectContent align="start" alignItemWithTrigger={false} className="min-w-52">
        {options.map((name) => <SelectItem key={name} value={name} className={TOUCH_ITEM}>{name}</SelectItem>)}
      </SelectContent>
    </Select>
  );
}

/** What Istaryo did, or would do, about the note's project, and the words it went by. */
function MoveNotice({ draft, note, className }: { draft: NoteDraft; note: DraftView; className?: string }) {
  const move = note.note?.move;
  if (!move) return null;
  const moved = move.state === "moved";
  const keep = moved ? "Keep it here" : `Keep it in ${note.project}`;
  const decide = (accept: boolean) => {
    void attempt(() => draft.decide(accept), "The note’s project was not changed");
    focusOn("#notes-project");
  };
  const because = move.because && <span className={cn("text-foreground", move.because.length < 32 && "whitespace-nowrap")}>{move.because}</span>;
  return (
    <div role="status" className={cn("min-w-0 items-center gap-x-2.5 gap-y-1.5 text-sm text-muted-foreground", className)}>
      {moved && <span className="min-w-0 xl:truncate" title={move.because}>Moved here by itself{because && <>: it says “{because}”</>}</span>}
      <span className={cn("inline-flex max-w-full min-w-0 items-center rounded-lg border xl:shrink-0", moved ? "border-border" : "border-dashed border-foreground/35")}>
        <Button variant="ghost" size="sm" className={cn("min-w-0 shrink rounded-r-none text-foreground", TOUCH)} onClick={() => decide(!moved)}>
          <span className="truncate">{moved ? "Undo" : `Move to ${move.project}?`}</span>
        </Button>
        <Hint label={keep}>
          <Button variant="ghost" size="icon-sm" className={cn("rounded-l-none", TOUCH_ICON)} aria-label={keep} onClick={() => decide(moved)}><X className="size-3.5!" /></Button>
        </Hint>
      </span>
      {!moved && because && <span className="min-w-0 xl:truncate" title={move.because}>It says “{because}”</span>}
    </div>
  );
}

/** Where a place in the text `before` is in `after`, which was changed around it. */
function follow(at: number, before: string, after: string) {
  const most = Math.min(before.length, after.length);
  let start = 0, end = 0;
  while (start < most && before[start] === after[start]) start++;
  while (end < most - start && before[before.length - 1 - end] === after[after.length - 1 - end]) end++;
  if (at <= start) return at;
  if (at >= before.length - end) return at + after.length - before.length;
  // Changed on both sides of it: to its own line, if that is still there.
  const from = before.lastIndexOf("\n", at - 1) + 1, [line] = before.slice(from).split("\n", 1);
  const found = line.trim() ? `\n${after}\n`.indexOf(`\n${line}\n`) : -1;
  return found >= 0 ? found + at - from : Math.min(at, after.length - end);
}

/** Keeps the caret at its word when the text changes by another hand: the browser would put it at the end. */
function useCaret(draft: NoteDraft, body: string) {
  const field = useRef<HTMLTextAreaElement>(null);
  const was = useRef<{ text: string; start: number; end: number } | null>(null);
  useEffect(() => draft.subscribe(() => {
    const area = field.current;
    // What was typed is in the field already.
    if (area && area === document.activeElement && area.value !== draft.body) was.current = { text: area.value, start: area.selectionStart, end: area.selectionEnd };
  }), [draft]);
  useLayoutEffect(() => {
    if (was.current) field.current?.setSelectionRange(follow(was.current.start, was.current.text, body), follow(was.current.end, was.current.text, body));
    was.current = null;
  }, [body]);
  return field;
}

/** The text. A copy behind it gives the field its height, so the page scrolls and not the field. */
type NoteField = React.RefObject<HTMLTextAreaElement | null>;
function NoteText({ draft, note, field, className }: { draft: NoteDraft; note: DraftView; field: NoteField; className?: string }) {
  const shared = "col-start-1 row-start-1 min-w-0 whitespace-pre-wrap break-words";
  return (
    <div className={cn("grid", className)} data-tour="note-text">
      <div aria-hidden className={cn(shared, "pointer-events-none invisible")}>{note.body}{"​"}</div>
      <textarea ref={field} id={NOTE_TEXT.slice(1)} aria-label="Note" value={note.body} readOnly={isLocked(note)} placeholder="Write here."
        onChange={(e) => draft.write({ body: e.target.value })}
        className={cn(shared, "resize-none overflow-hidden bg-transparent outline-none placeholder:text-muted-foreground")} />
    </div>
  );
}

function Notice({ children, role = "status" }: { children: React.ReactNode; role?: "status" | "alert" }) {
  return <div role={role} className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg bg-muted px-3 py-2 text-sm">{children}</div>;
}

/** Under the text: what the local model can do with it, and that it is saved. */
function Bar({ draft, note, field, model, now }: { field: NoteField; draft: NoteDraft; note: DraftView; model: boolean; now: Date }) {
  const size = cn("h-9 px-3", TOUCH);
  const [dictating, setDictating] = useState(false);
  const tidying = note.busy === "tidy";
  const saved = note.note;
  return (
    <footer role="group" aria-label="This note" data-tour="note-bar" className="shrink-0 border-t border-border px-3 py-3">
      <div className="mb-2.5 flex flex-wrap items-center justify-center gap-2">
        {model && (
          <Button variant="outline" className={size} disabled={!!note.busy || note.body.trim().length < SUMMARY_MIN}
            onClick={() => void attempt(() => draft.summarize(), "The note was not summarized")}>
            {note.busy === "summarize" ? <Spinner /> : <AlignLeft />} Summarize
          </Button>
        )}
        {!isLocked(note) && <Dictate field={field} onActive={setDictating} />}
        {model && (tidying ? (
          <Button variant="outline" className={size} disabled={note.stopping} onClick={() => void attempt(() => draft.stopTidying(), "Tidy up was not stopped")}><Spinner /> Stop</Button>
        ) : (
          <Button variant="outline" className={size} disabled={dictating || !!note.busy || !note.body.trim()} onClick={() => void attempt(() => draft.tidy(), "The note was not tidied up")}>
            <WandSparkles /> Tidy up
          </Button>
        ))}
      </div>
      <div className="flex min-h-4 flex-wrap items-center justify-center gap-x-2 gap-y-1 text-center text-xs text-balance text-muted-foreground">
        {note.error ? (
          <>
            <span role="alert" className="text-destructive">Not saved. {note.error}</span>
            <Button variant="outline" size="xs" className={TOUCH} disabled={note.saving} onClick={() => void draft.save()}>Try again</Button>
          </>
        ) : note.busy === "tidy" || note.busy === "summarize" ? (
          <span role="status">
            {note.stopping ? "Stopping. The local model finishes the part it is at, and your note stays as it was."
              : tidying ? `Tidying up. You can write again when it is done${note.body.length > LONG ? "; a long note takes a few minutes" : ""}.`
                : "Writing a summary. You can keep writing."}
          </span>
        ) : note.blank ? "Saved as soon as you write. Agents can read your notes, not change them."
          : note.unsaved || note.saving || !saved ? "Saving…"
            : (
              <span data-testid="note-saved">Saved {dayAndTime(saved.edited_at, now)}. {saved.error && !saved.searchable
                ? "Your agents cannot find this text yet; Istaryo tries again by itself." : "Agents can read your notes, not change them."}</span>
            )}
      </div>
    </footer>
  );
}

function FirstUse({ model }: { model: boolean }) {
  const points = [
    ["Saved as you type", "There is no Save button. The last 10 versions of each note are kept."],
    model ? ["Named and filed for you", "Leave the title empty and Istaryo writes one. A note that clearly belongs to a project moves there, with Undo."]
      : ["Filed for you", "A note that clearly belongs to a project moves there by itself, with Undo."],
    ["Yours to edit", "Your agents can read your notes. They cannot change them."],
  ];
  return (
    <dl className="mt-8 grid gap-x-8 gap-y-5 border-t border-border pt-6 sm:grid-cols-3">
      {points.map(([name, what]) => <div key={name} className="space-y-0.5 text-sm"><dt className="font-medium">{name}</dt><dd className="text-muted-foreground">{what}</dd></div>)}
    </dl>
  );
}

/** A note's versions, read while they are open and again when the note was saved. */
function useVersions(note: DraftView, workspace: string, open: boolean) {
  const key = open && note.note ? `note-versions:${note.note.id}:${note.note.revision}` : null;
  const { data, error, refresh } = useCached(key, () => getNoteVersions(workspace, note.note?.id ?? ""), { persist: false, revalidateOnJobs: false });
  return { data, error, refresh };
}

export function NoteEditor({ draft, model, firstUse, now, backToTrash, onBack, onTrash, onRestored, onRemoved }: {
  draft: NoteDraft;
  /** The local model is installed. */
  model: boolean;
  firstUse: boolean;
  now: Date;
  backToTrash: boolean;
  /** A narrow window goes back to the list. */
  onBack: () => void;
  onTrash: () => void;
  onRestored: () => void;
  onRemoved: () => void;
}) {
  const note = useDraft(draft);
  const field = useCaret(draft, note.body);
  const { trashed } = note;
  const [history, setHistory] = useState(false);
  const [number, setNumber] = useState(0);
  const [deleting, setDeleting] = useState(false);
  const versions = useVersions(note, draft.workspace, history && !trashed);
  const kept = versions.data?.versions ?? [];
  const chosen = history && !trashed ? kept.find((version) => version.number === number) ?? kept[0] : undefined;

  // What the local model, another window or a paired device changed is read while the note is open.
  useEffect(() => {
    const look = () => { if (document.visibilityState === "visible") void draft.refresh(); };
    const timer = setInterval(look, 5000);
    window.addEventListener("focus", look);
    return () => { clearInterval(timer); window.removeEventListener("focus", look); };
  }, [draft]);
  // The newest version is in view, and has the focus, once they are read.
  const listed = kept.length > 0;
  useEffect(() => { if (history && listed) focusOn('aside [aria-pressed="true"]', "#notes-version"); }, [history, listed]);

  const showHistory = (on: boolean) => {
    setHistory(on);
    setNumber(0);
    if (!on) focusOn("#notes-versions");
  };
  const restoreVersion = async (version: number) => {
    await attempt(async () => { await draft.restoreVersion(version); showHistory(false); }, "The version was not restored");
  };

  const back = (
    <Button id="notes-back" variant="ghost" size="icon-sm" className={cn("lg:hidden", TOUCH_ICON)} aria-label={backToTrash ? "Back to the Trash" : "Back to the list"} onClick={onBack}><ArrowLeft /></Button>
  );
  const header = "flex min-h-12 shrink-0 items-center gap-x-1 border-b border-border px-1 py-1.5 sm:gap-x-2 sm:px-3";
  if (note.gone || (note.id && !note.note)) {
    return (
      <section aria-label="Note" className="flex min-w-0 flex-1 flex-col">
        <header className={cn(header, "lg:hidden")}>{back}</header>
        <div className={cn(COLUMN, "pt-5 lg:pt-8")}>
          {note.gone ? <p role="status" className="text-sm text-muted-foreground">This note was deleted, or is in another workspace.</p>
            : note.error ? (
              <div role="alert" className="space-y-3 text-sm">
                <p>The note could not be read. <span className="text-muted-foreground">{note.error}</span></p>
                <Button variant="outline" size="sm" className={TOUCH} onClick={() => void draft.load()}>Try again</Button>
              </div>
            ) : <div role="status" aria-label="Loading the note" className="space-y-4"><Skeleton className="h-8 w-2/3" /><Skeleton className="h-4 w-full" /><Skeleton className="h-4 w-11/12" /><Skeleton className="h-4 w-3/5" /></div>}
        </div>
      </section>
    );
  }

  const left = timeLeft(note.note?.removed_at, now);
  return (
    <section aria-label={note.heading || "New note"} className="flex min-w-0 flex-1 flex-col">
      <header className={header}>
        {back}
        {trashed ? (
          <>
            <span className="min-w-0 flex-1 text-sm text-muted-foreground"><span className="max-sm:hidden">In Trash. Deleted for good in {left}.</span><span className="sm:hidden">{left} left</span></span>
            <Button variant="ghost" size="sm" className={cn("text-destructive", TOUCH)} onClick={() => setDeleting(true)}>Delete now</Button>
            <Button size="sm" className={TOUCH} onClick={() => void attempt(async () => { await draft.restore(); onRestored(); focusNote(); }, "The note was not restored")}>Restore</Button>
          </>
        ) : (
          <>
            <ProjectPicker draft={draft} note={note} />
            <MoveNotice draft={draft} note={note} className="hidden xl:flex" />
            <div className="ml-auto flex shrink-0 items-center sm:gap-0.5">
              <Hint label="Versions">
                <Button id="notes-versions" variant="ghost" size="icon-sm" aria-label="Versions" aria-pressed={history} data-tour="note-versions"
                  className={cn("aria-pressed:bg-accent", TOUCH_ICON)} disabled={!note.note} onClick={() => showHistory(!history)}><History /></Button>
              </Hint>
              <DropdownMenu>
                <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" className={TOUCH_ICON} aria-label="More" disabled={!note.note} />}><MoreHorizontal /></DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-44">
                  <DropdownMenuItem variant="destructive" className={TOUCH_ITEM} onClick={onTrash}><Trash2 /> Move to Trash</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </>
        )}
      </header>
      {chosen && <VersionStepper versions={kept} chosen={chosen} now={now} onChoose={setNumber} />}

      <div className="flex min-h-0 flex-1">
        <div className={cn("min-h-0 min-w-0 flex-1 overflow-y-auto", !trashed && FADE)}>
          <div className={cn(COLUMN, "flex min-h-full flex-col pt-5 pb-12 lg:pt-8")}>
            {history && !trashed && !chosen && (
              <Notice role={versions.error ? "alert" : "status"}>
                <span className="min-w-0 flex-1 basis-40">{versions.error ? `The versions could not be read. ${versions.error.message}` : versions.data ? "This note has no earlier versions yet." : "Reading the versions…"}</span>
                {versions.error && <Button variant="outline" size="sm" className={TOUCH} onClick={() => void versions.refresh()}>Try again</Button>}
                <Button variant="outline" size="sm" className={TOUCH} onClick={() => showHistory(false)}>Close</Button>
              </Notice>
            )}
            {chosen ? (
              <VersionText version={chosen} body={note.body} busy={!!note.busy} now={now} onRestore={() => void restoreVersion(chosen.number)} onBack={() => showHistory(false)} />
            ) : trashed ? (
              <>
                {note.unsaved && <Notice>Your last words here are not saved. Restore the note and they are.</Notice>}
                <h2 className="text-2xl font-semibold tracking-tight text-balance break-words">{note.heading || "New note"}</h2>
                {note.byEcho && <p className="mt-2 text-xs text-muted-foreground"><EchoMark /></p>}
                <p className="mt-5 text-base/7 break-words whitespace-pre-wrap text-muted-foreground">{note.body}</p>
              </>
            ) : (
              <>
                <MoveNotice draft={draft} note={note} className="mb-4 flex flex-wrap xl:hidden" />
                <textarea aria-label="Title" rows={1} maxLength={MAX_TITLE} readOnly={isLocked(note)} value={note.title} placeholder={model ? "Title, or leave it to Istaryo" : "Title"}
                  onChange={(e) => draft.write({ title: e.target.value.replace(/\n/g, " ") })}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); focusOn(NOTE_TEXT); } }}
                  className="field-sizing-content block w-full shrink-0 resize-none bg-transparent text-2xl font-semibold tracking-tight text-balance outline-none placeholder:font-medium placeholder:text-muted-foreground/70" />
                {(note.byEcho || note.titledByModel) && (
                  <p className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                    {note.byEcho && <EchoMark />}
                    {note.titledByModel && <span className="flex items-center gap-1.5"><Sparkles className="size-3.5 shrink-0" aria-hidden /> <span>Title by Istaryo. Type your own and it stays.</span></span>}
                  </p>
                )}
                {note.clash && (
                  <Notice>
                    <span className="min-w-0 flex-1 basis-40">This note was also changed in another window or on another device. What you wrote here is kept, and the other text is in the versions.</span>
                    <Button variant="outline" size="sm" className={TOUCH} onClick={() => { draft.dismissClash(); showHistory(true); }}>See it</Button>
                    <Button variant="ghost" size="icon-sm" className={TOUCH_ICON} aria-label="Close" onClick={() => draft.dismissClash()}><X className="size-3.5!" /></Button>
                  </Notice>
                )}
                {note.tidied && (
                  <Notice>
                    <span className="min-w-0 flex-1 basis-40">Tidied up. Your own words are kept.</span>
                    <Button variant="outline" size="sm" className={TOUCH} disabled={!!note.busy} onClick={() => { void attempt(() => draft.bringBack(), "Your words were not brought back"); focusNote(); }}>Bring back my words</Button>
                  </Notice>
                )}
                {note.note?.summary && (
                  <section aria-label="Summary" className="mt-5 rounded-lg bg-muted px-3.5 py-3 text-sm/6">
                    <h3 className="text-xs font-medium text-muted-foreground">Summary by Istaryo{!(note.note.summary_current && !note.unsaved) && ". The note has changed since."}</h3>
                    <p className="mt-1 break-words whitespace-pre-wrap">{note.note.summary}</p>
                  </section>
                )}
                <NoteText field={field} draft={draft} note={note} className={cn("mt-5 min-h-40 text-base/7", !(firstUse && note.blank) && "flex-1")} />
                {firstUse && note.blank && <FirstUse model={model} />}
              </>
            )}
          </div>
        </div>
        {chosen && <VersionColumn versions={kept} chosen={chosen} kept={versions.data?.kept ?? 10} now={now} onChoose={setNumber} onClose={() => showHistory(false)} />}
      </div>
      {!trashed && !chosen && <Bar field={field} draft={draft} note={note} model={model} now={now} />}

      <AlertDialog open={deleting} onOpenChange={setDeleting}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this note for good?</AlertDialogTitle>
            <AlertDialogDescription>“{note.heading || "New note"}” and its versions will be gone. This cannot be undone.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={TOUCH}>Cancel</AlertDialogCancel>
            <Button variant="destructive" className={TOUCH} onClick={() => void attempt(async () => { setDeleting(false); await draft.remove(); onRemoved(); }, "The note was not deleted")}>Delete</Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
