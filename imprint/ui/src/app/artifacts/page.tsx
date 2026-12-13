"use client";

import { Suspense, useCallback, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { PageHeader } from "@/components/split-page";
import { ArtifactLibraryView } from "@/components/artifacts/library";
import { ArtifactViewer } from "@/components/artifacts/viewer";
import { artifactHref } from "@/components/artifacts/artifact-card";

const DESCRIPTION = "What your agents made for you to look at: pages, documents, diagrams, mockups and code, each with every Version it had. They stay on this device and your paired devices, and open here in a sandbox.";

/** The library, or the Artifact the address names by `?id=&v=&workspace=`,
 * the form of an Artifact's links (ADR 0406). */
function Artifacts() {
  const params = useSearchParams();
  const router = useRouter();
  const id = params.get("id") ?? "";
  const version = params.get("v") ?? undefined;
  // A link names the workspace unless it is "default" (as `imprint/artifacts/view.py` writes them),
  // whichever workspace is active.
  const workspace = params.get("workspace") || "default";
  const [count, setCount] = useState<{ total?: number; updating: boolean }>({ updating: false });
  const onCount = useCallback((total: number | undefined, updating: boolean) => setCount({ total, updating }), []);
  const go = (href: string) => router.push(href);

  // An Artifact fills the page under its own controls; the library sits in the page's column with its header.
  if (id) {
    return (
      <ArtifactViewer key={`${workspace ?? ""}:${id}`} id={id} version={version} workspace={workspace}
        onOpenVersion={(v) => go(artifactHref(id, v, workspace))} onBack={() => go("/artifacts/")} />
    );
  }
  return (
    <div className="mx-auto max-w-[96rem] pb-10">
      <PageHeader title="Artifacts" count={count.total} description={DESCRIPTION} updating={count.updating} />
      <div className="px-4 sm:px-8"><ArtifactLibraryView onCount={onCount} /></div>
    </div>
  );
}

export default function ArtifactsPage() {
  // The static page has no address to read: the browser fills it in.
  return (
    <Suspense fallback={<div className="mx-auto max-w-[96rem]"><PageHeader title="Artifacts" description={DESCRIPTION} /></div>}>
      <Artifacts />
    </Suspense>
  );
}
