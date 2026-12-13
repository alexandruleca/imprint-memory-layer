"use client";

import { useEffect, useMemo, useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { getArtifactText, type ArtifactDetail, type ArtifactVersion } from "@/lib/api";
import { lineDiff, withContext } from "@/lib/line-diff";
import { cn } from "@/lib/utils";

type Texts = { before: string | null; after: string | null } | { error: string };

function VersionSelect({ label, versions, value, onChange }: {
  label: string; versions: ArtifactVersion[]; value: string; onChange: (id: string) => void;
}) {
  const items = versions.map((v) => ({ value: v.id, label: `v${v.number}${v.note ? `: ${v.note}` : ""}` }));
  return (
    <Select items={items} value={value} onValueChange={(next) => next && onChange(next as string)}>
      <SelectTrigger aria-label={label} size="sm" className="w-56"><SelectValue /></SelectTrigger>
      <SelectContent>{items.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
    </Select>
  );
}

/** Two Versions of a file side by side as one list of lines: removed, added and
 * the unchanged lines around them. `pair` names the two the person picked;
 * without it, the shown Version and the one before it. */
export function CompareDialog({ artifact, shown, pair, workspace, onClose }: {
  artifact: ArtifactDetail; shown: ArtifactVersion; pair?: { before: string; after: string }; workspace?: string; onClose: () => void;
}) {
  const versions = artifact.versions.filter((v) => !v.pruned);
  const at = versions.findIndex((v) => v.id === shown.id);
  const kept = (id?: string) => (id && versions.some((v) => v.id === id) ? id : undefined);
  const [after, setAfter] = useState(kept(pair?.after) ?? (shown.pruned ? versions[0].id : shown.id));
  const [before, setBefore] = useState(kept(pair?.before) ?? versions[Math.min(Math.max(at, 0) + 1, versions.length - 1)].id);
  const older = versions.find((v) => v.id === before)!;
  const newer = versions.find((v) => v.id === after)!;
  const paths = useMemo(() => [...new Set([...newer.files, ...older.files].map((f) => f.path))], [older, newer]);
  const [path, setPath] = useState(newer.entry);
  const file = paths.includes(path) ? path : newer.entry;
  const [texts, setTexts] = useState<Texts | null>(null);

  // Versions never change, so their ids and whether they hold the file say
  // what to read: fetching the detail again leaves the diff and its scroll.
  const olderHas = older.files.some((f) => f.path === file);
  const newerHas = newer.files.some((f) => f.path === file);
  useEffect(() => {
    let live = true;
    const read = (version: string, has: boolean) => (has ? getArtifactText(artifact.id, version, file, workspace) : Promise.resolve(""));
    const timer = setTimeout(() => setTexts(null), 0);
    Promise.all([read(older.id, olderHas), read(newer.id, newerHas)])
      .then(([b, a]) => { if (live) setTexts({ before: b, after: a }); })
      .catch((e) => { if (live) setTexts({ error: e instanceof Error ? e.message : String(e) }); });
    return () => { live = false; clearTimeout(timer); };
  }, [artifact.id, older.id, newer.id, olderHas, newerHas, file, workspace]);

  const diff = texts && !("error" in texts) && texts.before !== null && texts.after !== null ? lineDiff(texts.before, texts.after) : null;
  const rows = diff ? withContext(diff) : [];
  const changes = diff ? diff.filter((line) => line.kind !== "same").length : 0;
  const fileItems = paths.map((p) => ({ value: p, label: p }));

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="flex max-h-[90dvh] flex-col sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>Compare Versions of {artifact.title}</DialogTitle>
          <DialogDescription>Lines removed from the earlier Version are red, lines added in the later one green.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <VersionSelect label="Earlier Version" versions={versions} value={before} onChange={setBefore} />
          <span className="text-muted-foreground">to</span>
          <VersionSelect label="Later Version" versions={versions} value={after} onChange={setAfter} />
          {paths.length > 1 && (
            <Select items={fileItems} value={file} onValueChange={(next) => next && setPath(next as string)}>
              <SelectTrigger aria-label="File" size="sm" className="w-48"><SelectValue /></SelectTrigger>
              <SelectContent>{fileItems.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
            </Select>
          )}
          {diff && <span className="ml-auto text-xs text-muted-foreground" role="status">{changes ? `${changes} changed ${changes === 1 ? "line" : "lines"}` : "No differences"}</span>}
        </div>
        <div className="min-h-0 flex-1 overflow-auto rounded-lg border border-border bg-muted/30">
          {!texts && <Skeleton className="m-3 h-40" />}
          {texts && "error" in texts && <p role="alert" className="p-3 text-sm text-destructive">Could not read the file: {texts.error}</p>}
          {texts && !("error" in texts) && (texts.before === null || texts.after === null) && (
            <p className="p-3 text-sm text-muted-foreground">{file} is not text, so it cannot be compared line by line. Open each Version to compare them.</p>
          )}
          {texts && !("error" in texts) && texts.before !== null && texts.after !== null && !diff && (
            <p className="p-3 text-sm text-muted-foreground">These Versions of {file} are too different to compare line by line.</p>
          )}
          {diff && (
            <table className="w-full border-collapse font-mono text-xs" aria-label={`Changes to ${file}`}>
              <tbody>
                {rows.map((row, index) => row.kind === "gap" ? (
                  <tr key={index} className="bg-muted/60 text-muted-foreground">
                    <td colSpan={3} className="px-3 py-1 text-center">{row.count} unchanged {row.count === 1 ? "line" : "lines"}</td>
                  </tr>
                ) : (
                  <tr key={index} data-change={row.kind}
                    className={cn(row.kind === "added" && "bg-emerald-500/15", row.kind === "removed" && "bg-red-500/15")}>
                    <td className="w-12 px-2 text-right align-top text-muted-foreground select-none">{row.before ?? ""}</td>
                    <td className="w-12 px-2 text-right align-top text-muted-foreground select-none">{row.after ?? ""}</td>
                    <td className="px-2 whitespace-pre-wrap break-all">
                      <span className="sr-only">{row.kind === "added" ? "Added: " : row.kind === "removed" ? "Removed: " : ""}</span>
                      <span aria-hidden className="mr-2 select-none text-muted-foreground">{row.kind === "added" ? "+" : row.kind === "removed" ? "−" : " "}</span>
                      {row.text}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
