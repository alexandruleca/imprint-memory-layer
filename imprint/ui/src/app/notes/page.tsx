"use client";

import { Suspense, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { Lock } from "lucide-react";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { NoteEditor } from "@/components/notes/editor";
import { NotesList } from "@/components/notes/list";
import { NOTE_TEXT, OPEN_ROW, attempt, focusNote, focusOn, isWide } from "@/components/notes/shared";
import { useNow } from "@/components/timestamp";
import { canActForPerson, getNotes, PERSON_ACTING_CLOSED, restoreNote, type NoteList, type NoteView } from "@/lib/api";
import { guardDrafts, leaveDraft, newDraft, openDraft, unsavedDrafts, watchUnsaved, type NoteDraft } from "@/lib/note-draft";
import { useActiveWorkspace, useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";

const NONE: readonly NoteDraft[] = [];
/** Rows read at first, and more with each "Show more". */
const ROWS = 50;

function useDebounced(value: string, ms: number) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** The address names the open note, so a reload and a link open it. */
function setAddress(id: string | null) {
  const url = new URL(window.location.href);
  if (url.searchParams.get("note") === id) return;
  if (id) url.searchParams.set("note", id);
  else url.searchParams.delete("note");
  window.history.replaceState(null, "", url);
}

function Notes({ workspace }: { workspace: string }) {
  const wanted = useSearchParams().get("note");
  const now = useNow();
  const [view, setView] = useState<NoteView>("active");
  const [query, setQuery] = useState("");
  const [project, setProject] = useState("");
  const [rows, setRows] = useState(ROWS);
  const searched = useDebounced(query.trim(), 200);
  // Notes hold secrets in plain text: no copy of the list stays in the browser's storage.
  const list = useCached(`notes:${view}:${rows}:${project}:${searched}`, () => getNotes(workspace, { view, query: searched, project, count: rows }),
    // A restore in Trash also changes the inactive list. Recheck even on a quick return.
    { persist: false, refreshInterval: 15_000, revalidateOnJobs: false, dedupeMs: 0 });
  // What was listed last stays while a search, or the next rows, are read.
  const [shown, setShown] = useState<{ view: NoteView; list: NoteList } | null>(null);
  if (list.data && (shown?.list !== list.data || shown.view !== view)) setShown({ view, list: list.data });
  const current = shown?.view === view ? shown.list : undefined;

  const [draft, setDraft] = useState<NoteDraft | null>(null);
  // A narrow window shows the list or the note, one at a time.
  const [onNote, setOnNote] = useState(!!wanted);
  const firstUse = view === "active" && !!current && !current.trashed && !Object.keys(current.projects).length;
  const unsaved = useSyncExternalStore(watchUnsaved, unsavedDrafts, () => NONE).filter((note) => note.workspace === workspace);
  const { refresh } = list;

  /** Put another note on the page; the one that was open is saved and named. */
  const show = (next: NoteDraft | null) => {
    if (next) next.open = true;
    if (next === draft) return;
    if (draft) void leaveDraft(draft).then(() => latest.current.refresh()); // The list on the page by then.
    setDraft(next);
    setAddress(next?.id ?? null);
  };
  // For effects that only start something: they must not run again when these change.
  const latest = useRef({ show, draft, workspace, unsaved, refresh });
  useEffect(() => { latest.current = { show, draft, workspace, unsaved, refresh }; });

  useEffect(() => {
    guardDrafts();
    return () => {
      if (latest.current.draft) void leaveDraft(latest.current.draft);
    };
  }, []);
  // A link to a note, from here or from another page.
  useEffect(() => {
    const { show, draft, workspace } = latest.current;
    if (wanted && wanted !== draft?.id) show(openDraft(workspace, wanted));
  }, [wanted]);
  // Nothing chosen yet: a note whose words are not saved, else the last edited one beside the list, or a first one to write.
  useEffect(() => {
    const { show, draft, workspace, unsaved } = latest.current;
    if (!current || draft || wanted) return;
    if (view === "active" && unsaved.length && (firstUse || isWide())) show(unsaved[0]);
    else if (firstUse) show(newDraft(workspace));
    else if (current.notes.length && isWide()) show(openDraft(workspace, current.notes[0].id));
  }, [current, firstUse, view, wanted]);
  // Words that waited are saved: the list can have their note now.
  const waiting = useRef(0);
  useEffect(() => {
    if (unsaved.length < waiting.current) void refresh();
    waiting.current = unsaved.length;
  }, [unsaved.length, refresh]);

  // Once the open note is saved, named, moved or trashed, the list and the address follow.
  useEffect(() => {
    if (!draft) return;
    const facts = () => {
      const { note } = draft.snapshot();
      return note ? [note.id, note.revision, note.title, note.project, note.trashed_at, note.move?.state].join("|") : "";
    };
    let seen = facts();
    return draft.subscribe(() => {
      const now = facts();
      if (now === seen) return;
      // The first reading of a note says what the list says already.
      const read = !seen && !draft.made;
      seen = now;
      setAddress(draft.id);
      if (!read) void refresh();
    });
  }, [draft, refresh]);

  const open = (note: string | NoteDraft, byKey: boolean) => {
    const next = typeof note === "string" ? openDraft(workspace, note) : note;
    show(next);
    setOnNote(true);
    // With the keyboard, Enter goes on to the note once it is read; a click leaves the list as it is.
    if (byKey || !isWide()) void next.load().then(() => requestAnimationFrame(() => { if (latest.current.draft === next) focusNote(); }));
  };
  const create = () => {
    if (!draft?.blank) show(newDraft(workspace));
    setQuery("");
    setProject("");
    setOnNote(true);
    focusOn(NOTE_TEXT);
  };
  const turnTo = (next: NoteView) => {
    show(null);
    setView(next);
    setRows(ROWS);
    setQuery("");
    setProject("");
    focusOn(next === "trash" ? "#notes-all" : "#notes-trash");
  };
  /** The open note left this list: the next one takes its place, or on a phone the list does. */
  const next = async (left: NoteDraft) => {
    await refresh();
    const row = isWide() ? current?.notes.find((note) => note.id !== left.id) : undefined;
    show(row ? openDraft(workspace, row.id) : null);
    setOnNote(false);
    focusOn(OPEN_ROW, "#notes-all", "#notes-trash");
  };
  const trash = async (note: NoteDraft) => {
    const { id } = note;
    if (!id || (await attempt(async () => { await note.trash(); return true; }, "The note was not moved to the Trash")) === undefined) return;
    toast("Moved to Trash", { action: { label: "Undo", onClick: () => {
      void attempt(async () => {
        await restoreNote(workspace, id);
        await latest.current.refresh();
        setView("active");
        latest.current.show(openDraft(workspace, id));
      }, "The note was not restored");
    } } });
    await next(note);
  };

  return (
    <div className="flex h-full min-h-0">
      <div className={cn("w-full shrink-0 border-r border-border lg:block lg:w-72 xl:w-80", onNote && "hidden")}>
        <NotesList view={view} list={current} failed={list.error?.message} draft={draft} unsaved={unsaved} query={query} project={project} firstUse={firstUse} now={now}
          onQuery={(value) => { setQuery(value); setRows(ROWS); }} onProject={(value) => { setProject(value); setRows(ROWS); }}
          onView={turnTo} onOpen={open} onNew={create} onMore={() => setRows(rows + ROWS)} onRetry={() => void refresh()} />
      </div>
      <div className={cn("min-w-0 flex-1 lg:flex", onNote ? "flex" : "hidden")}>
        {draft ? (
          <NoteEditor key={draft.key} draft={draft} model={!!current?.model} firstUse={firstUse} now={now} backToTrash={view === "trash"}
            onBack={() => { setOnNote(false); focusOn(OPEN_ROW, "#notes-all", "#notes-trash"); }}
            onTrash={() => void trash(draft)} onRestored={() => { setView("active"); void refresh(); }} onRemoved={() => void next(draft)} />
        ) : current && <p className="m-auto p-6 text-sm text-muted-foreground">{view === "trash" ? "Choose a note to read or restore it." : "Choose a note, or start a new one."}</p>}
      </div>
    </div>
  );
}

/** The launch secret is fixed for the life of a page; nothing to subscribe to. */
const never = () => () => {};

function NotesOfWorkspace() {
  const workspace = useActiveWorkspace();
  const allowed = useSyncExternalStore(never, canActForPerson, () => true);
  if (!allowed) {
    return (
      <Empty className="h-full">
        <EmptyHeader>
          <EmptyMedia variant="icon"><Lock /></EmptyMedia>
          <EmptyTitle><h1>Your notes open in your own dashboard</h1></EmptyTitle>
          <EmptyDescription>Notes keep your exact words, so Istaryo shows them only to you. {PERSON_ACTING_CLOSED}</EmptyDescription>
        </EmptyHeader>
      </Empty>
    );
  }
  return workspace === null ? null : <Notes key={workspace} workspace={workspace} />;
}

export default function NotesPage() {
  // The static page has no address to read: the browser fills it in.
  return <Suspense fallback={null}><NotesOfWorkspace /></Suspense>;
}
