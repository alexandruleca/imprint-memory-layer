import type { GitHubBudget } from "@/lib/api";
import { cn } from "@/lib/utils";

const LABELS = { core: "REST", graphql: "GraphQL" } as const;

function clock(seconds: number) {
  return new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** This device's gh calls in the last hour and each GitHub budget left, with when
 * it resets, as the GitHub gate last read them (ADR 0326). Nothing before the first call. */
export function GitHubUsage({ github, className }: { github?: GitHubBudget | null; className?: string }) {
  if (!github) return null;
  const kinds = (Object.keys(LABELS) as (keyof typeof LABELS)[]).filter((kind) => github.budget[kind]);
  if (github.calls === 0 && kinds.length === 0) return null;
  const left = kinds.map((kind) => {
    const b = github.budget[kind]!;
    return `${LABELS[kind]} ${b.remaining.toLocaleString()} of ${b.limit.toLocaleString()}${b.reset ? ` until ${clock(b.reset)}` : ""}`;
  });
  const low = kinds.some((kind) => {
    const b = github.budget[kind]!;
    return b.reset !== null && b.remaining * 100 < github.floor * b.limit;
  }) || github.stops.length > 0;
  const title = [
    `${github.calls} gh call${github.calls === 1 ? "" : "s"} from this device in the last hour`
      + (github.deferred ? ` (${github.deferred} held by the gate)` : ""),
    ...(left.length ? [`Left of your account's hourly budget: ${left.join(", ")}`] : []),
    `Optional polling waits below ${github.floor}% (dispatch.github.floor)`,
  ].join("\n");
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap", low && "text-amber-700 dark:text-amber-300", className)}
      title={title} data-testid="github-usage">
      <span className="tabular-nums">GitHub {github.calls}/h</span>
      {kinds.length > 0 && (
        <span className="tabular-nums">
          · {kinds.map((kind) => `${LABELS[kind]} ${github.budget[kind]!.remaining.toLocaleString()}`).join(" · ")} left
        </span>
      )}
    </span>
  );
}

/** The same, as Settings' Dispatcher section shows it: a sentence per budget and what the gate holds. */
export function GitHubBudgetDetail({ github }: { github: GitHubBudget }) {
  const kinds = (Object.keys(LABELS) as (keyof typeof LABELS)[]).filter((kind) => github.budget[kind]);
  return (
    <div className="grid gap-1 text-xs text-muted-foreground" data-testid="github-budget">
      <p>
        <span className="font-medium text-foreground tabular-nums">{github.calls}</span> gh call{github.calls === 1 ? "" : "s"} from
        this device in the last hour{github.deferred ? `, and ${github.deferred} held by the gate` : ""}.
      </p>
      {kinds.length > 0 ? (
        <ul className="grid gap-0.5">
          {kinds.map((kind) => {
            const b = github.budget[kind]!;
            return (
              <li key={kind} className="tabular-nums">
                {LABELS[kind]}: {b.remaining.toLocaleString()} of {b.limit.toLocaleString()} left
                {b.reset ? `, resets at ${clock(b.reset)}` : ""}
              </li>
            );
          })}
        </ul>
      ) : (
        <p>The budget left is read before the first background check that needs it.</p>
      )}
      {github.notes.map((note) => <p key={note} className="text-amber-700 dark:text-amber-300">{note}</p>)}
    </div>
  );
}
