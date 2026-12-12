import type { ArtifactDetail, ArtifactLinks, ArtifactOrigin, ArtifactShared } from "./api";

/** An answer to one of the person's link POSTs as the cached Artifact keeps
 * it (ADR 0412): each link without its address, no `created`, and the origin
 * only the GET carries. Links keep only the fields the GET gives them, so a
 * secret the answer may carry later stays out as well. */
export function withoutAddresses(answer: ArtifactLinks | ArtifactShared, origin: ArtifactOrigin | undefined): ArtifactDetail {
  const kept: ArtifactDetail & { created?: unknown } = {
    ...answer,
    links: answer.links.map((link) => ({
      link: link.link, version: link.version, number: link.number, host: link.host, expires_at: link.expires_at,
      created_at: link.created_at, created_by: link.created_by, views: link.views, ended: link.ended, live: link.live,
    })),
    origin,
  };
  delete kept.created;
  return kept;
}
