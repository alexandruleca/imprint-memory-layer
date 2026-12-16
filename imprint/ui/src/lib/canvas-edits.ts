import type { Board, Note, Screen } from "./canvas-board";

export type LayoutChange =
  | { op: "screen"; id: string } & Partial<Pick<Screen, "x" | "y" | "width" | "height">>
  | { op: "note"; id: string } & Partial<Pick<Note, "x" | "y" | "text">>
  | { op: "add" } & Note
  | { op: "remove"; id: string };

/** Send only fields actually changed by this round. An agent may have published in between. */
export function differences(before: Board, after: Board): LayoutChange[] {
  const changes: LayoutChange[] = [];
  const screens = new Map(before.screens.map((s) => [s.id, s]));
  for (const screen of after.screens) {
    const original = screens.get(screen.id)!;
    const edits = Object.fromEntries((["x", "y", "width", "height"] as const)
      .filter((key) => original[key] !== screen[key]).map((key) => [key, screen[key]]));
    if (Object.keys(edits).length) changes.push({ op: "screen", id: screen.id, ...edits });
  }
  const notes = new Map(before.notes.map((n) => [n.id, n]));
  for (const note of after.notes) {
    const original = notes.get(note.id);
    if (!original) changes.push({ op: "add", ...note });
    else {
      const edits = Object.fromEntries((["x", "y", "text"] as const)
        .filter((key) => original[key] !== note[key]).map((key) => [key, note[key]]));
      if (Object.keys(edits).length) changes.push({ op: "note", id: note.id, ...edits });
    }
    notes.delete(note.id);
  }
  for (const id of notes.keys()) changes.push({ op: "remove", id });
  return changes;
}
