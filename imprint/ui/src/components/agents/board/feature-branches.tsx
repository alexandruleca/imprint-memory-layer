"use client";

import { useState } from "react";
import { ArrowRight, ChevronDown, GitBranch, GitMerge, ListOrdered, Pause, Play, Trash2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { changeTask, getFeatures, type FeatureEntry, type FeatureRepository, type FeaturesData } from "@/lib/api";
import { useCached } from "@/lib/use-cached";
import { cn } from "@/lib/utils";
import { ProgressBar } from "./progress";

type Open = { onOpen: (id: string) => void };
type ReportProps = Open & { compact?: boolean; data: FeaturesData; entry: FeatureEntry; onChanged: () => void };
type RepositoryProps = ReportProps & { repo: FeatureRepository };

export function waitingToLand(entry: FeatureEntry) {
  return entry.feature.status === "done" && entry.repositories?.some(r =>
    !["landed", "no_changes", "cancelled"].includes(r.stage));
}

function queueOf(entries: FeatureEntry[]) {
  return entries.flatMap(({ feature, repositories }) =>
    (repositories ?? []).filter(r => r.position !== undefined).map(repo => ({ feature, repo })))
    .sort((a, b) => a.repo.position! - b.repo.position!);
}

const green = "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200";
const blue = "bg-blue-50 text-blue-800 dark:bg-blue-950 dark:text-blue-200";

export function LandingQueue({ entries, onOpen }: Open & { entries: FeatureEntry[] }) {
  const queue = queueOf(entries);
  if (!queue.length && !entries.some(e => e.repositories?.length)) return null;
  return (
    <section aria-label="Landing queue" className="flex flex-wrap items-center gap-2 text-sm sm:gap-4">
      <h3 className="flex items-center gap-2 font-semibold"><ListOrdered className="size-4" aria-hidden />Landing queue</h3>
      {!queue.length ? <span className="text-muted-foreground">No Features in line</span> : (
        <ol className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
          {queue.map(({ feature, repo }, i) => (
            <li key={repo.position} className="flex min-w-0 items-center gap-2">
              {i > 0 && <ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />}
              <button type="button" className={cn("flex min-w-0 items-center gap-2 rounded-lg px-2.5 py-1.5 font-medium hover:underline",
                repo.stage === "landing" ? green : "bg-muted")} onClick={() => onOpen(feature.id)}>
                {repo.stage === "landing" && <><GitMerge className="size-4 shrink-0" aria-hidden /><span className="sr-only">Landing now</span></>}
                {repo.position}<span className="min-w-0 text-left wrap-anywhere">{feature.title}
                  {Object.keys(feature.branches ?? {}).length > 1 && ` · ${repo.project}`}</span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function explanation({ data, entry, repo }: Pick<RepositoryProps, "data" | "entry" | "repo">): [string, string] {
  const { remaining, stage, position } = repo;
  const target = entry.feature.branches?.[repo.project]?.base || "the project";
  switch (stage) {
    case "tasks": return entry.feature.status === "ready" ? ["Ready", "Waiting for work to start."] : remaining ? ["In progress", remaining === 1 ? "One Task still needs work." : `${remaining} Tasks still need work.`]
      : ["Planned", "Waiting for the first Task."];
    case "landing": return ["Landing now", `Publishing the combined work to ${target}.`];
    case "queued": {
      const ahead = queueOf(data.features).find(e => e.repo.position === (position ?? 0) - 1);
      return ahead ? [position === 2 ? "Next in line" : `#${position} in line`, `Waiting for ${ahead.feature.title} to finish.`]
        : ["First in line", `Ready for the next landing on ${target}.`];
    }
    case "landed": return ["Landed", `The combined work is on ${target}.`];
    case "paused": return ["Paused", "Waiting for you to resume landing."];
    case "person": return ["Needs you", "A Task needs your help before work can continue."];
    case "manual": return ["Manual", "Waiting for you to allow the Dispatcher to work this Feature."];
    case "device": return ["Another device", "Waiting for the device responsible for this work."];
    case "merging": return ["Combining", "Waiting for finished Tasks to join this branch."];
    case "review": return ["In review", "Waiting for a review of the combined work."];
    case "checks": return ["Checks", "Waiting for the automatic checks to pass."];
    case "failed": return ["Checks failed", "Waiting for a fix to a failed check."];
    case "refresh": return ["Checking", "Checking the latest changes before landing."];
    case "dependency": return ["Waiting", "A Task in another project needs to land first."];
    case "conflict": return ["Needs a fix", `Changes in ${target} need to be reconciled first.`];
    case "pull": return ["Needs you", "Waiting for you to merge the pull request."];
    case "land_off": return ["Ready", "Turn on Land on the Board or wait for another device."];
    case "disabled": return ["Off", "Feature branches are off on this device."];
    case "cancelled": return ["Cancelled", "Landing has stopped. Cancelling leaves the branch in place."];
    case "no_changes": return ["Finished", "No changes to publish."];
    default: return ["Waiting", "Open the branch for details."];
  }
}

function BranchDetails({ entry, repo }: RepositoryProps) {
  const branch = entry.feature.branches?.[repo.project];
  const proof = branch?.verification;
  const commits = entry.tasks.filter(t => t.project === repo.project && t.status !== "cancelled"
    && (t.last_checkpoint?.commit || t.landing_commit?.commit)
    && (repo.stage === "landed" || t.feature_branch?.landing !== "landed"));
  return (
    <div className="grid gap-2 rounded-lg bg-muted/60 p-3 text-xs wrap-anywhere">
      <p>Branch <code>{branch?.branch || "Not created yet"}</code></p>
      <p>Base <code>{branch?.base || "Not recorded yet"}</code></p>
      {proof?.head && <p>Combined commit <code>{proof.head}</code></p>}
      {proof?.base && <p>Base commit <code>{proof.base}</code></p>}
      {proof?.landed && <p>Published commit <code>{proof.landed}</code></p>}
      {proof?.detail && <p className="text-muted-foreground">{proof.detail}</p>}
      {commits.length > 0 ? <ul aria-label="Task commits" className="grid gap-2 border-t pt-2">
        {commits.map(t => <li key={t.id}>
          <div className="font-medium">{t.title}</div>
          {t.last_checkpoint?.commit && <div>Task <code>{t.last_checkpoint.commit}</code></div>}
          {t.landing_commit?.commit && <div>Merge <code>{t.landing_commit.commit}</code></div>}
        </li>)}
      </ul> : <p>No Task commits recorded yet.</p>}
    </div>
  );
}

const actions = {
  pause: { label: "Pause", detail: "Hold this project’s landing. Its branch can still take updates and other Features can pass it.", done: "Landing paused" },
  resume: { label: "Resume", detail: "Resume checks against the current project. Once they pass, this Feature can land.", done: "Landing resumed" },
  "opt-out": { label: "Land each Task on its own", detail: "Each Task in this project will land separately. Once work starts you can’t change this choice here.", done: "Tasks will land separately" },
  delete: { label: "Delete branch", detail: "Permanently remove this remote branch. Unpublished changes could be lost. The cancelled Feature stays on the Board.", done: "Remote branch deleted" },
};
type Action = keyof typeof actions;

function BranchAction({ action, data, entry, repo, onChanged }: RepositoryProps & { action: Action }) {
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [deleted, setDeleted] = useState(false);
  const name = entry.feature.branches?.[repo.project]?.branch;
  const removing = action === "delete";
  const { label, detail, done } = actions[action];
  const Icon = removing ? Trash2 : action === "pause" ? Pause : action === "resume" ? Play : null;

  async function apply() {
    setSaving(true);
    setError("");
    try {
      await changeTask(entry.feature.id, "branch", {
        action, project: repo.project, workspace: data.workspace, ...(removing && { confirm }),
      });
      setOpen(false);
      if (removing) setDeleted(true);
      toast.success(done);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setSaving(false); }
  }

  if (deleted) return <span className="text-xs text-muted-foreground" role="status">{done}</span>;
  return (
    <>
      <Button variant={removing ? "destructive" : "outline"} size="sm"
        onClick={() => { setOpen(true); setConfirm(""); setError(""); }}>
        {Icon && <Icon aria-hidden />}{label}
      </Button>
      <AlertDialog open={open} onOpenChange={next => { if (!saving) setOpen(next); }}>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto wrap-anywhere">
          <AlertDialogHeader>
            <AlertDialogTitle>{label}?</AlertDialogTitle>
            <AlertDialogDescription>{entry.feature.title} · {repo.project}</AlertDialogDescription>
          </AlertDialogHeader>
          <p className="text-sm">{detail}</p>
          {removing && <label className="grid gap-2 text-sm">Type the full branch name to confirm
            <code className="text-xs select-all">{name}</code>
            <Input aria-label="Full branch name" value={confirm} autoComplete="off" spellCheck={false}
              onChange={e => setConfirm(e.target.value)} />
          </label>}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={saving}>Cancel</AlertDialogCancel>
            <AlertDialogAction variant={removing ? "destructive" : "default"} onClick={() => void apply()}
              disabled={saving || (removing && (!name || confirm !== name))}>
              {saving ? "Working…" : label}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

export function BranchBadge({ data, entry, repo }: Pick<RepositoryProps, "data" | "entry" | "repo">) {
  const [label] = explanation({ data, entry, repo });
  const tone = ["landed", "landing"].includes(repo.stage) ? green :
    ["paused", "cancelled", "disabled"].includes(repo.stage) ? "bg-muted" : blue;
  return (
    <span className={cn("inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs font-medium", tone)}>
      {repo.stage === "landing" && <GitMerge aria-hidden className="size-3.5" />}
      {repo.stage === "paused" && <Pause aria-hidden className="size-3.5" />}{label}
    </span>
  );
}

function Repository(props: RepositoryProps) {
  const { data, repo, entry, onOpen } = props;
  const [expanded, setExpanded] = useState(false);
  const { feature } = entry;
  const branch = feature.branches?.[repo.project];
  const pull = branch?.verification?.pull;
  const [, detail] = explanation(props);
  const paused = repo.stage === "paused";
  const canPause = !["disabled", "cancelled", "landed", "landing", "no_changes"].includes(repo.stage);
  const warningPeers = feature.branch_warnings?.filter(w => w.project === repo.project) ?? [];
  return (
    <section className="grid min-w-0 gap-2 text-sm wrap-anywhere" aria-label={`Landing in ${repo.project}`}>
      {!props.compact && <div className="flex flex-wrap items-center justify-between gap-1">
        <span className="text-xs font-medium text-muted-foreground">{repo.project}</span>
        <BranchBadge {...props} />
      </div>}
      <p className="text-muted-foreground">{detail}{" "}
        {pull && /^https:\/\//i.test(pull) &&
          <a className="text-foreground underline underline-offset-2" href={pull} target="_blank" rel="noopener noreferrer">Open pull request</a>}
      </p>
      <div className="flex items-center gap-3 text-xs text-muted-foreground">
        <ProgressBar className="flex-1 [&>div:first-child]:bg-emerald-700 dark:[&>div:first-child]:bg-emerald-400"
          done={repo.merged} total={repo.total} label={`${feature.title} in ${repo.project}, Tasks on branch`} />
        <span className="tabular-nums">{repo.merged} of {repo.total} {repo.total === 1 ? "Task" : "Tasks"} on branch</span>
      </div>
      {warningPeers.map(warning => {
        const peer = data.features.find(e => e.feature.id === warning.feature)?.feature;
        return (
          <p key={warning.feature} className="flex items-start gap-1.5 text-xs font-medium text-amber-800 dark:text-amber-300">
            <TriangleAlert className="size-4 shrink-0" aria-hidden />
            <span>May conflict with{" "}
              <button type="button" className="underline underline-offset-2" title={warning.files.join(", ")}
                onClick={() => onOpen(warning.feature)}>{peer?.title || warning.feature}</button>
            </span>
          </p>
        );
      })}
      <div className="flex flex-wrap items-center gap-2 border-t pt-2">
        <Button size="sm" variant="ghost" className="-ml-2 mr-auto text-muted-foreground" aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}>
          <GitBranch aria-hidden />Branch<ChevronDown aria-hidden className={cn(expanded && "rotate-180")} />
        </Button>
        {repo.can_opt_out && <BranchAction {...props} action="opt-out" />}
        {canPause && <BranchAction {...props} key={repo.stage} action={paused ? "resume" : "pause"} />}
        {repo.stage === "cancelled" && branch?.branch && branch.landing !== "landed" &&
          <BranchAction {...props} key={branch.branch} action="delete" />}
      </div>
      {expanded && <BranchDetails {...props} />}
    </section>
  );
}

export function BranchProgress(props: ReportProps) {
  return props.entry.repositories?.map(repo => <Repository key={repo.project} repo={repo} {...props} />);
}

/** The drawer can open directly from the Board, a warning or a shared URL. */
export function FeatureLandingDetails({ id, onOpen, onChanged }: Open & { id: string; onChanged: () => void }) {
  const list = useCached<FeaturesData>("tasks-features:all", () => getFeatures({ archived: true }), { refreshInterval: 5000 });
  const entry = list.data?.features?.find(e => e.feature.id === id);
  if (!entry || !list.data) return null;
  return <BranchProgress data={list.data} entry={entry} onOpen={onOpen} onChanged={() => { void list.refresh(); onChanged(); }} />;
}
