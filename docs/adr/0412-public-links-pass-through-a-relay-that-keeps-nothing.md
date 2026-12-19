---
title: ADR 0412 — Public links pass through a relay that keeps nothing
description: A Public link shows one Version for up to 7 days from an origin of its own on a separate share domain; the relay forwards each visitor's request to an online paired device holding that Version and sees only ciphertext, since the key lives in the link's fragment.
---

- Status: Amended
- Date: 2026-12-12
- Amended by:
  - [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) — who may connect to `/_share` and answer for links: devices holding a share token the operator listed, unless the operator passes `--public-links-open`
  - [ADR 0414](0414-a-relays-operator-can-take-a-public-link-down.md) — how a link ends: the relay's operator may also block it
  - [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) — the bundle's header also names the shared Version's id as `version`
  - [ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md) — the share host: `quentistaryo.com`, with the public relay's sync host under it, without a Public Suffix List entry until the list's requirements hold
  - [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) — a deck's speaker notes are not among the files a bundle is made from
  - [ADR 0506](0506-public-links-open-in-an-independent-viewer.md) — viewer delivery, address and share event
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md), [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md), [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md), [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)

## Context

The owner wants no public access to Artifacts at first, and later a way to create a temporary public link through the relay, if possible.
The relay (`imprint relay`, Go) keeps everything in memory, and its explainer page tells visitors it stores nothing.
It serves WebSocket rooms, `GET /health` and that page; every other path answers 404 on purpose, so a path carrying a share code never reads as a page of its own.
Traffic between paired devices is end-to-end encrypted (SPAKE2, then AES-256-GCM, [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)); the relay sees room ids, sizes, timing and addresses.
The default public relay, `sync.alexandruleca.com`, is the owner's.
Paired devices already keep a live link through the relay for request and answer ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
With Artifacts syncing to every paired device ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)), more than one device can answer for the same Version.

## Decision

The person shares one Version through a **Public link** from the dashboard; agents cannot.
A link lasts 24 hours by default and 7 days at most, can be revoked at any time, and shows how often it was opened.
The design below was agreed with the owner on 2026-12-12, in a round of seven questions all answered as recommended.

### The link

- Each link has two random 32-byte secrets: a **key** that encrypts what it shows, and a **proof** that lets the person's devices answer for it.
- Its id is the first 15 bytes of SHA-256 of `imprint-share-v1`, a zero byte and the proof, in RFC 4648 base32 lower case without padding: 24 characters, a valid DNS label.
- Its address is `https://<id>.<share host>/#<key>`, the key in base64url without padding; browsers send neither the fragment nor, with `no-referrer`, the address it came from.
- The share host is a domain of its own, not a subdomain of the sync relay's, since blocklists flag whole registrable domains: one reported page must not take sync down with it.

### Link state

- A link is three Artifact events that sync with the rest ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)): `shared` {version, link, proof, key, host, expires_at} by the person only, `unshared` {link, reason} by the person (`revoked`) or Imprint (`expired`), and `share_views` {link, device, count} by Imprint.
- Sync takes them only in these forms: ids as above, secrets as 32 bytes, an expiry at most 7 days after the event, a `shared` from no one but the person.
- The fold lists each Artifact's links with their Version, expiry, end and the sum of every device's highest count; the key and proof stay out of the folded state, so MCP tools, the CLI and the dashboard's open GET routes never carry them, and only the person's authenticated requests read a link's address.
- A Version with a link that is not yet `unshared` is never pruned; the rule reads only events, so every device prunes alike, and a device that sees a link past its expiry records `unshared` with `expired`.

### The bundle

- The Version is packed as a 4-byte big-endian header length, a UTF-8 JSON header {format: 1, title, kind, number, entry, expires_at, files: [{path, type, size, sha256}]} and the files' bytes in the header's order.
- It is encrypted as `imprint-share-1` and a newline (16 bytes), a random 8-byte nonce prefix, then the packed bytes in 65,536-byte chunks, each sealed with AES-256-GCM under the key with the nonce prefix and the chunk's 4-byte big-endian number, and the additional data `0x00`, or `0x01` for the last chunk, so a cut, reordered or extended bundle fails.
- `expires_at` is a Unix time in seconds. A bundle whose packed bytes end exactly on a chunk boundary ends with that full chunk, sealed as the last; no empty chunk follows.
- A Version that is not a page carries the view the dashboard shows of it (a rendered document, diagram, code or image page) as `.imprint-view.html` beside its entry, and the header names that file as the entry, so the viewer only ever serves files; no file of a Version has a path part starting with a dot, so the name is free. A view that would take the bundle past its limit is left out and the entry shows itself, so every Version Imprint keeps can be shared. A share host is a lower-case DNS name of two labels or more, or `localhost`, with an optional port; a relay that reports anything else serves no links.
- A bundle is at most 64 MiB, counted sealed; each device that answers builds its own, with its own prefix. A sealed chunk is 65,552 bytes, so the device splits it across the relay's binary frames.

### The relay's share mode

- The relay serves links only when its operator starts it with `--public-links <share host>`, and `/health` then reports `public_links: <share host>`; a relay without it, or an older one that ignores the flag, reports nothing, and devices offer no links through it.
- A device's **share provider** is one WebSocket to `/_share` on the relay it syncs through, with JSON text frames, each an object whose `type` names it: `announce` {proofs} and `withdraw` {proofs} from the device, proofs in base64url, at most 1,000 links a connection; `get` {req, link} and `cancel` {req} from the relay, `req` a number below 2³² the relay picks; `head` {req, status, size}, binary frames of a 4-byte big-endian request number and at most 64 KiB, and `end` {req} from the device.
- The relay computes each announced link's id from its proof, so only someone who knows the proof can answer for a link, and keeps nothing but an in-memory map from ids to the connections that announced them.
- `GET https://<id>.<share host>/bundle` goes to one of those connections at random and streams back; no connection gives 503, the device's 404 or 410 pass through, a broken stream ends the response.
- At most 16 requests run on one provider and 8 on one link; provider connections count against the relay's connection limits, not its rooms; a stream that stalls for 2 minutes ends.

### The viewer and the page's origin

- `https://<id>.<share host>/` serves a small viewer from the relay: a fixed banner saying an Imprint user shared it and asking visitors not to enter passwords, the expiry, and a frame.
- The viewer fetches `/bundle`, decrypts it in the visitor's browser with WebCrypto and the fragment's key, and hands the files to the frame at the page's own origin, `https://<id>-p.<share host>/`, with `postMessage`.
- There a bootstrap page the relay serves checks the message came from the viewer's origin, keeps the files in that origin's Cache Storage and registers a service worker that answers the page's requests for its own files, so multi-file pages and their `fetch` calls work as they do on the dashboard.
- The frame's `sandbox` allows scripts and its own origin only: no forms, popups, downloads or top-level navigation, and links in the page do not open; the service worker's responses carry the Artifact origin's policy, the page's own files and the CDNs Imprint allows ([ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md)), `connect-src` only its own origin.
- Each link's page runs on an origin of its own and apart from the viewer's, so it reaches no other link and cannot remove the banner.
- Every share response carries `no-referrer`, `noindex` and `no-store`.

### Who answers

- Any of the person's paired devices whose dashboard server runs and that holds the Version answers, the Docker image on a home server included; `imprint sync watch` alone does not.
- It keeps its share provider only while it holds a live link and its relay reports public links, and records the bundles it served as `share_views` at most every ten minutes.
- It keeps announcing a revoked or expired link for a day after it ended and answers it with 410, so a visitor learns the link ended rather than that its device is offline.
- A relay that does not answer its `/health` keeps the share host it last reported, so a moment offline withdraws no links; one never heard from is asked again after 30 seconds.

## Rejected alternatives

- **The relay keeps a copy until the link expires.** It would work with every device asleep, but it would break the relay's promise to store nothing and need quotas and abuse handling on the public relay.
- **The relay forwards plaintext.** Simpler, but the relay's operator would read every shared page.
- **One file for the whole Version, or files as `blob:` URLs on one share origin.** Pages that `fetch` their own files or compute paths break, and every link would share an origin; a service worker on an origin per link keeps pages as they are.
- **Sharing only single-file Versions.** Most pages agents make load a script, a stylesheet or data of their own.
- **A relay room per link.** A room holds one provider and one consumer and closes when either leaves, so a link would show one visitor at a time, every link would use one of the relay's 128 rooms, and unpaired rooms are cut every hour.
- **The page on the viewer's origin.** A frame allowed its own origin could reach the viewer's page and remove the banner; two origins per link keep them apart.
- **`share.alexandruleca.com`.** A blocklist entry for the owner's domain would reach the sync relay, and a wildcard certificate one level below it costs extra on Cloudflare; a separate domain has a free one.

## Consequences

A Public link works only while one of the person's devices holding the Version is online and syncs through the relay that serves the link's host; an always-on device such as a home server covers a laptop that sleeps.
The relay gains a WebSocket path, HTTP routing for the share host's names and three static files, and its explainer page must describe Public links.
The share host needs wildcard DNS and a wildcard certificate, which the relay's operator sets up.
It must be a registrable domain of its own, on the Public Suffix List: a page may set cookies for its registrable domain, so without that entry one link's page could set cookies every other link reads.
A visitor's browser must support service workers; one that does not, such as some private windows, is told so.
The key travels to every paired device inside end-to-end encrypted sync, so any of them can show the link again.

## Invalidation conditions

- If browsers stop keeping URL fragments out of requests and the Referer header, move the key out of the URL.
- If people need links that outlive every device being asleep, revisit a copy kept by the relay with the operator's quotas.

## Validation

Built in Feature T-fwn89 (Tasks T-108zq, T-5a7zy, T-zq8kj, T-hv5js, T-b0kjd, T-dfg3c), each reviewed independently before it landed.

- `tests/test_artifacts_links.py`: the fold, the keep rule on every device, sync refusing each malformed or unauthorised link event (an agent's `shared`, a link its proof does not give, an expiry beyond 7 days, a host no device takes), the person-only API behind the dashboard secret, and no key or proof in GET routes, MCP tools or the CLI.
- `tests/test_artifacts_bundle.py`: the format byte for byte, two test vectors (a page spanning two chunks, and a document whose view is its entry and whose last chunk is full) decrypted by an implementation written from this record's text, and every cut, reordered, extended or tampered bundle refused.
- `tests/test_artifacts_share_provider.py`: the device's provider against a fake relay: announce, withdraw, answers in frames of at most 64 KiB, cancel, 404 and 410, one packing shared by simultaneous requests, a relay that misses a health check, views counted.
- `tests/test_artifacts_share_relay.py`: the relay built from the checkout with `--public-links`, and a visitor's bundle that opens with the key from the link the dashboard made; 503 with no device, 410 once revoked.
- The relay's Go tests (`cmd/relay_share_test.go`) cover the frame protocol and its limits, and `cmd/share/testdata/browser.mjs` opens both vectors in headless Chromium: the page runs on its own origin under the Artifact policy, cannot reach the viewer or navigate the top, and every error state shows.
- `imprint/ui/tests/artifacts.spec.ts` covers Share, the Links list, Revoke and the unavailable state, and that no GET carries a link's address.

Not yet run: Firefox and Safari, a relay behind real TLS with wildcard DNS, and the share host's Public Suffix List entry.
