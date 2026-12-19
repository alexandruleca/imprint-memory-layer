---
title: Peer Sync & Visualization
description: Sync one Istaryo workspace between two machines through a WebSocket relay — one share code, end-to-end encrypted (SPAKE2 + AES-GCM), device approval, receive-only joins unless you choose to send, deduplicated import of precomputed vectors.
---
## Device provenance

Memory and graph origins survive sync; imported paths are references until mapped on the receiver. A received memory keeps the time it was first stored: its `timestamp` is the origin's `recorded_at` (else the sender's `timestamp`), never later than its arrival, so statistics and recent lists show when it was made; memories received before this are dated back once by upkeep ([ADR 0200](adr/0200-synced-memories-keep-the-time-they-were-first-stored.md)). Device identity does not partition shared knowledge or change vectors. Local identity/root mappings are not transferred. See [devices and portable project paths](devices.md).

## Peer Sync

Live sync copies one workspace between two machines through a relay that only pairs them by room and forwards frames. The serving machine prints a one-time share code; the other machine passes it to `istaryo sync`. Sessions are end-to-end encrypted with the code's secret part, so the relay — including the default public one — never sees it, the devices or the memories. Joining only receives unless you add `--two-way` or `--send-only`, and then you see which machine gets your workspace and confirm before anything is sent.

There is one implementation, [`imprint/sync_ws.py`](../imprint/sync_ws.py) (async-generator sessions that yield events). The CLI renders them in a terminal ([`imprint/cli_sync.py`](../imprint/cli_sync.py); `istaryo sync` is a thin Go wrapper that runs it), and the dashboard streams the same events over SSE. The relay itself is Go ([`cmd/relay.go`](../cmd/relay.go)). See [ADR 0018](adr/0018-single-sync-implementation-and-end-to-end-encryption.md).

Beside it, [`relay_cluster.go`](../cmd/relay_cluster.go) lets several instances act as one and [`relay_drain.go`](../cmd/relay_drain.go) ends one without losing its devices.
For [Public links](artifacts.md#public-links), [`relay_share_tokens.go`](../cmd/relay_share_tokens.go) decides which devices may share, [`relay_share_block.go`](../cmd/relay_share_block.go) takes links down and [`relay_present.go`](../cmd/relay_present.go) carries [Presentations](artifacts.md#presentations).

```mermaid
sequenceDiagram
    participant A as Machine A (serving)
    participant R as Relay
    participant B as Machine B (joining)

    A->>R: connect (room=7f3a9c21, role=provider)
    Note over A: istaryo sync serve [--workspace W] [--send-only or --receive-only]<br/>share code 7f3a9c21-PIN, workspace and mode shown on screen
    B->>R: connect (room=7f3a9c21, role=consumer)
    Note over B: istaryo sync 7f3a9c21-PIN [--workspace W] [--two-way or --send-only]

    B->>R: PAKE (SPAKE2 message bound to the room)
    R->>A: forward
    A-->>R: PAKE (SPAKE2 message)
    R-->>B: forward
    Note over A,B: both derive the session key from the PIN<br/>every later frame is AES-256-GCM, unreadable to the relay

    B->>R: sealed HELLO (hostname, user, os, fingerprint)
    R->>A: forward
    Note over A: cannot open it: wrong PIN, session ends<br/>paired session: accept, else ask [y/N]
    A-->>R: sealed 200 + grant {pull, push} + A's device, or 403
    R-->>B: forward
    Note over B: plan = grant AND own policy (receive-only by default)<br/>push planned: show A's device, ask [y/N]<br/>no phase left: fail with nothing to sync

    opt plan includes pull (A sends)
        B->>R: sealed GET /sync/pull
        A-->>R: sealed meta, batch x N, done
        Note over B: store precomputed vectors and facts, deduplicated
    end

    opt plan includes push (A imports)
        B->>R: sealed POST /sync/push, then meta, batch x N, done
        Note over A: store precomputed vectors and facts, deduplicated
        A-->>R: sealed ack {status 200, body: stats}
    end

    Note over A,B: a request outside the grant gets 403 and ends the session<br/>a frame that fails authentication ends the session, nothing from it is stored
```

The public relay at `wss://sync.quentistaryo.com` is the default. Pass `--relay` to use your own.
It answered at `sync.alexandruleca.com` and `imprint.alexandruleca.com` before; a pairing saved with either host, a `--relay` or code that names one and a `share.token` set for one all mean `sync.quentistaryo.com` now, so paired devices keep syncing without pairing again ([ADR 0432](adr/0432-the-relay-and-public-links-move-to-quentistaryo-com.md)).
Each room pairs one provider and one consumer. Frames sent before the other peer joins are delivered first and in order, so paired devices can reconnect in either order. Relays before v0.20.1 dropped those frames: when the consumer joined first, its key exchange was lost and automatic sync failed with "The other machine did not answer the key exchange" until one side's timing changed.

Each relay process accepts up to 128 rooms and 256 WebSocket connections, at most 64 of them from one client address.
Behind a reverse proxy every connection comes from the proxy's address, so without more, the proxy's clients share one address's limits: 64 connections and 4 MiB of waiting data for all of them.
`istaryo relay --trusted-proxy <ranges>` (addresses or CIDR ranges, comma-separated) counts a connection from those addresses under the client its `X-Forwarded-For` names: the right-most address there that is not itself a trusted proxy.
Trust only addresses that nothing but your proxies can connect from. When a CDN sits in front of your proxy, the proxy must trust the CDN's forwarded header and the relay must list the CDN's ranges too; [`docker-compose.relay.yml`](../docker-compose.relay.yml) trusts the private ranges of its overlay network, where only Traefik reaches the relay.
From any other address the header is ignored.
When the proxy in front of the relay cannot trust the CDN, for instance because other services share it, and the CDN is Cloudflare, `istaryo relay --cloudflare <ranges>` (comma-separated, or `@FILE` with one range per line and `#` comments) counts a client the trusted proxies name at one of Cloudflare's ranges under the `CF-Connecting-IP` Cloudflare set ([ADR 0420](adr/0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md)).
From any other address that header is ignored too, so a visitor who reaches the server directly cannot name another address; refresh the file from https://www.cloudflare.com/ips/ when Cloudflare changes its ranges.
A waiting room can hold up to 64 messages or 1 MiB. Up to 32 MiB is held across all rooms in a shared pool, with at most 4 MiB from one client address, and each room may always keep 16 KiB for its handshake outside those shared caps.
A paired room passes each message on as it arrives, in 64 KiB pieces, so a connection holds one piece rather than the message (up to 80 MiB); each piece read or written re-arms a two-minute deadline, and a message the relay stops partway, too large or stalled, never reaches the other peer as a whole message.
An unpaired room expires after an hour. A paired room stays open until a peer disconnects or a transfer stalls, so a one-shot pull whose silent side only receives can finish.
HTTP headers have a ten-second deadline, and idle HTTP keep-alive connections close after one minute. See [ADR 0383](adr/0383-relay-work-is-bounded-by-connection-and-message-limits.md) and [ADR 0388](adr/0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md).

Only WebSocket requests reach rooms, so protocol errors go to sync clients alone.
The relay serves a static [explanation](../cmd/relay.html) at the root and a 404 for unknown paths.
The page has no scripts or third-party requests unless the operator starts the relay with `--ga4-id G-…`, which adds the website's consent banner.
Google Analytics loads only after a visitor accepts and reports page views as `/` or `/not-found`, since a path may carry a share code.
Use `--privacy-url https://…` to give the banner a policy to link ([ADR 0194](adr/0194-website-and-relay-analytics-load-only-after-consent.md)).

`GET /health` returns the relay's `status`, `version`, number of open `rooms`, paired `sessions`, start time (`since`) and whether [push](#encrypted-board-notifications) is configured (`push`).
Each time both peers join a room counts as a session, including automatic reconnects about once a minute.
Counters live in memory and reset on restart.
Any origin may read it, so the website can show the public relay's status.

Add `--public-links-api-origin https://sync.example.com` to enable the [independent viewer API](public-link-viewer.md).
The client pins its paired relay, even if another relay reports the same sharing domain.
Only the sharing device sends a provider token.
For legacy installations `istaryo relay --public-links <share host>` also serves Public links at `https://<id>.<share host>/` ([ADR 0412](adr/0412-public-links-pass-through-a-relay-that-keeps-nothing.md)), and `/health` then adds `"public_links": "<share host>"`.
It also needs to know who may share through it ([ADR 0413](adr/0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)), and refuses to start with neither of these:

- `--public-links-tokens <file>` lets only devices holding a token the file lists connect to `/_share`. Each line is `<label> <token>`: the label names the person, the token is at least 32 base64url characters, and lines starting with `#` are comments. A device sends its token as `Authorization: Bearer <token>`; without a listed one the upgrade gets 401 and no WebSocket. The relay compares tokens in constant time, keeps only their SHA-256, and logs labels, never tokens. It reads the file again when it changes, at each `/_share` upgrade and every 10 seconds, once it has not changed for 2 seconds (a file rewritten in place is empty for a moment), and then closes the connections made with a token the file no longer lists. A malformed line is logged by its line number and skipped; a file that cannot be read keeps the tokens last read, while one that cannot be read at start stops the relay.
- `--public-links-open` lets every device that connects share, as ADR 0412 had it.

`/health` reports which one beside the share host: `"public_links_access": "token"` or `"open"`.
The relay takes `--flag value` and `--flag=value` alike, and refuses to start on any other argument beginning with `--public-links`, so a mistyped access flag never starts a relay without it.
A device sends its token only to the relay its `share.token` names, as `<relay host>/<token>`, only over `wss://` (or `ws://` to `localhost`) and only when that relay's `/health` reports `"public_links_access": "token"`.

`--public-links-block <file>` takes links down ([ADR 0414](adr/0414-a-relays-operator-can-take-a-public-link-down.md)).
For v2 take the 24 characters after `v-` as the id.
For v2 take the 24 characters after `v-` in the viewer or page name.
The file lists link ids, the first label of a legacy link's address, one per line and optionally followed by `# note`; `<id>-p`, its page's label, names the same link, and lines starting with `#` are comments.
A listed link's `GET /bundle` answers 410 with `Imprint-Share-Ended: taken-down`, and the viewer says the relay's operator took it down and clears the page's origin as for any 410; no device is asked for it, and its visitors' running requests are cut.
The relay still remembers which device announced the link, so removing the id brings the link back at once, for as long as it has left.
The relay reads the file again when it changes, at each `/bundle` request and every 10 seconds, once it has not changed for 2 seconds (a list rewritten in place is empty for a moment, and reading it then would lift every takedown); a malformed line is logged by its line number and skipped, a file that cannot be read keeps the ids last read, and one that cannot be read at start stops the relay.
The share host takes the form devices accept: a DNS name of at least two labels, or `localhost`, with an optional port; links use `http` only under `localhost`, where browsers treat plain HTTP as secure.
Only embedded delivery needs wildcard DNS and a wildcard TLS certificate for `*.<share host>`.
The relay serves embedded links on `<id>` and `<id>-p` and rejects v2 viewer and page names.
The apex and `sync.<share host>` can serve the relay page, `/health` and sync rooms.
The public relay does this on `quentistaryo.com` and accepts what it costs: a blocklist entry for one shared page could reach sync, and until the domain is on the list below, shared pages can read its cookies ([ADR 0432](adr/0432-the-relay-and-public-links-move-to-quentistaryo-com.md)).
A relay of your own avoids both.
Make the share host a domain of its own, such as `examplelinks.net`, used for nothing else and never a subdomain of a site with other uses, and list it on the [Public Suffix List](https://publicsuffix.org/submit/): each link's page runs its own scripts with its own origin, and until the list names the share host, a page can set a cookie for the whole domain that every other link's pages, and the relay's own page, then receive.
A domain apart from the relay's also keeps a blocklist entry for one shared page from reaching sync.
Every share response carries `Cache-Control: no-store, no-transform`, so a CDN in front of the share host, such as Cloudflare's proxy, keeps nothing and leaves the viewer's scripts, which its policy pins, as they are.
Devices hold one WebSocket to `/_share` and announce their links; the relay keeps only which connection announced which link id, in memory, and streams each visitor's `GET /bundle` from one of them, which the visitor's browser decrypts.
The relay never waits for one visitor while it reads a device's connection: what visitors have not taken yet waits at the relay, up to 128 MiB in all; once half of that is held, a visitor more than 4 MiB behind is cut and its request cancelled on the device, and when it is full the request furthest behind gives way.
A link takes at most 8 visitors at once, a device 16 and one visitor's address 32; a device's connection counts against the connection limits above, not the rooms; a bundle is at most 64 MiB; a stream that stalls for two minutes, or a visitor who takes nothing for 30 seconds, is cut; and the relay pings each device every 30 seconds and closes a connection from which nothing, pong or data, arrives within 10, so a device that sleeps stops getting visitors.

A device can also present a link it announced ([ADR 0418](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md); the messages are in [Public link channels](public-link-channels.md)): it sends sealed pieces of the page's events over the same `/_share` connection, and the relay passes each one to the visitors following on `wss://<id>.<share host>/.imprint/present`, reading none of them.
The relay takes a Presentation's messages only for links that connection announced and ends the connection on anything else; a piece is at most 1 MiB of base64url text.
`--presentation-visitors N` lets N visitors follow one Presentation, 50 by default and at most 4096; the next one gets 503, one address may follow with at most 64 (or N, if more) at once before getting 429, and an instance holds 4096 followers in all.
Each visitor may fall up to 8 MiB behind; then it is closed with 1013, so it never slows the others or the device, and the viewer reconnects and follows from the next key batch, which the relay asks the device for, at most once a second.
Every Presentation queue of an instance, its visitors' and what it holds for other instances, draws on one pool of 128 MiB, apart from the bundles' 128 MiB. A piece that many visitors wait for is held once, so the pool counts what the instance really keeps; each visitor still counts it against its own queue. When the pool is full, the queue furthest behind is cut the same way.
A browser opens one only from the link's own page (its `Origin`). The relay first sends the visitor a number of its own. After that, a visitor may send only its sealed presence: its name, pointer and pings ([ADR 0425](adr/0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md)). The relay closes the visitor for a frame over 1 KiB, a frame of another kind, or frames faster than 20 a second beyond a burst of 60. While the link is presented, the relay passes each presence message, unread, to the presenting connection alone, and tells that connection when a visitor leaves. When 64 KiB of presence already wait for a slow device, the relay drops new presence rather than hold up the Presentation.
The Presentation ends for its visitors when the device stops it, when its link is withdrawn or taken down, and when the device's connection is lost.
Over several instances it lives at the link's home ([ADR 0415](adr/0415-relay-instances-find-each-other-and-forward-connections.md)), to which other instances forward its visitors, and the device's pieces on a stream of their own that only an instance can open: a client's request, forwarded or not, never reaches it.
When the members change, the old home closes its visitors with 1012, those still waiting for a Presentation too, and they reconnect to the new home; a visitor whose home cannot be reached goes to the next in line, or gets 503.

**Dead sockets free their role.** The relay pings every client of a sync or live-link room every 30 seconds too ([ADR 0416](adr/0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md)).
It closes a client from which nothing, pong or data, arrived within 10 seconds of a ping, unless the relay was still writing to it or passing its data on, so a slow receiver in a long transfer is not cut.
The closed client's role in the room is then free within 40 seconds of its socket going silent, so a device whose network changed can rejoin its own room instead of waiting for TCP to give up on the old socket.
A newcomer to a role whose holder answers is still refused with 1008, so nobody who knows a room's name can push out a working peer.

**A relay told to stop drains.** On SIGTERM it answers `/health` with 503 and `"status": "draining"`, so a proxy that checks it stops routing there.
It closes every client socket with 1012 "service restart", forwarded ones included, and ends once they have all closed or after 10 seconds; a second signal ends it at once.
A client that arrives meanwhile gets 1012 on a WebSocket and 503 with `Retry-After` on any other request.
After a 1012, and only then, a paired device's sync worker, a live link and the share provider connect again within 0 to 5 seconds, at random so they do not all arrive together, instead of after their usual wait; any other close keeps it, so a relay that keeps failing is not hammered.
A paired sync cut by the close resumes from the chunks the other device already acknowledged (below), while a one-shot `istaryo sync <code>` session has to be started again.
Devices of earlier releases treat 1012 as any other close and come back at their usual pace.

**Several instances act as one** with `istaryo relay --peers <dns name> --peer-tls-cert <file> --peer-tls-key <file> --peer-tls-ca <file>`.
The relay resolves the cluster name every 10 seconds and asks the other listed instances whether they are there and draining ([ADR 0415](adr/0415-relay-instances-find-each-other-and-forward-connections.md)).
The private peer port (`--peer-port`, default 8431) requires mutual TLS 1.3 for every call and forward ([ADR 0507](adr/0507-relay-peers-require-mutual-tls.md)).
Each side verifies the other against the private cluster CA, the cluster name and the member's address before trusting routing or a forwarded client address.
See [peer certificates and migration](relay-peer-tls.md) before upgrading an HMAC-only cluster.
A standalone relay needs no peer certificates.
Each sync or live-link room and each Public link has a home instance, chosen from its name by rendezvous hashing over the instances that answer and do not drain.
An instance that misses a call is passed over until it answers again, but its homes keep what it told them until it has been silent for a minute or comes back as a new instance, so a blip does not cut its links off or split its rooms.
An instance a client reaches asks the home where the room or link lives and forwards the whole request or WebSocket there, byte for byte, over the peer port; a room not live anywhere opens at its home.
A device's `/_share` connection stays on the instance it reached, which tells each of its links' homes about them; a visitor's requests go to the link's home and on to an instance where a device announced the link.
A room or link in use never moves when instances come or go: one that opened elsewhere while the instances were changing reports to its home, and when a room turns out to be open on two instances, the client waiting alone on the instance that reports it gets 1012 and reconnects to the other.
Only a draining instance hands off what it holds, by closing its clients with 1012.
Each instance counts its own limits, so with N instances the relay holds N times the rooms and connections above, and one client address can reach N times its per-address limits; a forwarded connection counts on both the instance it reached and the one that serves it.
Every instance must read the same share tokens and block list, since each checks a device's token where the device connects and the block list where the visitor arrives.
`/health` then adds `"instance"`, an id the instance draws at start, and `"peers"`, the number of other instances it sees.
[Docker](docker.md#several-relay-instances) shows a Swarm setup.

**What transfers** (from the selected workspace only):

- Qdrant points — content, metadata **and the stored vector**, streamed in batches.
  Each record carries the `embedding_identity` of the runtime that made its vector, even when another device forwards it.
  The importer checks [embedding profile compatibility](#embedding-profile-compatibility) and deduplicates by logical ID.
- Tags follow the latest retag. A memory the receiver already has keeps its content and vector, but takes the sender's tags, type and LLM-tagged flag when they were set more recently (`tagged_at`, stamped by `istaryo retag` and background LLM tagging). So a memory created on one machine and retagged on the other gets the new tags on both. Ties keep the local tags. A retag always stamps past the tags it replaced, so the order holds even when the devices' clocks disagree. Memories retagged before this existed carry no stamp and stay as they are until their next retag ([ADR 0051](adr/0051-synced-tags-follow-the-latest-retag.md)).
- Complete redacted source snapshots and character-span manifests, as bounded compressed checksummed frames after the point batches. Only complete validated transfers publish. Newer source update times win for heads; points still merge without deletions. Purge exclusions and project placement apply: a source a purge excluded is neither offered nor sent, even while an interrupted purge has left its snapshot here. Snapshot bundles include `source-snapshots.jsonl`. See [source memory](source-memory.md) for version compatibility and clock-skew limits.
- Knowledge graph facts are streamed in batches and deduplicated by `(subject, predicate, object, valid_from)`. An open copy cannot reopen an ended fact. Capable paired devices propagate the latest end time. A pair with an older release exchanges missing facts by key until both devices support updating end times ([ADR 0350](adr/0350-fact-ends-sync-between-capable-peers.md)).
- Project placement rules (moves), with when each last changed and moves back as removed rules, to a peer that offers them. The receiver takes a rule newer than its own and moves its own copies of the memories it governs, as a move made there; when a job holds the queue, an `apply-placements` job does it next. Rules stream before memories, so memories that follow are placed by them ([ADR 0134](adr/0134-placement-rules-and-organize-proposals-sync.md)).
- Organize's proposals and decisions, newest change winning, to a peer that offers them, with quotes and previews redacted again on arrival.
- Memories that wait for LLM tagging, to a peer that offers them: the receiver marks those it has not classified as waiting too, so a device that runs LLM tagging tags them, and their tags come back like any classification. Each sync also says whether the device runs LLM tagging; with `tagger.llm` off and `tagger.peer` on (the default), a device paired with one that tags marks its new memories for it and never loads a tagging model itself ([ADR 0138](adr/0138-memories-that-wait-for-llm-tagging-travel-to-a-paired-device-that-tags.md)).
- **Not** transferred: other workspaces, the WAL, config, the trust list, workspace roots and purge exclusions. Memories and facts that arrive from a source you purged on the receiving device are left out there and counted as skipped, and everything else is stored. This holds for paired devices and a one-time sync; a snapshot bundle is still refused whole while the workspace has purge exclusions, since restoring it would bring the sources back. A local path exclusion still allows another device's memories and saved source text at that path.
  When a purge stops after saving its exclusion, a synced project move skips the excluded chunks and snapshots and moves the remaining sources.
- Moved memories travel with their origin project, and each device computes IDs from its own placement. A peer on an older version gets no rules and keeps its own layout; copies dedupe instead of undoing a move ([ADR 0036](adr/0036-move-memories-between-projects.md)).
- Imported records are evidence, not authority: `istaryo refresh-urls` (and the MCP refresh) re-fetch only URLs this device recorded, never URLs that arrived through sync.
- A satellite device, such as the Android app, takes none of the points, snapshots and facts above, only the extra datasets both devices offer ([ADR 0509](adr/0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)).

### Core memories

Core memories ([ADR 0129](adr/0129-core-memories-are-user-approved-and-start-every-session.md)), guidelines and records alike ([ADR 0143](adr/0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md)), belong to no workspace, so every paired workspace's sync carries them. Each is one record, and the newest change wins: approving, retiring or editing one on any device holds on all of them. A device sends them only to a peer whose handshake offers them and says it tells guidelines from records (`core_tiers`); a release before that would give every record to its sessions, so it is sent none, though its own still arrive and take the tier their origin gives. Only the device that runs LLM tagging for a pair drafts guidelines in the background, so two devices do not propose the same ones. Meeting recordings' transcripts sync as ordinary memories; their audio syncs only where both devices turn it on (below).

A received core memory is kept only in a state a change on a device could give it ([ADR 0381](adr/0381-received-core-memories-keep-their-tier-and-a-guideline-is-active-only-with-its-approval.md)).
One held here keeps its tier, since no change moves a core memory between guidelines and records.
A guideline is active only with the stamp the person's approval gives it (`approved_at`); one that arrives active without it waits as a proposal on the Core memories page.
A core memory without an origin, or that names `user` without that stamp, is kept as an agent's.

### Meeting recordings

Recordings stay on the device that made them unless **Settings → Device sync → Sync recordings** (`sync.recordings`, off by default) is on at both ends ([ADR 0177](adr/0177-recordings-travel-between-devices-that-both-turned-it-on.md)). Then each finished recording, its audio, details, transcript and speakers' names, reaches the other device by itself, end-to-end encrypted like the rest of sync; the transcript's memories sync either way, as memories. The audio goes in 1 MiB pieces, each stored and acknowledged before the next, into a partial file that becomes the recording only once its size and SHA-256 match, so an interrupted transfer resumes where it stopped, and audio the other device already holds is not sent again. Deleting a recording, or only its audio, on one device does the same on the other. A recording larger than `audio.max_file_size_mb` is not received. Audio from a release that did not yet give it its length and seek index is given them on arrival, and that newer version goes back to the sender ([ADR 0184](adr/0184-a-recordings-audio-states-its-length-and-can-be-sought.md)); audio that cannot replace the copy held, as when Windows has it open, is sent again by the next sync. The relay forwards ciphertext and keeps nothing, but sees how much passes and when, so it can tell roughly how long a recording is.
A device with `recordings.transcribe_here` off leaves transcription to a named paired device: the untranscribed recording travels, that device transcribes it when it arrives, and the newer version comes back ([ADR 0512](adr/0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md)).
A satellite, such as the Android app, turns recordings sync on for itself and is sent back only the recordings it made, with their transcripts, never the laptop's own meetings ([ADR 0517](adr/0517-a-satellite-is-sent-only-the-recordings-it-holds.md)).

### Skills and personas

Skills and personas ([ADR 0168](adr/0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md)) also belong to no workspace, and travel the same way: one record per item, the newest change wins, sent only to a peer whose handshake offers them. The version a received change replaces stays in the receiving device's history, which never syncs. A device writes the items it receives into its own clients' folders at once ([ADR 0169](adr/0169-skills-and-personas-are-written-into-the-folders-clients-read.md)); see [skills and personas](skills.md).

An item whose origin is missing or unknown here is kept with the origin `agent`, not as yours ([ADR 0381](adr/0381-received-core-memories-keep-their-tier-and-a-guideline-is-active-only-with-its-approval.md)).

A workspace's [Board](tasks.md) travels with that workspace between paired devices, as the extra dataset `tasks`, sent only to a peer whose handshake offers it ([ADR 0209](adr/0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)). Its manifest lists the Board's events, which never change and merge by union; each claim's latest lease renewal; the workspace's settings, such as what agents take unasked, where the newest change wins; and the comments you have read. Arriving text is redacted again, a deleted Task's events lose their content on every device, and two Tasks given the same id are told apart the same way everywhere ([ADR 0218](adr/0218-imprint-renames-a-task-whose-id-another-device-gave-out.md)). Agents' names and what each agent session has read stay on its device. A one-shot `istaryo sync` session and snapshot files do not carry the Board.

A workspace's Artifacts travel with it too, as the extra dataset `artifacts`, while **`artifacts.sync`** is on, as it is by default, at both ends ([ADR 0408](adr/0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)). Its manifest lists each Artifact event and each file a kept Version needs, with how many bytes of it the device holds. Events merge by union, as the Board's do, so Versions published at once on two devices both appear, with the same number, on both. A device sends the files the other device lacks and needs, and those of the new Versions it sends, end-to-end encrypted like the rest: at most 1 MiB of file bytes a stream, each stored and acknowledged before the next, into a partial file kept only once its size and SHA-256 match, so an interrupted transfer resumes where it stopped. No device asks for the files of a pruned Version or a deleted Artifact. A delete is an event and never expires: the Artifact and its files go on the other device, and one sync never deletes more than half of a workspace's Artifacts once that is 200 or more; a larger deletion is refused and reported like memories'. Two Artifacts given the same id on two devices are told apart as Tasks are. A device that turns `artifacts.sync` off keeps what it has and neither sends nor receives Artifacts; a one-shot session does not carry them.

Your [Notes](notes.md) in a workspace travel with it as the extra dataset `notes`, while **`sync.notes`** is on, as it is by default, at both ends ([ADR 0444](adr/0444-notes-sync-by-which-edits-each-device-has-seen.md)).
A Note goes in its exact words, secrets included, with its versions and its place in the Trash, in batches of at most 4 MiB; one longer than that goes without its oldest versions.
Each Note carries when each device last edited its words, so a device can tell an edit that saw the other device's words from one that did not, and keeps the second kind as a version.
A Note deleted for good leaves a marker for 180 days, so a device that was away does not bring it back; one away for longer can, and so can the sender of a one-way pairing after that time.
A one-time session and snapshot files carry no Notes.

### Reminders

Reminders, timers, scheduled jobs and questions ([ADR 0513](adr/0513-reminders-sync-between-paired-devices.md)) belong to no workspace, so every paired workspace's sync carries them as the extra dataset `reminders`.
Each entry is one record, and its newest change wins: an edit, a pause or a deletion on any device holds on all of them.
Each occurrence's alert is one record, keyed by its entry and its time.
Marking it done on any device marks it done everywhere, and a later snooze from a device that had not heard yet does not reopen it.
A snooze changes the alert's next time on every device.
A device sends them only to a peer whose handshake offers them; a release before that is sent none and is not broken by them.
A reminder or timer alerts on every device that holds it.
The Android app rings it with an exact alarm and a notification with Done and Snooze, and done or snoozed there travels at the next exchange ([ADR 0519](adr/0519-the-android-app-rings-synced-reminders-with-one-exact-alarm.md)).
A job fires only on the device that created it, and a prompt is answered once, by that device.
The change stamps a paired device sends are held to a day past this device's clock ([ADR 0384](adr/0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md)).
An entry's due time is kept as sent.
Firing bookkeeping that keeps an occurrence from firing twice stays on each device.
Deletions use the existing deletion records, so a deleted entry does not return from a device that was offline.
A one-time session and snapshot files carry no reminders.

### Automatic sync between paired devices

A one-time sync stays one-time unless **both** devices enable automatic pairing.
In the dashboard, check **Enable automatic sync with this device after pairing**
on Serve and Receive before starting. Choose the workspace and direction first;
joining still defaults to receive-only. The existing approval and send
confirmation apply. A declined push is never remembered as permission to send.
The success note confirms when pairing has completed.

```bash
# Device A: offer pairing for this workspace
istaryo sync serve --workspace team --remember
# Device B: receive and send, after confirmation; workspace names may differ
istaryo sync <code> --workspace team-local --two-way --remember
# Keep this running on each device, or leave each dashboard/backend running
istaryo sync watch
```

The backend reconnects through the same relay using a new, private pair capability,
not the old share PIN or a device fingerprint. It verifies the paired workspace
mapping and only runs the approved directions. About once a minute, when both
workers can connect, each device lists what sync can change without reading
vectors (each memory with its classification stamp, each fact with its end time
when supported, each source snapshot with its update time), the devices swap these lists, and each sends
only what the other lacks or holds an older version of. An unchanged workspace
sends nothing else. The records travel in chunks of up to 200 memories (with
their vectors) or facts, or one source snapshot, and the receiver stores and
acknowledges each before the next, so an interrupted sync keeps what arrived
and the next attempt sends the rest. The sender prepares the next chunk while the other device stores the last ([ADR 0123](adr/0123-a-paired-sender-prepares-the-next-chunk-while-the-last-is-stored.md)). An attempt runs as long as it makes
progress and stops after 10 minutes without any. Both devices need a compatible
delta protocol version. A peer without it gets and sends whole workspaces
([ADR 0116](adr/0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md)).
To [pair an Android phone](../android/README.md#pair-with-a-laptop), choose two-way automatic sync when serving the workspace.
The dashboard renders the same share code as a QR locally, including the address of a custom relay.
Scan it in the unlocked app, unlock again on return from the camera and check both devices before approving.
The phone shares its one local workspace with every approved laptop.
Its foreground service requests an exchange when the app opens.
A network-constrained periodic worker also requests exchanges while the app is closed.

A **satellite**, such as the Android app, says `satellite: true` in this handshake ([ADR 0509](adr/0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md), `sync.satellite`).
It is sent no memories, facts, source snapshots or memories that wait for tagging, and sends none; it exchanges the Board, Notes, Artifacts, core memories, skills, personas and reminders, and recordings where both devices turn them on.
Its manifest lists only those, so it reads no Qdrant and loads no embedding runtime, and a device lists a satellite the same small manifest, so the phone sees no key of a memory, fact or snapshot.
Pairing with a satellite skips the whole-workspace sync that follows a desktop's pairing: the session ends once paired, whichever side the satellite is on, and the paired exchange brings the rest. A satellite takes no one-time sync.
Every device that can serve one says `satellites: true`; a satellite stops before any transfer with a device that does not, and says that device needs an update.
A device records at every handshake whether its peer is a satellite, and its Dispatcher neither waits for a satellite nor sends it claims ([exchanging at once](#exchanging-at-once-for-the-dispatcher)).
A satellite says so already in the first authenticated message of the handshake, which is stored with the time the pair was seen, so a handshake that ends early never makes it a device to wait for.
Received records are redacted again before they are stored; with
`redact.privacy_filter` on, that takes about a second a memory on a CPU, so a
first sync of a large workspace can store for hours, unless the sending device
runs the filter on a GPU and marks what it sent (see
[secret redaction](#secret-redaction)). A device storing a chunk
says so every 30 seconds, which counts as progress, and both devices show
*storing* meanwhile ([ADR 0120](adr/0120-a-device-storing-a-chunk-says-so.md)).
Whether the receiver needs to embed a memory depends on [embedding profile compatibility](#embedding-profile-compatibility) and redaction.
Turning off the app, network outages or an unavailable relay delay sync.
`watch` runs in the foreground and pairing installs no startup service.

**Devices and sync → Paired devices** (under the dashboard's gear) shows the relay, local/remote workspace, direction,
last completed sync with what it received and sent, when the devices last found
nothing to change, and the last connection problem. While an attempt runs, the
device shows what it is doing: waiting for the other device, comparing the
workspaces, then sending, receiving or storing records, with how many of how
many and a progress bar. Any process's worker keeps this on the pairing record,
so the dashboard shows it whether the dashboard or `istaryo sync watch` runs the
sync. The Devices and sync page has a tab each for paired devices, live sync and snapshots;
the address keeps the open one (`/sync/#live`). Each device's actions
menu (**⋯**) holds **Pause automatic sync**, which stops workspace transfers
from either side, **Resume automatic sync**, which needs no new code, **Stop
syncing this workspace…**, **Forget on both devices…** and **Remove from this
device…**. CLI equivalents:

```bash
istaryo sync peers
istaryo sync disable <pair-id>
istaryo sync enable <pair-id>
istaryo sync end <pair-id>     # this workspace only; asks for confirmation
istaryo sync end <pair-id> --here  # the same, without waiting for the other device
istaryo sync forget <pair-id>  # the device, with all its workspaces; asks for confirmation
istaryo sync remove <pair-id>  # this device only, now; asks for confirmation
```

**Stop syncing this workspace…** ends one pairing and leaves the device paired for
its other workspaces. Transfers stop here at once. The pairing shows **Ending**
until both devices next connect, and then both delete it; with the last pairing,
the trust between the two devices goes too. Both keep the memories they have.
**Drop this pairing now…**, on a pairing that is ending, deletes this device's side
without waiting: the other device is not told, so end it there the same way. A
device on a release that cannot end one pairing shows it as paused by the other
device until it is updated.
[Deleting a workspace](workspaces.md#workspaces) ends its pairings like this. See
[ADR 0500](adr/0500-one-workspaces-pairing-can-end-without-the-others.md).

**Forget on both devices…** requires confirmation and affects **all paired workspaces
with that device**. It revokes automatic transfer locally and removes the device
from the trust list earlier releases kept immediately. When both workers reconnect, an encrypted
notification causes the other device to forget this one too. While it is offline,
the interface says **remote removal pending**. Keep Istaryo running on both to
finish; the relay does not store an offline revocation mailbox. A lost final
acknowledgement may leave a pending notification rather than a false success.
Existing memories remain on both machines; forgetting cannot retract knowledge
already shared. Pair again with a fresh code to restore authorization.

**Remove from this device…** is for a device that will not come back: uninstalled,
reset or lost. It has its own confirmation, also affects all paired workspaces
with that device, and deletes this device's side at once: the pair records with
their relay room, pair secret and sync checkpoints (the store overwrites deleted
rows), its entry in the trust list earlier releases kept, and any session running for it (a worker in
another process stops within its two-second management tick). Nothing is sent;
neither the relay nor the other device is contacted. It works on an active or
paused pairing and on one whose removal is pending. **Paired devices** highlights
it when a forget is pending or the device has not answered for 7 days (since its
last contact, or since pairing if it never reconnected).

The other device is not told. If it comes back, it still holds its pairing and
keeps trying the paired room, where this device no longer appears, which to it
looks the same as this device being offline. Each of its attempts ends with
*The other device hasn't answered since 2026-10-19 14:03; it may be offline or
have removed this pairing*, with the time of its last contact: after 90 seconds
when it joins the room (the higher device id), after 10 minutes without an
answer when it opens the room.
**Paired devices** shows it as the last connection, and `istaryo sync peers` as
`last_error`. After 7 days without contact its **Paired devices** also
highlights removal: remove the pairing there the same way. The protocol cannot
tell a removed pairing from an offline device without that device answering,
so the message names both. Stopping an attempt on purpose (pause, forget,
remove, closing Istaryo) records nothing. See
[ADR 0073](adr/0073-remove-a-pairing-from-one-device.md).

Pause/forget control frames run before opening either index, so revocation also
works after a workspace is removed or embedding settings become incompatible.
Automatic data transfer never recreates a deleted workspace implicitly.

Pair credentials live only in `data/sync-pairs.sqlite3` (0600 on Unix; the data
directory ACL applies on Windows) and are omitted from peer API responses,
exports and snapshots. Back up this data directory as sensitive local state.
Do not clone its device identity or pairing database onto another machine.
The relay can correlate a stable opaque pair room but cannot read credentials,
device names, workspace names or memories. Protocol-2 peers without this optional
pairing extension can still perform one-time sync.

Istaryo checks the pairing database's integrity whenever it opens it and
rebuilds its indexes when the check fails. Earlier Windows releases opened the
file in text mode, and the C runtime then removed its last byte whenever that
byte was 0x1A, which happened after about 26 automatic syncs. Sync stopped and
**Paired devices** reported "database disk image is malformed". The pairings
themselves were intact, so the first open after updating repairs the file and
automatic sync resumes. A database the rebuild cannot repair is reported with
its path. Pair the device again after moving that file aside.

Sync is a deduplicating **merge** that also carries deletions
([ADR 0176](adr/0176-deletions-reach-paired-devices-that-hold-the-memory.md)).
After the manifests, each device names, in the direction data may flow, the
memories the other holds that it deleted; nothing the other never held is
named, so no device learns the ID of a memory it did not have. The other device
deletes its copy when it is older than the deletion and passes the deletion on
to its own pairings, and no device imports a memory older than a deletion it
holds, so one that was away cannot bring it back. Deletions are kept 180 days.
A copy is older when it was recorded before the deletion, or at or before the
copy the deletion deleted, by the time that copy's origin recorded it, which
the deletion carries ([ADR 0353](adr/0353-a-deletion-also-covers-the-copy-it-deleted-by-its-origins-time.md)).
So a device whose clock lags keeps its deletions. A memory stored again after
a deletion stays when the device that stores it again records it no earlier
than the deletion and later than the copy deleted. A device on an older release
compares by the deletion's time alone.
A deletion's time from another device is held to at most a day past this device's clock, and a copy counts as recorded at most a day after it was first stored here, so a deletion still expires after its 180 days and a later deletion still reaches every copy; a copy's own time stays as its origin recorded it ([ADR 0384](adr/0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md)).

A device that only receives from another, as a join does by default, cannot make it delete anything.
It names its deletions to that device as refused instead ([ADR 0365](adr/0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md)).
The sender keeps its copies and stops sending those the refusal covers; a copy it records again later still comes through.
The receiving device keeps each refused deletion past the 180 days, for as long as the sender holds the memory and the pairing lasts.
It drops one when the sender no longer holds the memory or it holds the memory again itself, and drops them all when the pairing is removed or the device is paired again.
A refused recording lasts until this device holds it again or the pairing ends, since the sender lists only finished recordings; it is refreshed only while both devices sync recordings ([ADR 0385](adr/0385-a-refused-recording-lasts-while-its-pairing-does-and-a-removed-pairings-refusals-are-swept.md)).
Refusals of a pairing that no longer exists are swept at the next sync.
Past the 180 days it asks no device to delete that memory, since a device that applied the deletion would drop it at once as expired; a device it also receives from is told the memory is refused, and stops sending it.
A sender on an older release ignores the refusal and keeps sending the memory, which the receiving device keeps out.

| Deleted here by | Deleted on paired devices |
| --- | --- |
| You: the `delete` tool, deleting a recording, `istaryo purge` | Yes, any memory; a deleted recording's folder too, where recordings sync |
| A newer version of a file, URL or inline source; an emptied file; a rewritten project profile | The chunks this device recorded; another device's chunks of its own version stay |
| A file gone from disk (refresh) | No: its memories may still matter on the other device. This device keeps the file's snapshot for a while, marked missing; the mark does not travel ([ADR 0196](adr/0196-a-file-gone-from-disk-keeps-its-snapshot.md)) |
| `istaryo scrub` | No deletion record: the redacted version supersedes it as before, and no hash of the removed secret is kept |
| Moves, wipes, removing a workspace | No: placement rules carry moves |

One sync deletes at most half of a workspace (and at most 200 memories in a
small one); a larger request is kept, not applied, and the paired device line
says so. The dashboard's paired devices list what the last sync deleted. The
digest check scans local exported records, and imports can cause one extra
deduplicating pass. See [ADR 0020](adr/0020-explicit-pairing-and-automatic-workspace-sync.md).

### Encrypted Board notifications

The device where a Question was asked, a Task entered Review for the person, or an agent or Istaryo addressed a comment to `user` sends the notification after the Board commits the change.
Review follows Needs you and skips Tasks a Dispatcher will review here or on another device.
Importing the same events by sync or live link sends nothing.
The device that runs an agent waiting for the person's answer, a Claude Code permission prompt or question or a hosted session's request, sends one notification to every phone paired with it, if the prompt still waits 15 seconds after it was asked. It names only the client and whether it asks a question or for permission, never the command, the question or the folder. Cursor's ten-second offers send nothing.
Run `istaryo config set sync.push false` on a sending device to silence it while keeping sync on.
On a phone this also withdraws the request for notifications at its next exchange with each device.

The phone supplies its current subscription to `sync_pairs.set_push_subscription` at startup and on rotation.
The encrypted paired snapshot then includes `web_push` with an HTTPS `endpoint` and `keys` containing the uncompressed P-256 public key `p256dh` and 16-byte secret `auth`, both base64url.
An absent field withdraws a previous subscription even when the workspace has no changes.
Devices without push support omit it and sync as before.
Only active, unpaused pairs that send this workspace to the phone can notify it.
The subscription stays with the other pair credentials in the private pairing database and is omitted from the dashboard, CLI listings and snapshot exports.
Exclude that database and the device's private VAPID signing key `data/vapid.pem` from portable backups.

The [sender](../imprint/web_push.py) encrypts the kind, redacted Task title, Task id, stable Task uid and event id (for an agent, its prompt's id) with [RFC 8291](https://www.rfc-editor.org/rfc/rfc8291) and authenticates the request with VAPID.
It sends only visible notifications at high urgency, with a five-minute lifetime.
Delivery runs in the background and can be missed if the service is unreachable, the queue fills or the sending process exits.
The phone can still catch up by sync.

The optional [relay gateway](docker.md#encrypted-web-push-on-your-relay) uses `--push-credentials FILE`, `--push-key FILE` and `--push-host HOST` and reports `"push": true` or `false` on `/health`.
It opens the sealed FCM token and forwards ciphertext without retaining the registration or learning the title ([ADR 0511](adr/0511-a-phone-is-woken-by-encrypted-web-push-through-a-stateless-gateway-on-the-relay.md)).
Only `push.quentistaryo.com` is trusted by default.
For a private gateway or a UnifiedPush distributor, set `sync.push_hosts` on each sender to the exact trusted hosts, for example `istaryo config set sync.push_hosts push.example.org,ntfy.example.org`, then sync again.
UnifiedPush receives the same encrypted POST directly and needs no Firebase gateway.

### Live link between paired devices

While the dashboard server runs, it keeps a live link with each paired device it both sends to and receives from ([`live_link.py`](../imprint/live_link.py), [ADR 0251](adr/0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
It carries another device's agents for the Agents page, claims and requests from a satellite.

- **A room of its own.** The link meets in a relay room whose id is an HMAC of the pair's room keyed by its secret. It is the room of the active pair with the lowest id, so a device paired in several workspaces has one link with that device. The same key exchange on the pair's secret seals it end to end, the lower fingerprint opening the room; a device that answers there under another identity closes it.
- **Which devices.** A link needs active, enabled pairs in both directions. A pair set to receive only or send only, a paused pair and a forgotten or removed one open none, and pausing, forgetting or removing closes a running link at once. Pausing one of several pairs keeps the link and hides that pair's workspace on both devices.
- **What it carries.** A versioned hello naming each device's active, enabled pairs with the other, a new list when one is paused or resumed, requests that get an answer or a refusal within their timeout, and the device's Live report every 3 seconds while the other device watches. A report holds only the agents in workspaces of pairs both devices have on, in the direction they send; Board holders of other devices, prompts of sessions Live does not show and today's token totals stay on the device. A frame carries at most 4 MiB; a larger one, or one the device cannot read (not JSON, an id that is not a short string, an unknown kind), is refused and the link stays.
- **Conversations on request.** Op `trail` asks for one agent's conversation page (`{agent, after?, before?}`). The agent's own device reads and redacts it as its own panel does, only for agents the pair shares; an unknown or unshared agent is refused. A hosted session uses that device's hosted record reader. The reply re-checks the agent's workspace under the send lock before it is written, so a pause while the reply waits refuses rather than sending. The dashboard's `GET /api/agents/remote/{fingerprint}/{id}/conversation` forwards it while the panel is open (every 2.5 seconds); an offline device is 503 with `offline: true` so the panel can keep what it already loaded, while the device's own refusal or failure is 404 or 502. A page that would not fit one frame comes in parts cut at a line, which the panel's next poll or "Load earlier" reads; a hosted session's page is cut by version, and the panel replaces an entry its record rewrote in place (a reply being written, a tool call that ends). A single line too large for a frame comes with its longest texts cut and marked, and paging goes on after it. The person's messages to the agent (up to 200 of up to 4,000 characters each on its device) take at most a quarter of a page: the newest that fit come, `messages_left_out` counts the older ones, and the panel says how many its device alone shows.
- **Claims.** Op `claim` (`{pair, task, records}`) brings the events and leases of one Task a Dispatcher claimed. The other device stores them as a sync would and answers `{records}`, its own of that Task and its Blockers. It takes them only through a pair that is active, enabled and both ways in its own record at that moment, and refuses anything but that Task's events and leases. A device that answers `claim` says `claims: true` in its hello ([ADR 0451](adr/0451-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md)).
- **Agent actions by permission.** On the device that runs the agents, turn on **Let `<device>` answer my agents** for a pair to let that peer answer prompts, message the agents it sees through that workspace, and stop their Dispatched runs ([ADR 0252](adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)). The grant defaults off and stays in that device's pair record. The hello and later pair frames advertise the ids of sending pairs that allow actions. Missing grants count as off. The receiving end of an `answer`, `message` or `stop` request checks the live pair and reads its current local grant before it acts. The asking device's name comes from the authenticated pair and is recorded with the action. Hosted Cursor prompts and questions travel with their Live card even with the grant off. The host delivers the first accepted answer to Cursor as its own ACP option ids and names the answering device in Istaryo's session record.
- **Reports and trail pages live in the dashboard server's memory.** Action results are recorded on the agent's device as for local actions. A link that drops reconnects within a second to a minute, and within 0 to 5 seconds when the relay closed it with 1012 for a restart; a device that speaks no common version is tried again after 10 minutes, and an older device without the link stays on the Board-derived line.

Pushes and `live` answers are filtered against the current pair scope under the send lock, immediately before the frame is sealed and written. Pausing a workspace while its report waits behind another frame removes its agents from that queued report too; the peer's pause has the same effect once received.

The dashboard renews its watch for 15 seconds while the Agents page polls. A failed or timed-out watch request leaves the remote watch state unknown; the link retries the current wish every 2 seconds until acknowledged, including off when the page closed while the request waited. A late answer to an expired request is ignored.

#### Requests from a satellite

A device with `sync.satellite` on includes `satellite: true` and `claims: false` in its live hello. The other device writes that into its pairs with the satellite, carries it no claim and leaves it out of the devices its Dispatcher waits for; a satellite refuses a claim that reaches it anyway.
The link keeps what the last hello said while the device sleeps, so a satellite stays left out even when writing it into the pairs failed.
A home device names the operations it offers in `serves` and answers them only for a peer whose hello said it was a satellite ([ADR 0510](adr/0510-a-linked-device-searches-chats-and-ingests-for-a-satellite.md)).
An older device ignores the extra hello fields and refuses an unknown operation without dropping the link.

The satellite asks one home device for each request.
It prefers the fingerprint in [`sync.home_device`](configuration.md#all-settings) when that device is linked and offers the operation for the workspace.
Otherwise it asks the most recently seen linked device that can answer.
It never retries a request on a second device, even if the answer to a capture is lost.

The Python calls `home_request(op, body)` and `home_chat(body)` take the satellite's `workspace` in the body, defaulting to its active one.
They send the corresponding home workspace over the link.
The home device checks that both devices have a pair on that sends this workspace to the satellite, and checks again under the send lock before sealing each reply frame.
A pause while an answer waits turns it into a refusal.
The home device records the time, operation, workspace and asking device's name from the authenticated pair in `data/live-requests.jsonl`.
The request text and reply stay out of this log.

- `search` takes the [MCP search arguments](mcp.md#search--retrieval) and returns ranked, redacted results.
- `recall` takes a question and an optional [recall plan](mcp.md#recall-several-reads-in-one-call), including `kg_query` for facts.
  Every step uses the same workspace.
- `chat` takes a `message` for one turn with the home device's Chat model and fallback settings, and the conversation's earlier turns in `history` (at most 200 `user` and `assistant` messages, redacted on arrival); the phone keeps the conversation.
  The model can look up memories and facts in the shared workspace with read tools only.
  `home_chat` yields Chat events: `token` events with the reply text, and a `tool_call` with only the tool's name while the model looks something up.
  Each part has its own frame with `more: true`, followed by a final answer or refusal.
  The first part has the usual 10 seconds, then each part renews the 120-second inactivity limit shared with Echo.
  Closing the iterator or cancelling a pending read sends `cancel` with the request id and stops generation.
  Two streams per link run separately from the eight ordinary requests.
- `ingest` takes one `url`, `text` or `file` (a name and base64-encoded bytes in `{name, base64, mime?}`) within the 4 MiB frame limit.
  The home device checks that the same pair is active both ways before ingestion and again before storage.
  It uses its own fetch, extraction, redaction and embedding paths and returns the status, source, project, workspace and count of new chunks.
  A URL, and each redirect it follows, must resolve only to public addresses, so a phone cannot reach the home device's router, local services or cloud metadata.
- `notes_assist` takes a `note` (text or a Note with a `body`) and an `action` of `title`, `summarize` or `tidy`.
  The [Notes model](notes.md#the-local-model) returns a `suggestion` for the satellite to apply.
  The home device leaves its Notes unchanged.

### The share code

`istaryo sync serve` prints one argument for the other machine: `7f3a9c21-Ab3xY9Kq` on the default relay, or `wss://sync.example.com/7f3a9c21-Ab3xY9Kq` on any other. Before the dash is the room ID, which tells the relay which two connections to pair; after it is the 8-character PIN, generated per session, which only the two machines use. The joining side also accepts `<host>/<code>` and `ws://` addresses. A code works for one session; serve again for a new one.

**Payload framing:** inside the sealed channel, data is newline-delimited JSON — `{"kind":"meta",...}`, `{"kind":"batch","dataset":"memories"|"facts","seq":N,"records":[...]}`, `{"kind":"done"}`, or `{"kind":"error","message":"..."}` when the sender cannot export. Batches hold 500 records; a frame may be up to 64 MiB.

### End-to-end encryption

Both machines turn the PIN in the share code into a shared key with **SPAKE2** (a password-authenticated key exchange; [`spake2`](https://github.com/warner/python-spake2) 0.9, the release magic-wormhole uses) over Ed25519, with the protocol label and room ID bound into the key:

- The PIN never crosses the relay. The two exchange messages reveal nothing a relay can test PIN guesses against offline.
- A relay that tries to take part gets one guess per session: a wrong PIN ends the session on the serving side.
- HKDF-SHA256 derives a key per direction; every later frame is **AES-256-GCM** with the frame count as nonce, so a frame that is altered, dropped, replayed or reordered fails to open and the session stops. Nothing from a failed stream is stored.
- A wrong PIN shows as *Wrong PIN from peer* on the serving side and *Handshake rejected: wrong PIN* on the joining side.

**What the relay can see:** the room ID, the two key-exchange messages, the number, sizes and timing of ciphertext frames, and the machines' IP addresses. Not the PIN, hostnames, users, fingerprints, memories, vectors or facts. A relay can always refuse to forward (deny service), and before the session is sealed it can send a plaintext notice that ends the handshake; notices are shown as fixed text, never as what the frame says. Text from the peer (device names, error messages) is stripped of control characters before it is shown. Run [your own relay](./docker.md) if metadata such as transfer size and timing matters to you.

**Compatibility:** this is sync protocol 2. Versions before it sent the PIN and data in clear and are rejected on both sides — there is no unencrypted fallback a relay could force. Those versions took the PIN as a separate `--pin`, so given a share code they stop with *--pin is required* before connecting: an older joining machine cannot leak the PIN to the relay. A newer joining machine tells you when the serving one is older; an older joining machine that does connect gets *update Istaryo on both machines: live sync is now end-to-end encrypted* (status 426). Update both machines before syncing.

### Direction: who sends

Each machine states what **it** is willing to do. The dashboard and API call this policy `direction`: `both`, `send` or `receive`.

| Serving (`istaryo sync serve`) | Dashboard | Served to the peer |
|---|---|---|
| _(none)_ | Two-way | the peer may pull and push |
| `--send-only` | Send only | the peer may pull; pushes are refused |
| `--receive-only` | Receive only | the peer may push; pulls are refused |

| Joining (`istaryo sync <code>`) | Dashboard | This machine |
|---|---|---|
| _(none)_ | Receive only | pulls; sends nothing |
| `--two-way` | Two-way | pulls, then pushes after you confirm |
| `--send-only` | Send only | pushes after you confirm; imports nothing |

Joining defaults to receive-only because the code is all a machine needs to join: whoever handed it to you should not get your workspace unless you choose to send it.

- **Handshake.** The serving side's sealed `200` reply body is the grant plus its device: `{"pull": bool, "push": bool, "device": {hostname, user, os, fingerprint}}`. `pull` means the serving side sends; `push` means it imports.
- **Plan.** The joining side runs `pull = grant.pull AND it may receive` and `push = grant.push AND it may send`, prints the plan (`Plan: pull only — push skipped (this machine is receive-only)`) and skips the other phase. The dashboard shows the same line from a `{"type":"plan",...}` event. If no phase remains, it fails before transferring anything: `nothing to sync: pull skipped (this machine is send-only), push skipped (the provider is send-only)`.
- **Confirmation.** When the plan includes a push, the joining side first shows the serving machine and asks: `Send your workspace 'team' to studio (alice, Linux, id a3f2c1d4)? [y/N]`. Anything but yes skips the push — the pull still runs, or the session ends with `nothing to sync: … push skipped (you chose not to send)` if there is none. The dashboard asks with **Send** / **Don't send** buttons (a `confirm_push` event answered through `/api/sync/approve`). A paired session skips the serving side's approval, never this question.
- **Enforcement.** The serving side applies its own policy whatever the joining side requests: a request outside the grant gets `{"status":403,"body":"provider is serving send-only: pushes are refused"}` (or the receive-only equivalent) and ends the session without importing or sending anything.
- Unknown flags are errors, so a misspelled flag cannot widen a sync. `--fresh` with `--send-only` is rejected because nothing is downloaded.

### Workspace selection

`--workspace NAME` syncs that workspace without changing the active one. Without it, the session uses the active workspace, captured once at start so a later `istaryo workspace switch` or dashboard switch cannot redirect it. The workspace is passed explicitly through export and import, and both front-ends show which one is being synced.

- **Serving** requires an existing workspace.
- **Joining** may name a new workspace as the destination for the peer's memories. It is registered (not switched to) when the pull starts. A join that only pushes needs an existing workspace to send from.

### Resuming an interrupted download

Every run downloads into a file of its own in the data directory (mode 0600 on Linux and macOS; on Windows the data directory's access rules apply) and stores from it, so concurrent runs never share a download. If storing fails, the CLI keeps the download as `data/sync-buffer.jsonl`, and re-running the same `istaryo sync <code> --workspace W` stores it locally without the peer, whose room has closed by then. Every line of the stream is validated (one header with vectors, batches, then `done`) and written re-serialised, so a malformed or hostile stream is rejected instead of kept. The buffer records its destination workspace; a run for a different workspace is refused until you finish it (`--workspace <that one>`) or discard it (`--fresh`). Buffers from versions before `--workspace` carry no workspace and resume into the active one. A `--send-only` join leaves the buffer untouched. The dashboard stores pulls from a temporary file instead.

### Share part of your memory

Curate a workspace with [`migrate --copy`](workspaces.md#copy-move-and-share-a-workspace), which leaves your own workspace intact, then serve only that workspace, one way:

```bash
# Your machine: build a team workspace from selected projects/topics
istaryo migrate --from default --to team --project payments-api --copy
istaryo migrate --from default --to team --topic auth --copy
istaryo sync serve --workspace team --send-only
#   Workspace:   team
#   Mode:        send-only — peers can pull, pushes are refused

#   istaryo sync 7f3a9c21-Ab3xY9Kq

# Colleague's machine: receive it into a workspace of their own
istaryo sync 7f3a9c21-Ab3xY9Kq --workspace from-alice
#   Plan: pull only — push skipped (this machine is receive-only)
```

The colleague can read `team` but cannot write to it, and nothing outside `team` leaves your machine. Their join receives only, so nothing of theirs comes back either. Re-run the copies and the sync to refresh: memories and facts are deduplicated on both steps. Neither step deletes: a memory you remove or rewrite on your side stays in `team` and on the colleague's machine until it is removed there too. In the dashboard, pick the workspace and **Send only** on **Sync → Live Sync → Serve**; the colleague pastes the code on **Receive** with a workspace name of their own.

### Choosing a relay

| Form | Example | Meaning |
|------|---------|---------|
| _(omit `--relay`)_ | `istaryo sync serve` | Use default `wss://sync.quentistaryo.com` |
| Bare host | `--relay sync.example.com` | Auto-pick scheme (`wss` unless localhost/127.*) |
| Explicit WSS | `--relay wss://sync.example.com` | Force `wss://` |
| Plain WS | `--relay ws://localhost:8430` | Force `ws://` (useful for local testing) |

The serving side prints the share code with the relay address in front when it is not the default (`wss://<host>/<code>`); the joining side also accepts `<host>/<code>`. The dashboard's **Serve** tab takes the same optional relay host, and **Receive** accepts any of these forms. With end-to-end encryption, a self-hosted relay protects transfer metadata rather than content.

### Device approval

The share code authenticates the session. On top of it, the serving machine decides which devices may sync, and the joining machine sees the serving device before it sends anything ([confirmation](#direction-who-sends)):

- **Device fingerprint** — stable 8-char hex ID persisted at `data/device_id.txt`, one per machine. It arrives inside the sealed HELLO. A fingerprint is an identifier, not a secret: it names the device on the prompt and proves nothing, so the serving machine asks about every one-time session, whatever fingerprint it names ([ADR 0366](adr/0366-every-one-time-sync-waits-for-the-serving-sides-approval.md)). Devices that sync again without asking are [paired](#automatic-sync-between-paired-devices): their pairing was approved on both sides and carries its own secret.

Prompt options on the serving side:
- `y` / `yes` — accept this session
- anything else — reject

The dashboard surfaces the same gate: after the key exchange, the server emits an `approval_required` event with the peer's hostname / user / os / fingerprint, and waits. The UI renders **Accept** / **Reject** buttons that POST `/api/sync/approve` with `{session_id, decision}`; any other decision rejects. `trust`, which dashboards and CLIs of earlier releases send, accepts that session only. Sessions between paired devices, which the paired-sync worker runs rather than this stream, are accepted without asking. Earlier releases kept a list of trusted fingerprints in `data/trusted_devices.json`; nothing accepts a session by it any more, and removing a pairing still removes that device from it.

```bash
# Use the default public relay
istaryo sync serve
# → prints: istaryo sync 7f3a9c21-Ab3xY9Kq
# → also prints: This device: hostname (id: a3f2c1d4)

istaryo sync 7f3a9c21-Ab3xY9Kq              # Machine B, default relay: receives only
istaryo sync 7f3a9c21-Ab3xY9Kq --two-way    # or receive, then send after confirming

# Or self-host the relay
istaryo relay --port 8430

istaryo sync serve --relay sync.yourdomain.com
# → prints: istaryo sync wss://sync.yourdomain.com/7f3a9c21-Ab3xY9Kq

istaryo sync wss://sync.yourdomain.com/7f3a9c21-Ab3xY9Kq --two-way
# → Machine A sees hostname/user/os/fingerprint + prompts [y/N]
# → Machine B sees Machine A's device and is asked before sending [y/N]
# → on both yes: two-way merge of the active workspace, done
```

The relay listens on port 8430 when you omit `--port`.
Both `--port` and `--peer-port` require a number from 1 to 65535.
An invalid port stops startup before the relay opens a listener.

Prebuilt relay images are on GHCR — see the [Docker deployment guide](./docker.md) for pinned tags, `docker compose`, and TLS termination.

### What sync guarantees

Sync converges once each device has received the other's changes for the datasets the pairing offers.
It keeps no single global order.
Memories merge by logical ID, tags follow the latest retag, deletions win over older copies, Board and Artifact events merge by union, and leases, settings and skills take the newest changes.
For knowledge graph facts, the latest end wins and an open copy cannot reopen an ended fact ([ADR 0350](adr/0350-fact-ends-sync-between-capable-peers.md)).
The CLI and dashboard report an end received for an existing fact as an update.
Rules that take the newest change compare the devices' clocks.
Where a time another device sends meets this device's clock it counts as at most a day ahead, and neither the Board's clock nor the Artifacts' moves past that bound for an imported event ([ADR 0384](adr/0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md)).
The [threat model](threat-model.md#what-storage-sync-and-the-board-guarantee) lists these guarantees and what a paired device is trusted with.

## Dashboard

```bash
istaryo ui
```

Opens the Istaryo dashboard (FastAPI + Next.js) with memory browsing, search, stats, and chat.

## Embedding profile compatibility

For a new memory, the receiver checks the vector's `embedding_identity` against its own.
A matching vector must have the configured dimension and finite values or the whole chunk fails before any write.
By default the receiver embeds memories with a different or missing identity from their redacted content ([ADR 0421](adr/0421-paired-devices-on-different-embedding-profiles-re-embed-what-they-receive.md)).
A memory already held keeps its vector and takes only newer tags.

One exception holds for the shipped MLX Safetensors and llama.cpp Q8_0 GGUF checkpoints of Qwen3-Embedding-0.6B ([ADR 0437](adr/0437-synced-memories-of-the-other-embedding-runtime-keep-their-vector-until-upkeep-re-embeds-them.md)).
When dimensions, token cap, pooling and query instruction match, the receiver stores a usable vector from the other runtime and searches it at once.
It marks that vector **provisional** until upkeep replaces it with a local embedding.
A missing or unusable vector from that runtime still triggers embedding on arrival, as does any change to the text during redaction.

Full and delta sync forward a provisional vector under its original identity.
When upkeep replaces it, the device keeps a copy at float16 precision ([ADR 0439](adr/0439-a-device-keeps-the-other-runtimes-vector-and-forwards-it-to-peers-of-that-runtime.md)).
Each peer can advertise its current `embedding_identity` in the encrypted handshake.
If that identity matches the saved copy, sync sends that vector under its original identity.
Other peers, including older releases that send no identity, receive the searchable vector as before.
Only one vector travels with each memory.
For example, a Linux device can forward the first Mac's MLX vector to a second Mac even after upkeep, so the second Mac can use it without embedding the memory again.

Set `sync.reembed_received=false` to keep using received vectors on this device.
The default is `true`, and turning it back on lets upkeep catch up.
Search, store and queued jobs do not wait for a batch of them ([ADR 0471](adr/0471-re-embedding-received-vectors-stays-on-and-gives-way-after-each-embedding-call.md)).
While both runtimes' vectors are in the collection, search rankings may differ.

Snapshot recovery and workspace migration retain stored vectors and require compatible collection profiles.
Reingest the source text to rebuild for a different model.
An embedding identity checks compatibility and cannot authenticate a peer.

Precomputed imports preserve a supplied logical ID only when it matches the content/project/source identity, with or without the supplied chunk position. This keeps a manually stored note distinct from an indexed chunk at position zero and prevents sync from duplicating a note under a recalculated chunk ID. Conflicting IDs fail before upsert.

## Secret redaction

A receiving device applies its own redaction rules to every memory and fact it imports ([secret redaction](redaction.md), [ADR 0060](adr/0060-redact-secrets-before-memories-are-stored.md)).
This also covers peers on releases from before redaction existed.
The receiver validates the logical ID against the content as sent.
If redaction changes a memory, the receiver computes a new ID and a fresh embedding from the redacted content.
Otherwise the memory keeps its ID and the [embedding profile rules](#embedding-profile-compatibility) determine whether it keeps the vector.

When the sending device has `redact.privacy_filter` on and its filter runs on a GPU, it runs its redaction, rules and Privacy Filter, over the memories it sends, in full and paired syncs alike, and marks each one the redaction leaves unchanged with the filter it applied: the model's revision and file. A receiver whose filter is on and is that same filter skips the model for a marked memory; it still applies its rules and keeps the most redacted version, as below. An unmarked memory, or one marked with another filter, is filtered on arrival as before. A memory the sender's redaction would change is sent as stored and unmarked, so its ID and vector stay those of its stored content and the receiver redacts, relabels and embeds it again. A device whose filter runs on the CPU marks nothing: the faster side does the work ([ADR 0122](adr/0122-the-sending-device-filters-on-its-gpu.md)). The mark is trusted only because it arrives from a paired device of the same owner over the authenticated, encrypted sync channel. A device on an older release ignores the mark and filters everything; an older sender sends none.

Redaction placeholders record the length of the text they replaced, so a device can tell that a received memory is a further-redacted version of one it holds, at the same project, source and chunk position. Every write keeps the most redacted version:

- **A further-redacted version arrives.** It replaces the held copy.
- **A less redacted copy arrives, from a peer that has not scrubbed or that redacts less.** It is recognised and not stored.

Nothing besides the memories themselves travels, and nothing derived from a secret is kept. A scrub on one device therefore reaches every device that syncs with it, directly or through another device, and the strictest redaction any device applied wins. Facts follow the same rule, matched by their creation time.

`istaryo sync import <bundle>` restores storage byte for byte, then scrubs the restored workspace.

## Exchanging at once for the Dispatcher

A device's Dispatcher ([Dispatcher claims](dispatcher/sessions.md)) claims a Task before it starts an agent, and asks the sync worker to exchange with the paired devices of that workspace at once rather than at its next attempt. Each pair's record keeps when its last completed exchange began, so the Dispatcher can wait until an exchange that began after its claim has completed with every pair seen in the last 10 minutes, at most 2 minutes, before it starts the agent. A request to exchange at once is honoured for 150 seconds, so a device that does not answer is not asked again in a loop ([ADR 0224](adr/0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md)). A device with a live link answers the claim over that link instead, and no exchange is asked for ([ADR 0451](adr/0451-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md)). Only the dashboard server holds the links: a claim made in a terminal asks the server to carry it, through its loopback route `/api/live-link/claims` ([ADR 0508](adr/0508-a-claim-made-in-a-terminal-goes-over-the-dashboard-servers-live-link.md)).
A satellite runs no agents and cannot hold a competing claim, so the Dispatcher leaves it out: it neither waits for one, nor holds claims because its exchange failed, nor sends it the claim ([ADR 0509](adr/0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)).

Only this device starts out of turn: the other one keeps its own minute between attempts.
When this device joins the paired room (the higher device id), it waits 90 seconds for the other one to answer, longer than that minute, so the exchange meets the other device's next attempt.
A one-time session waits 30 seconds.

