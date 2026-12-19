---
title: Docker
description: Deploy Istaryo with Docker — full runtime (dashboard + API + auto-Qdrant) and stateless sync relay. Pinned tags, compose files, TLS termination, and health checks.
---
The lightweight relay image runs as the unprivileged `imprint` user and probes `/health` with a Docker healthcheck. Hosted CI verifies both effective user and HTTP health. The all-in-one image has its own non-root user and API health probe.

Two images are published to GHCR on every release:

| Image | What it runs | When to use |
|---|---|---|
| `ghcr.io/alexandruleca/imprint` | Dashboard UI + API on :8420, auto-Qdrant, CLI baked in | You want a containerized Istaryo dev environment, with local loopback access |
| `ghcr.io/alexandruleca/imprint-relay` | Stateless WebSocket forwarder for peer sync on :8430 | You want to self-host the sync relay behind your own domain |

Both are multi-arch (`linux/amd64`, `linux/arm64`). Same tag scheme: `latest`,
pinned `vX.Y.Z` and floating `vX.Y`. Images are published after stable releases
only; dev prereleases publish none ([ADR 0066](adr/0066-dev-prereleases-from-the-dev-branch.md)).
The `dev` and `vX.Y.Z-dev.N` tags that remain come from earlier dev releases.

## Quick start — full Istaryo runtime

```bash
docker run -d \
  --name imprint \
  --restart unless-stopped \
  -p 127.0.0.1:8420:8420 \
  -p 127.0.0.1:8421:8421 \
  -v imprint-data:/data \
  ghcr.io/alexandruleca/imprint:latest
```

Then browse `http://localhost:8420` for the dashboard. It opens read-only for
what only you may do: settings, the Board, sync and pairing, guidelines and
skills need the dashboard's secret ([ADRs 0320 and 0344](adr/0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md)).
The container prints an address that carries it when it starts; open that one:

```bash
docker logs imprint 2>&1 | grep "To act as yourself"
```

The secret changes with every start. To keep one, set `IMPRINT_DASHBOARD_SECRET`
in the container's environment (for example `-e IMPRINT_DASHBOARD_SECRET=…`, a
long random value) and open `http://localhost:8420/#dashboard=<that value>`.
Anyone who can read the container's logs or environment can act as you on the
dashboard.

The first request takes
longer than subsequent ones — Istaryo downloads the Qwen3-Embedding-0.6B model
(~800 MB) and the Qdrant binary (a 33–35 MB download, 96 MB unpacked on
x86-64) into `/data` on first use, then everything is local. Mount `/data` as a volume so the cache + Qdrant storage
survives container restarts.

### Ingest content from the host

The container bind-mounts well — point `/workspace` at the repo you want
indexed and drive the CLI via `docker exec`:

```bash
docker run -d \
  --name imprint \
  -p 127.0.0.1:8420:8420 \
  -p 127.0.0.1:8421:8421 \
  -v imprint-data:/data \
  -v "$PWD:/workspace:ro" \
  ghcr.io/alexandruleca/imprint:latest

# Ingest the mounted repo:
docker exec -it imprint istaryo ingest /workspace

# Check status:
docker exec -it imprint istaryo status
```

### Ingest content from an API

For pushing arbitrary data into memory from an external service, use the
`ingest_content` MCP tool (see [MCP tools](./mcp.md)). If your service
already speaks MCP, point it at the container and call:

```json
{
  "tool": "ingest_content",
  "arguments": {
    "content": "...your text, CSV, JSON, or code...",
    "name": "user-upload-2026-04-20",
    "format": "csv",
    "project": "uploads"
  }
}
```

Re-sending the same `name` replaces the prior chunks for that source, so the
tool is safe for idempotent retries. `format` accepts `text`, `markdown`,
`csv`, `json`, or `code:<lang>` (e.g. `code:python`, `code:typescript`).

### `docker compose`

The [`docker-compose.yml`](https://github.com/alexandruleca/istaryo/blob/main/docker-compose.yml)
at the repo root defines both services. Default `docker compose up` starts
only the Istaryo runtime:

```bash
docker compose up -d                  # imprint on :8420
docker compose logs -f imprint
```

Add the relay with the `relay` profile:

```bash
docker compose --profile relay up -d  # imprint + relay
```

Pin a specific channel by editing the `image:` lines:

```yaml
services:
  imprint:
    image: ghcr.io/alexandruleca/imprint:v0.3.0   # pinned stable
    # image: ghcr.io/alexandruleca/imprint:v0.3    # latest v0.3.x
```

### What ships inside the image

- Istaryo Go CLI (`istaryo ingest`, `istaryo status`, `istaryo workspace`, …)
- Python package (`imprint.api` dashboard, `python -m imprint` MCP server)
- The base requirements with the CPU ONNX Runtime (OCR, privacy filter), plus
  `llama-cpp-python` from upstream's prebuilt Linux CPU wheel (ADR 0035), which
  runs embeddings, the tagger and the `local` chat provider (ADR 0086). The
  container embeds on the CPU. Remote chat providers (OpenAI, Anthropic,
  Ollama, vLLM, Gemini) and [model connections](configuration.md#model-connections) need no local model.

### What's lazy (first-run downloads)

- Qdrant binary (v1.17.x, 96 MB unpacked on x86-64) — written to `/data/qdrant-bin/`
- Qwen3-Embedding-0.6B Q8_0 GGUF (639 MB) — written to `/data/models/embeddings/`
  via `HF_HOME`
- Qwen3.5-4B Q4_K_M GGUF (~2.7 GB) — written to `/data/models/` by the first
  local chat only

Total first-run network usage is ~900 MB. Pre-warm by invoking a search or
ingest inside the container before handing it to your team.

### MCP from inside the container

The MCP server speaks stdio. To bridge from a host-side IDE:

```bash
docker exec -i imprint python -P -m imprint
```

Point your IDE's MCP config at that command. Most users prefer to install
Istaryo locally via [install.sh](./installation.md) for the MCP side and use
the container only for the dashboard / API / bulk ingest from external
services.

## Quick start — sync relay only

If you just want to self-host the sync relay (not the full Istaryo runtime),
use the smaller relay-only image:

```bash
docker run -d \
  --name imprint-relay \
  --restart unless-stopped \
  -p 8430:8430 \
  ghcr.io/alexandruleca/imprint-relay:latest
```

The relay is stateless — no volume required. `/health` reports status, release, open rooms and the sessions relayed since start for health checks, deploys and the website's live status (any origin may read it); any other plain HTTP request gets the page that explains the relay. Add `--ga4-id G-XXXXXXXXXX` to the relay command to count visits to that page in Google Analytics, for visitors who accept its consent banner, and `--privacy-url https://…` to link your privacy policy from the banner. Without `--ga4-id` the page loads no scripts. See [sync.md](./sync.md) for how
peers authenticate through it.

Point clients at your host:

```bash
istaryo sync serve --relay ws://your-host:8430
istaryo sync ws://your-host:8430/<code>   # the line serve prints
```

## Tags

Available tags on both images:

| Tag | Channel | Example |
|---|---|---|
| `latest` | stable (most recent `vX.Y.Z`) | `ghcr.io/alexandruleca/imprint:latest` |
| `vX.Y.Z` | pinned stable | `ghcr.io/alexandruleca/imprint:v0.3.0` |
| `vX.Y` | floating stable minor | `ghcr.io/alexandruleca/imprint:v0.3` |

## Dashboard access boundary

The dashboard validates a loopback Host, refuses requests that carry another origin ([ADR 0355](adr/0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)) or that a browser marks as from another site ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)) and has no authenticated remote mode. The container entry point uses `--container-bind` to listen on its network namespace and explicitly accept Docker NAT peers; publish the host port on `127.0.0.1` and keep its container network trusted. The Artifact origin on port 8421, where Artifacts open in a sandbox ([ADR 0407](adr/0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md)), follows the dashboard: in container mode it listens on the container's interfaces and accepts Docker NAT peers, so publish it on `127.0.0.1` too; without it the Artifacts page lists Artifacts but cannot show them. Unlike the normal native launcher, container mode cannot require loopback peer addresses. A remote client can forge local Host/Origin headers, so publishing `8420:8420` on all host interfaces is unsafe. Qdrant HTTP/gRPC stay on container loopback and are not published. The dashboard cannot be exposed through an arbitrary remote domain using the relay TLS examples below. TLS alone is not authentication. The full image now builds its dashboard from source and installs a Python 3.12 venv from the hashed CPU lock; CLI and API share `/data`.

## TLS termination (relay)

The relay speaks plain WS; put it behind a TLS reverse proxy for remote use. Browsers require `wss://` from HTTPS pages. These examples apply to the relay, not remote dashboard access.

### Caddy (easiest)

```caddyfile
sync.yourdomain.com {
    reverse_proxy localhost:8430
}
```

Caddy auto-provisions a Let's Encrypt certificate for the relay domain.

### Docker Swarm + Traefik (relay)

For swarm deployments of just the relay, [`docker-compose.relay.yml`](https://github.com/alexandruleca/istaryo/blob/main/docker-compose.relay.yml)
includes Traefik labels with a `letsencrypt` cert resolver:

```bash
docker stack deploy -c docker-compose.relay.yml imprint
```

The relay counts clients by the `X-Forwarded-For` that Traefik sends from the
overlay network's private ranges (`--trusted-proxy`), so its per-client limits
apply to each client rather than to Traefik's one address. Keep the relay off
any published port. If a CDN sits in front of Traefik, Traefik must trust the
CDN's forwarded header (`forwardedHeaders.trustedIPs`) and `--trusted-proxy`
must list the CDN's ranges too ([sync.md](./sync.md)). Behind Cloudflare and a
Traefik that other stacks share, leave Traefik as it is and give the relay
Cloudflare's ranges instead (`--cloudflare @/path/to/cloudflare-ips`): it then
counts each visitor under the `CF-Connecting-IP` Cloudflare sets, and ignores
that header from anywhere else ([ADR 0420](./adr/0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md)).

Edit the `Host(...)` rule to match your domain before deploying. Updates start
the new relay before stopping the old one and roll back if it never turns
healthy, so an automated redeploy (below) cannot leave the relay down. Rooms
live in the relay's memory. The old relay drains when it stops: it closes every
connection with 1012, devices of this release connect again within 0 to 5
seconds and a paired sync resumes where it was cut, while a one-shot
`istaryo sync <code>` session has to be started again. The compose file gives
it 15 seconds (`stop_grace_period`) for its 10-second drain.

### Nginx (relay)

```nginx
server {
    listen 443 ssl http2;
    server_name sync.yourdomain.com;

    ssl_certificate     /etc/letsencrypt/live/sync.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/sync.yourdomain.com/privkey.pem;

    location / {
        proxy_pass         http://127.0.0.1:8430;
        proxy_http_version 1.1;
        proxy_set_header   Upgrade $http_upgrade;
        proxy_set_header   Connection "upgrade";
        proxy_set_header   Host $host;
        proxy_read_timeout 3600s;   # long-lived sessions
        proxy_send_timeout 3600s;
    }
}
```

### Encrypted Web Push on your relay

The optional [push gateway](sync.md#encrypted-board-notifications) runs on the relay's HTTP port under a dedicated HTTPS name such as `push.example.org`.
Without `--push-credentials`, `/v1/*` returns 404 and `/health` includes `"push": false`.
With the gateway configured it reports `"push": true` even before the first send.

1. Create your own Firebase project on the [Spark plan](https://firebase.google.com/pricing), register the Android app in it and enable the Firebase Cloud Messaging HTTP v1 API.
   The phone must obtain its FCM token for that project.
   Give a [service account](https://firebase.google.com/docs/cloud-messaging/send/v1-api) permission to send FCM messages and mount its JSON key as a read-only secret for the relay alone.
2. Generate a separate sealing key with `openssl rand -hex 32` and mount it as a secret file, or supply the same hex value through `IMPRINT_PUSH_KEY`.
   Give every replica the same key and credentials.
   Replacing the sealing key invalidates every endpoint, so phones must register again and sync the new endpoints.
3. Point DNS for the push host at the TLS proxy and route that host to the relay, preserving the Host header.
   Keep URLs, request bodies and headers out of proxy and CDN logs, traces and caches because the path itself is a secret.
   Apply the same `--trusted-proxy` and `--cloudflare` settings as for sync.
4. Add these arguments to the relay command, using the paths inside the container.
   The host defaults to `push.quentistaryo.com`.

   ```sh
   istaryo relay --push-host push.example.org \
     --push-credentials /run/secrets/firebase.json --push-key /run/secrets/push-key
   ```

The phone posts JSON `{"token":"…"}` to `/v1/register` and receives 201 with `{"endpoint":"https://push.example.org/v1/<seal>"}`.
The versioned base64url seal holds the token under AES-256-GCM, so any replica can open it without a registration database.
The sender posts the binary `aes128gcm` body to that endpoint with `Content-Encoding`, `TTL`, `Urgency` and optionally `Topic`.
The gateway returns 201 when FCM accepts the data message, with standard base64 ciphertext in `data.ciphertext`.
Only `Urgency: high` selects high priority, TTL is capped at four weeks and Topic becomes the Android collapse key.
The HTTP body limit is 4096 bytes, but [FCM's own 4096-byte limit](https://firebase.google.com/docs/cloud-messaging/customize-messages/set-message-type) includes the base64 expansion and data keys, so keep notifications small.
Each instance allows a burst of 60 requests per client address, refilling one per second, and 10 sends per FCM token, refilling one every three seconds.
Each table holds at most 4096 entries in memory, and excess requests get 429.

### Public links on your relay

A relay can also serve [Public links](artifacts.md#public-links), which show one Artifact Version to people without Istaryo ([ADR 0412](adr/0412-public-links-pass-through-a-relay-that-keeps-nothing.md)).
It forwards each visitor's encrypted request to the sharing person's device and keeps nothing.

1. **Use a domain of its own** for links, such as `examplelinks.net`: a separate registrable domain, never a subdomain of a site with other uses.
   Every link's page runs on its own name under it, and browsers let pages under one registrable domain set cookies for each other, so a shared page could plant cookies other links (or your other sites) read.
   Ask for the domain to be added to the [Public Suffix List](https://publicsuffix.org/submit/) (private section); once browsers ship it, each link's cookies stay its own.
   The list asks for at least two years of registration left and a `_psl` TXT record on the domain that holds the URL of your pull request.
2. **Point a wildcard at the relay**: `*.examplelinks.net` to the relay's address.
   Each link uses two names, `<id>.examplelinks.net` (the viewer) and `<id>-p.examplelinks.net` (the page), both one label deep.
   Every other name, the domain itself included, is the relay's own: a relay that syncs at `sync.examplelinks.net` serves its page, `/health` and the sync rooms there, though a sync host on another domain keeps a blocklist entry for one shared page from reaching sync ([ADR 0432](adr/0432-the-relay-and-public-links-move-to-quentistaryo-com.md)).
3. **Get a wildcard certificate** for `*.examplelinks.net`, which needs a DNS challenge.
4. **Decide who may share** through it, since you answer for every page on the domain ([ADR 0413](adr/0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)).
   Give each person a token of their own, so you can withdraw one without re-issuing the others, and hand it out as `<relay host>/<token>`, such as `sync.yourdomain.com/q5Yv3Jx2…`, with the host your devices pair with (and its port, if it has one): devices send a token only to the relay it names, so another relay their workspaces sync through never sees it:

   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
   ```

   List the tokens in a file, one person per line, `<label> <token>`; the label is how the relay's log names the person:

   ```text
   # Public links on examplelinks.net
   alex  q5Yv3Jx2mWnR8sKdT0bLhPzA7uEgC1oFiN4yVwX6eQ9
   maria Zk8_Ue2-Wq5Lr1Xc9Vb3Nm7Ah0Sd4Fg6Jh2Kl8Pt1Qy
   ```

   Keep the file out of the command line and the image: mount it as a Docker secret, as [`docker-compose.relay.yml`](https://github.com/alexandruleca/istaryo/blob/main/docker-compose.relay.yml) shows commented out, and pass `--public-links-tokens /run/secrets/share-tokens`.
   The relay runs as the image's `imprint` user, so the file must be readable by it; Swarm secrets are, by default.
   Each person sets it on every device that should answer for their links: `istaryo config set share.token sync.yourdomain.com/<token>`, or Settings → Public links.
   Devices send it only over TLS, so pair them through `wss://`.
   To let every device that syncs through the relay share instead, pass `--public-links-open`; with neither flag the relay refuses to start.
5. **Start the relay with `--public-links examplelinks.net`** and the access flag; `/health` then reports `"public_links": "examplelinks.net"` and `"public_links_access": "token"` (or `"open"`), and devices that sync through the relay, with a token it lists when it asks for one, offer Public links.
   Devices connect to `/_share` on the relay's usual address, so the sync host's proxy needs nothing new.
6. **Stream responses through the proxy**: a Version can be up to 64 MiB, a visitor's request waits up to two minutes for a device, and buffering a whole response first delays every visitor.
7. **Pass WebSockets on the share host too**: visitors follow a Presentation of a link over a WebSocket at `/.imprint/present` on its name ([ADR 0418](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)).
   `--presentation-visitors N` sets how many may follow one Presentation, 50 by default; see [Sync](sync.md) for its other limits.

**Taking a link down.** When someone reports a link, take its id, the first label of its address (`<id>` in `https://<id>.examplelinks.net/#…`, or `<id>-p` from the page's own address), and add it to a block list the relay reads with `--public-links-block` ([ADR 0414](adr/0414-a-relays-operator-can-take-a-public-link-down.md)):

```text
# Public links taken down
lfbger5mmzeezshjx2yj3yrm  # phishing, reported 2026-12-12
```

Within seconds, and without a restart, its visitors read that the relay's operator took it down, the page's origin is cleared in their browsers, and no device is asked for it.
The sharer is not told: their dashboard shows the link as live until it expires.
Remove the line to bring the link back. A link expires within 7 days anyway, so ids older than that can be pruned.
Unlike the tokens, the block list needs editing, so keep it in a folder bind-mounted from the host rather than a secret (`./share:/run/share:ro`, with `--public-links-block /run/share/share-block`), created before the relay starts (`touch share/share-block`; the relay refuses to start without it).
Change it as the tokens file below: write the new list beside it and move it over the old one (`mv share-block.new share-block`), then check the relay's log for `share block list: read <file> again`, which counts the links taken down.
A list the relay cannot read keeps the links last taken down, so a takedown written to it does not apply; the log then says `share block list: keeping the N link(s) last read` and why.
In a Swarm, pin the relay to the node that holds the folder.

**Adding or removing a person.** The relay reads the tokens file again whenever it changes, once it has not changed for 2 seconds, and closes the connections of a token that left it; the person's devices then get 401 and Share tells them the relay refused their token.
Write the new list to a temporary file beside it and move it over the old one (`mv share-tokens.new share-tokens`): a rename is atomic, so the relay never reads a half-written list.
Writing in place (`cat > share-tokens`, or an editor that saves in place) empties the file first; the relay waits out 2 quiet seconds before it reads, but a slower write could still be read half done.
Outside Swarm, bind-mount the folder that holds the list (`./share:/run/share:ro`, with `--public-links-tokens /run/share/share-tokens`), not the file: a bind mount of one file, which `docker compose up` makes of `secrets: file:`, keeps the file it started with, so a list moved over it on the host never reaches the container.
After each change, check the relay's log for `share tokens: read <file> again`, which names the labels it now holds.
A list the relay cannot read, such as one with an owner or mode that the image's `imprint` user cannot read, keeps the list last read, so a withdrawal written to it does not apply; the log then says `share tokens: keeping the N token(s) last read` and why.
A Swarm secret cannot change: create the new list as a new secret (`docker secret create share-tokens-2 ./share-tokens`) and swap it in with `docker service update --secret-rm <current secret> --secret-add source=share-tokens-2,target=share-tokens <relay service>`, which restarts the relay; devices reconnect within a minute.

Caddy, with a DNS provider module for the wildcard certificate:

```caddyfile
*.examplelinks.net {
    tls {
        dns cloudflare {env.CLOUDFLARE_API_TOKEN}
    }
    reverse_proxy localhost:8430 {
        flush_interval -1
    }
}
```

Nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name ~^[a-z2-7]{24}(-p)?\.examplelinks\.net$;

    ssl_certificate     /etc/letsencrypt/live/examplelinks.net/fullchain.pem;   # *.examplelinks.net
    ssl_certificate_key /etc/letsencrypt/live/examplelinks.net/privkey.pem;

    location / {
        proxy_pass         http://127.0.0.1:8430;
        proxy_http_version 1.1;
        proxy_set_header   Host $host;
        proxy_set_header   Upgrade $http_upgrade;   # Presentations' visitors
        proxy_set_header   Connection $http_connection;
        proxy_buffering    off;
        proxy_read_timeout 180s;
    }
}
```

With Traefik, [`docker-compose.relay.yml`](https://github.com/alexandruleca/istaryo/blob/main/docker-compose.relay.yml) carries the share router commented out: uncomment it, set your domain in its rule and in `--public-links`, and give it a certificate resolver that uses a DNS challenge.
For a domain on Cloudflare, that resolver takes `dnschallenge.provider=cloudflare` and an API token from the "Edit zone DNS" template, limited to the share domain's zone, as `CF_DNS_API_TOKEN` (or a Swarm secret through `CF_DNS_API_TOKEN_FILE`).

**Behind Cloudflare.** The simplest setup leaves the wildcard record DNS-only: Cloudflare answers DNS and the relay's own certificate serves visitors.
A proxied record works too, since Cloudflare's Universal SSL covers one label under the domain, which is every link's names.
Proxied, set SSL to Full (strict) with a certificate for `*.examplelinks.net` on the relay's proxy (a Cloudflare Origin CA certificate does), and leave Bot Fight Mode and "I'm Under Attack" off, because their challenge pages replace the viewer's requests.
Cloudflare answers 524 when a device takes longer than 100 seconds to start its answer, before the relay's own two-minute limit.
Every share response says `Cache-Control: no-store, no-transform`, so Cloudflare stores nothing and leaves the viewer's pinned scripts unchanged; it sees only encrypted bundles, since each link's key stays in the address's fragment, which browsers never send.

## Several relay instances

Several relay instances can act as one, so the relay can grow past one process's limits and an update or a node's failure cuts only the clients of one instance ([ADR 0415](adr/0415-relay-instances-find-each-other-and-forward-connections.md)).
Each instance forwards every connection, byte for byte, to the instance where its sync room or Public link lives, so the proxy can send each client to any instance.
[sync.md](./sync.md) explains how they share the work.
With Docker Swarm and [`docker-compose.relay.yml`](https://github.com/alexandruleca/istaryo/blob/main/docker-compose.relay.yml):

1. **Make a secret every instance shares**, at least 16 bytes, which the instances prove they hold without sending it:

   ```bash
   openssl rand -hex 32 | docker secret create relay-peer-secret -
   ```

   Uncomment the `relay-peer-secret` secret in the service and at the bottom of the file, and turn the bottom one into `external: true`, or keep it as `file:` with the file beside the compose file.
   Outside Swarm, mount a file that the image's `imprint` user can read.
2. **Add `--peers` and `--peer-secret` to the command**: `"--peers", "tasks.imprint_imprint-relay", "--peer-secret", "/run/secrets/relay-peer-secret"`.
   `tasks.<stack>_<service>` resolves to every running instance of the service; this one is the service `imprint-relay` of a stack deployed as `imprint`.
   On Kubernetes, use a headless Service's name.
   Each instance resolves the name every 10 seconds and finds itself among the addresses.
3. **Keep the peer port private.** Instances talk to each other on port 8431 (`--peer-port`), which must differ from `--port`; publish it nowhere and give no router a rule for it.
   Like the proxy's traffic to the relay, the peer traffic has no TLS: sync frames and Public link bundles are encrypted end to end, but room names, link ids and client addresses cross in clear, so keep it on the private network the proxy reaches the relay on (`docker network create --opt encrypted` encrypts a Swarm overlay network).
   A connection that cannot prove it holds the secret is closed, and the relay logs it at most every 10 seconds.
   The peer port listens on every network the relay joins, so put the relay on a network that only its instances and the proxy share.
   On it, nothing without the secret gets past the challenge, but anything can connect: the relay lets at most 32 connections prove themselves at once, 4 from one address, and closes one whose first bytes take more than 2 seconds, so a container that only knocks cannot keep the instances from reaching each other.
   [`docker-compose.relay.yml`](https://github.com/alexandruleca/istaryo/blob/main/docker-compose.relay.yml) uses `traefik-public`; when other stacks' containers share that network too, give the relay and Traefik an overlay network of their own instead, and name it in the `traefik.docker.network` label.
   Adding the network to Traefik's service restarts Traefik; with its ports published in host mode, every site it serves pauses for a few seconds.
   Keep to one label family on a service: Traefik v3 skips a service that carries both `traefik.docker.*` and `traefik.swarm.*` labels ("both Docker and Swarm labels are defined"), and its routers disappear.
   A second network beside `traefik-public` only for the peer traffic would not help, since the peer port would still listen on `traefik-public`.
4. **Give every instance the same share tokens and block list.** An instance checks a device's token where the device connects and the block list where a visitor arrives.
   A Swarm secret reaches every replica; a block-list folder must exist on every node the replicas run on, or pin them all to the node that holds it.
5. **Let the proxy check `/health` often**, so it stops sending clients to an instance that drains: the compose file carries Traefik's health check commented out.
6. **Set `replicas`** and deploy.

Each instance's `/health` then adds `"instance"`, an id it draws at start, and `"peers"`, how many other instances it sees, which should be one fewer than the replicas.
An instance that cannot reach another logs `relay peers: <address> does not answer`, and one missing from the list it resolved says so at start.

Limits are counted by each instance, so they multiply: three instances hold three times the rooms and connections [sync.md](./sync.md) lists, and one client address can open three times its per-address share.
A connection forwarded to another instance counts on both.
Divide the limits you want by the number of instances when you size the cluster.

An instance told to stop (an update, `docker service scale`, a node drained) answers `/health` with 503 and `"status": "draining"`, closes every client socket with 1012, including those other instances forwarded to it, and ends within 10 seconds ([ADR 0416](adr/0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md)).
Devices of this release then connect again within 0 to 5 seconds and reach another instance; their rooms open there, and a paired sync resumes from the chunks the other device already acknowledged.
Keep `stop_grace_period` above 10 seconds, as the compose file's 15 do, so Docker does not kill an instance before it has drained.

## Health & observability

- **imprint** — healthcheck hits `GET /api/version`. `docker logs -f imprint`
  tails the FastAPI / Qdrant output.
- **imprint-relay** — healthcheck hits `GET /health` (returns
  `{"status":"ok","version":"vX.Y.Z","rooms":N,"sessions":N,"since":"<start time>"}`,
  and `"public_links":"<share host>"` with `"public_links_access":"token"` or `"open"`
  when the relay serves Public links, and `"instance"` and `"peers"` with `--peers`).
  While it drains it answers 503 with `"status":"draining"`.

## Building from source

```bash
# Keep the folder name imprint-memory-layer: it is the project's name in memories and on the Board.
git clone https://github.com/alexandruleca/istaryo.git imprint-memory-layer
cd imprint-memory-layer

# Full Istaryo runtime: its base (Python, system packages and the dependency
# venv) first, then Istaryo on top. Rebuild the base only after a lock file or
# Dockerfile.base changed; or use the published one: --build-arg BASE_IMAGE=$(scripts/base-image-tag.sh)
docker build -f Dockerfile.base -t imprint-base:local .
docker build --build-arg VERSION=dev -f Dockerfile.imprint -t imprint:local .

# Sync relay:
docker build --build-arg VERSION=dev -f Dockerfile -t imprint-relay:local .
```

## Release pipeline

Both images are built by [`image.yml`](https://github.com/alexandruleca/istaryo/blob/main/.github/workflows/image.yml)
— a dedicated workflow that fires **after** the release workflow succeeds via
`workflow_run`. The relay and the imprint image build in separate jobs, so
the relay is deployed as soon as its own image is ready, without waiting for
the larger imprint image or a new base. Manual rebuilds of a specific tag are available
via `workflow_dispatch`, useful for rebasing an image without cutting a new
release.

Before them, the `base` job looks up the imprint image's base,
`ghcr.io/alexandruleca/imprint-base:<hash>`. The hash covers `Dockerfile.base`
and the lock files it installs ([`scripts/base-image-tag.sh`](https://github.com/alexandruleca/istaryo/blob/main/scripts/base-image-tag.sh)),
so the base is built only when one of them changed, which takes about 35
minutes for arm64 under emulation; every other release reuses it and builds
the imprint image in minutes. Moving the pinned Python digest in
`Dockerfile.base` takes Debian and Python updates into a new base.

After a stable build, the `deploy-relay` job redeploys the public relay: it
POSTs the URL in the repository secret `RELAY_DEPLOY_WEBHOOK` (a Portainer
service webhook on the Swarm service running `imprint-relay:latest`, which
re-pulls that tag) and waits up to five minutes for
`https://sync.quentistaryo.com/health` to report the new version. A
self-hosted relay can be wired the same way: enable the service webhook in
Portainer and POST it after pushing the image.
