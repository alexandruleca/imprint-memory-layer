---
title: ADR 0431 — The site moves to istaryo.com, and the relay and Public links to quentistaryo.com
description: The website is served at istaryo.com from GitHub Pages with its other names redirected there, the public relay moves to sync.quentistaryo.com and Public links to *.quentistaryo.com, the old relay and share hosts are cut once the owner's devices run v0.76.0, and the share domain's Public Suffix List entry waits until the list's registration and user requirements hold.
---

- Status: Accepted
- Date: 2026-12-14
- Amends: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — the share host: `quentistaryo.com`, under which the public relay's own host `sync.quentistaryo.com` also sits, without a Public Suffix List entry until the list's requirements hold
- Related: [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) (the product is named Istaryo), [ADR 0031](0031-website-analytics-and-public-relay-status.md) (the public relay's hosts and status), [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) (share tokens bound to a relay's host), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md) (the relay behind Cloudflare and a shared Traefik), [ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md) (analytics on the relay page), [ADR 0231](0231-the-website-asks-for-consent-with-volenti.md) (the site's consent banner), [ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) (the site deploys to GitHub Pages by hand)

## Context

[ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) renames the product Istaryo.
Its public hosts carry the old name or the owner's personal domain:

- The website is a GitHub Pages site at `imprintmcp.alexandruleca.com` ([ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md), [ADR 0231](0231-the-website-asks-for-consent-with-volenti.md)).
- The public relay answers at `sync.alexandruleca.com`, the default relay host since 2026-10-30 (`DEFAULT_RELAY_HOST` in `imprint/sync_ws.py`), and was also served as `imprint.alexandruleca.com` ([ADR 0031](0031-website-analytics-and-public-relay-status.md)).
  It runs in the sys.cloud node's Swarm stack, behind Cloudflare and a Traefik that other stacks share ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md)).
- Public links are served under `thesoulguard.com`, a domain apart from the relay's ([ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) rejected `share.alexandruleca.com`), proxied by Cloudflare with SSL Full and a certificate Traefik serves on that node.

The new hosts have to fit these constraints:

- GitHub Pages serves one custom domain per site.
- A saved pairing stores the relay it was made with (`offer` in `imprint/sync_pairs.py`), and a share token names the relay host it is bound to ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)).
- [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) expects the share host on the Public Suffix List, so that a link's page cannot set cookies other links' pages receive.
  The list's [guidelines](https://github.com/publicsuffix/list/wiki/Guidelines) ask that a private-section domain be registered more than 2 years beyond the date of the pull request, and say projects not serving more than thousands of users are quite likely to be declined; its [request template](https://github.com/publicsuffix/list/blob/main/.github/pull_request_template.md) asks for a minimum of 2,000 to 3,000 distinct users.
- `quentistaryo.com` is registered for one year, and the public relay has one user, Alex.

## Decision

Decided by Alex on 2026-12-14.

### The site

- The website is served at `istaryo.com` from GitHub Pages, with HTTPS enforced; the apex record on Cloudflare is DNS-only.
- Pages serves one custom domain, so `www.istaryo.com`, `imprintmcp.alexandruleca.com` and, while they still resolve, `imprint.alexandruleca.com` and `share.alexandruleca.com` answer with a permanent 301 to `https://istaryo.com` that keeps the path.
- The redirects are Traefik routers that only redirect (service `noop@internal`), declared as labels on the relay service in the node's Swarm stack.
  Traefik's static configuration is not changed.

### The relay and Public links

- The public relay moves to `sync.quentistaryo.com`, which becomes the default relay host.
- Public links move to `*.quentistaryo.com`: the relay runs with `--public-links quentistaryo.com`, and the apex `quentistaryo.com` shows the relay's own page, rebranded.
- `quentistaryo.com` is the relay and share domain, not a product.
- It is proxied by Cloudflare with SSL Full, and Traefik serves its own certificate for it on the sys.cloud node, as for `thesoulguard.com`.

### The old hosts

- `sync.alexandruleca.com` and `thesoulguard.com` are cut once Alex's devices run v0.76.0, with no grace period: Alex is the only user.
- Saved pairings store their relay, so the client reads a saved `sync.alexandruleca.com` as `sync.quentistaryo.com`, and nobody pairs again.

### The Public Suffix List entry waits

- `quentistaryo.com` is not submitted to the Public Suffix List now: registered for one year and with one user, it meets neither requirement above.
- It is submitted once both hold: the domain is registered for more than 2 years beyond the date of the request, and it serves the thousands of users the list expects (about 2,000).
- Until then the cost stands: one link's page can set cookies on the share domain that other links' pages receive, as already accepted for `thesoulguard.com` ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)'s context).
- The domains renew automatically.

### The cutover, in one sitting

1. The new hosts go live beside the old ones.
2. v0.76.0 is released, and the site is deployed on `istaryo.com`.
3. Alex's devices update.
4. The old hosts are cut.

## Rejected alternatives

- **Submit `quentistaryo.com` to the Public Suffix List now.** The list declines private-section domains registered for less than 2 years beyond the request and projects with fewer than thousands of users ([guidelines](https://github.com/publicsuffix/list/wiki/Guidelines)); the domain has one year and one user.
- **A grace period before cutting the old hosts.** Alex is the only user of the public relay and its share domain, so once his devices run v0.76.0 nothing else depends on the old hosts.

## Consequences

- Everything that names the old hosts changes before they are cut, among them the default relay host (`imprint/sync_ws.py`), the image workflow's relay health check (`.github/workflows/image.yml`), the site's relay status and privacy page (`site/src/components/RelayStatus.astro`, `site/src/pages/privacy.astro`) and the docs.
- The relay treats every name under its share host as a link's name and answers 404 to one that is not a link id (`nameOf` and `serveName` in `cmd/relay_share.go`).
  With `--public-links quentistaryo.com` it would answer 404 on `sync.quentistaryo.com`, its rooms and `/health` included, so the relay has to keep its own host out of the share names before step 1 of the cutover.
- [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) kept the share host apart from the sync relay's domain so that a blocklist entry for one reported page would not take sync down with it.
  With both under `quentistaryo.com`, a flag or suspension of the share domain reaches sync too.
  Sharing through the public relay is limited to holders of its operator's tokens ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)), and Alex is its only user.
- The cookie cost also reaches the relay's own page, now on the same registrable domain: Google Analytics, which runs there after the visitor consents ([ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md)), sets its cookies on the widest domain it can (`cmd/relay-consent.js`), and link pages can read them.
- Links made on `thesoulguard.com` carry that host in their address and end when it is cut.
- A share token is bound to the relay host it names ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)): one set as `sync.alexandruleca.com/<token>` does not match `sync.quentistaryo.com` unless it is read the way saved pairings are, or set again with the new host.
- Pairings saved with `imprint.alexandruleca.com`, the relay's other name before the default moved to `sync.alexandruleca.com`, are not read as the new host; while that name resolves it redirects to the site instead of reaching the relay.
- The site's Volenti settings name `imprintmcp.alexandruleca.com`, and Volenti's loader runs only on that domain and its subdomains ([ADR 0231](0231-the-website-asks-for-consent-with-volenti.md)); they must name `istaryo.com` for the consent banner, and with it Google Analytics, to run on the new domain.
- Old addresses, such as links to the old site and the relay's `--privacy-url` ([ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md)), keep working through the path-keeping redirects while the routers stay.
- The redirects live in the relay service's labels, so a change to that service's stack carries them.

## Invalidation conditions

- If `quentistaryo.com` is registered for more than 2 years beyond the date of a request and serves the thousands of users the Public Suffix List expects, then it is submitted to the list's private section and this record's deferral ends.
- If `quentistaryo.com` is flagged by a blocklist, or suspended by its registrar or by Cloudflare, because of a link's page, then the sync relay moves to a registrable domain apart from the share host, as [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) had it.
- If anyone other than Alex comes to share through the public relay, then the cookie cost accepted here is weighed again.
- If the relay service leaves the node's Swarm stack, then the redirects it carries need another home, named in a record that amends this one.

## Validation

This record's change deploys nothing and changes no code; the cutover's changes validate it.
The Public Suffix List's requirements were read from its guidelines and request template on 2026-12-14.
The relay's handling of names under its share host was read in `cmd/relay_share.go` on `origin/dev` at e7380a86.
Not run: anything on the new hosts.
