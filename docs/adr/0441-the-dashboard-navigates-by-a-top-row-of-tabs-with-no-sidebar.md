---
title: ADR 0441 — The dashboard navigates by a top row of tabs, with no sidebar
description: A top row holds Home, the tabs Imprint, Forge and Artifacts, an Echo button and a gear, and a second row lists the pages beside the open one, the Agents page's tabs among them; this replaces the sidebar in both dashboards and at every width.
---

- Status: Accepted
- Date: 2026-12-15
- Amends:
  - [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) — its five umbrellas as the groups of the dashboard's navigation: Artifacts is a tab of its own, and Mesh and Core are not named there
  - [ADR 0217](0217-the-simple-dashboard-lists-the-board-as-tasks.md) — the simple dashboard's page titled and listed as Tasks: its tabs are listed and titled by their own names
  - [ADR 0182](0182-the-dashboard-has-a-simple-and-an-advanced-form.md) — the simple dashboard's page list: it is grouped by tab, and Voice keeps its name there instead of Echo
  - [ADR 0025](0025-desktop-owned-background-service.md) — Quit in the sidebar: it is in the gear menu
- Related: [ADR 0183](0183-each-page-has-a-short-tutorial-that-can-be-skipped.md) (the tutorials, whose steps point at the navigation), [ADR 0232](0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md) (the Agents window), [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) and [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md) (the Agents page's tabs), [ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md) (the Mend tab), [ADR 0039](0039-shadcn-overlays-and-desktop-drag-handles.md) (the desktop window's drag handles), [dashboard](../dashboard.md#layout)

## Context

The dashboard listed every page in a sidebar 224 px wide, 19 of them in the advanced dashboard, grouped since v0.77.0 under the five umbrellas of [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md).
The Agents page had six tabs of its own under its title, so its parts were a third level of navigation.

On 2026-12-15 Alex asked for "a separation on the top row, like tabs", that switches between Imprint, Forge and Artifacts instead of having every page in the sidebar (Task T-0kfzm).
Three variants were built on the real dashboard with mocked data (branch `proto/top-tabs`) and compared as screenshots on twelve screens, in light and dark, on a phone and in the simple dashboard.

Where the Board's columns start from the top of a 1440×900 window, in those prototypes:

| Layout | Board columns start at | Width the navigation takes from the page |
| --- | --- | --- |
| The sidebar | 448 px | 224 px |
| A, umbrella tabs and a sidebar | 448 px | 208 px |
| B, three spaces and a sidebar | 400 px | 208 px, none on Artifacts |
| C, two rows and no sidebar | 440 px | none |

## Decision

Alex chose on 2026-12-15 from the three variants: C's layout, with B's names and Echo button.

**The top row** is the same on every page.
The logo is Home.
Three tabs follow: **Imprint**, **Forge** and **Artifacts**.
On the right, beside the controls that were there, an **Echo** button opens a box to ask a question and the pages Chat, Voice, Reminders and Recordings; a gear opens Settings, Devices and sync, Queue and Commands, and holds the installed version and, in the desktop app, **Quit Istaryo**.

**The second row** lists the open page and its siblings: the pages of the same tab, or of Echo or the gear, whose button then shows as current.
There is no sidebar in either dashboard or at any width.
Artifacts is one page and has no second row.
Home's lists the daily pages, under "Jump to".

**The Agents page's tabs are Forge's pages.**
Live, Needs you with its count, Board, Features, History and Mend stand in the second row with Skills, in place of the tabs under the page's title.
Their addresses (`/agents/#board`) stay.
The page's title is the open tab's name, and going back in the browser returns to the tab before.

**A tab reopens the page last used there**, remembered per browser.
A page the dashboard in use does not list is not reopened; the tab then opens its first page.

**The simple dashboard has the same rows** with its plain names and shorter list.
Its page for talking to Echo is called **Voice** there too, since the Echo button would otherwise hold a page called Echo.

**On a phone** one button at the start of the second row holds the areas, and the open page's siblings scroll beside it: the open one is brought into view, and a fading edge with an arrow says where more follow.

**The desktop app's Agents window** has the top row's controls without Home, the tabs, Echo and the gear, and a second row with the Agents page's tabs alone.
It keeps that row on every page a link there leads to, so the tabs are the way back.
In both windows the top row keeps an empty stretch at least 44 px wide to drag the window by, however many notices it shows.

**One table lists the pages** (`imprint/ui/src/lib/pages.ts`), each with its names, its area and its icon, and one line adds a page.
Every row, menu and list of pages is read from it.

The umbrellas of ADR 0430 stay what groups the features in the documentation and on the website.

## Rejected alternatives

The measurements are those in *Context*.

- **A: a tab for each umbrella (Imprint, Echo, Forge and Mesh) with the umbrella's pages in a sidebar.**
  The smallest change, but it gains the Board no height, and Forge and Mesh have two pages each, so a 208 px column holds two links.
  The Agents page keeps its third level of tabs.
  On a phone a tab row and a rail of icons both take room from the content.
- **B: three spaces (Imprint, Forge and Artifacts), each with a sidebar.**
  It starts the Board's columns highest, at 400 px, because the sidebar holds the Agents page's tabs.
  It still takes a column's width from every page but Artifacts, and keeps the rail of icons on a phone.
  Its names, its Echo button and its gear menu are in the decision.
- **C as it was drawn, with a tab for each umbrella.**
  Its four tabs are Imprint, Echo, Forge and Mesh, where Alex had asked for Imprint, Forge and Artifacts.
  Echo became the button, and Devices and sync joined Settings behind the gear, as in B.

## Consequences

- The Board and the Graph get the window's whole width. Pages with a maximum width, such as Search and Live, gain margins only.
- A page of another area is usually two clicks away, where the sidebar took one: its tab, then the page. Remembering the last page and Home's row make the common ones one click. Settings is two clicks from everywhere.
- The dashboard names its areas Imprint, Forge, Artifacts and Echo, and the documentation names five umbrellas. Someone who looks for "Mesh" or "Core" in the dashboard finds Artifacts and the gear.
- "Agents" and "Tasks" are no longer names in the navigation; the desktop app's tray and floating button still say **Open Agents**. "Sync" is listed and titled "Devices and sync".
- The top row holds more than before, so below 1400 px wide its controls shorten to icons, and on a phone the workspace's name is in its menu and label only.
- Browsers that had seen the welcome tutorial see it once more if tutorials start by themselves, because it points at the new rows (ADR 0183).
- The switch that turns the Board off (Task T-v6ck7) is not part of this change; it can filter the one table.

## Invalidation conditions

- If an area grows to more pages than its row shows at 1280 px wide, then that area's pages are grouped again, or the row gives way to a list for that area.
- If Artifacts, Echo or the gear gains or loses pages so that Devices and sync belongs with Artifacts again, then the areas are decided again.
- If people using the dashboard report that they cannot find Settings, Devices or Queue behind the gear, then those get a place in the top row.
- If the umbrellas of ADR 0430 change, then the tabs' names are weighed again.

## Validation

- Playwright, Chromium on Linux (WSL), against mocked API answers: the whole dashboard suite, 642 tests passed on 2026-12-16 and 12 that write the website's screenshots skipped.
  `navigation.spec.ts` is new and covers:
  - every page in one area and each row's links in both dashboards, the page a tab reopens, going back between the Agents page's tabs and each opening at its top, the Agents window's way back from another page, and a question from the Echo button;
  - the menus closing on Escape, the marked current page, and the phone's row with its open page in view and its edge arrows;
  - the top row fitting a 360 px phone, and the desktop window at 800, 1024, 1280 and 1400 px with a running job, an update and Hey Echo showing, its drag handle on Artifacts included.
- The Board's columns also start at 440 px from the top at 1440×900 in the built dashboard, read from its screenshot.
- Screenshots of Home, Search, Board, Artifacts, Chat and Settings at 1440 and 390 px wide, light and dark, were looked at.
- Not run: the desktop app itself (its window and its drag handles were checked only with its interface replaced by a double in the browser), Windows and macOS browsers, a screen reader, and a touch device.
