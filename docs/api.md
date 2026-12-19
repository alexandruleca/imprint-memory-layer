---
title: HTTP API
description: Reference for the Istaryo dashboard HTTP API, with a downloadable Postman collection and auto-generated OpenAPI schema.
---

Project association review:

- `GET /api/projects/associations?source=…&project=…&limit=200` returns the explicit
  workspace, known projects, canonical sources and versioned evidence for
  suggested/accepted/rejected links. Optional source and primary-project filters
  narrow the review; `limit` is 1–1,000.
- `POST /api/projects/associations` accepts `{workspace, source, project, target,
  status}` with an explicit review workspace and status `accepted` or `rejected`.
  `project` is the canonical primary owner, including an empty string for legacy
  unassigned sources. Decisions share the ingestion lock and update related
  retrieval membership without changing IDs or duplicating points.
- `POST /api/commands/associate-projects` queues a scan of existing snapshots.
  Optional `{model: true}` uses the installed local helper for section analysis;
  it never sends content to a remote provider or downloads a model. Follow the
  ordinary queue status/log endpoints for completion or errors.

`GET /api/sources` now includes optional canonical `project` and `linked` fields
on entries. Linked sources can be read through the related project; readers
return the canonical owner. Destructive operations still target primary owners.
See [project organization](workspaces.md#associate-one-source-with-several-projects).

Experimental voice routes are documented in [Echo voice companion](live-voice.md):
`GET /api/voice/status`, `POST /api/voice/sessions`, `WS /api/voice/stream`,
`GET /api/voice/conversation`, `POST /api/voice/conversation/end` and
`POST /api/voice/warm` (same-origin, empty body), which the window sends when it
opens, so that a connection whose model is asleep starts loading it.
Voice requires exact same-origin loopback access and a one-use session capability;
the native speech listener is private to the API. The capability pins the
workspace, the reasoning `engine` (`chat` or `lfm`) and the voice of the
`voice.avatar` look current when the session was created. The stream's `ready`
event reports that `voice` and its `effect` (`robot` for Echo, otherwise
`null`), which the dashboard applies to reply audio. A different look or engine
takes a new session. A `turn` may carry `"wake": true` (a conversation "Hey Echo"
started); a whole utterance like "stop" then ends it with an `end` event instead
of an answer.

The conversation belongs to the API, not to the socket
([ADR 0145](adr/0145-a-request-runs-until-it-is-answered-or-explicitly-stopped.md)): a closed socket detaches it and its reply
goes on, text kept and audio skipped. The next session attaches to it; `ready`
then carries `resumed`, `busy`, `last_id` (the next `turn` id must be greater)
and `turns` (recent turns: `id`, `user`, `answer`, `state` of `queued`,
`running`, `done`, `cancelled` or `failed`, `detail`, `error`, and `away` when it
finished with no socket). A session for another engine or look carries the
conversation on with it; one for another workspace starts a new conversation,
after the reply in progress if one runs (a second `ready`).
A `turn` sent during a reply waits: `queued` (`position`), later `start`. A spoken
`turn` may carry `"overlap": true` (speech began while Echo's audio played); after
transcription it can come back `ignored` (`reason`: `unheard` for noise, `echo` for
Echo's own words) or, said alone as "stop" or "cancel", stop the reply and what
waits (`cancelled` for each, then `stopped`). `{"type": "cancel"}` stops the reply
and every waiting turn; with an `id`, only that turn. `{"type": "replay", "id", "of"}`
reads finished turn `of` aloud again. `{"type": "end"}` ends and forgets the
conversation and closes the socket. A completed reply is kept without the client's
`played` acknowledgement, which is accepted and ignored. `GET /api/voice/conversation`
returns `{"conversation": null}` or the conversation's `attached`, `busy`,
`engine`, `workspace`, `voice`, `last_id`, `turns`, `chat` and `saving`, without
starting the worker; `POST /api/voice/conversation/end` (same-origin, empty body)
ends one no socket holds and answers `409` while one does. The API forgets a
conversation 30 minutes after its socket left with nothing running.

While `voice.save_conversations` is on, each answered exchange is also written to
Chat history as a chat of `kind` `voice`, numbered as Chat stores messages, with
its running summary ([ADR 0146](adr/0146-echo-saves-its-conversations-in-chat-history-and-carries-chats-on.md)).
`ready` and the conversation report `saving` (whether this conversation is
saved). `POST /api/voice/sessions` takes an optional `chat` (a Chat history
session id, at most 64 characters) to carry that chat on: its messages and
summary become the conversation's, `ready.chat` is `{"id", "title"}` and
`ready.turns` holds its last exchanges with ids below zero, so `last_id` stays
the client's own. An unknown chat answers `404`; another chat takes over an
idle conversation at once and a busy one after its reply.

The desktop app's "Hey Echo" listener ([ADR 0137](adr/0137-echo-wakes-on-hey-echo-from-a-hidden-desktop-listener.md))
uses `GET /api/voice/wake/status` (whether the pinned `tiny.en` model is
installed, its download progress, whether a listener is connected, and
`idle_seconds`), `POST /api/voice/wake/setup` and `POST /api/voice/wake/setup/cancel`
(the model download, only on the user's Turn on; same-origin, empty body),
`POST /api/voice/wake/sessions` (a one-use 30 s capability, body `{"battery": bool}`,
`409` until the model is installed) and `WS /api/voice/wake/stream`. After the
capability, the socket answers `{"type": "ready"}` once its worker has loaded;
`{"type": "probe", "id", "audio", "quiet"}` (a base64 16 kHz mono PCM16 WAV of at
most 2.5 s, ids increasing) gets `{"type": "probe", "id", "wake": bool}`, with
`"skipped": true` when the per-minute CPU budget is spent;
`{"type": "utterance", "id", "audio"}` (at most 30 s) is accepted only for a probe
that woke, within 35 s, and gets `{"type": "question", "id", "text"}`;
`{"type": "power", "battery": bool}` halves or restores the budget. One listener
connects at a time; audio is never written and no transcript of a probe that
did not wake is returned.

The Istaryo container runs a FastAPI server on port **8420**. Everything the
built-in dashboard does — search, ingest, retag, graph walks, sync, chat — is
available over local HTTP for clients on the same machine: a backend service pushing
data, a CI job retagging after a merge, your own UI, or a quick `curl` to see
what's in memory.

:::note
The dashboard API supports loopback access.
It validates the connection address and Host, and refuses every request that carries an Origin other than the dashboard's own, `http://` followed by the Host the request was sent to: such a request, which includes every browser request with a method other than GET or HEAD from a page on another port of this machine, gets 403 and no CORS grant ([ADR 0355](adr/0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)).
It also refuses, on every route and with or without an Origin, every request a browser marks with a `Sec-Fetch-Site` other than `same-origin` or `none`, such as `cross-site` or `same-site` ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)).
Three requests from another site pass: those from a development origin the launcher names, the browser extension's requests to the capture API under `/api/browser/`, which name the extension and which its own checks judge, and a link that opens one of the dashboard's pages (never an address under `/api/`).
Clients that are not browsers, such as the CLI and `curl`, send no `Sec-Fetch-Site` and are judged by the other checks.
No GET route changes state or exports data: the export download, the WSL probe and the Dispatcher's client check are POSTs. Two GETs still run a client's program when their hourly answer has expired: `/api/tasks/dispatch` (the clients' check) and `/api/agents/hosted/models`.
A dashboard development server's origin is accepted only when the API is started with `--dev --dev-origin <origin>` ([building](building.md#dashboard-development)).
Every response, refusals included, carries `Content-Security-Policy: frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN`, so only a page of the dashboard's own origin may show it in a frame ([ADR 0359](adr/0359-no-page-of-another-origin-may-frame-the-dashboard.md)).
There is no authenticated remote dashboard mode.
Routes that act for the person also require the per-launch `X-Imprint-Dashboard` secret that only the desktop app or `istaryo ui open` holds and hands to the page out-of-band ([ADR 0320](adr/0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)): prompt answers, hosted session start/stop/messages, remote answer/message/stop, every Board write, core memory and Organize decisions, skill changes, pairing and sync, settings other than `desktop.*`, updates, the person's messages to running sessions, and queued commands, new or retried, that change settings, pairing or sync, wipe, migrate or switch workspaces, change WSL profiles or connect clients ([ADR 0344](adr/0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md)), the export download ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)), approving or declining an agent's `use_workspace` request and adding, removing or restoring a workspace's roots ([ADR 0386](adr/0386-an-agents-use-workspace-for-an-unapproved-folder-waits-for-the-person.md)); read-only routes need no secret.
The desktop app re-attaches the fragment on reload so those writes keep working there; a browser tab that lost it stays readable and says how to reopen ([ADR 0330](adr/0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md)). The WIP `/api/browser/*` router additionally admits an explicitly paired Chrome extension with workspace-bound credentials; it does not change general dashboard access. The supported launcher disables proxy-header interpretation. Container mode explicitly permits NAT peers and relies on host ports published on `127.0.0.1` plus a trusted container network. Host/Origin headers can be forged by a remote HTTP client, so they do not replace network isolation. TLS alone does not add authentication.
:::

## Get started

<div class="grid gap-3 md:grid-cols-2 not-content" style="margin:1.25rem 0">
  <a href="/postman/imprint-api.postman_collection.json" download class="block rounded-lg border border-[color:var(--sl-color-gray-5)] bg-[color:var(--sl-color-gray-6)] p-4 hover:border-[color:var(--sl-color-accent)] transition">
    <div class="text-xs uppercase tracking-widest opacity-70">Postman</div>
    <div class="mt-1 font-semibold">Download collection →</div>
    <div class="mt-1 text-sm opacity-80">Import into Postman, Insomnia, or Bruno. Covers every endpoint below with example bodies and a <code>{{base_url}}</code> variable preset.</div>
  </a>
  <a href="http://localhost:8420/openapi.json" class="block rounded-lg border border-[color:var(--sl-color-gray-5)] bg-[color:var(--sl-color-gray-6)] p-4 hover:border-[color:var(--sl-color-accent)] transition">
    <div class="text-xs uppercase tracking-widest opacity-70">OpenAPI</div>
    <div class="mt-1 font-semibold">Live schema at <code>/openapi.json</code> →</div>
    <div class="mt-1 text-sm opacity-80">Auto-generated by FastAPI on every boot. Import into any OpenAPI-aware tool, or open <code>/docs</code> for interactive Swagger UI.</div>
  </a>
</div>

### Quick tour

```bash
# 1. Confirm the server is up
curl -s http://localhost:8420/api/version

# 2. Search the corpus
curl -s "http://localhost:8420/api/search?q=chunking+system&limit=5"

# 3. Enqueue an ingest job — returns {job_id, position, merged}
curl -s -X POST http://localhost:8420/api/commands/ingest \
  -H "Content-Type: application/json" \
  -d '{"args": ["/workspace"], "project": "my-project"}'

# 4. Tail job output live (Server-Sent Events)
curl -N http://localhost:8420/api/jobs/<job_id>/stream
```

In Docker, publish `127.0.0.1:8420:8420` and use the same local URL. Arbitrary remote Host/Origin values are rejected.

## Endpoint reference

Endpoints are grouped by responsibility. The Postman collection mirrors this
structure folder-for-folder so you can scan the reference and the collection
side by side.

### Overview & stats

Dashboard statistics, summary, overview and graph requests against a collection with a mismatched embedding profile, or nonempty unversioned embeddings, return HTTP **409** with `{"error": "embedding_profile_conflict", "collection": "memories", "detail": "…"}`. The detail explains how to rebuild explicitly; the stored collection is preserved. `/api/ping` can still return 200 because the API itself is healthy. Workspace creation and switching remain available so the dashboard can recover in a fresh workspace. See [rebuilding an index](embeddings.md#rebuild-for-a-different-embedding-profile), [ADR 0010](adr/0010-qwen-defaults-and-explicit-reindex.md) and [ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/version` | Version of this installation's istaryo CLI (`bin/imprint` beside the package, else PATH); `unknown` when it can't be run. |
| GET | `/api/update` | Latest release, `update_available`, how this installation updates (`method`, or `unsupported` with the reason), plus `running`, `failed` (the updater exited with an error; a successful exit hands over to the installer or the server restart) and the updater `log` tail. The release check is cached for six hours; `?refresh=true` repeats it. |
| POST | `/api/update` | Start `imprint update -y` (the same binary as `istaryo`) detached; it restarts this server once the release is installed. 400 when this installation cannot update or is current, 409 while an update or job is running. |
| POST | `/api/restart` | Finish in-flight requests and exit with status 75; the desktop app or `istaryo ui` that started the server starts it again with the installed code (`istaryo ui restart` uses this, [ADR 0050](./adr/0050-registered-dashboard-server-and-supervised-restart.md)). 409 when the app is not served by Istaryo's launcher. |
| GET | `/api/stats` | Aggregate counts per project, type, and language. |
| GET | `/api/dashboard` | The Home summary of the active workspace from its snapshot: totals, real counts of projects, sources, topics and languages, their largest groups, memories per month, memories in the last 7 days, the tagging backlog and recently added sources, with `workspace`, `built_at`, `age`, `stale` and `refreshing`. A stale snapshot is answered at once while a newer one is built; `?fresh=1` waits for an up-to-date one ([ADR 0152](adr/0152-dashboard-summaries-are-served-stale-while-they-refresh.md)). |
| GET | `/api/projects` | Every project of the active workspace, largest first, as `{name, count, color}` (a source linked to several projects counts in each), and the workspace's `total`. What the dashboard's project rails, filters and pickers read: one facet, plus one exact count per project with linked sources, so it stays cheap while the workspace is written. Cached until the next write. |
| GET | `/api/overview` | Bubble-chart overview: each project's types, top domains and languages, plus global facets. Repeat `?type=` for multi-filter. Three facets per project, so pages that only need names and counts read `/api/projects`. |
| GET | `/api/timeline` | Recent activity feed. `?project=`, `?limit=`. |
| GET | `/api/cross-project` | Project-to-project similarity matrix. |

### Search & retrieval

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/search` | Hybrid search. Filters: `q` (1–4,000 chars), `project`, `type`, `limit` (1–50), `mode` (`hybrid`/`semantic`). Returns `nodes` and `notes`: when the query cannot be embedded, hybrid search returns exact-term matches with a `Semantic channel unavailable` note, and semantic search without the downloaded model answers 503 ([ADR 0356](adr/0356-hybrid-search-ranks-the-lexical-channel-alone-when-the-query-cannot-be-embedded.md), [ADR 0357](adr/0357-read-tools-never-download-the-embedding-model.md)). |
| GET | `/api/neighbors` | KNN over embeddings. `?id=<memory_id>&k=10`. |
| GET | `/api/memory/{id}` | Full payload for a single memory. |
| GET | `/api/nodes` | Graph node list (positions + clusters) for visualization. |

```bash
# Search only decisions in one project
curl -s "http://localhost:8420/api/search?q=chunking&project=imprint&type=decision&limit=10"
```

### Sources

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/sources` | Indexed sources with chunk counts, most chunks first, up to `?limit=` (default 100; the dashboard asks for every one). `?project=` narrows to one project and its linked sources. Each entry has a conversation's `title` (its first question), the canonical `project` (null without a snapshot or with several owners), `linked`, the snapshot's `kind` (`conversation`, `text`, `extracted`, `url`, `inline`; `""` without one) and `updated`, its snapshot time (0 without one). See [ADR 0139](adr/0139-projects-and-sources-browse-in-paged-tabs.md). |
| GET | `/api/sources/read` | A source's full redacted snapshot in readable blocks: a conversation's events, or a file cut where its chunks end. `?source=&project=&topic=`; each block lists the chunks covering it and is marked `match` where one carries `topic`. 404 when the source has no snapshot; 409 when `project` is needed. See [ADR 0094](adr/0094-the-dashboard-reads-whole-sources-from-their-snapshots.md). |
| GET | `/api/sources/summary/{source_key}` | Summary metadata for one source. |
| GET | `/api/source/{source_key}` | Chunks + tags + neighbors for one source. |

### Projects & topics

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/project/{name}` | Counts by type, domain, language and topic for one project. |
| POST | `/api/projects/move` | Preview, or apply, moving a project's memories (`sources: [keys]`, or all of them) to `target`. Apply needs `apply: true` and the `workspace` the preview returned. See [ADR 0036](adr/0036-move-memories-between-projects.md). |
| GET | `/api/topics` | One page of topics with their counts and top projects. `?q=` keeps names containing it (any case), `sort=count\|name`, `offset`, `limit` (1–500, default 100); the response adds `matched`, `topic_count`, `offset`, `limit`, `sort` and `q` ([ADR 0150](adr/0150-topics-page-on-the-server-and-workspace-copies-are-previewed.md)). |
| GET | `/api/topic/{name}` | Every memory tagged with one topic, grouped by the source it came from (titled, largest group first), its projects and `source_count`. `?project=` limits it to one project; `limit` (1–200) and `offset` return one page of sources, and `q` keeps sources whose key or title contains it ([ADR 0150](adr/0150-topics-page-on-the-server-and-workspace-copies-are-previewed.md)). |
| POST | `/api/migrate/preview` | What copying or moving `values` (1–200 names) of one `mode` (`project`, `topic` or `source`) from workspace `from` to `to` takes: per value and in all (`total`, each memory once), its sources and projects, and how many the target already holds (`existing`). Changes nothing; the `migrate` command applies ([ADR 0150](adr/0150-topics-page-on-the-server-and-workspace-copies-are-previewed.md)). |
| GET | `/api/graph` | Graph walk. `?scope=root\|project:X\|topic:X\|source:X\|chunk:X&depth=1..3`. Returns `nodes`, `edges`, `center` and `more` (kinds listed only up to their cap); cached until the workspace's data changes ([ADR 0148](adr/0148-the-graph-draws-itself-on-a-canvas-and-as-a-star-system.md)). `&lens=topics` draws the root as topics alone (60/80/100 by depth) joined by `related` edges (`weight` 1–10, `strength` 0–1, `count` of memories carrying both); each topic has `hub`, `group` (its hub's id) and `projects` (top three), and the response carries `lens`. A topic scope also links its eight most related topics ([ADR 0199](adr/0199-topics-form-a-map-of-their-own.md)). Topic counts and filters take every spelling of a topic under one name ([ADR 0198](adr/0198-every-spelling-of-a-topic-counts-under-one-name.md)). The dashboard's `search:X` scope is built from `/api/search` in the browser. |

### Core memories, Organize and recordings

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/core` | Every core memory, guidelines and records, each with its `tier` (`guideline` or `record`), `amends` (the guideline a proposed rewrite replaces, or empty) and `covers` (the records a guideline generalises); `budget` and `used` are the session's estimated tokens and those the guidelines for every project take ([ADR 0129](adr/0129-core-memories-are-user-approved-and-start-every-session.md), [ADR 0143](adr/0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md)). |
| POST | `/api/core` | A guideline the user wrote: `{text, kind, scope, covers?}`, active at once; `covers` lists the records it was made from. |
| PATCH | `/api/core/{id}` | Edit `text`, `kind` or `scope`, or set `state` to `active` (approve, restore) or `retired`. `state: "proposed"` returns a guideline an agent or Organize proposed to the proposals, unapproved (an undo); one the user wrote is refused with 400 ([ADR 0136](adr/0136-review-pages-use-paged-tabs-and-decisions-reopen.md)), and so is any record. Approving a rewrite retires the guideline it amends, and undoing that approval restores it. `updated_at`, the version the change was decided on (the core memory's `updated_at` as `GET /api/core` gave it), makes the change apply only to that version: once the core memory has changed, nothing is written and the answer is 409 `{error, code: "changed", memory}` with the version held now, for a new decision ([ADR 0382](adr/0382-a-review-decision-applies-only-to-the-version-the-person-was-shown.md)). The dashboard sends it with every approval and restore; a number is required, 400 otherwise. |
| POST | `/api/core/{id}/resolve` | Settle a newer record's `conflicts` with older records: `{keep: "newer"}` retires the older ones, `"older"` retires this one, `"both"` dismisses them, and `"open"` undoes a settlement, restoring what it retired. Returns `{changed: [...]}` ([ADR 0144](adr/0144-newer-core-memories-that-contradict-older-ones-wait-for-the-user.md)). A rewrite that contradicts an approved guideline is settled by approving or rejecting it. |
| GET | `/api/organize` | Project profiles, placement proposals (moved automatically ones as `auto`; a conversation's carries its first question as `title`), the last organize run and `background` (`organize.background`, `organize.auto_move`, the last background pass) ([ADR 0130](adr/0130-reorganization-is-proposed-by-a-background-job-and-reviewed.md)). The job itself is `POST /api/commands/organize` (`{no_model: true}` to skip the local model). |
| POST | `/api/organize/decide` | `{workspace, items: [{origin, source, updated_at?}], accept}`: move (a placement rule) or keep proposals. Returns `{decided, failed: [{origin, source, error, code?}]}`. An item with `updated_at`, the proposal's version as `GET /api/organize` gave it, is decided only while the proposal is still that version; otherwise it is in `failed` with `code: "changed"` and stays pending ([ADR 0382](adr/0382-a-review-decision-applies-only-to-the-version-the-person-was-shown.md)). The dashboard sends it with every move. |
| POST | `/api/organize/undo` | `{workspace, items: [{origin, source}]}`: move sources Organize moved by itself back, and keep them there ([ADR 0133](adr/0133-strong-placements-apply-by-themselves.md)). |
| POST | `/api/organize/reopen` | `{workspace, items: [{origin, source}]}`: return moved (`accepted`) or kept (`rejected`) proposals to review. A move is taken back first, holding the ingestion lock without waiting, so it fails while another job holds it. Returns `{reopened, failed: [{origin, source, error}]}`; pending proposals and moves Organize made by itself (use `undo`) are refused in `failed` ([ADR 0136](adr/0136-review-pages-use-paged-tabs-and-decisions-reopen.md)). |
| GET | `/api/recordings` | Recordings, newest first ([ADR 0131](adr/0131-meetings-are-recorded-by-channel-and-transcribed-locally.md)). |
| POST | `/api/recordings` | Start one: `{title, project, others, consent: true}`; refused without consent. |
| POST | `/api/recordings/{id}/audio` | The next piece of its audio (raw WebM/Opus bytes). |
| POST | `/api/recordings/{id}/stop` | Stop it (`{duration}` seconds), give its audio its length and seek index ([ADR 0184](adr/0184-a-recordings-audio-states-its-length-and-can-be-sought.md)) and queue its transcription. |
| POST | `/api/recordings/{id}/transcribe` | Queue its transcription again. |
| GET | `/api/recordings/{id}/transcript`, `/api/recordings/{id}/audio` | The transcript text; the raw audio (`?download=1` sends it as a file named after the recording). |
| DELETE | `/api/recordings/{id}/audio`, `/api/recordings/{id}` | Delete the audio only, or the recording with its transcript and memories. |

### Notes

The person's own [Notes](notes.md).
Every route here, `GET` included, needs the dashboard's secret ([ADR 0441](adr/0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md)), and takes `?workspace=`, the active one by default.
A refusal is `{error, code?}`:

- 400 for what a Note cannot be, with `code: "trashed"` for a change to one in the Trash;
- 404 with `code: "missing"` for one that is not there;
- 409 with `code: "changed"` when the Note is no longer at the `revision` sent, and `code: "stopped"` when Tidy up was stopped;
- 503 with `code: "model"` when the local model is not installed or gave no usable answer.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/notes` | Notes, last edited first: `?view=active` (the default) or `trash`, `query`, `project`, `limit` and `offset`. Also returns `model`, whether the local model is installed, and `trash_days`. |
| POST | `/api/notes` | Create a Note with `{id?, title?, body?, project?}`, filed in `notes` by default and titled by the local model if no title was given. |
| GET | `/api/notes/{id}` | One Note, with its `revision`, where it is filed, and any suggested or automatic move. |
| PATCH | `/api/notes/{id}` | Save `{revision, title?, body?, done?, keep?}` or send `{project}` alone to pick a project. |
| DELETE | `/api/notes/{id}` | Move it to the Trash; `?forever=true` deletes one that is there. |
| POST | `/api/notes/{id}/restore` | Take it out of the Trash. |
| POST | `/api/notes/{id}/move` | `{accept, project?}`: take or decline the suggested project, or undo a move made by itself. `project` is the one that was shown; 409 when it is another by now. |
| POST | `/api/notes/{id}/summarize`, `/api/notes/{id}/tidy` | Have the local model write a summary beside the text, or clean the text up (`{revision}`). |
| POST | `/api/notes/{id}/tidy/stop` | Stop cleaning it up: `{stopping}`, false when it was not running. The request that cleans up then answers `stopped`, and the Note is as it was. |
| GET | `/api/notes/{id}/versions` | Its earlier versions. |
| POST | `/api/notes/{id}/versions/{n}/restore` | Bring one back (`{revision}`); the text it replaces is kept. |

For the first save the dashboard supplies a random `id` of 32 lowercase hexadecimal digits.
A retry with that id returns the existing Note, leaving later edits and project choices intact.
While a marker for a permanent deletion remains, that id returns 404.
If the caller omits `id`, each request creates a new Note.

On later saves `keep: true` keeps the replaced words as a version.
The dashboard sends `done: true` when the person leaves the Note.
If that final save names an older revision, the server keeps differing words as an `elsewhere` version and still returns 409.
Fields omitted from the save come from the current Note.

### The Board

The active workspace's [Tasks](tasks.md) ([ADRs 0208-0212](adr/0208-agents-track-work-as-tasks-on-a-board-in-each-workspace.md)). Ready-to-go Tasks include `ready_at`, the earliest time a Dispatcher can move them to Ready, in Unix seconds ([ADR 0257](adr/0257-a-refinement-that-finds-a-task-complete-moves-it-to-ready-unless-the-person-objects.md)). Every change is the user's; a change that breaks the Board's rules is refused with `{error}` and 400 (403 for what only the user or another session may do, 404 for an unknown or deleted Task).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/tasks/board` | `{workspace, columns, total, options, autonomy}`: Tasks by status, filtered by `project`, `feature`, `tag`, `status`, `priority`, `assignee`, `holder` and `text`; `archived=true` adds Tasks that ended over 14 days ago. `options` lists every project, tag, assignee, holder and Feature for the filters. |
| POST | `/api/tasks` | Create: `{title, project, description?, status? (backlog or ready), priority?, acceptance?, tags?, assignees?, feature?, blockers?}`. Returns `{task}`. |
| GET | `/api/tasks/{id}` | `{task, history, handoff, related}`; `related` maps the id of each Task it links to (its Feature, the Feature's Tasks, the Tasks it waits on and those in `task.blocking`, waiting on it) to `{title, status, priority, project, stale, blocked}`. |
| POST | `/api/tasks/{id}/{action}` | `move` `{status, position?}`, `edit` (any of `title`, `description`, `project`, `priority`, `acceptance`, `position`), `append` `{text}`, `comment` `{text, to?}`, `tags` and `assignees` `{add, remove}`, `link` `{feature?, add_blockers?, remove_blockers?}`, `block` `{reason}`, `unblock`, `release`. Returns `{task}`. |
| DELETE | `/api/tasks/{id}` | Delete, leaving a tombstone. |
| POST | `/api/tasks/{id}/mend` | The person's "Mend this task": a mending of the Task on this device now, with or without a symptom, watched by the server's Dispatcher. Returns `{run: {id, task, client, role, started_at, worktree}}`. A refusal says why: 403 for a limit or a Task kept to another device, 400 for a Feature or a Cancelled Task, 404 for an unknown Task or a start this device cannot make, such as no folder or client for its project ([ADR 0314](adr/0314-the-person-asks-for-a-mending-of-a-task-on-this-device.md)). |
| GET | `/api/tasks/mend-log` | `?offset=&limit=` (20 by default, at most 100): this device's Mend log for the active workspace, newest first. Returns `{workspace, device, total, offset, next, entries}`; each entry has `id`, `at`, `kind`, `task`, `title`, `project`, `diagnosis`, `outcome`, `detail`, `run`, `live_holder` and `filed` (`[{id, title, status}]`). Needs-you rows of kind `digest` carry `digest`: `{day, counts, decisions, entries, more, filed}` ([ADR 0315](adr/0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md)). |
| GET | `/api/tasks/needs-you` | `{workspace, rows}`: what waits for the person, one row per reason (`id`, `kind`, `task`, `title`, `reason`, `since`, `workspace`, `project`), from every workspace ([ADR 0241](adr/0241-a-needs-you-list-shows-what-waits-for-the-person.md)). While Mend has a part in a row it also has `mend`: `{state, why}`, `state` being `left`, `yours` or `looking` ([ADR 0497](adr/0497-needs-you-says-why-an-entry-needs-the-person-and-lists-what-mend-settled.md)). |
| GET | `/api/tasks/decisions` | `?offset=&limit=` (20 by default, at most 100): what Mend settled for the person in the active workspace, on any device, newest first. Returns `{total, offset, next, entries}`; each entry has `id`, `task`, `title`, `project`, `status`, `decision`, `at`, `why`, `did`, `changed`, `ways`, `kept` and `question`. |
| POST | `/api/tasks/{id}/decisions/{decision}` | `{how, option?, text?}`, `how` being one of the entry's `ways`: `answer`, `undo`, `take` or `follow_up`. The person changes what Mend decided. Returns `{how, task, reopened, follow_up}`. |
| POST | `/api/tasks/needs-you/dismiss` | `{id, workspace?}`, `{ids, workspace?}` (any number of one workspace's rows) or `{rows: [{id, workspace?}]}` (any number of rows of any workspaces, in one call), every id and workspace checked before any row is dismissed: a comment is read, any other row hides until its Task changes. Returns `{dismissed}`, how many were shown ([ADR 0248](adr/0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md)). |
| POST | `/api/tasks/{id}/answer` | `{option}` (a number from 1, or an option's text) or `{text}`, with `question?` and `workspace?`: the person answers the Task's Question, or the Assumption Istaryo made for it. Returns `{task, reopened, follow_up}`: whether open work went back to Ready, and the id of the Ready Task that changes Done work ([ADR 0256](adr/0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)). `POST /api/tasks/{id}/block` with `options`, `recommendation` and `category` asks one. Needs-you rows of kind `question` carry `question`: `{id, text, options, recommendation, category, assumed, assumed_at, until}`. |
| GET | `/api/tasks/features` | `{workspace, features}` with optional `project` and `archived` filters. Each entry has `feature`, `summary`, ordered `tasks` and, for shared branches, `repositories` with project, stage, merged, total, remaining, can_opt_out and optional position in the [landing queue](agents/features.md#landing-queue). |
| POST | `/api/tasks/{id}/branch` | Person only. Send `{workspace, project, action, confirm?}` with `pause`, `resume`, `opt-out` before the first Task starts, or `delete` for a cancelled Feature with the exact branch name in `confirm`. Returns `{task}`. |
| GET | `/api/tasks/progress` | `{projects, features}`: each project's and Feature's `total`, `done`, `cancelled`, `counts` by status, `blocked`, `stale`, `finished_recently` (last 14 days), `pace` (a day) and `days_left` (null until 3 were finished in that time; 0 when all are done). `project` or `feature` narrows it. |
| GET | `/api/tasks/inbox` | `{workspace, comments, review}`: unread comments agents or the Dispatcher addressed to the user, from every workspace, each naming its `workspace`; Tasks in Review on the active workspace, which `workspace` names. |
| POST | `/api/tasks/inbox/read` | `{ids, workspace?}`: mark those comments read, in `workspace` (default the active one). |
| PUT | `/api/tasks/autonomy` | `{value}`: `off`, `stale` or `ready` for this workspace. |
| GET | `/api/tasks/dispatch` | This device's Dispatcher for the active workspace, as the Board's strip shows it, from the clients' last check ([ADR 0220](adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)). |
| POST | `/api/tasks/dispatch/refresh` | The same status after checking the clients again, which runs each client's program; the strip asks for it when it opens on a page that holds the secret ([ADR 0222](adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md), [ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)). |

### Reminders, timers and scheduled jobs

Device-local entries the dashboard API's scheduler fires ([ADR 0158](adr/0158-reminders-timers-and-scheduled-jobs-fire-from-the-api-process.md)). Refused requests answer 400 (409 for done or snooze with nothing waiting) with `{error}` saying why.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/schedule` | One page of entries: `view=upcoming` (scheduled, soonest first) or `past` (fired, done, cancelled, missed; latest first), `limit` (at most 100), `before` (the previous page's `next`). Returns `{entries, next, total}`. Each entry has `id`, `kind` (`reminder`, `timer`, `job`, `prompt`), `title`, `message`, `due_at` (epoch seconds), `timezone`, `recurrence`, `repeat` and `when` (readable), `workspace`, `payload`, `status`, `created_by` (`chat`, `voice`, `dashboard`), `last_fired_at`, `snoozed_until`, `ended_at` and `alert` (its waiting firing, or null). |
| POST | `/api/schedule` | Create: `{kind, title?, message?, at? \| in?, recurrence?, payload?, timezone?}`. `at` is a local ISO-8601 date-time or a time of day, `in` a duration (`10m`, `1h30m`); a time already past is refused. `recurrence`: `none`, `daily`, `weekdays`, `weekly:mon,thu` or `every 30m` (at least 5 minutes). A job's `payload` is `{command, ...}` with `command` one of `ingest`, `refresh` (both with an absolute `dir` inside the workspace's approved roots, optional `force`), `learn` (`desktop`), `organize` (`no_model`), `refresh-urls`, `retag` (`pending`, `project`); a question's is `{question}`. Returns the entry with `note` when its time was adjusted (a time the clocks skip). |
| GET | `/api/schedule/{id}` | One entry. |
| PATCH | `/api/schedule/{id}` | Change an upcoming entry's `title`, `message`, `at`/`in`, `recurrence`, `payload` or `timezone`. |
| POST | `/api/schedule/{id}/snooze` | `{minutes}` (1–1440): its waiting reminder or timer alert rings again then. |
| POST | `/api/schedule/{id}/done` | Put its waiting alert away; a one-time entry becomes `done`. |
| POST | `/api/schedule/{id}/cancel` | It no longer fires, and its waiting alert is put away. |
| GET | `/api/schedule/alerts` | Firings waiting for the user, latest first: `{alerts: [{id, entry_id, kind, title, message, occurrence_at, fired_at, alerted_at, late, missed, ring, repeats, when, outcome}]}`. `ring` grows each time a snoozed alert rings again; `outcome` holds a job's `job_id`, a question's `chat`, or `error`. |
| GET | `/api/schedule/options` | The kinds, the job allow-list with each job's fields, this device's time zone and the snooze choices. |

### Knowledge graph

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/kg` | Facts list. `?subject=` partial match. |
| GET | `/api/kg/entity/{entity}` | Facts about one entity. |

### Workspaces

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/device` | Current device ID/name/OS, process working directory and workspace. |
| GET | `/api/workspaces` | List all workspaces + active one. |
| GET | `/api/workspace/roots?workspace=NAME` | Approved roots and purge exclusions for one workspace. |
| POST | `/api/workspace/roots` | Add/remove a root or restore an exclusion. JSON: workspace, path, action; add accepts explicit boolean `allow_overlap`. Requires the dashboard secret ([ADR 0386](adr/0386-an-agents-use-workspace-for-an-unapproved-folder-waits-for-the-person.md)). |
| POST | `/api/sources/purge` | Preview by default. JSON: target, workspace, kind (`path`/`source`), recursive, apply. Apply requires an explicit workspace and boolean confirmation. |
| POST | `/api/workspace/switch` | Switch the active workspace, registering it if new. Body: `{"workspace": "..."}`. Invalid names return 400. |
| POST | `/api/workspace/create` | Register a workspace without switching to it. Body: `{"name": "..."}`. Invalid names return 400. |
| POST | `/api/workspace/requests/{id}/approve` | The person approves an agent's `use_workspace` request from Needs you: what `istaryo workspace use` does in its folder. JSON: `allow_overlap` (boolean) confirms sharing with other workspaces' roots. 404 once it is gone; 400 when sharing is unconfirmed. Requires the dashboard secret ([ADR 0386](adr/0386-an-agents-use-workspace-for-an-unapproved-folder-waits-for-the-person.md)). |
| POST | `/api/workspace/requests/{id}/decline` | The person declines an agent's `use_workspace` request: it is forgotten and nothing changes. 404 once it is gone. Requires the dashboard secret. |

### CLI commands (async jobs)

Every queue-safe istaryo CLI command is reachable here. The endpoint enqueues
a background job, returns `{job_id, position, merged}` immediately, and the job runs
through the same single-slot queue the dashboard uses. `merged` is true when
an identical job (same command, workspace and normalized arguments) was
already waiting: `job_id` is that job and nothing new is queued
([ADR 0068](adr/0068-merge-identical-waiting-jobs.md)).

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/wsl` | WSL distributions and, per WSL target, the client's default-user profile and whether it is enrolled (`istaryo wsl list --json`). Probing can start stopped distributions, so it is a POST ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)). On a runtime that is not Windows: `{"supported": false, "platform"}` without probing. 502 when the CLI fails. |
| GET | `/api/commands` | The Commands page catalog (`imprint/commands.py`): each command's label, group, fields and confirmation, plus `clients` from `istaryo clients --json`. 502 when the CLI cannot list them. |
| POST | `/api/commands/{command}` | Enqueue a command. See below for the allowlist. |
| GET | `/api/queue` | Active + queued + recent jobs, and `background`: background LLM tagging's state, the memories waiting for it and its running or latest run ([queue](queue.md#http-api)). Each job carries `label`, `params` and `workspace`: its name and arguments in the command catalog's words (`commands.describe`). |
| POST | `/api/queue/background/resume` | Start background work (tagging, then background Organize) again after a cancel or a failure. |
| GET | `/api/queue/history` | Finished jobs a page at a time, newest first (`limit`, `before` cursor, `status`), with counts per period for `bounds` and each job's waiting or running `twin` ([queue](queue.md#http-api)). |
| GET | `/api/agents` | The MCP sessions of every client ([ADR 0117](adr/0117-the-dashboard-shows-each-agent-session-and-its-calls.md)), one page at a time ([ADR 0151](adr/0151-agent-sessions-page-by-last-activity-with-a-cursor.md)): `running` (connected sessions, on the first page only), `sessions` (the others, most recently active first), `next` (a cursor, or `null` on the last page), `total` (finished sessions that match) and `clients` (every session totalled by client). `?limit=` (default 50, at most 500), `?before=<next>` for the following page (400 when malformed), `?client=` (a name as `clients` gives it, `Unknown client` for none), `?project=` (the project its folder holds), `?agent=` (its Board name) and `?q=` (text in the folder, workspace or client). Each session also carries `project`, `tasks` (the Tasks it claimed), `outcome` and `dispatched_role` (a Dispatched run's), `model`, `tokens` (`new_input`, `cached_input`, `output`; a finished session's are read once from its transcript and kept, at most 5 a request) and `conversation` (`{source, project}` once learned), and `options` lists the projects and agents to filter by ([ADR 0233](adr/0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)). |
| GET | `/api/agents/live` | This device's running agents and what each is doing, read from session records, the Board, the Dispatcher and the tails of the clients' transcripts, without any model ([ADR 0233](adr/0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)). `agents[]`: `id`, `name`, `client`, `model`, `project`, `workspace`, `state` (`needs_answer`, `working`, `waiting` or `idle`), `question` (what a session that needs your answer asks, [ADR 0246](adr/0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)), `activity` (`kind`, `label`, `detail`, `since`, `long`: a call without a result for a minute, which may be waiting for approval; with `needs_answer` also `rule` (`choice`, `question` or `permission`), `question`, `options[]` and `hint`), `task` (`id`, `title`, `status`, `role`: `working`, `reviewing`, `taking-over` or `refining`, `next`), `dispatched`, `actions[]` (the last three), `tokens` (`context`, `window`, `new_input`, `cached_input`, `output`, `thinking`, `cache_share`, `rate_limit`, `partial`), `transcript` and, on each of several OpenCode conversations open in a folder of which none has called Istaryo yet, `served_by` (the `id` whose server they share; none takes a message). Transcripts of Claude Code, Codex and Cursor are read, and exports of Grok's and OpenCode's sessions ([ADR 0478](adr/0478-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md)); a Cursor agent has `model` and `tokens` `null`, and `today[]` leaves Cursor out ([ADR 0262](adr/0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md)). Also `others[]` (paired devices' Board holders), `counts` and `today[]` (tokens per client today). `devices[]`: each device this one keeps a live link with ([ADR 0251](adr/0251-paired-devices-show-each-others-agents-over-a-live-link.md)), online or not: `fingerprint`, `name`, `online`, `since`, `seen_at`, `report_at` (`null` before its first report, or when the last is over 30 s old), `agents[]` in the shape above as that device shared them (each field checked, so another release cannot break the page; `rate_limit` left out), `counts`, `truncated` (agents its report left out to fit a frame), `error` and `answer_workspaces` (peer workspaces that granted this device agent access). A holder shown there as an agent is left out of `others[]`, and `counts.others` counts both. Each request asks the linked devices to push their reports for the next 15 s (`live_link.WATCH_LEASE`). |
| GET | `/api/agents/remote-control` | `?folder=<absolute path>` returns `{sessions: [{id, client, name, directory, workspace, on, by, at}]}` for running sessions in that exact folder on this device ([ADR 0509](adr/0509-remote-control-is-a-switch-on-each-agent-session.md)). |
| POST | `/api/agents/remote-control` | Send `{folder, action, id?}` with `X-Imprint-Dashboard` to set one switch as the person and receive `{session}` in the GET shape. |
| GET | `/api/agents/prompts` | Claude Code's permission prompts and questions waiting on this device, recorded by Istaryo's PermissionRequest hook ([ADR 0249](adr/0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md)): `prompts[]` with `id`, `tool`, `kind` (`permission` or `question`), `description`, `preview` (redacted), `questions[]` (`question`, `header`, `multi`, `options[]` of `label` and `description`), `suggestions[]` (what Allow always adds, in words), `created_at`, `expires_at`, `answered`, `answered_from` (the paired device when a remote answer is pending delivery), `session` and `cwd`; a Cursor CLI call about to be asked in its terminal also has `client: "cursor"` and `terminal_allow: true`, and is listed for 10 s ([ADR 0277](adr/0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md)). A Codex terminal session's request has `client: "codex"`, no suggestions, and is listed for 15 s ([ADR 0515](adr/0515-the-dashboard-allows-or-denies-a-codex-request-before-codex-asks-in-its-terminal.md)). A hosted session's request or question ([ADR 0281](adr/0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)) has `client` (`cursor`, `grok` or `opencode`), `hosted` and `session` (the hosted session's id), `project`, `options[]` (its client's own choices: `name` and `kind`, `allow_once`, `allow_always` or `reject_once`), `allowlist[]` (the entries Allow always adds, as Cursor names them, such as `Shell(npm)`), `always` (an Allow always that ends with the session, as Grok or OpenCode words it, or `null`; [ADR 0477](adr/0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)), `suggestions[]` (when Allow always is offered, its label with the exact entries or an explanation that it is unavailable) and `expires_at: null`: it waits as long as its turn. A hosted answer of `allow_always` requires an option of that kind and either a nonempty `allowlist[]` or `always`. Live's agents carry theirs as `prompts[]` and `activity.prompt`; `/api/agents/live` lists the rest as `prompts[]`, hosted ones included. |
| POST | `/api/agents/prompts/{id}/answer` | Answer one: `{decision: "allow"}`, `{decision: "allow_always"}` (Claude Code's suggestions), `{decision: "deny", message}`, or for a question `{decision: "answer", answers: [{options: [0, 2], text}]}`, one per question, options by place. A Cursor call (`terminal_allow`) takes only `{decision: "deny", message}` and `{decision: "terminal"}`, which lets Cursor ask in its terminal at once; anything else is 400 ([ADR 0277](adr/0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md)). A Codex request (`client: "codex"`) takes only `{decision: "allow"}` and `{decision: "deny", message}`; anything else is 400 ([ADR 0515](adr/0515-the-dashboard-allows-or-denies-a-codex-request-before-codex-asks-in-its-terminal.md)). A hosted session's request (`hosted`) takes `allow` (Allow once), `allow_always` (Cursor writes the entry itself) or `deny` (Reject; a `message` is not passed on), each only when Cursor offered it; its question takes `{decision: "answer", answers: [{options: [0, 2]}]}`, options only, at least one per question and one for a single-choice question, or `{decision: "skip"}`; the session gives Cursor the answer as its own option ids ([ADR 0281](adr/0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)). `{state: "delivered"}` once the hook or hosted session took it, `"sent"` while it has yet to look; 409 when the prompt was answered (`"This prompt was answered already"`) or ended, also when the terminal answered it while this answer was written (the answer is removed), 400 for an answer that does not fit it. |
| GET | `/api/agents/hosted` | The Cursor, Grok and OpenCode sessions this dashboard server hosts ([ADR 0477](adr/0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md), [ADR 0278](adr/0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)), running first, newest first: `sessions[]` (as below), `max` (`agents.hosted_max`), `running` and `notice` ("Confined where Cursor's sandbox runs: …"). A session: `id`, `client` (`cursor-hosted`, `grok-hosted` or `opencode-hosted`), `label`, `project`, `workspace`, `folder` (as the client sees it), `distro` (its WSL distribution, or `null`), `model` (`null`: the client's default), `mode` (`agent`, `plan` or `ask`), `title` (Cursor's name for it), `task` (`{id, title}` of the Task it was started on, or `null`; [ADR 0297](adr/0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)), `state` (`starting`, `working`, `waiting`, `idle`, `stopping` or `ended`), `turn_at`, `started_at`, `ended_at`, `outcome` (`stopped`, `failed`, `exited`, `idle`, `signed_out` or, after a restart, `ended`) and `detail`, `last_at`, `sandbox` (`true` when it runs inside Cursor's sandbox helper or Istaryo's sandbox; [ADR 0322](adr/0322-a-hosted-cursor-session-runs-inside-cursors-own-sandbox-helper.md)), `sandbox_reason` (why it is not, or `null`), `notice` ("Confined: …" or "No sandbox (<reason>): …"), `queue[]` (messages waiting for the turn to end: `id`, `text` redacted, `sent_at`) and `prompts[]` (its permission requests and questions, as `/api/agents/prompts` lists them, answered there; [ADR 0281](adr/0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)). |
| GET | `/api/agents/hosted/options` | What **New session** offers first: `projects[]` this device knows a folder for (`project`, `path`, `distro`, `cwd`, `available`, `reason` when it cannot run there), `modes`, `max`, `running` and `notice`. `?project=` (a Task's, for **Work on this**) puts that project first when the list lacks it, `available: false` with the reason when it has no folder here (`path` and `cwd` then `null`; [ADR 0297](adr/0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)). |
| GET | `/api/agents/hosted/clients` | `?project=`: the clients a session in that project could run in ([ADR 0477](adr/0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)): `clients[]` of `client` (`cursor`, `grok` or `opencode`), `label`, `modes`, `notice` (what confines it), `sandbox` (`true`: it only runs inside Istaryo's), `available`, `missing` (not installed there) and `reason` when it cannot be started. 409 when the project has no folder here. |
| GET | `/api/agents/hosted/models` | `?project=&client=` (`cursor` by default): the models that client lists where the project's session would run, asked at most hourly: `models[]` of `id`, `name` and `current`, `choice` (`true`: none is its default, so one has to be chosen) and `reason` (why it cannot start there at all, or `null`). 409 when the client is missing or cannot list them. |
| POST | `/api/agents/hosted` | `{project, text, client?, model?, mode?}`: start a hosted session of `client` (`cursor` by default) in the project's folder with `text` as its first message; `{session}` while it starts. 409 when `agents.hosted_max` sessions run already (the error names the setting), when no folder is known or the client is not found or cannot start there, or when the folder is on Windows outside WSL; 400 for an empty message, an unknown client, a mode the client does not have, or a model that is not a model id. `{task, client?, text?, model?, mode?}` instead starts one on a Task of the active workspace, in its project: the first message is the Task's id, title and acceptance criteria and the instruction to claim it with the imprint-tasks skill, then `text` (a note of at most 4,000 characters); a Task assigned to `user` is taken off the person once the session has opened, just before the Task is sent, unless the Board changed meanwhile; a start that fails or is stopped before then leaves it as it was. Grok and OpenCode need a linked checkout on the Task branch and Board tools ([ADR 0485](adr/0485-hosted-task-sessions-use-linked-worktrees.md)). 409 also for an unknown Task, a Feature, a Done or Cancelled Task, or one a live session holds ([ADR 0297](adr/0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)). Only the person starts one: no MCP tool calls this. |
| GET | `/api/agents/hosted/{id}/conversation` | `?after=<version>`: the session and the entries of Istaryo's own record of it changed since that version (`0`, the default: all of it), with `version`, the one to ask after next. Entries have `/api/agents/{id}/conversation`'s shape plus `n` (their order) and `v`; a reply still being written has `open: true` and grows; `permission` is the person's answer to a request or a question (`text`, `detail`, `decision`: `allowed`, `rejected`, `unanswered`, or for a question `answered` or `skipped`); `notice` is what Istaryo says (a start that failed, a stop, a restart). A session this server no longer holds is read from `data/hosted/<id>.jsonl`; 404 for none. |
| POST | `/api/agents/hosted/{id}/messages` | `{text, now?}`: send the person's message. With no turn running it goes at once; otherwise it waits for the turn to end (`{message}` with `state: "waiting"`). `now: true` cancels the running turn (`session/cancel`) and sends it next. 409 when the session has ended, 400 for an empty or too long text. |
| POST | `/api/agents/hosted/{id}/cancel` | Cancel the running turn; waiting messages then go as usual. |
| POST | `/api/agents/hosted/{id}/stop` | Stop the session: its requests are answered as cancelled and its whole process group ends (inside its WSL distribution for a project there). `{session}`. |
| POST | `/api/agents/hosted/{id}/reopen` | Reopen an ended hosted session ([ADR 0283](adr/0283-hosted-cursor-sessions-show-on-live-and-history-close-when-idle-and-reopen.md)): a new process loads the client's ACP session (`session/load`) so the conversation continues in the dashboard. `{session}`. 409 when the cap is reached or the client cannot load it; 400 when it has no ACP session id to load, or what a Grok or OpenCode session needs is no longer kept; 404 when the record is missing. |
| GET | `/api/agents/waiting` | The agents on this device waiting for you or needing your answer, by Live's rules, for the desktop app's floating button and tray ([ADR 0232](adr/0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md), [ADR 0246](adr/0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)): `count` and `agents[]` (`id`, `name`, `client`, `project`, `task` `{id, title}` or `null`, `since`, `question` or `null`, `prompts`: how many Claude Code prompts wait); `needs_you`, the Needs-you entries beyond those agents, one per Task ([ADR 0241](adr/0241-a-needs-you-list-shows-what-waits-for-the-person.md), [ADR 0248](adr/0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md)); `needs_you_listed`, every entry the Needs-you tab lists, an agent's question included, which the app's count opens when above 0. |
| GET | `/api/agents/search-first` | For each client that got the short rules block ([ADR 0214](adr/0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md)): `client`, `short_since`, `decide_at`, `before` and `after` (`sessions`, `search_first`, `share` in percent or `null`) and `decision` (`outcome` `restored`, `kept` or `too_few`, `at`, both shares; `null` while measuring), with `min_sessions` and `max_drop`. |
| POST | `/api/agents/{id}/name` | `{name}`: rename that session's agent on its workspace's Board ([ADR 0216](adr/0216-agents-choose-their-own-names.md)); 400 when the name is invalid, reserved or taken. |
| GET | `/api/agents/{id}/conversation` | A running session's conversation from its client's transcript on this device, redacted, without thinking ([ADR 0244](adr/0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)): the last 2 MB, `?before=<offset>` for an earlier part, `?after=<offset>` for the complete lines written since. `entries[]` (`kind` `prompt`, `reply`, `tool`, `result`, `context` or `turn`, `id`, `text` or the call's `label`, `detail`, input and result cut at 2,000 characters, `at`), `start`, `next`, `size`, `more_before`, `client` (`claude`, `codex`, `cursor`, `grok` or `opencode`), `conversation` (Grok's and OpenCode's own id of the conversation; when it changes, offsets read before no longer count, [ADR 0478](adr/0478-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md)), `transcript` (`false` when none was found) and `messages[]`, the person's messages to it; reading it marks a delivered message `seen` once its text appears. For Cursor CLI ([ADR 0276](adr/0276-the-conversation-panel-reads-cursor-cli-sessions-without-tool-results-or-seen-marks.md)): a prompt is the `<user_query>` text, timed by Cursor's `<timestamp>`; a `tool` has `no_result: true` and no `call`, since Cursor records no results; `turn` is the end of a turn, with its `status` and `error` (any status but `success`); `at` is null except on prompts and on lines read with `after`, which are timed by the file's last write; and no message is marked `seen`. Nothing read is kept. |
| GET | `/api/agents/remote/{fingerprint}/{id}/conversation` | Read a shared agent's trail on its own device, with the same offsets as the local endpoint. For a hosted session listed in `/api/agents/live` under `devices[].agents`, this reads Istaryo's hosted record and uses its version in `after`. The response can include `messages_left_out` and recent `remote_actions`. 503 with `offline: true` when the link is down. |
| POST | `/api/agents/remote/{fingerprint}/{id}/actions/{action}` | Forward `answer` with `{prompt, answer}` (the local prompt answer body's shape), `message` with `{text}`, or `stop` with `{run}` (a Dispatched run id). The agent's device checks its current per-pair grant, the shared workspace and the target before using its local action code. Hosted sessions' requests and questions use the same answer choices and first-answer behavior as the local prompt endpoint. 409 carries that device's refusal, and 503 is a link failure. [ADR 0252](adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) |
| GET | `/api/agents/{id}/messages` | The person's messages to that session, oldest first: `id`, `text`, `sent_at`, `state` (`waiting`, `inbox`, `delivered`, `held`, `refused` or `failed`), `via`, `delivered_at`, `seen_at`, `note`, `task` (the Task a copy went to, or `null`). |
| POST | `/api/agents/{id}/messages` | `{text}`: message a running agent session on this device, with or without a Task ([ADR 0245](adr/0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)). Kept redacted with the session, never synced; Claude Code's inbox first where the session has one, else told once as a [comment](tasks.md#comments) is, in most clients after its next tool call; a session holding a Task also gets it there as your comment, already told. `{message}`; 409 when the session has ended, 400 for an empty or too long text. |
| GET | `/api/agents/{id}/calls` | One session and its tool calls, newest first: tool, start, duration, outcome, shortened and redacted arguments. `?limit=` (default 200) and `?before=<call id>` page back. |
| GET | `/api/jobs/{id}` | Job status + exit code, named like the queue's jobs. |
| GET | `/api/jobs/{id}/stream` | SSE stream of live stdout/stderr. |
| POST | `/api/jobs/{id}/cancel` | SIGTERM the job (SIGKILL after 3 s). |
| POST | `/api/jobs/{id}/retry` | Queue a finished job again with the same command, arguments and workspace; an identical waiting job absorbs it (ADR 0068). A job only the person queues (see `/api/commands/{command}`) needs the dashboard's secret (ADR 0344). |

**Allowlisted commands:** the catalog's (`learn`, `ingest`, `refresh`,
`ingest-url`, `refresh-urls`, `retag`, `scrub`, `upkeep`, `sync`, `connect`, `disconnect`,
`status`, `doctor`, `config`) plus the dashboard dialogs' `wipe`, `migrate`,
`workspace` and `wsl` (Settings → WSL profiles: `action` `setup` or `remove`,
`distribution`, `target`). `connect` and `disconnect` take `target` (a client name or
`all`); `doctor` takes `probe_mcp`; `learn` takes `desktop`; `scrub` takes `apply`; `retag` takes
`project`, `all`, `dry_run` and `pending` (only the memories waiting for background tagging); `upkeep` takes `dry_run`. Commands that
install into or stop the running dashboard (`setup`, `enable`, `profile`,
`disable`, `ui`, `server`, `uninstall`) are refused with 404; see
[queue](queue.md#allowed-commands).

`migrate` takes `from`, `to`, one of `project` / `topic` / `source`, and the
booleans `copy` (keep the source's memories; `--copy`) and `dry_run`. The
dashboard counts a selection with `POST /api/migrate/preview` first and then
queues one `migrate` job per selected project, topic or source.

`ingest` and `refresh` take the path as `dir`. A `dir` the workspace's approved
roots would refuse is rejected before anything is queued, with 409
`{"error", "code": "root_not_approved", "workspace", "root", "overlaps"}`:
`root` is the directory to approve (the path, or a file's folder) and
`overlaps` lists other workspaces whose roots it shares. A workspace without
roots binds its first ingest only when the request carries the dashboard
secret; without it, a `dir` gets the same 409 and CLI argv sent as `args`
gets 403 `{"error", "code": "first_root_not_confirmed", "workspace"}`, as does
a retry ([ADR 0386](adr/0386-an-agents-use-workspace-for-an-unapproved-folder-waits-for-the-person.md)). The dashboard offers to add `root`
through `POST /api/workspace/roots` (confirming any sharing) and submits the
job again. CLI argv sent as `args` is otherwise checked when the job runs, like a direct
CLI call. See [workspaces](workspaces.md#approved-roots-and-sharing).

```bash
# Ingest a URL in the "docs" project
curl -s -X POST http://localhost:8420/api/commands/ingest-url \
  -H "Content-Type: application/json" \
  -d '{"args": ["https://example.com/article"], "project": "docs"}'
```

:::tip
For inline content that doesn't live at a URL or filesystem path (API uploads,
pasted transcripts, generated logs), prefer the **`ingest_content` MCP tool**
over `/api/commands/ingest-url` — it takes the bytes inline, handles
dedup/replace by `name`, and avoids a trip through the job queue. See
[MCP tools](./mcp.md#writes).
:::

### Prompt answer delivery

For `POST /api/agents/prompts/{id}/answer`, `delivered` acknowledges the exact
submission the hook (or, for a hosted session, the dashboard server's session)
took. If two dashboard tabs submit answers, a later submission cannot claim
the first tab's acknowledgement. It receives HTTP 409 once another answer has
been accepted ("This prompt was answered already", also after the prompt's
record is gone) or the prompt has ended.

### Sync

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/sync/export` | Write a snapshot bundle to a server-side path. |
| POST | `/api/sync/import` | Restore from a server-side bundle path. |
| POST | `/api/sync/export/download` | Stream a zipped snapshot of the active workspace as a download. Needs the dashboard's secret; the dashboard fetches it and saves the answer ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)). |
| POST | `/api/sync/import/upload` | Multipart upload of a zip bundle. |
| POST | `/api/sync/serve` | SSE stream: serve one workspace for live sync. JSON body (all optional): `workspace` (an existing workspace; default: active, captured at start), `direction` = `both` \| `send` \| `receive` (default `both`) and `relay` (host, default: the public relay). Invalid values return 400. A POST with a JSON body so a cross-site page cannot start a session. |
| POST | `/api/sync/receive` | SSE stream: join a served room. Body: `{"code"}` — the share code the serving side shows, `<room>-<pin>`, on its own or behind `<host>/` or `wss://<host>/` — plus optional `workspace` (default: active; a new name is created when data arrives) and `direction` = `receive` (default) \| `both` \| `send`. A send-only receive needs an existing workspace. |
| POST | `/api/sync/cancel` | Cancel an active peer-sync session by `session_id`. |
| POST | `/api/sync/approve` | Resolve a pending sync decision. Body: `{"session_id": "...", "decision": "accept" \| "reject"}`. Serving: answers `approval_required` (`trust`, which dashboards of earlier releases send, accepts that session only). Joining: answers `confirm_push` (`accept` sends the workspace, anything else skips the push). |
| POST | `/api/live-link/claims` | For another process of this device, such as `istaryo tasks dispatch run`: carry its claim on a Task to one paired device over this server's live link, and that device's record of the Task back. Body: `{"workspace", "task", "pair"}`. Answers `{"carried": true}` only when the pair belongs to the workspace and its link takes claims now; otherwise `false`, and the caller falls back to a sync. Needs no dashboard secret: it makes no Board change as the person ([ADR 0508](adr/0508-a-claim-made-in-a-terminal-goes-over-the-dashboard-servers-live-link.md)). |
| GET | `/api/desktop-learn/history` | Previously-indexed Claude Desktop / ChatGPT Desktop export zips (SHA-keyed). |
| POST | `/api/desktop-learn/scan` | One-shot Downloads scan for new desktop-app conversation exports. Body (optional): `{"paths": ["/extra/dir", ...]}`; extra folders must be inside the workspace's approved roots (ADR 0034). Returns the structured scan result used by the dashboard. |

Live peer sync runs the same sessions as `istaryo sync` (one implementation,
`imprint/sync_ws.py`), end-to-end encrypted — see [sync](./sync.md). Beyond
status events, `serve` emits `room` (`code`, `target` — what the other
machine enters: the code, behind the relay address unless it is the default —
`room_id`, `pin`, `relay`, `workspace` and the `pull`/`push` grant peers
receive), `approval_required`, `peer_connected`
and `refused` (`request`: `pull` \| `push`) when its direction policy turns a
peer's request down; `receive` emits `session` (`session_id`, `workspace`),
`peer_connected` (the serving device), `confirm_push` (`workspace` and the
serving device; answer through `/api/sync/approve`), `plan` (`pull`, `push`,
`skipped` reasons), `workspace_created` and `warning`. `progress` events carry
`phase` = `send` \| `receive` \| `pull` \| `push` \| `store`. The session uses
the workspace passed explicitly and never changes the active one. Snapshot
endpoints cover export → transfer zip → import when a relay connection isn't
available.

### Config

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/config` | All resolved config values + their source, and each setting's choices; `model.device`'s say what each value does on this device, and `model.gpu_device`'s list the GPUs llama.cpp finds. |
| PUT | `/api/config/{key}` | Set a config key. Body: `{"value": ...}`. |
| DELETE | `/api/config/{key}` | Remove the `config.json` override. |
| GET | `/api/connections` | The [model connections](configuration.md#model-connections), `{connections, kinds, defaults}`. Each has its address, model, limits and `used_by`; `key_in` says where its key is (`keychain`, `file` or empty), and no answer holds a key. |
| POST | `/api/connections` | Add one: `{"kind", "name", "url", "key", "model", "context", "max_tokens", "use"}`. `use` lists the jobs to give it, `chat` (Chat and Echo) and `recaps`. This and the next three need the per-launch secret. |
| PUT | `/api/connections/{id}` | Change one; fields left out stay. Without `key` the saved one stays, `""` removes it, and a new host needs it again. |
| DELETE | `/api/connections/{id}` | Remove one and its key. `stopped` lists the jobs that went back to the local model. |
| POST | `/api/connections/test` | Ask a server for its models: `{ok, text, models}`. Takes the fields above, with `id` for a saved one, whose key goes only to its own server. |
| GET | `/api/ui` | `{mode, tutorials}`: the dashboard this device shows (`ui.mode`) and whether tutorials start by themselves (`ui.tutorials`), read by the dashboard before it draws its navigation ([ADR 0182](adr/0182-the-dashboard-has-a-simple-and-an-advanced-form.md)). |
| GET | `/api/settings/simple` | The simple dashboard's settings: groups of items, each a `switch` (`on`), a `choice` (`options`, `selected` or `null` when the stored values match none), a `link`, the `theme` or the `report` of what leaves the computer. `locked` names the environment variable that holds an item's setting. |
| PUT | `/api/settings/simple/{item}` | Apply one item: `{"on": bool}` for a switch, `{"option": n}` for a choice, which writes every setting of that option. Returns the keys written and the groups again. 400 for a choice the item does not offer or an option that is unavailable here, 404 for an unknown item. |

PUT answers `{"ok": true, "value": ...}` and DELETE `{"ok": true, "removed": ...}`. No setting installs anything: a change to `model.device` or `model.gpu_device` takes effect in each process once it restarts ([ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md)).

```bash
# Turn on LLM tagging
curl -s -X PUT http://localhost:8420/api/config/tagger.llm \
  -H "Content-Type: application/json" \
  -d '{"value": true}'
```

### Audio file ingestion

The dashboard's Audio action uses `POST /api/commands/ingest` with the ordinary
`{"dir": "/server/path/meeting.m4a"}` body. The existing queue pins its workspace,
reports model preparation/download bytes and transcription seconds, and cancels
its owned process group. Meeting recordings are the one raw media upload and
media-serving path (see above). Settings are exposed through `/api/config` under
`audio.*`; see [audio ingestion](audio-ingestion.md).

Completed audio is read from `/api/sources/read` as `kind="conversation"` with
`details.media="audio"`. Segment blocks have `role="speaker"`, `kind="message"`,
`audio_start`/`audio_end` seconds, `language` and `speaker=null`. These are ASR
estimates; they do not imply a recognized speaker or an exact recording transcript.

### Chat

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/chat/status` | Configured provider + model + readiness. For `local`, `error` reports a llama.cpp binding that does not load (a damaged installation). |
| GET | `/api/chat/sessions` | List chat sessions, each with its `kind` (`chat`, or `voice` for a conversation with Echo) and `replying` while a reply is being written in it. |
| POST | `/api/chat/sessions` | Create a new session. |
| GET | `/api/chat/sessions/{sid}` | Session transcript (`messages`, each with its `seq`) and `summary`: the running summary (`text`, `covers`: the last message seq it stands in for, `exchanges`: user messages covered, `retry_after`, `updated_at`), or `null` before the first one; `replying` while a reply is being written, and `question`: the question that reply waits on (the `question` event), or `null`. |
| GET | `/api/chat/sessions/{sid}/reply` | The reply being written, as the same SSE stream as `/api/chat`, from its first event; `404` when none is. |
| POST | `/api/chat/sessions/{sid}/stop` | Stop the reply being written (`{"ok": false}` when none is). The only thing that cancels it. |
| POST | `/api/chat/sessions/{sid}/answer` | Answer the question the reply waits on: `{"id", "answer"}`, from any window ([ADR 0159](adr/0159-a-reply-can-ask-the-user-and-wait-for-the-answer.md)). `404` when no reply is being written, `409` when no question with that `id` waits, `400` for an empty answer, one over 2,000 characters, or a choice outside `options` when `allow_other` is false. |
| POST | `/api/chat/sessions/{sid}/rename` | Rename session. |
| DELETE | `/api/chat/sessions/{sid}` | Delete session. |
| POST | `/api/chat` | Send a message. Returns an SSE stream of tokens + tool calls. The reply runs in the API: closing the stream only stops watching it ([ADR 0145](adr/0145-a-request-runs-until-it-is-answered-or-explicitly-stopped.md)). `409` while a reply is being written in the session. Replies are written one at a time; one that waits for another chat's first sends `analysis` "Waiting for the reply in another chat to finish…". |

`/api/chat` events, in order of appearance:

- `download_start` (`file`, `repo`, `path`), `download_progress`
  (`downloaded`, `total` bytes), `download_complete`: the model download.
- `load_start`: the local model is being loaded into memory.
- `analysis` (`text`): transient section-worker/synthesis progress for oversized
  questions or evidence, and `Summarizing the earlier conversation…` while the
  running summary is written. Worker findings are not streamed as assistant text.
- `summary` (`text`, `covers`, `exchanges`, `retry_after`): the session's running
  summary changed, before the reply's research starts. It is stored with the
  session. After a summary that failed, `text` and `covers` are unchanged and
  `retry_after` is the message seq to wait for before trying again. See
  [ADR 0141](adr/0141-chat-summarizes-what-no-longer-fits-and-can-look-back.md).
- `fallback` (`text`): the model on this computer answers instead of the chosen connection, and why ([ADR 0503](adr/0503-the-model-on-this-computer-stands-in-for-a-connection-that-is-away.md)). Chat history keeps it as the assistant message's `note`.
- `notice` (`text`, optional `title` and `code`): an informational status, not a
  failed reply. Research completion uses `title="Finishing the answer"` and
  `code="research_complete"`, followed by final answer generation without tools.
  Research now ends on resource budgets or evidence stagnation, with no fixed
  tool-round cutoff; the notice text names the reason. See
  [ADR 0102](adr/0102-chat-research-follows-progress-and-resource-budgets.md).
  On a conversation's first reply, the local model may have no
  tool-call format (`chat.tool_format` is `auto` and its template matches none),
  so the reply runs without tools
  ([ADR 0061](adr/0061-local-tool-call-formats.md)).
- `token` (`text`): reply text. Tool-call markup is never streamed, so the
  tokens of a reply concatenate to what the user sees.
- `tool_call` (`name`, `args`), `tool_result` (`name`, `result`). One model
  turn may call several tools; each call is followed by its result before
  the next. Calls use each model's native tool protocol
  ([ADR 0059](adr/0059-chat-speaks-each-models-native-tool-protocol.md)).
- `question` (`id`, `question`, `options`, `allow_other`), between an
  `ask_user` call and its result: the reply waits for
  `POST /api/chat/sessions/{sid}/answer`, then sends `answer` (`id`, `text`;
  `null` when none came within 30 minutes). The exchange is stored as the
  `ask_user` tool call and its result
  ([ADR 0159](adr/0159-a-reply-can-ask-the-user-and-wait-for-the-answer.md)).
- `assistant_message` (`text`): the complete reply, stored in the session.
- `error` (`error`), then `done`.

Closing the stream early stops the reply; the text already streamed is
stored in the session as the assistant's message.

`chat.analysis_workers` is exposed through the ordinary config endpoints, with
default `2` and choices `0` (off) through `8`. Section workers run sequentially.
When analysis captures a source, tool-capable chat replies may call the
reply-local `read_chat_section(source_id, start=0, max_chars=2000)` function;
`max_chars` is limited to 1–4,000 and offsets are characters. Originals and IDs
are scoped to that reply, with no filesystem or cross-workspace read authority.
See [large chat questions and evidence](local-models.md#large-chat-questions-and-evidence).

When the session has earlier messages, tool-capable replies may also call the
read-only `conversation_history(query?, message?, start=0)` function: `query`
searches the session's earlier messages, tool results included, and `message`
reads one by its seq, 4,000 characters from `start`. It reads only the session
the reply belongs to. See [long conversations](local-models.md#long-conversations).

## Remote control of a local session

`istaryo rc` lists the current folder's sessions from this API's store, and `istaryo rc on|off` sets one with the same selection rules as the POST below.
`istaryo rc start <client> [folder]` starts a hosted session with `"remote_control": true`; the route takes the dashboard's secret, so a terminal without it is refused.
`GET /api/agents/remote-control?folder=…` returns an empty list when no session runs there.
Each session has an opaque `id`, its `directory`, and its `client`, agent `name` and `workspace` when known.
The boolean `on` gives the current state.
When on, `by` is `person`, `agent` or `setting` and `at` is the Unix time in seconds when it turned on.
Both are `null` when off.
Repeating an action preserves its original attribution and time.

`POST /api/agents/remote-control` accepts JSON such as `{"folder":"/work/app","action":"on","id":"f2ac"}`.
Use `on` or `off` and omit `id` only for a single session.
An exact id wins, otherwise a prefix must select exactly one session in the folder.
An ambiguous or missing match returns 409 with `{error, sessions}` listing the folder's candidates and changes nothing.
An invalid folder or action returns 400, and a missing or incorrect dashboard secret returns 403.

Local `agents[]` in `GET /api/agents/live` carry `remote_control: {id, on, by, at}`.
Send that id and the card's `directory` as `folder` because one OpenCode server can show different conversations on its main card.
A session with no available switch has `remote_control: null`.
Paired devices receive no switch data.

For a new hosted session, `POST /api/agents/hosted` accepts `"remote_control": true` alongside `project`, `text` and the optional client settings.
This authenticated request turns the switch on as `person` when Istaryo first records the session, before the first prompt.
Omitting the flag or passing `false` leaves the start to `remote.sessions`.
The response keeps the usual hosted `{session}` shape.

### Controllers

A controller is a browser paired with this device by QR ([ADR 0510](adr/0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)); the dashboard server's remote host answers it through the relay, never through this API.
Every route below acts for the person and takes the dashboard's secret, reading a pairing too, since it shows the code to compare ([ADR 0320](adr/0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)).
`istaryo rc pair`, `controllers` and `revoke` work on the same store, `remote_controllers.sqlite3` in the data folder.

- `GET /api/remote/controllers` returns `{controllers, permissions, defaults, workspaces, active}`.
  Each controller has `id`, `name`, `permissions`, `workspaces`, `relay`, `paired_at`, `last_seen`, `revoked_at`, `expired` (unused for 30 days), `passkey` (registered or not) and `usable`.
- `POST /api/remote/pairings` starts a pairing through the first relay this device syncs through, else the default relay (`istaryo rc pair --relay` names another), and returns `{pairing}` with its `url`, whose fragment holds the one-time token, and `qr`, that URL's QR code as SVG.
  It ends any pairing still waiting.
- `GET /api/remote/pairings/{id}` returns its `state`: `waiting`, `arrived` once a browser proved it holds the token, then `paired`, `cancelled` or `expired` after 10 minutes; `code` while it has arrived, `suggested_name`, `expires_at` and, once paired, `controller`.
- `POST /api/remote/pairings/{id}/confirm` takes `{code, name, permissions?, workspaces?}`: the code both screens show.
  A new controller holds `see`, `write`, `approve` and `stop` unless `permissions` says otherwise, and the active workspace unless `workspaces` does.
  Confirming a browser whose controller was revoked or expired pairs that same controller again; a usable controller's browser is refused.
  `POST /api/remote/pairings/{id}/cancel` ends it.
- `PATCH /api/remote/controllers/{id}` changes `name`, `permissions` or `workspaces`; `POST /api/remote/controllers/{id}/revoke` ends it at once.

An unknown id returns 404, a pairing or confirmation inside a Dispatched session 403, and a wrong code, permission or workspace 400.

## Streams & long-polling

These endpoints return **Server-Sent Events**:

- `/api/jobs/{id}/stream` — live stdout/stderr for a background job
- `/api/chat` — agent tokens + tool call events
- `/api/sync/serve` and `/api/sync/receive` — peer-sync progress events
- `/api/stream` — an `update` event when the active workspace's data changes
  (any process: ingest jobs, agents, sync). Overview and project views are
  checked against the data on every read, so refetching after an event, or
  at any time, returns current data.

Use `EventSource` in the browser, `sseclient` in Python, or `curl -N` to
consume. Postman shows raw bytes — useful for inspecting events but not for
interactive streaming.

## MCP vs HTTP

The HTTP API and the MCP server expose similar capabilities through different
transports. Pick the one that matches your integration:

| | MCP (stdio) | HTTP API |
|---|---|---|
| Consumer | Coding agents (Claude Code, Cursor, Copilot, Cline, OpenClaw) | Anything that speaks HTTP |
| Transport | JSON-RPC over stdio | REST + SSE |
| Auth | None (local process) | Local access only; no supported authenticated remote mode |
| Ingest content | [`ingest_content`](./mcp.md#writes) | `POST /api/commands/ingest*` (job queue) |
| Search | `search` | `GET /api/search` |
| Streaming | Native | SSE |
| Best for | Agent integrations | Local services, CI, dashboards |

## Browser capture

The [Chrome extension](browser-extension.md) uses credential-free local
capture routes. Requests require a loopback peer, loopback Host and
`X-Imprint-Extension-Id: ID`. Submissions require Origin to match
`chrome-extension://ID`. GETs can omit it. See [ADR 0185](adr/0185-local-chrome-capture.md).
A request a browser marks as from another site reaches these routes only when it names the extension, by that header or by its Origin ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)).

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/browser/local/status` | Active workspace, available workspace names, and maximum request bytes, file size limit, and supported file suffixes. |
| POST | `/api/browser/local/captures` | JSON `{workspace, project, documents: [{kind, url, title, text}]}` or `{workspace, project, url}`. Returns 202 `{job_id, status, workspace}`. |
| POST | `/api/browser/local/files` | Raw `application/octet-stream` file with URL-encoded JSON in `X-Imprint-File`. Returns 202 `{job_id, status, workspace}`. |
| GET | `/api/browser/local/jobs/{id}` | Capture job status and timing for the submitting extension ID. |

The selected workspace must already exist. The extension submits `page` or
`selection` documents. Text uses the inline pipeline and indexes
`source_type=browser`, `source_url` and `doc_metadata`. The URL mode reuses
the single-page URL ingestion pipeline. Limits are 1,000,000 UTF-8 request bytes
and, for documents, 1–50 entries with 10–800,000 characters each.

File metadata is `{workspace, project, filename, title?, source_url?, kind?}`.
The metadata header is at most 8,192 ASCII bytes after encoding. Filenames
must have a supported suffix and may contain no filesystem path. Payloads
are capped at the smaller of 25 MiB and `ingest.max_doc_size_mb`. File bytes
persist in the local queue for retries. See [ADR 0187](adr/0187-browser-file-capture.md).

The extension searches via the dashboard. `GET /api/search`,
`GET /api/memory/{id}` and `GET /api/sources/read` accept an optional
`workspace` name. `POST /api/recordings` accepts an optional `workspace`
for the transcript, and still requires explicit recording consent.
See [ADR 0188](adr/0188-browser-dashboard-handoff.md).

The legacy `/api/browser/status`, `/api/browser/captures` and
`/api/browser/jobs/{id}` routes retain the workspace-bound Bearer token
protocol for older extensions and queued jobs. That protocol accepts the
backend's dormant `gmail` payload shape with account and message ID. Gmail
capture remains unavailable in the extension. See [ADR 0029](adr/0029-paired-browser-capture.md)
and [ADR 0030](adr/0030-chrome-extension-release-zip.md).

## Versioning

The API follows the same release channel as the rest of Istaryo — see
[installation](./installation.md#install-a-specific-version-or-channel). The
Postman collection in this repo is versioned alongside the code; the live
OpenAPI schema at `/openapi.json` always matches the running container.

## Paired sync controls

`GET /api/sync/peers` returns public pair status without credentials, including the local `lets_peer_answer` flag, which defaults to false.
`POST /api/sync/peers/{pair_id}` accepts `{"action":"enabled","enabled":false}`,
`{"action":"lets_peer_answer","enabled":true}`, `{"action":"forget","confirm":true}` or `{"action":"remove","confirm":true}`.
`lets_peer_answer` changes the local grant for this pair only and returns the updated `peers` list.
Forget and remove require prior user confirmation (the literal `true`) and cover
every paired workspace with that device. Forget revokes and reports remote
removal as pending until the other device acknowledges. Remove deletes this
device's pairing, credentials and trust for that device at once without
contacting it, for a device that is gone. Existing memories remain. Both answer
with the updated `peers` list; an unknown pairing is a 400. The local-origin
boundary applies. Serve/receive SSE requests accept optional boolean `remember` (default
false); both sides must opt in. A `paired` event confirms completion. The backend
runs automatic reconnects while alive. See [sync](sync.md).
