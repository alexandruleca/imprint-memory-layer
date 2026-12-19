---
title: Independent Public link viewer
description: Choose the code that opens links, operate an HTTPS relay and release an independent viewer.
---

[ADR 0506](adr/0506-public-links-open-in-an-independent-viewer.md) separates the application that can read a link from the relay carrying its encrypted data.

## Sharing and trust

In Settings → Public links, choose External (the default) and a trusted viewer DNS suffix.
The official suffix is `quentistaryo.com`.
An operator running only a [relay](docker.md#public-links-on-your-relay) needs one public HTTPS origin and no viewer, bucket, DNS wildcard or Cloudflare credentials.
Use `istaryo config set share.viewer_host viewer.example.com` for your own separately secured deployment.
That host's operator can read the key.
For an older relay, upgrade or deliberately select `istaryo config set share.viewer_mode embedded` to trust the relay operator to supply the viewer.
External mode never falls back to embedded code.
Return to it with `istaryo config set share.viewer_mode external`.
The settings are local and do not move existing links.
A paired device needs the same trusted suffix to copy an existing external link.

A v2 link opens at `https://v-<id>-<tag>.quentistaryo.com/?r=https%3A%2F%2Fsync.quentistaryo.com#v=2&key=<key>`.
The optional `title` and `description` query fields supply public Open Graph and Twitter summary tags in the initial response.
The dashboard starts with these fields enabled, editable up to 100 and 200 characters.
Turn off **Publish a link preview** to omit both.
The gateway never requests a page or a title from the relay.
A card can be forged by editing the query or retained after revocation, and some apps omit text-only cards.
The decrypted title comes from the authenticated bundle.
Anyone with the whole address can read and retain the Version.
The URL fragment stays out of browser requests but the service you paste a URL into can see it.

The id still comes from the separate proof.
The public tag is lowercase unpadded base32 of the first 16 bytes of SHA-256 over `istaryo-viewer-origin-v2`, the id, canonical relay origin and 32 raw key bytes separated by single zero bytes.
Use only random keys.
The viewer verifies the tag before requesting data or framing the fresh page origin, whose first label adds `-p`.
Credentials are omitted from HTTP fetches and redirects fail.
Browser WebSockets can carry ambient cookies, so keep relay origins cookie-free and never authenticate visitors by cookie or Origin.
The gateway and relay require fully qualified ASCII DNS hosts without local suffixes, IP literals or IDNA labels.
Explicit non-default ports are supported.
DNS syntax cannot prevent rebinding.
Preserve browser private-network controls.
No server fetches the locator.

## Compatibility and transport

The client pins the paired secure relay and locally chosen viewer in a `shared_external` event with `link_format: 2`.
Legacy readers preserve unknown events without generating an address.
Update all serving devices before issuance so they also retain the Version and understand visitor Comments.
Legacy `shared` events keep their original URLs.
An external provider must still be paired with the pinned origin and its matching sharing domain.
The host returned by health cannot change the viewer trust root.

Set `--public-links-api-origin https://sync.example.com` with the existing access flags.
This enables `public_links_api_version: 2` in health.
On an API-only relay, `public_links_scope` reports the sharing domain and the legacy `public_links` field is absent so old clients cannot issue broken links.
By default the relay permits the official viewer.
Repeat `--public-links-viewer-host` to give the complete allowed list of suffixes with optional ports.
The exact viewer Origin is mandatory for every v2 request including native clients.
It identifies a browser origin, without proving possession of the key.
The relay checks id and label syntax and cannot verify the tag.
Use GET on `/api/public-links/v2/<id>/bundle`, POST sealed bytes to its `comment` sibling and upgrade its `present` sibling to WSS.
The [encrypted channels](public-link-channels.md), quotas, admission, blocks and home routing stay in effect.
Keep Host, Origin and Upgrade at the proxy, disable caching on the API and omit credentials from logs.

Existing deployments without the new API flag keep embedded service with a warning.
Add `--public-links-embedded-viewer` alongside the API flag to keep old links alive.
Only after old issuance has ceased and all links have expired (up to seven days), remove that flag and disable legacy forwarding.
Rolling back a viewer means redeploying its trusted release with active release manifests retained.
Keep the API and viewer routes in place.
Do not redirect v2 hosts to a relay.

For a cluster, check the [peer TLS migration](relay-peer-tls.md) before updating the relay image.
The viewer API can roll out on a cluster with compatible peers.
Moving from HMAC-only peers to a release requiring mutual TLS needs a separate cutover with a certificate for each instance.
Check the peer count and both link modes on every instance after the change.

## Build and self-host

```bash
make viewer-dist VERSION=v2-$(git rev-parse --short HEAD)
(cd dist/viewer && sha256sum -c SHA256SUMS)
node --test cmd/share/testdata/*.test.mjs viewer/gateway.test.mjs
go build -o build/imprint .
node viewer/browser.mjs
```

To exercise the packaged Worker with the Cloudflare runtime, install Miniflare in a temporary directory and run the test from the repository root.

```bash
edge=$(mktemp -d)
npm install --prefix "$edge" --ignore-scripts --no-audit --no-fund miniflare@4.20260730.0
NODE_PATH="$edge/node_modules" node viewer/workerd.cjs
```

The browser smoke needs Node 22+, dashboard dependencies and Chromium, OpenSSL and the Python environment.
Use `RELAY`, `CHROMIUM` and `PLAYWRIGHT_PATH` for alternate paths.
It tests only synthetic links.
Use `EXISTING_RELAY=1` to test an isolated relay already listening on the loopback port immediately above `LOCAL_HTTPS_PORT` (default 19447).
Use `LIVE_VIEWER=1 node viewer/browser.mjs --hosts` for the two exact staging route names.
After binding them, `LIVE_VIEWER=1 node viewer/browser.mjs` opens them against the local independent test relay.
The temporary Chromium session grants the synthetic staging viewer origin local network access so it can reach the loopback test proxy.
The public viewer and visitors' browsers receive no such grant.

Extract `dist/istaryo-viewer-<version>.tar.gz` in a fresh directory, verify its checksums and run `VIEWER_HOST=viewer.example.com node server.mjs` there.
For example, use this Caddy configuration with wildcard DNS and a provisioned wildcard certificate.

```caddyfile
*.viewer.example.com {
    tls /etc/caddy/fullchain.pem /etc/caddy/key.pem
    reverse_proxy 127.0.0.1:8080
}
```

Nginx can forward the same requests with the original Host to this loopback server.
Keep the per-request connection and framing policies.
A plain file server with broad HTTPS and WSS permissions weakens those restrictions.
The standalone server reads only local release objects.
Keep earlier release directories alongside the current one and build with `RETAIN="path/to/old/manifest.json"` for rolling updates.
All browser scripts and styles use the reserved `/.imprint/viewer/<release>/` path.
The pinned service worker is revalidated and has root scope on the page origin only.
An Artifact still has its documented script, CDN and local file capabilities.

## Release operations

Create a dedicated bucket, preferably in a separate Hetzner project.
Grant anonymous `s3:GetObject` only on `releases/*`.
Deny anonymous listing, writes and deletes.
Use a release-specific writer and keep it out of the Worker, relay, browser and untrusted builds.
The initial deployment uses an existing storage project with project credentials accessible to the server administrator.
It does not isolate a compromised server from storage.
The gateway checks object length, MIME and SHA-256 against its independently built manifest even on cache hits.
A writer can still deny access.

The manual viewer workflow expects a trusted isolated Linux x64 runner labelled `viewer`, with Node, Python, boto3, Wrangler, Go, OpenSSL and Chromium with Playwright available via `PLAYWRIGHT_PATH`.
Restrict all viewer environments to main and require independent reviewers for production before enabling deployment.
Configure `VIEWER_REGION`, `VIEWER_BUCKET` and `VIEWER_ACCOUNT` as variables.
Scope `VIEWER_S3_ACCESS` and `VIEWER_S3_SECRET` to viewer-storage and separate `VIEWER_CF_TOKEN` values to viewer-staging and viewer-production.
Use restricted script credentials, MFA and separate DNS administration.
Review the release commit, attestation, checksums and staged browser smoke before approving production.
Use the previous trusted manifest checksum when retaining a release.
No relay workflow needs these secrets.

### First deployment and routes

Provision the routes separately from routine script uploads.
Cloudflare [requires Worker editing rights and Workers Routes Write for each affected zone](https://developers.cloudflare.com/workers/authorization/workers/).
A successful script upload or route listing alone does not establish that the credential can bind a route.
Give the administrator Zone Read to identify the correct zone and account.
Keep route and DNS privileges out of the normal release jobs.

Run `LIVE_VIEWER=1 node viewer/browser.mjs --hosts` with the default test port.
Bind only those two names, each followed by `/*`, to `istaryo-viewer-staging`.
Check that the two staging origins return the expected `X-Viewer-Release` before promoting.
If either route is unavailable, keep production unchanged.
After the staging smoke passes, deploy `istaryo-viewer`, configure exclusions before the wildcard and test the public gateway before enabling the relay API.
Check a legacy viewer and page, the apex, Sync health and a malformed v2 address with synthetic data.
Keep the staging routes more specific than the wildcard.

Upload only manifest objects under an unused release prefix and verify anonymous reads at the regional bucket endpoint.
Use a proxied wildcard with first-level TLS, HTTPS enforcement and fail-closed routing.
Exclude the apex, sync and every other named service with more specific routes before binding `*.quentistaryo.com/*`.
Keep the reverse proxy restricted to legacy labels.
Disable analytics, Rocket Loader and script rewriting on viewer names.
Do not log request URLs or headers.

### Storage traffic

The gateway uses [Cloudflare's per-location cache](https://developers.cloudflare.com/workers/reference/how-the-cache-works/) for unmodified release bytes by checksum.
Check `X-Viewer-Release` and `X-Viewer-Cache` on a repeated synthetic GET.
Expect a MISS on a cold edge and HIT after the background write at that location.
A build uses the same cache entry for a file across link hosts, with no preview fields, cookies or relay locator in the cache key.
Cache misses and evictions still incur reads.
HTML, service worker responses and personalized policies bypass browser caching.
Static filenames pinned to an immutable release can be cached for a year.
If an object cannot be verified or fetched on a miss, the viewer returns 503.
Sync and local work continue independently.
