---
title: ADR 0431 — The website moves to istaryo.com
description: The website is served at istaryo.com from GitHub Pages behind Cloudflare's proxy, which enforces HTTPS; Pages redirects www.istaryo.com to the apex, and a Traefik router on the relay service redirects imprintmcp.alexandruleca.com there, each keeping the path.
---

- Status: Accepted
- Date: 2026-12-14
- Related: [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) (the product is named Istaryo), [ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md) (the relay and Public links move in the same sitting), [ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) (the site deploys to GitHub Pages by hand), [ADR 0231](0231-the-website-asks-for-consent-with-volenti.md) (the site's consent banner), [ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md) (the relay page's privacy link), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md) (the shared Traefik)

## Context

[ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) renames the product Istaryo.
The website is a GitHub Pages site at `imprintmcp.alexandruleca.com`, deployed by hand ([ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md)).
GitHub Pages serves one custom domain per site.
The public relay runs in the sys.cloud node's Swarm stack, behind Cloudflare and a Traefik that other stacks share ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md), [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md)).
The site's Volenti settings name `imprintmcp.alexandruleca.com`, and Volenti's loader runs only on that domain and its subdomains; Google Analytics runs only once the visitor allows it there ([ADR 0231](0231-the-website-asks-for-consent-with-volenti.md)).

## Decision

Decided by Alex on 2026-12-14; on 2026-12-15 Alex kept the serving setup that has been live since the move, recorded here.

- The website is served at `istaryo.com` from GitHub Pages, whose custom domain it is.
- Cloudflare proxies `istaryo.com` and `www.istaryo.com`, CNAMEs to GitHub Pages, with SSL mode Full, as it proxied the old address.
  Visitors get Cloudflare's certificate, and Always Use HTTPS on the `istaryo.com` zone turns `http` into `https` with the path and query kept.
  GitHub issues no certificate for a name it does not see unproxied, so Pages' own Enforce HTTPS stays off.
- `www.istaryo.com` reaches Pages, which answers it with a permanent redirect to the apex that keeps the path.
- `imprintmcp.alexandruleca.com` is a proxied record for the relay node, where a Traefik router that only redirects (service `noop@internal`), declared as labels on the relay service in the node's Swarm stack, answers with a permanent 301 to `https://istaryo.com` that keeps the path and query.
  Traefik's static configuration is not changed.
- The site's Volenti settings name `istaryo.com`, without which neither the consent banner nor Google Analytics runs on the new domain.
- The site moves in the sitting that moves the relay ([ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md)):
  1. `istaryo.com` and the redirect router go live beside the old site.
  2. `istaryo.com` becomes Pages' custom domain and `imprintmcp.alexandruleca.com`'s record moves to the node, which turns it into the redirect; this ran on 2026-12-14, ahead of v0.76.0.
  3. v0.76.0's release deploys the renamed site.

## Rejected alternatives

- **A DNS-only apex, with GitHub's certificate and Pages' Enforce HTTPS** (this record's first draft).
  `istaryo.com` has been proxied since it went live on 2026-12-14, and Pages reports no certificate for it (`https_certificate` null, `https_enforced` false on 2026-12-15).
  Leaving the proxy would make HTTPS wait on GitHub issuing one, while the proxied setup passes every check under Validation; Alex kept it on 2026-12-15.
- **A Traefik router for `www.istaryo.com`** (also the first draft).
  Its record leads to Pages, which already redirects it to the apex with the path kept, so the node's router for it is never reached; the cutover removes it.

## Consequences

- Old addresses, such as links to the old site, the relay's `--privacy-url` ([ADR 0194](0194-website-and-relay-analytics-load-only-after-consent.md)) and text in records, keep working through the path-keeping redirect while its router stays.
- The redirects live in the relay service's labels, so a change to that service's stack carries them.
- Between Cloudflare and GitHub the connection is HTTPS under SSL mode Full, which does not check GitHub's certificate against `istaryo.com`; Full (strict) would refuse it while GitHub holds none for the name.
- Visitors' TLS ends at Cloudflare, which sees the site's requests, as it did for the old address.
- Other names of the owner's domain, such as `imprint.alexandruleca.com`, are not redirected to the site; that one was a relay host, which [ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md) cuts.

## Invalidation conditions

- If the relay service leaves the node's Swarm stack, then the redirects it carries need another home, named in a record that amends this one.
- If Cloudflare stops proxying `istaryo.com`, then HTTPS rests on a certificate GitHub has to issue first and on Pages' Enforce HTTPS, and this record's HTTPS part no longer holds.
- If the site leaves GitHub Pages, then the record of its new host supersedes this one's Pages part, as [ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) says for its own.

## Validation

This record's change deploys nothing; the cutover validates it, and the record is accepted when the release that ships it does.
Reported on 2026-12-14: the live Traefik configuration redirects exactly `www.istaryo.com` and `imprintmcp.alexandruleca.com`.
Checked on 2026-12-15 after the move, with `curl` from outside:
- `https://istaryo.com/` answers 200, and `http://istaryo.com/` answers 301 to `https://istaryo.com/`.
- `www.istaryo.com` answers 301 to the apex.
- `imprintmcp.alexandruleca.com/sync/?x=1` answers 301 to `https://istaryo.com/sync/?x=1`, and `/docker/?a=b` keeps its path and query the same way.
- The Pages API reports the custom domain `istaryo.com`, `build_type` workflow, `https_certificate` null and `https_enforced` false.

Not yet done on 2026-12-15: Volenti's settings still name the old domain.
On `istaryo.com` its loader logs "this banner belongs to imprintmcp.alexandruleca.com, not istaryo.com" and shows no banner, so Google Analytics does not run there until Alex changes the domain in Volenti.
