---
title: ADR 0432 — The relay and Public links move to quentistaryo.com
description: The public relay's sync host and Public links move under quentistaryo.com, the relay keeps its own names out of share handling, saved pairings and share tokens read the old relay hosts as the new one, the old hosts are cut once the owner's devices run v0.76.0, and the share domain's Public Suffix List entry waits until the list's registration and user requirements hold.
---

- Status: Amended
- Date: 2026-12-14
- Amends:
  - [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — the share host: `quentistaryo.com`, with the public relay's sync host under it, without a Public Suffix List entry until the list's requirements hold
  - [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) — the host a share token is bound to: a token saved for an old public relay host is read as bound to the new one
- Amended by: [ADR 0506](0506-public-links-open-in-an-independent-viewer.md) — v2 names belong to the viewer gateway
- Related: [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) (the product is named Istaryo), [ADR 0431](0431-the-website-moves-to-istaryo-com.md) (the website moves in the same sitting), [ADR 0031](0031-website-analytics-and-public-relay-status.md) (the public relay's hosts and status), [ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md) (analytics on the relay page), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) (the relay's Swarm stack), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md) (the relay behind Cloudflare and a shared Traefik)

## Context

[ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) renames the product Istaryo, and the public relay's hosts carry the old name or the owner's personal domain:

- The public relay answers at `sync.alexandruleca.com`, the default relay host since 2026-10-30 (`DEFAULT_RELAY_HOST` in `imprint/sync_ws.py`), and at `imprint.alexandruleca.com`, the default until then (commit cac6397a, [ADR 0031](0031-website-analytics-and-public-relay-status.md)).
  It runs in the sys.cloud node's Swarm stack, behind Cloudflare and a Traefik that other stacks share ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md)).
- Public links are served under `thesoulguard.com`, a domain apart from the relay's ([ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) rejected `share.alexandruleca.com`), proxied by Cloudflare with SSL Full and a certificate Traefik serves on that node.

What the move has to work with:

- The relay serves one `--public-links` host, and a device announces only the links made for the host its relay reports (`wanted()` in `imprint/artifacts/share_provider.py`).
- The relay treated every name under its share host as a link's name and answered 404 to one that is not a link id (`nameOf` and `serveName` in `cmd/relay_share.go` at e7380a86), so a sync host under the share host got 404 for everything.
- A saved pairing stores the relay it was made with (`offer` in `imprint/sync_pairs.py`), and a share token names the relay host it is bound to ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)).
  ADR 0413's invalidation condition for devices that reach one relay under a relay address that changes is met by this move.
- [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) expects the share host on the Public Suffix List, so that a link's page cannot set cookies other links' pages receive.
  The list's [guidelines](https://github.com/publicsuffix/list/wiki/Guidelines) ask that a private-section domain be registered more than 2 years beyond the date of the pull request, and say projects not serving more than thousands of users are quite likely to be declined; its [request template](https://github.com/publicsuffix/list/blob/main/.github/pull_request_template.md) asks for a minimum of 2,000 to 3,000 distinct users.
- `quentistaryo.com` is registered for one year, and the public relay has one user, Alex.

## Decision

Decided by Alex on 2026-12-14, and the sync host's name on 2026-12-15.

### The hosts

- **Sync host:** `sync.quentistaryo.com`, the default relay host.
- **Share host:** `quentistaryo.com`. The relay runs with `--public-links quentistaryo.com`, Public links are served at `<id>.quentistaryo.com`, and the apex shows the relay's own page, rebranded.

Alex kept `sync.quentistaryo.com` on 2026-12-15, over `sync.istaryo.com` (see Rejected alternatives).
The rest of this record calls these the sync host and the share host.
`quentistaryo.com` is the relay and share domain, not a product.
It is proxied by Cloudflare with SSL Full, and Traefik serves its own certificate for it on the sys.cloud node, as for `thesoulguard.com`.

### The relay keeps its own names out of share handling

- Only a single label under the share host that is a link id (`[a-z2-7]{24}`, alone or followed by `-p`) is a link's name.
- The apex, `sync.<share host>` and every other name fall through to the relay's own handler: its page, `/health` and the sync rooms.
- The release that carries this ships first; only then does the relay's flag switch to the share host, since an older relay would answer 404 on the sync host.

### Old relay hosts read as the new one

- `sync.alexandruleca.com` and `imprint.alexandruleca.com` are read as the default relay host wherever a device meets them: in a relay or pairing code it is given, in its saved pairings, and in the host its `share.token` names.
  A saved pairing keeps the old host until the device next updates the pairing (each sync attempt does), which saves the new one.
- Nobody pairs again, and a share token set for an old host keeps working with the sync host.
  This is the response to ADR 0413's condition: the token stays bound to a host, and an old host is read as the new one.

### The old hosts are cut

- `sync.alexandruleca.com`, `imprint.alexandruleca.com` and `thesoulguard.com` are cut once Alex's devices run v0.76.0, with no grace period: Alex is the only user.
- Public links on `thesoulguard.com`, and Presentations live on them, end the moment the relay's flag switches to the share host: the relay serves one share host, and devices announce only links made for the host it reports.
  Alex accepted this hard cut.

### The Public Suffix List entry waits

- `quentistaryo.com` is not submitted to the Public Suffix List now: registered for one year and with one user, it meets neither requirement above.
- It is submitted once both hold: the domain is registered for more than 2 years beyond the date of the request, and it serves the thousands of users the list expects (about 2,000).
- Until then the cost stands: one link's page can set cookies on the share domain that other links' pages receive, as already accepted for `thesoulguard.com` ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)'s context).
- The domains renew automatically.

### The cutover, in one sitting

1. The new hosts go live beside the old ones.
2. v0.76.0 is released, the relay from it is deployed and its flag switched to the share host, and the website moves ([ADR 0431](0431-the-website-moves-to-istaryo-com.md)).
3. Alex's devices update.
4. The old hosts are cut.

## Rejected alternatives

- **Submit `quentistaryo.com` to the Public Suffix List now.** The list declines private-section domains registered for less than 2 years beyond the request and projects with fewer than thousands of users ([guidelines](https://github.com/publicsuffix/list/wiki/Guidelines)); the domain has one year and one user.
- **`sync.istaryo.com` as the sync host.** It would keep sync off the share domain, as [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) had it, so a blocklist entry or suspension of `quentistaryo.com` would not reach sync.
  Alex kept `sync.quentistaryo.com` on 2026-12-15: v0.76.0 ships it as the default relay host, the relay has answered on it since 2026-12-14 (`/health` reported `status` ok on 2026-12-15), and the invalidation condition below moves sync apart if the share domain is ever flagged.
- **A grace period before cutting the old hosts.** Alex is the only user of the public relay and its share domain, so once his devices run v0.76.0 nothing else depends on the old hosts.

## Consequences

- Everything that names the old hosts changes before they are cut, among them the default relay host (`imprint/sync_ws.py`), the image workflow's relay health check (`.github/workflows/image.yml`), the website's relay status and privacy page (`site/src/components/RelayStatus.astro`, `site/src/pages/privacy.astro`) and the docs.
- [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) kept the share host apart from the sync relay's domain so that a blocklist entry for one reported page would not take sync down with it.
  While the sync host sits under the share domain, a flag or suspension of the share domain reaches sync too.
  Sharing through the public relay is limited to holders of its operator's tokens ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)), and Alex is its only user.
- Shared pages at `<id>-p.quentistaryo.com` can set and read cookies for `.quentistaryo.com`.
  With the relay's `--ga4-id`, the Google Analytics cookies its page sets after consent ([ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md)) on the apex, or on a sync host under the share domain, go on the widest domain they can (`cmd/relay-consent.js`) and could be read by any shared page.
  Open follow-up, not decided here: set those cookies host-only on the share domain, or run the relay without `--ga4-id` there.
- Tokens stay bound to hosts: a later move of the relay needs another reading of its old host, or the relay identity ADR 0413's condition names.

## Invalidation conditions

- If `quentistaryo.com` is registered for more than 2 years beyond the date of a request and serves the thousands of users the Public Suffix List expects, then it is submitted to the list's private section and this record's deferral ends.
- If `quentistaryo.com` is flagged by a blocklist, or suspended by its registrar or by Cloudflare, because of a link's page, then the sync host moves to a registrable domain apart from the share host, as [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) had it.
- If anyone other than Alex comes to share through the public relay, then the cookie cost accepted here is weighed again.
- If the public relay moves to another host again, then tokens bound to hosts are weighed against binding them to a relay identity, as ADR 0413's condition suggests.

## Validation

This record's change deploys nothing and changes no code; the cutover validates it, and the record is accepted when the release that ships it does.
Task T-4hrdj builds the relay's link names and the old hosts' reading (pushed as 3dc2a270, not yet landed): `nameOf` in `cmd/relay_share.go` takes only a link id as a link's name, and `MOVED_RELAY_HOSTS` in `imprint/sync_ws.py`, applied by `current_host()` in `parse_relay` and `parse_code`, reads both old hosts as the default host for saved pairings (`imprint/sync_pairs.py`) and for `share.token` (`imprint/artifacts/links.py`).
The Public Suffix List's requirements were read from its guidelines and request template on 2026-12-14.
`wanted()`, `nameOf` and `serveName` were read on `origin/dev` at e7380a86.
Checked on 2026-12-15 after the cutover, with the relay at v0.76.0 under `--public-links quentistaryo.com`:
- `/health` on each of the three instances reports `status` ok, version v0.76.0 and `public_links` `quentistaryo.com`.
- `https://quentistaryo.com/` answers 200 with the relay's page, and a name in link-id form under it reaches the Public link viewer.
- `thesoulguard.com` and names under it answer 404: their routes are gone.
- bedrock and Northrend, updated to v0.76.0 without pairing again, saved `wss://sync.quentistaryo.com` for their pairing and synced through it after the switch.
- Once Alex had updated Dalaran and Outland to v0.76.0, the relay's routes for `sync.alexandruleca.com` and `imprint.alexandruleca.com` were removed at 10:57 UTC: both hosts answer 404, while `sync.quentistaryo.com` reports `status` ok on v0.76.0.
  bedrock's pairings with Northrend, Outland and Dalaran all name `wss://sync.quentistaryo.com` and each synced through it within two minutes of the removal, without pairing again.
  Their DNS records were left in place.
- Alex made a new Public link in the dashboard (only the person's dashboard makes one, [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)) and reported that it opened end to end on `quentistaryo.com`.
