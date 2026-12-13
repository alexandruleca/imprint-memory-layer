"use client";

import Link from "next/link";
import { ArtifactCardLink } from "@/components/artifacts/artifact-card";
import { useNow } from "@/components/timestamp";
import { getArtifacts } from "@/lib/api";
import { useCached } from "@/lib/use-cached";

/** Home's row of the four newest Artifacts; nothing while there are none. */
export function ArtifactsRow() {
  const list = useCached("artifacts:home", () => getArtifacts(), { revalidateOnDataChange: true, workspaceOf: (d) => d.workspace || null });
  const now = useNow();
  const cards = Array.isArray(list.data?.artifacts) ? list.data.artifacts : [];
  if (!cards.length) return null;
  const newest = [...cards].sort((a, b) => b.updated_at - a.updated_at).slice(0, 4);
  return (
    <section aria-labelledby="home-artifacts-heading" className="space-y-3" data-tour="home-artifacts">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="home-artifacts-heading" className="text-sm font-medium text-muted-foreground">Newest Artifacts</h2>
        <Link href="/artifacts/" className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
          All {list.data?.total ?? cards.length}
        </Link>
      </div>
      <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {newest.map((card) => (
          <li key={card.id} className="flex"><ArtifactCardLink card={card} now={now} workspace={list.data?.workspace} className="w-full" /></li>
        ))}
      </ul>
    </section>
  );
}
