---
title: ADR 0431 — The website moves to istaryo.com
description: The website is served at istaryo.com from GitHub Pages with its apex DNS-only on Cloudflare, and Traefik routers on the relay service redirect www.istaryo.com and imprintmcp.alexandruleca.com there with the path kept.
---

- Status: Proposed
- Date: 2026-12-14
- Related: [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) (the product is named Istaryo), [ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md) (the relay and Public links move in the same sitting), [ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) (the site deploys to GitHub Pages by hand), [ADR 0231](0231-the-website-asks-for-consent-with-volenti.md) (the site's consent banner), [ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md) (the relay page's privacy link), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md) (the shared Traefik)

## Context

[ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) renames the product Istaryo.
The website is a GitHub Pages site at `imprintmcp.alexandruleca.com`, deployed by hand ([ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md)).
GitHub Pages serves one custom domain per site.
The public relay runs in the sys.cloud node's Swarm stack, behind Cloudflare and a Traefik that other stacks share ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md)).
The site's Volenti settings name `imprintmcp.alexandruleca.com`, and Volenti's loader runs only on that domain and its subdomains; Google Analytics runs only once the visitor allows it there ([ADR 0231](0231-the-website-asks-for-consent-with-volenti.md)).

## Decision

Decided by Alex on 2026-12-14.

- The website is served at `istaryo.com` from GitHub Pages, with HTTPS enforced; the apex record on Cloudflare is DNS-only.
- Pages serves one custom domain, so `www.istaryo.com` and `imprintmcp.alexandruleca.com` answer with a permanent 301 to `https://istaryo.com` that keeps the path.
- The redirects are Traefik routers that only redirect (service `noop@internal`), declared as labels on the relay service in the node's Swarm stack.
  Traefik's static configuration is not changed.
- The site's Volenti settings name `istaryo.com`, without which neither the consent banner nor Google Analytics runs on the new domain.
- The site moves in the sitting that moves the relay ([ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md)):
  1. `istaryo.com` and the redirect routers go live beside the old site.
  2. With v0.76.0 the site is deployed on `istaryo.com`, which becomes Pages' custom domain, and `imprintmcp.alexandruleca.com` turns into the redirect.

## Rejected alternatives

*No alternative evaluation was recorded.*

## Consequences

- Old addresses, such as links to the old site, the relay's `--privacy-url` ([ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md)) and text in records, keep working through the path-keeping redirect while its router stays.
- The redirects live in the relay service's labels, so a change to that service's stack carries them.
- Other names of the owner's domain, such as `imprint.alexandruleca.com`, are not redirected to the site; that one was a relay host, which [ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md) cuts.

## Invalidation conditions

- If the relay service leaves the node's Swarm stack, then the redirects it carries need another home, named in a record that amends this one.
- If the site leaves GitHub Pages, then the record of its new host supersedes this one's Pages part, as [ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) says for its own.

## Validation

This record's change deploys nothing; the cutover validates it, and the record is accepted when the release that ships it does.
Reported on 2026-12-14: the live Traefik configuration redirects exactly `www.istaryo.com` and `imprintmcp.alexandruleca.com`.
This record's branch did not inspect it.
