import { Circle, CircleCheck, CircleDashed, CircleDot, CircleX, Eye } from "lucide-react";
import type { BoardTask, TaskHolder, TaskPerson, TaskPriority, TaskStatus } from "@/lib/api";
import { clientName } from "../format";

/** The Board's statuses in the words of the glossary. */
export const STATUS_LABELS: Record<TaskStatus, string> = {
  backlog: "Backlog", ready: "Ready", in_progress: "In progress", review: "Review", done: "Done", cancelled: "Cancelled",
};
export const STATUS_HINTS: Record<TaskStatus, string> = {
  backlog: "Captured, not yet ready to start",
  ready: "Described well enough for an agent to start",
  in_progress: "Claimed by an agent and being worked on",
  review: "Finished, waiting to be checked",
  done: "Checked and finished",
  cancelled: "Will not be done",
};
/** Each status's mark beside a Task's title in a list. */
export const STATUS_MARKS: Record<TaskStatus, { icon: typeof Circle; tone: string }> = {
  backlog: { icon: CircleDashed, tone: "text-muted-foreground" },
  ready: { icon: Circle, tone: "text-muted-foreground" },
  in_progress: { icon: CircleDot, tone: "text-amber-600 dark:text-amber-400" },
  review: { icon: Eye, tone: "text-sky-600 dark:text-sky-400" },
  done: { icon: CircleCheck, tone: "text-emerald-600 dark:text-emerald-400" },
  cancelled: { icon: CircleX, tone: "text-muted-foreground" },
};
/** What a Feature's status says, since its Tasks decide it (ADR 0242). */
export const FEATURE_HINTS: Record<TaskStatus, string> = {
  backlog: "No task of it is Ready yet",
  ready: "A task of it is Ready, and none has started",
  in_progress: "Its tasks are being worked on",
  review: "Its tasks are being checked",
  done: "Every task of it is Done",
  cancelled: "Cancelled by hand: its tasks no longer decide its status",
};
export const PRIORITY_LABELS: Record<TaskPriority, string> = { P0: "P0 · urgent", P1: "P1 · high", P2: "P2 · normal", P3: "P3 · low" };

/** Who wrote something: "you", or an agent by its name and client. */
export function who(person: TaskPerson | TaskHolder | null | undefined): string {
  if (!person) return "nobody";
  if ("kind" in person && person.kind === "user") return "you";
  if ("kind" in person && person.kind === "system") return person.name || "Istaryo"; // Mend signs what it decides (ADR 0491)
  const name = person.name || "an agent";
  return person.client ? `${name} (${clientName(person.client)})` : name;
}

/** "3 min ago", "2 h ago", "4 d ago". */
export function ago(seconds: number, now: Date): string {
  const minutes = Math.max(0, Math.floor((now.getTime() / 1000 - seconds) / 60));
  if (minutes < 1) return "just now";
  if (minutes < 120) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.floor(hours / 24)} d ago`;
}

/** What holds a Task up, in the order a reader should see it. */
export function trouble(task: BoardTask): { label: string; tone: "danger" | "warning" | "muted"; detail: string }[] {
  const found: { label: string; tone: "danger" | "warning" | "muted"; detail: string }[] = [];
  if (task.stale) found.push({ label: "Stale", tone: "danger", detail: `${who(task.previous_holder)} stopped working on it; another agent can take it over` });
  if (task.stalling) found.push({ label: "Stalling", tone: "warning", detail: `No progress from ${who(task.holder)} for a while` });
  if (task.blocked) found.push({ label: "Blocked", tone: "danger", detail: task.blocked.reason });
  if (task.open_blockers.length) found.push({ label: `Waits on ${task.open_blockers.length}`, tone: "muted", detail: `Waits on ${task.open_blockers.join(", ")}` });
  if (task.status === "done" && task.landing) {
    if (task.landing.landed) {
      found.push({ label: "Landed", tone: "muted", detail: "Its work is on the project's base" });
    } else {
      found.push({
        label: task.landing.label || "Not landed",
        tone: task.landing.escalated ? "danger" : "warning",
        detail: task.landing.action || "Its work is not on the project's base yet",
      });
    }
  }
  return found;
}
