---
title: ADR 0429 — The website deploys by hand from main or dev, without waiting for CI
description: pages.yml can be started on main or dev at any time and publishes that branch's site with no CI run, test or Release in between; the github-pages environment admits main and dev only.
---

- Status: Amended
- Date: 2026-12-14
- Amended by: [ADR 0435](0435-the-website-deploy-checks-its-branch-before-it-joins-the-deploy-group.md) — a run on another branch is refused by a check job before any concurrency group, not by the build job's first step under a group of its own, and the build and deploy jobs move to `pages-publish.yml`
- Related: [ADR 0335](0335-releases-start-only-by-hand.md) (releases start only by hand), [ADR 0231](0231-the-website-asks-for-consent-with-volenti.md) (the website's consent banner), [Building](../building.md#website-deployment)

## Context

`pages.yml` builds `site/` and deploys it to GitHub Pages on three triggers: a push to `main` that touches `site/`, `docs/`, `README.md` or `BENCHMARK.md`, a completed Release on `main`, and `workflow_dispatch`.
The workflow itself never waits for CI, but the `github-pages` environment had one deployment branch, `main` (its branch policy, read with `gh api …/environments/github-pages/deployment-branch-policies` on 2026-12-14), so only `main` could publish.
`main` moves when a release is cut, after CI passed on the commit ([ADR 0335](0335-releases-start-only-by-hand.md)), so a site change on `dev` waited for both.
On 2026-12-14 the landing's new Artifacts section sat on `dev` while CI ran, and Alex asked to separate the website deploy from CI: "we should be able to deploy the website on a whim".

## Decision

`pages.yml` can be started by hand on `main` or `dev` at any time, `gh workflow run pages.yml --ref dev`, and builds and deploys that branch's `site/` with no CI run, test or Release in between.
The `github-pages` environment's deployment branches are `main` and `dev`.
A run started on another branch stops in its first step with the reason, before it builds; the environment would refuse its deploy anyway.
Such a run takes a concurrency group of its own, so it never cancels a deploy from `main` or `dev`, which share the group `pages`, where the newest run wins.
The push and Release triggers stay as they were, on `main` only.

## Rejected alternatives

- **Deploy on every push to `dev` that touches the site.** Alex asked to deploy when he chooses, not on every landing; `dev` takes several pushes a day from agents, and each would publish docs for work not yet released.
- **Allow any branch.** A task branch holds work nobody reviewed yet, and the environment's branch policy is the only gate on what reaches the public site; `main` and `dev` hold only landed work.
- **Keep deploying from `main` only, and fast-forward `main` for site changes.** `main` is the line every stable Release builds from ([ADR 0335](0335-releases-start-only-by-hand.md)); moving it for the site ties the site to `main`'s CI and release state, which is the coupling Alex asked to remove.

## Consequences

- No CI result gates a deploy, but its jobs run on bedrock's one trusted Linux runner like every job ([ADR 0112](0112-ci-runs-on-the-owners-machines.md), [ADR 0341](0341-bedrock-runs-one-ci-runner-per-lane.md)), so a deploy started while CI holds that runner waits in the queue: the first dispatch on 2026-12-14 queued behind two CI runs. Its build itself takes about a minute.
- A deploy from `dev` can describe features that no stable release has yet, while the download page still offers the latest stable release; whoever starts it decides that this is acceptable.
- The newest deploy wins (`concurrency: pages`): a later push to `main` that touches the site, or a stable Release, publishes `main`'s site over a `dev` deploy. Releases fast-forward `main` to `dev` first in practice, so this usually keeps the newer pages; when it does not, `dev`'s changes are gone from the site until it is deployed again.
- A site that fails to build publishes nothing: the build job fails before it uploads.

## Invalidation conditions

- If a deploy from `dev` publishes pages that mislead users about what a release does (for example support questions about unreleased features), then dispatch goes back to `main` only, or `dev` deploys go to a preview address instead.
- If GitHub Pages offers preview deployments beside production for this repository, then `dev` deploys move to a preview and production stays `main`'s.
- If deploys keep waiting long behind CI on bedrock's runner, then the deploy gets a lane of its own or a GitHub-hosted runner, which amends [ADR 0112](0112-ci-runs-on-the-owners-machines.md).
- If the site leaves GitHub Pages, then this record is superseded by the record of its new host.

## Validation

- `pages.yml` parses as YAML with the guard as the build job's first step; actionlint runs in CI's `workflows` job on the commit that lands it.
- The `github-pages` environment's branch policies were read before the change (`main` only) and after Alex allowed adding `dev` on 2026-12-14 (`dev`, `main`).
- The first dispatch from a task branch (run 49292957606) never ran: the `dev` dispatch that followed cancelled it through the shared group `pages`, which showed that a refused run could cancel a real deploy the same way and led to the group of its own above.
- With that group, a dispatch from the task branch (run 49294884324), started while the `dev` deploy waited, failed in its step "Deploy only main or dev" with the error naming ADR 0429, its deploy job skipped, and the `dev` deploy carried on.
- The first deploy from `dev` (run 49294612747, 2026-12-14) published: it waited 3 minutes for bedrock's runner while CI held it, built in 50 seconds and deployed in 30. The live site then served the new nav button, and a Playwright script clicking, hovering, tabbing and tapping it on https://imprintmcp.alexandruleca.com/ passed its 13 checks.
