"use client";

import { ArrowLeft, FolderInput, Search, SquarePen, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { groupByTime } from "@/lib/time-groups";
import type { NoteList, NoteMove, NoteRow, NoteView } from "@/lib/api";
import type { NoteDraft } from "@/lib/note-draft";
import { cn } from "@/lib/utils";
import { EchoMark } from "./echo-mark";
import { FADE, TOUCH, TOUCH_ITEM, TOUCH_SELECT, arrowKeys, rowTime, timeLeft, useDraft } from "./shared";

function Row({ heading, active = false, byEcho, meta, onOpen }: { heading: string; active?: boolean; byEcho: boolean; meta: React.ReactNode; onOpen: (byKey: boolean) => void }) {
  return (
    <button type="button" data-row onClick={(e) => onOpen(e.detail === 0)} aria-current={active ? "true" : undefined}
      className={cn("block w-full scroll-my-10 rounded-lg px-2.5 py-2 text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset", active ? "bg-accent" : "hover:bg-muted")}>
      <span className={cn("line-clamp-2 text-sm leading-snug break-words", active ? "text-foreground" : "text-foreground/90")}>{heading || "New note"}</span>
      <span className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
        <span className="flex min-w-0 flex-1 items-center gap-1.5">{meta}</span>
        {byEcho && <EchoMark short />}
      </span>
    </button>
  );
}

const NotSaved = () => <span className="text-destructive">Not saved</span>;

/** The open note's row says what is in its fields, before it is saved and the list read again.
 * Until the note is read, it says what the list does. */
function OpenRow({ draft, row, now, onOpen }: { draft: NoteDraft; row?: NoteRow; now: Date; onOpen: (byKey: boolean) => void }) {
  const note = useDraft(draft);
  const at = row?.edited_at ?? note.note?.edited_at;
  const { heading, project, move } = note.note || !row ? { ...note, move: note.note?.move ?? null } : row;
  return (
    <Row heading={heading} active byEcho={row ? row.made_by === "echo" : note.byEcho} onOpen={onOpen} meta={note.blank ? "Nothing written yet" : note.unsaved && note.error ? <NotSaved /> : row?.trashed_at ? `${timeLeft(row.removed_at, now)} left`
      : at === undefined ? "Saving…" : <RowMeta at={at} project={project} move={move} now={now} />} />
  );
}

function RowMeta({ at, project, move, now }: { at: number; project: string; move: NoteMove | null; now: Date }) {
  return (
    <>
      <span className="shrink-0 tabular-nums">{rowTime(at, now)}</span>
      <span className="min-w-0 truncate">{project}</span>
      {move && <FolderInput role="img" className="ml-auto size-3.5 shrink-0" aria-label={move.state === "moved" ? "Moved by Istaryo" : "Istaryo suggests a project"} />}
    </>
  );
}

export function NotesList({ view, list, failed, draft, unsaved, query, project, firstUse, now, onQuery, onProject, onView, onOpen, onNew, onMore, onRetry }: {
  view: NoteView;
  /** What was read last; undefined until the first answer. */
  list: NoteList | undefined;
  /** Why the list could not be read. */
  failed: string | undefined;
  /** The open note. */
  draft: NoteDraft | null;
  /** The notes whose words could not be saved. */
  unsaved: readonly NoteDraft[];
  query: string;
  project: string;
  /** No note was ever written here: there is nothing to look through. */
  firstUse: boolean;
  now: Date;
  onQuery: (query: string) => void;
  onProject: (project: string) => void;
  onView: (view: NoteView) => void;
  onOpen: (note: string | NoteDraft, byKey: boolean) => void;
  onNew: () => void;
  onMore: () => void;
  onRetry: () => void;
}) {
  const trash = view === "trash";
  const rows = list?.notes ?? [];
  const all = Object.values(list?.projects ?? {}).reduce((sum, count) => sum + count, 0);
  // A note made just now stands on top until the list has it.
  const made = !trash && draft?.made && !query && !project && !rows.some((row) => row.id === draft.id) ? draft : null;
  const item = (row: NoteRow, meta: React.ReactNode) => (draft && row.id === draft.id
    ? <OpenRow key={row.id} draft={draft} row={row} now={now} onOpen={(byKey) => onOpen(row.id, byKey)} />
    : <Row key={row.id} heading={row.heading} byEcho={row.made_by === "echo"} meta={unsaved.some((note) => note.id === row.id) ? <NotSaved /> : meta} onOpen={(byKey) => onOpen(row.id, byKey)} />);
  const heading = "flex items-baseline gap-2 text-lg font-semibold tracking-tight";
  const count = "text-sm font-normal text-muted-foreground tabular-nums";

  return (
    <div className="flex h-full min-h-0 flex-col" data-tour="notes-list">
      {trash ? (
        <div className="space-y-1 p-3 pb-2">
          <Button id="notes-all" variant="ghost" size="sm" className={cn("-ml-1.5 text-muted-foreground", TOUCH)} onClick={() => onView("active")}><ArrowLeft /> All notes</Button>
          <h1 className={cn(heading, "px-1")}>Trash {list && <span className={count}>{all}</span>}</h1>
          <p className="px-1 text-xs text-muted-foreground">Notes stay here for {list?.trash_days ?? 30} days, then they are deleted for good.</p>
        </div>
      ) : (
        <div className="space-y-2 p-3">
          <div className="flex items-center justify-between gap-2 pl-1">
            <h1 className={heading}>Notes {list && <span className={count}>{all}</span>}</h1>
            <Button size="sm" className={TOUCH} data-tour="notes-new" onClick={onNew}><SquarePen /> New note</Button>
          </div>
          {!firstUse && (
            <>
              <InputGroup className={cn("bg-card", TOUCH)}>
                <InputGroupAddon><Search aria-hidden /></InputGroupAddon>
                <InputGroupInput type="search" className={TOUCH} aria-label="Find a note" placeholder="Find a note" value={query} onChange={(e) => onQuery(e.target.value)} />
              </InputGroup>
              <Select value={project || "all"} onValueChange={(value) => onProject(!value || value === "all" ? "" : value)}>
                <SelectTrigger size="sm" aria-label="Show a project" className={cn("w-full", TOUCH_SELECT)}><SelectValue>{project || "All projects"}</SelectValue></SelectTrigger>
                <SelectContent alignItemWithTrigger={false}>
                  <SelectItem value="all" className={TOUCH_ITEM}>All projects</SelectItem>
                  {/* The chosen one stays listed after its last note left it. */}
                  {Object.entries({ ...(project && { [project]: 0 }), ...list?.projects }).sort(([a], [b]) => a.localeCompare(b)).map(([name, held]) => (
                    <SelectItem key={name} value={name} className={TOUCH_ITEM}>{name} <span className="text-muted-foreground tabular-nums">{held}</span></SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </>
          )}
        </div>
      )}

      <nav aria-label={trash ? "Trash" : "Notes"} onKeyDown={arrowKeys} className={cn("min-h-0 flex-1 overflow-y-auto px-2 pb-8", trash ? "space-y-0.5" : "space-y-4", FADE)}>
        {failed && (
          <div role="alert" className="space-y-2 px-2.5 text-sm">
            <p>{list ? "The list could not be read again." : "Your notes could not be read."} <span className="text-muted-foreground">{failed}</span></p>
            <Button variant="outline" size="sm" className={TOUCH} onClick={onRetry}>Try again</Button>
          </div>
        )}
        {!list && !failed && (
          <div role="status" aria-label="Loading your notes" className="space-y-4 px-2.5 pt-1">
            {["w-4/5", "w-3/5", "w-11/12", "w-2/3"].map((width) => <div key={width} className="space-y-2"><Skeleton className={cn("h-4", width)} /><Skeleton className="h-3 w-24" /></div>)}
          </div>
        )}
        {made && <OpenRow draft={made} now={now} onOpen={(byKey) => onOpen(made, byKey)} />}
        {/* Even the open note needs a row: on a phone Back hides its editor. */}
        {!trash && unsaved.filter((note) => note !== made && !rows.some((row) => row.id === note.id)).map((note) => (
          note === draft ? <OpenRow key={note.key} draft={note} now={now} onOpen={(byKey) => onOpen(note, byKey)} />
            : <Row key={note.key} heading={note.snapshot().heading} byEcho={note.snapshot().byEcho} meta={<NotSaved />} onOpen={(byKey) => onOpen(note, byKey)} />
        ))}
        {trash
          ? rows.map((row) => item(row, `${timeLeft(row.removed_at, now)} left`))
          : groupByTime(rows, (row) => row.edited_at * 1000, { now }).map((group) => (
            <section key={group.key} aria-label={group.label} className="space-y-0.5">
              <h2 className="px-2.5 pb-1 text-xs font-medium text-muted-foreground">{group.label}</h2>
              {group.items.map((row) => item(row, <RowMeta at={row.edited_at} project={row.project} move={row.move} now={now} />))}
            </section>
          ))}
        {list && list.total > rows.length && (
          <Button variant="ghost" size="sm" className={cn("w-full text-muted-foreground", TOUCH)} onClick={onMore}>Show more ({list.total - rows.length} left)</Button>
        )}
        {list && !rows.length && (trash || !unsaved.length) && (
          <p className="px-2.5 py-2 text-sm text-muted-foreground">
            {trash ? "Trash is empty." : firstUse ? "Your notes will be listed here, newest first." : query || project ? "No note matches." : made ? "" : "You have no notes now."}
          </p>
        )}
      </nav>

      {!trash && !firstUse && (
        <div className="border-t border-border p-2">
          <Button id="notes-trash" variant="ghost" size="sm" className={cn("w-full justify-start text-muted-foreground", TOUCH)} onClick={() => onView("trash")}>
            <Trash2 /> Trash {list && <span className="ml-auto tabular-nums">{list.trashed}</span>}
          </Button>
        </div>
      )}
    </div>
  );
}
