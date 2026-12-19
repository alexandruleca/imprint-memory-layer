---
title: ADR 0504 — Atlas and Iris share a graph design setting
description: The Graph page starts with Atlas and remembers one choice of Atlas or Iris across Graph view and Star view in this browser.
---

- Status: Accepted
- Date: 2026-12-17
- Scope: the dashboard's [Graph page](../dashboard.md#graph)
- Amends: [ADR 0148](0148-the-graph-draws-itself-on-a-canvas-and-as-a-star-system.md) — the layout and presentation shared by the two views
- Related: [ADR 0199](0199-topics-form-a-map-of-their-own.md)

## Context

After trying the interactive designs, the user chose both Atlas and Iris, requested Atlas by default and asked to keep the graph responsive.
The graph already remembers which renderer the person chose, including on browsers where only the flat graph works.

## Decision

**Remember one design for both views, with Atlas as the default.**
The existing browser setting `imprint:graph:v2` holds `settings.design` alongside `settings.mode`.
Missing or unknown designs open Atlas.
Reset restores Atlas and keeps the view.

Atlas gives the overview up to seven project groups, with the most widely connected projects as candidates and the strongest link assigning each shared topic.
The topic map keeps its own groups.
Iris draws attention to the scope's focus or a prominent node chosen by connection count and size.
Both designs use the same graph response and force simulation.

## Rejected alternatives

The comparison also offered Trace.
The user selected Atlas and Iris, so only those two appear in settings.
The comparison's fixed sample groups would misrepresent other workspaces, so Atlas derives groups from the current scope.

## Consequences

Changing the design needs no extra graph request or data migration.
Atlas groups serve as visual filters and leave the stored relationships alone.
Nodes without a group remain visible in the full overview.
Star view loads the small Echo eye texture only when it has an Iris centre to draw.
A pause control and the system reduced-motion setting let the view stop drawing when idle.

## Invalidation conditions

If people need different designs in Graph view and Star view, revisit the shared browser preference.
If the overview starts providing authoritative project groups, use those in place of the local assignment.

## Validation

Playwright in headless Chromium on Linux exercised the default, group filtering, switching views, pausing, reloading, reset and a 360-pixel viewport against a production build with sample data.
On a 1440 × 900 viewport with 109 nodes and 171 connections, 20 wheel steps per design and view after layout produced no tasks of 50 ms or more at normal CPU speed.
With the CPU throttled fourfold, the same check recorded three such tasks across the four combinations, the longest 61 ms.
Graph view and paused Star view cleared no canvas frames during 1.2 seconds at rest in either run.
Star view used software WebGL.
Native macOS and Windows, physical phones and hardware WebGL remain unverified.
