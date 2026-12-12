---
title: ADR 0413 — Only devices holding the relay operator's share token may share through it
description: A relay serving Public links accepts a device's share connection only with a share token its operator listed, one per person, unless the operator explicitly opens it to every device; devices keep the token as a secret setting of their own.
---

- Status: Accepted
- Date: 2026-12-12
- Amends: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — who may connect to `/_share` and answer for links: devices holding a share token the operator listed, unless the operator passes `--public-links-open`
- Related: [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md) (the relay's connection limits), [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md) (clients behind a trusted proxy), [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md) (pairs are rooms keyed by secrets the relay never sees)

## Context

[ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) has a device prove each link it answers for with that link's proof, so nobody can answer for a link someone else made. It does not limit who may make links.
A device offers Share whenever a relay it syncs through reports `public_links` on `/health` (`imprint/artifacts/links.py`, `share_relay`), and the relay accepts any WebSocket on `/_share` that stays within its connection limits (`cmd/relay_share.go`, `serveProvider`).
On the public relay, `sync.alexandruleca.com`, that means every Imprint user who syncs through it could publish pages on its operator's share domain once the flag is on.

The operator answers for that domain. A phishing or malware page on one link can get the whole domain flagged by Safe Browsing or suspended by its registrar or its CDN, which breaks every link on it.
Until the domain is on the Public Suffix List, one link's page can also set cookies that every other link's pages receive.
The relay cannot read a page, by design, and cannot end a link: only the sharer can.
On 2026-12-12 Alex, who operates the public relay, decided that only people he gives a token to may share through it.

## Decision

- **The operator lists share tokens in a file.**
  - `--public-links-tokens <file>` holds one token per line as `<label> <token>`. The label names the person, and lines starting with `#` are comments.
  - A token has at least 32 base64url characters, so at least 192 bits.
  - The relay reads the file again whenever its modification time changes, so the operator adds or removes a person without a restart. Connections made with a token that has left the file are closed at that reread.
  - It checks at every `/_share` upgrade and every 10 seconds. A malformed line is logged by its line number and skipped, and a label shaped like a token is refused, so a line written the wrong way round never puts a token in the log. A file that cannot be read keeps the tokens last read; one that cannot be read at start stops the relay.
  - The file can be a Docker secret; tokens never appear on the command line, where `docker service inspect` and process lists would show them.
- **A device presents its token.**
  - The `/_share` upgrade must carry `Authorization: Bearer <token>`. Without a listed token it gets 401 and no WebSocket.
  - Tokens are compared in constant time. The relay keeps only each token's SHA-256 and may log a token's label, never the token itself.
- **Opening a relay to everyone is explicit.**
  - `--public-links` without a tokens file refuses to start unless `--public-links-open` is also given; that serves every device, as ADR 0412 did.
  - `/health` reports `"public_links_access": "token"` or `"open"` next to `"public_links"`.
- **Devices keep the token as their own secret setting.**
  - The setting is `share.token` (`IMPRINT_SHARE_TOKEN`), a device-local secret that is never synced and never shown. The person sets it on each device that should answer for their links.
  - A device's share provider sends it. A device without one does not connect to a relay that asks for one, and after a 401 it waits a minute before it connects again, so a token the operator lists again works without a restart.
  - The dashboard's Share says why it is unavailable in two cases: when the relay asks for a token and none is set, and when the relay refused the token.
    The device learns the relay's answer from its provider's connections; for a token the relay has not answered yet, and when the person asks again, Share opens a share connection that closes at once.
  - The setting takes only 32 to 512 base64url characters, so no value can add a header, and the websockets library never logs a share connection at the debug level, where it would write the request's headers.
- **One token per person.** The operator can withdraw one person's token without re-issuing the others.

## Rejected alternatives

- **Every device that syncs through the relay may share** (ADR 0412 as built). It exposes the operator's domain to every user of a public relay; this record exists because Alex rejected that on 2026-12-12.
- **An allow-list of devices or pairs.** The relay knows no device identities: pairs meet in rooms keyed by secrets the relay never sees (ADR 0018). Giving devices an identity the relay checks is a larger change than a bearer token, and a token already identifies a person by its label.
- **One token for everyone the operator trusts.** Withdrawing one person would mean giving everyone else a new token.
- **The token as a command-line flag.** Anyone who can inspect the service or list processes could read it; a file can be mounted as a Docker secret.
- **A second, private relay only for links.** Devices answer through the relay they sync through (ADR 0412), so this would need a second deployment and a second relay setting on every device.

## Consequences

The operator of a public relay decides who may share through it; everyone else sees Share unavailable, with the reason.
Tokens travel outside Imprint: the operator hands one to a person, who sets it on each device that should answer for their links.
A token holder can share anything, so the operator trusts the people they give tokens to; [ADR 0414](0414-a-relays-operator-can-take-a-public-link-down.md) lets them take down a link that breaks that trust.
A relay started with `--public-links` alone by an earlier build of this flag must add a tokens file or `--public-links-open`; no stable release has shipped the flag yet.

## Invalidation conditions

- If the relay comes to know devices or people by an identity of their own, such as accounts, replace bearer tokens with an allow-list of those identities.
- If token holders routinely abuse their access, revisit with per-token limits or quotas.

## Validation

Built in Task T-pfc2m.

- `cmd/relay_share_tokens_test.go`: the file's format, with every malformed line skipped and no token in a problem; an upgrade with a listed token accepted and one with none, an empty or Basic one, a wrong one, a prefix, a longer one, two tokens or a label refused with 401 and the right `WWW-Authenticate`; a token listed later admitted at the next upgrade; a removed token's connection closed by the periodic check while the others go on serving; a file that goes missing keeping the tokens last read; an open relay taking every device; `public_links_access` on `/health`; the relay refusing to start without an access rule or with both; and no token in the relay's log.
- `tests/test_artifacts_links.py`: the access a relay reports, Share's reason with no token and with a refused one, a token checked once and again when asked afresh, the provider keeping a refused relay, a relay that takes the token chosen over one that refused it, and the token never in CLI output, logs, Artifact events or GET routes, masked as its last four characters.
- `tests/test_artifacts_share_provider.py`: the provider sends `Authorization: Bearer <token>` only when one is set, records the relay's answer, waits a minute after a 401, and writes no token to any logger at the debug level. That check failed before the share connections got a logger of their own: websockets logged the header.
- `tests/test_artifacts_share_relay.py`: the relay built from the checkout with a tokens file. No token: Share says how to set one and visitors get 503. A wrong token: Share says it was refused, the provider's connection gets 401 and visitors get 503. The listed token: the visitor's bundle opens. The token removed from the file: the next upgrade closes the provider's connection, Share says it was refused and visitors get 503. Neither the device's log nor the relay's holds a token. An open relay serves as before, and `--public-links` alone, or a tokens file that is missing, stops the relay.
- `cmd/share/testdata/browser.mjs` starts its relay with `--public-links-open`; its 35 checks pass in headless Chromium.

Not yet run: a relay deployed with a Docker secret, and a tokens file edited in place on a bind mount.
