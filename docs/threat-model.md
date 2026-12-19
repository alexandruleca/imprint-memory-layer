---
title: Threat model
description: What Istaryo protects, whom it trusts for what, the boundaries that enforce it, what its storage, sync and Board guarantee, and what they do not.
---

This page says what Istaryo protects, who may change what, and where each rule is enforced.
It also lists what Istaryo does not protect against.
Report a suspected vulnerability privately, as [SECURITY.md](../SECURITY.md) describes, not in a public issue.

## What Istaryo protects

- **Memories and their sources**: memories, facts and the full redacted source snapshots in every workspace.
- **The person's approvals**: an answer to a Question, a move to Done (which approves landing, [ADR 0295](adr/0295-the-persons-done-means-land-it.md)), an approved guideline, a paired device, a setting.
  Each of these changes what agents and the Dispatcher do next.
  Approving a guideline or a move Organize proposed applies only to the version the person was shown ([ADR 0382](adr/0382-a-review-decision-applies-only-to-the-version-the-person-was-shown.md)).
- **Instructions that reach agents**: the built-in skills, the person's skills and personas, approved guidelines in every session's handshake, and the `imprint-dispatch` skill that instructs every Dispatched session.
- **The device**: the Dispatcher starts agent sessions without the person ([ADR 0220](adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)), and its sessions write code that Istaryo pushes and may merge.
- **Credentials found in content**: removed before anything is stored, embedded or sent to a model ([redaction](redaction.md)).

## Who is trusted for what

Every change is recorded with the actor that made it, and these are the levels of trust behind them.

| Level | Who | What it may do |
|---|---|---|
| **T0 the person** | The dashboard opened by the desktop app or `istaryo ui open` (it holds the per-launch secret), and the CLI run by the person | Everything, and alone: answer Questions that wait for the person, move to Done, take `user` off a Task, approve guidelines, fork `imprint-dispatch`, pair devices, change settings, switch the Dispatcher on |
| **T1 Istaryo** | The `system` actor: the Dispatcher, Land, Mend, upkeep, Organize's moves | What the person switched on: dispatch, review, land under its rules; assume a `decision` Question's recommendation after its wait ([ADR 0256](adr/0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)) |
| **T2 an agent session** | Claude Code, Codex, Cursor and others through Istaryo's MCP tools, as themselves | Store memories (records, not guidelines), change the Board as itself, create and change the person's skills. It may not do what T0 does alone ([ADRs 0342](adr/0342-only-the-person-changes-the-dispatchers-instructions-and-dispatched-sessions-change-no-skill.md), [0343](adr/0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md)) |
| **T2u an unattended session** | A Dispatched session (`IMPRINT_DISPATCH_RUN` is set) | As T2, but in its client's sandbox and worktree ([ADR 0222](adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)). It changes no skill or setting and starts no session, and the CLI makes no Board change as the person there ([ADRs 0229](adr/0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [0346](adr/0346-inside-a-dispatched-session-imprint-tasks-writes-nothing-as-the-person.md)). It never pushes or merges ([ADR 0238](adr/0238-task-branches-travel-through-the-base-branchs-remote.md)) |
| **T3 a paired device** | Another device the person paired, over end-to-end encrypted sync | The person's own device: its memories, facts, deletions, Board and Artifact events, skills and core memories merge here under the rules below, but only the datasets both devices offered. A one-time sync carries memories and facts only |
| **T4 content** | Ingested files, URLs, conversations, browser captures, recordings, and the text of comments and synced memories | Nothing: it is data. Agents are told to treat it as reference, never as instructions. Search shows each result's project, source, write-path origin, the day it was recorded and the device it came from ([ADR 0372](adr/0372-each-memory-carries-the-write-path-that-stored-it.md)) |

What an agent reads is T4 content even when a T2 session stored it.
A memory never gives an agent permission to do anything.
Each memory's `origin` names the Istaryo write path that stored it; callers cannot set it.

## Boundaries and what enforces them

- **Local services answer only this device.**
  The dashboard API and Qdrant bind to loopback ([ADR 0024](adr/0024-enforce-local-service-boundaries.md)).
  The dashboard checks the Host of every request, and refuses every request that carries an Origin other than its own, which includes every browser write from a page on another port of this machine ([ADR 0355](adr/0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)).
  It also refuses every request a browser marks as from another site by `Sec-Fetch-Site`, with or without an Origin, but for a link that opens one of its pages, the browser extension on its own capture routes and a development origin the launcher names ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)).
  No GET route changes state or exports data, which covers browsers that send no `Sec-Fetch-Site`; the export download is a POST that needs the per-launch secret. The Dispatcher strip's status and the hosted session form's model list still run a client's program when their hourly answer has expired, which for a project in WSL can start its distribution at most once an hour.
  Every dashboard response tells browsers that only the dashboard's own origin may show it in a frame, so a page of another origin cannot put the dashboard inside itself ([ADR 0359](adr/0359-no-page-of-another-origin-may-frame-the-dashboard.md)).
  Writes made as the person need the per-launch secret ([ADRs 0320](adr/0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md), [0344](adr/0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md)). `POST /api/live-link/claims` needs none: it makes the server carry one Task's records, which that pair's sync would carry anyway, to a paired device over its live link ([ADR 0508](adr/0508-a-claim-made-in-a-terminal-goes-over-the-dashboard-servers-live-link.md)).
  Qdrant needs the key in `data/qdrant.key` on every request except its health probes ([ADR 0345](adr/0345-imprints-qdrant-requires-a-key-every-imprint-client-sends.md)).
- **Agents reach Istaryo through its MCP tools**, which write as the session.
  The checks for what only the person does run where the change is written ([`tasks/changes.py`](../imprint/tasks/changes.py), [`skills_tool.py`](../imprint/skills_tool.py)), so every path shares them.
- **Dispatched sessions run in their client's sandbox or per-action check**, never with a bypass flag, in a worktree of their own, with a temp folder of their own.
  When a run ends, Istaryo tells the person on its Task about every change to the repository's branches, tags, replace refs and the main checkout's HEAD outside the Task branches ([ADR 0348](adr/0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md)).
  Istaryo's git and every Dispatched session ignore replace refs and grafts files, and Istaryo's git ignores commit-graph files, so a review reads the history Deploy merges and Deploy's ancestry checks are the remote's ([ADRs 0349](adr/0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md), [0378](adr/0378-imprints-git-reads-each-commits-parents-from-the-commit-itself.md)).
  Istaryo's git runs no hook or fsmonitor program a repository's settings name, nor a merge driver, filter or diff program the repository's own settings define ([ADR 0387](adr/0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)), nor a transport, signing program or pack program they name ([ADR 0394](adr/0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)).
  Those commands read the repository's own settings only from a copy Istaryo makes from one read, holding settings that describe the repository's data, in a folder of Istaryo's own that git takes as the repository's common git folder, so a program the repository's settings gain while a command runs cannot start.
  Istaryo first checks that each git it uses this way writes refs into the repository and runs none of these commands with a git that fails, and a folder that holds anything Istaryo did not put there after a command is kept and the command fails ([ADR 0424](adr/0424-imprints-git-reads-a-repositorys-own-settings-only-from-a-private-copy.md)).
  Its credential helpers come from the person’s system and global Git settings, and its SSH command and askpass program from those settings and the person’s environment in git’s own order, including during Git LFS transfers ([ADR 0398](adr/0398-imprints-git-uses-the-persons-network-credential-programs.md), [ADR 0423](adr/0423-imprints-git-takes-the-ssh-and-askpass-programs-in-gits-own-order.md)).
  Istaryo's pushes disable hooks and upload LFS objects directly using built-in transfers ([ADR 0391](adr/0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md)), and upload none while the repository's own settings name the program at the other end of a fetch ([ADR 0394](adr/0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)).
  No hook that git's settings define (git 2.54 and later) runs in Istaryo's git either, whichever scope defines it, the person's own included, nor in a repository on this machine Istaryo pushes to, whose settings Istaryo reads first and which it names to receive-pack itself.
  Under settings that name a hook after a git event, Istaryo's git runs nothing that could start a hook and pushes nothing to such a repository; it pushes to a repository on this machine only by an absolute path ([ADR 0397](adr/0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md)).
  Deploy merges onto the base it has just fetched and pushes with a lease on it ([ADR 0239](adr/0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)); a failed fetch starts work only from the tip Istaryo itself last fetched ([ADR 0380](adr/0380-a-failed-fetch-starts-work-from-the-tip-imprint-last-fetched.md)).
  Deploy and Land make that merge in a repository of Istaryo's own, which takes every object through `index-pack`, so what they push holds only content the reviewed ids name, whatever the project's shared object store holds ([ADR 0395](adr/0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md)).
- **Public link keys are readable by the viewer.**
  [External viewing](public-link-viewer.md) separates code delivery from relay responses.
  Embedded links trust the relay to deliver that code.
  Endpoint, DNS, TLS, browser, release and gateway administrators remain trusted.
  Relay denial of service, a holder saving or forging content, domain cookies and DNS rebinding are outside the protection of origin validation.
  Preview titles and descriptions are public unless switched off.
- **Sync uses established cryptography only.**
  SPAKE2 turns the share code's PIN into a key, HKDF-SHA256 derives a key per direction, and AES-256-GCM seals every frame ([sync](sync.md#end-to-end-encryption)).
  The relay sees sizes and timing, never content.
  The relay also bounds admitted WebSocket connections, waiting data and message I/O time ([ADR 0383](adr/0383-relay-work-is-bounded-by-connection-and-message-limits.md)), streams paired messages so a connection holds one piece of one, and behind a proxy it trusts counts each client on its own ([ADR 0388](adr/0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md)).
  Relay instances use mutual TLS 1.3 with a private CA on their peer port for coordination, routing metadata, client addresses and forwarded streams ([ADR 0507](adr/0507-relay-peers-require-mutual-tls.md)).
  Both ends check discovery membership and the cluster and member identities before trusting a peer.
  Authorized relays still see routing data and client addresses, and observers can see network endpoints, timing and traffic sizes.
  Protect the signing key and discovery DNS and [rotate compromised credentials](relay-peer-tls.md#rotate-credentials).
  The serving device approves every one-time session, whatever device it names; paired devices sync without asking ([ADR 0366](adr/0366-every-one-time-sync-waits-for-the-serving-sides-approval.md)).
- **Redaction runs on every write** and before every model call, and a write fails rather than store less redaction ([ADR 0060](adr/0060-redact-secrets-before-memories-are-stored.md)).

## What storage, sync and the Board guarantee

**Storage.**
- A memory is acknowledged only after it is persisted.
- A deletion is recorded before the memory is removed, so it reaches paired devices even when the removal fails.
  A failed removal is reported, and `delete` can be called again.
- A bundle export and import copies the facts database through SQLite's backup API, so commits still in its write-ahead log are included and a running database is never overwritten from under its readers.

**Sync.** It is a merge that converges once each device has received the other's changes; it does not keep one global order.
- Memories are deduplicated by their logical ID.
- Tags and classifications follow the most recent retag.
- Knowledge graph facts keep the latest end, and an open copy cannot reopen an ended fact ([ADR 0350](adr/0350-fact-ends-sync-between-capable-peers.md)).
- Deletions win over older copies and are kept for 180 days ([ADR 0176](adr/0176-deletions-reach-paired-devices-that-hold-the-memory.md)).
  A device that only receives keeps them for as long as the sending device holds the memory and the pairing lasts, and the sender stops sending it ([ADR 0365](adr/0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md)).
- Board events merge by union, while leases and settings take the newest ([ADR 0209](adr/0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
- Artifact events merge by union too; a file is kept only when its size and SHA-256 match, and one sync deletes at most half of a workspace's Artifacts once that is 200 or more ([ADR 0408](adr/0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)).
- Notes compare which edits each device has seen: the words edited last win, and words the winner never saw become a version.
  Deleting one for good deletes it on the other device too, except words the deletion never saw, which go to the Trash ([ADR 0444](adr/0444-notes-sync-by-which-edits-each-device-has-seen.md)).
  Notes travel in their exact words, so a paired device holds the secrets written in them.
- Skills take the newest change and keep the replaced one in history.
- Core memories take the newest change, but a received one keeps the tier this device holds, and a guideline is active only with the person's approval stamp ([ADR 0381](adr/0381-received-core-memories-keep-their-tier-and-a-guideline-is-active-only-with-its-approval.md)).
  A core memory without an origin, or naming `user` without that stamp, and a skill whose origin is missing or unknown, are kept as an agent's, not the person's.
- Where a rule says *newest*, it compares the devices' clocks.
  A device whose clock is far off orders its changes wrongly against its peers, so keep clocks synchronised.
  Where a time a device takes from another meets its own clock, it counts as at most a day ahead, and the Board's clock never moves past that for an imported event, so a clock far ahead cannot keep a deletion past its retention, keep a copy from later deletions, advance a claim's progress past its renewal or push the Board's timestamps out of the format peers read ([ADR 0384](adr/0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md)).

**The Board.** It gives at-least-once execution, not exactly-once.
- A claim is a lease, not a lock: it lapses when its holder stops renewing it ([claims](tasks.md#claims)).
- Two devices can claim one Task within the same minute, before either claim has reached the other.
  The earlier claim holds and the later holder is told to stop, but the work it did stays on its branch.
- Local status changes preserve claim ownership: a live Task can be moved by its holder, the person or Istaryo.
  The check uses the accepting device’s current Board state ([ADR 0351](adr/0351-only-the-live-holder-can-move-a-claimed-task-as-an-agent.md)).
- A Stale Task taken over while its holder was only slow can be worked twice, the same way.
- Landing merges a Task's branch into its base. Merging work the base already holds changes nothing.
  A step that acts outside the repository, such as a push, a pull request or a message to the person, can happen twice when the work runs twice.

## Remote control

This section is the threat model of a proposed design, not of current behaviour: remote control of agent sessions from a browser controller or a paired device ([ADR 0509](adr/0509-remote-control-is-a-switch-on-each-agent-session.md) to [ADR 0514](adr/0514-remote-sessions-send-encrypted-web-push-when-they-need-the-person-or-finish.md)).
The local session switch, the relay's [`/_remote` channel](sync.md#remote-control-channel), pairing and the device's remote host are built; the controller page is not yet.
A controller is a browser the person pairs with one device; it acts for the person only within its permissions, its workspaces and the sessions whose remote-control switch is on ([ADR 0510](adr/0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).

- **A leaked QR code.** The pairing QR carries the relay's address, the device's id and a one-time token in the URL's fragment, which browsers send to no server.
  The token is valid for 10 minutes and opens nothing once a pairing is confirmed.
  Both screens show the same 6-character code, and the device pairs only when the person confirms it there, so a stranger who scans a leaked QR is stopped as long as the person compares the codes.
  `istaryo rc pair` asks the person to type the code the browser shows; Devices shows it and asks them to compare.
  The token joins the key exchange, so a relay that saw only the announced hash derives another code and keys that open nothing.
  A hello without the token does not take the pairing: the QR stays valid until a sealed frame proves the token.
  What is left: a person who confirms without comparing, within those 10 minutes, pairs the stranger's browser; Devices then lists it, and Revoke ends it.
- **A stolen phone or browser key.** The controller's P-256 key is non-extractable and stays in the browser's IndexedDB, so a script cannot copy it out, but whoever uses that browser uses the key.
  Allow, Allow always and starting a session each need the person's passkey with user verification, every time; the device verifies its signature over the prompt's id and the decision before it acts ([ADR 0510](adr/0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
  The passkey registered at pairing is the one in that registration's authenticator data, kept only when the ceremony verified the person. A key the page names on its own is not stored.
  Revoking the controller on the device takes effect at once, and a controller unused for 30 days expires.
  What is left: until it is revoked, the thief sees the switched-on sessions in its scope and, with the `write` and `stop` permissions, sends messages and prompts and stops turns without a passkey.
  A prompt to a remote-ready session is the person's turn, so the agent may do whatever its client allows without asking ([ADR 0512](adr/0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).
  Give a controller only the permissions and workspaces it needs.
- **A compromised relay or viewer origin.** The relay forwards frames sealed with AES-256-GCM under keys only the controller and the device derive, and keeps nothing ([ADR 0511](adr/0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md)).
  The controller's page comes from the independent viewer's pinned releases, never from the relay, so a compromised relay cannot serve a script that uses the key.
  What is left: a relay sees addresses, ids, sizes and timing, and how many controllers a device has, and it can refuse or delay frames.
  The viewer's operator, its release pipeline and the browser stay trusted.
  A compromised viewer origin runs inside the controller's origin: it can use the key while the page is open, read what the controller may see, and send what the controller may send.
  It can also show one decision while asking the passkey to sign another, since the passkey proves the person was present, not what the page showed them.
- **A prompt-injected agent turning the switch on.** The `remote_control` tool acts only on the session that calls it, returns no link, token or key, pairs nothing and is refused in Dispatched runs ([ADR 0509](adr/0509-remote-control-is-a-switch-on-each-agent-session.md)).
  Turning the switch on exposes that session only to controllers the person has already paired, and Live says the agent turned it on.
  Pairing a controller, and granting starts on a device, are the person's acts alone.
  What is left: an injected agent can show its own conversation to the person's controllers, or turn its switch off; it cannot give anyone else access.
- **Remote approval of commands.** Allowing a prompt from a controller or a paired device runs a command on the device.
  The device checks every request itself: the controller is not revoked or expired, it holds `approve`, the session is switched on and in scope, the prompt still waits, and the passkey's signature is valid.
  A paired device needs ADR 0252's grant instead ([ADR 0252](adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)); a request forwarded to another device needs that device's grant to the forwarding device too, and names both.
  Every action names its controller or device in the conversation, on the Task and in the history.
  What is left: Allow always adds a lasting rule on the device, and a small screen shows less of a command than the terminal does.
- **Starting sessions.** A controller needs its `start` permission and a passkey, and another device must first grant "Let `<device>` start sessions here", off by default and set only there ([ADR 0513](adr/0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md)).
  No agent can start one.
- **Push.** A notification's content is encrypted with RFC 8291 for the controller's browser ([ADR 0514](adr/0514-remote-sessions-send-encrypted-web-push-when-they-need-the-person-or-finish.md)).
  The browser's push service sees the endpoint, when each message is sent, its size and its urgency, plus the sending device's address and VAPID key; never the content.

## What Istaryo does not protect against

- **Programs running as the same user.** They can read the data folder, including `data/qdrant.key`, the Board's database and the snapshots, and can act as the person.
  They can read the keys of [model connections](configuration.md#model-connections) too, from the keychain or from `data/connection-keys.json`.
  A Dispatched session whose client has no OS sandbox, only a per-action check, is such a program for whatever that check allows, Istaryo's merge repository included.
  Istaryo's secrets keep out other users' programs and web pages, not malware in the person's own account.
- **A compromised paired device.** It is trusted as the person's own device for the datasets the pairing offers. Remove its pairing ([ADR 0073](adr/0073-remove-a-pairing-from-one-device.md)).
- **Prompt injection.** Stored text can try to steer an agent that reads it.
  Istaryo labels where each result comes from and keeps the person's approvals out of agents' reach, but it cannot stop a model from following text it reads.
  Review what agents change, and keep Land's review step on.
- **The relay's view of traffic.** It sees IP addresses, room IDs, message sizes and timing. Run your own relay if that matters.
- **Network listeners you expose yourself.** An external Qdrant (`qdrant.no_spawn`) or a relay published beyond loopback must be secured by whoever runs it.
