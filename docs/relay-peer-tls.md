---
title: Mutual TLS between relay instances
description: Issue individual relay certificates, deploy Docker Secrets, migrate a cluster and rotate keys and trust roots.
---

One standalone `istaryo relay` needs no peer credentials and opens no peer port.
For several instances, `--peers` requires mutual TLS 1.3 and all three PEM file paths before the relay starts.
The public reverse proxy and [device encryption](sync.md#end-to-end-encryption) stay as configured.
[ADR 0507](adr/0507-relay-peers-require-mutual-tls.md) covers the trust boundary.

## Choose names and issue certificates

Use a private CA dedicated to one cluster and a separate key for each live relay.
Keep its signing key offline, outside source control, build contexts, images and relay secrets.
On the signing machine, run these commands in a protected directory with the new Istaryo binary.

```sh
istaryo relay pki init ca-v1
istaryo relay pki issue ca-v1 relays.internal relay-a.internal a-v1
istaryo relay pki issue ca-v1 relays.internal relay-b.internal b-v1
```

The first command creates a five-year CA.
Each issue creates a 90-day certificate and a fresh P-256 key in a new directory.
The commands refuse to overwrite a directory.
Distribute `ca-v1/ca.crt` and only that member's `peer.crt` and `peer.key` to each relay.
Restrict the private key to the relay account.
Keep a public copy of each issued certificate for rotation.

- The cluster name `relays.internal` must resolve to **every instance's direct address**, including this one.
  A headless Service or a Swarm [task DNS record](https://docs.docker.com/engine/swarm/networking/#container-discovery) can supply the addresses.
  A load-balancer VIP cannot identify the peers.
- Each individual name, such as `relay-a.internal`, must resolve to that member's peer address as seen by the other relays.
  Supply a literal IP instead for a fixed address.
  Use direct connections without a proxy or source address translation.
  Protect the DNS records and ensure the hosts' clocks agree.
- An external private CA can issue the same profile.
  Each non-CA leaf must explicitly allow both client and server authentication and have exactly two DNS/IP subject alternative names, the exact cluster DNS name and one distinct member DNS name or IP.
  Wildcards and Common Name matches are rejected.
  Put the leaf first in the certificate file followed by any intermediate certificates.
  The trust file contains PEM CA certificates only.

Start each instance with its own files at the same paths.

```sh
istaryo relay --peers relays.internal --peer-port 8431 \
  --peer-tls-cert /run/secrets/peer.crt \
  --peer-tls-key /run/secrets/peer.key \
  --peer-tls-ca /run/secrets/ca.crt
```

The relay refreshes discovery every 10 seconds and retains the last successful list on a lookup error.
Both sides check the certificate chain, cluster name and individual name against the socket address on each new connection.
Only listed peers may send new requests, including on pooled connections.
The relay closes connections at credential expiry, including upgraded WebSockets.
An expired certificate, missing file, key mismatch or wrong cluster name prevents startup.
An unreachable peer or failed handshake leaves that peer out until it authenticates again.
Check each instance's `/health` directly for `peers` equal to the expected number of other members before routing clients or continuing a rollout.
An HTTP 200 alone does not establish membership.

## Docker Swarm

Use a dedicated [encrypted Linux Swarm overlay](https://docs.docker.com/engine/network/drivers/overlay/#encrypt-traffic-on-an-overlay-network) as defense in depth.
Measure the additional overhead under real load.
The peer listener binds on all interfaces, so limit network access to peer port 8431 on every attached network and never publish it or route it through Traefik.
Keep public traffic on a separate restricted proxy network.

```sh
docker network create --driver overlay --opt encrypted relay-peers
docker secret create relay-ca-v1 ca-v1/ca.crt
docker secret create relay-a-cert-v1 a-v1/peer.crt
docker secret create relay-a-key-v1 a-v1/peer.key
docker secret create relay-b-cert-v1 b-v1/peer.crt
docker secret create relay-b-key-v1 b-v1/peer.key
```

Run these commands on a manager with only the files being imported.
[Swarm secrets](https://docs.docker.com/engine/swarm/secrets/) are granted by service.
Use a one-replica service per identity or a provisioner that gives each task only its own key.
Scaling one service with a shared certificate makes replicas present the same key and the handshake fails.
For separate services, configure cluster DNS on the peer network to return the union of their task addresses and maintain one direct DNS name per service.
Check these records from each task before directing clients to the cluster.

For example, adapt the following portion of the [relay stack](../docker-compose.relay.yml) for member A.
Use the numeric UID of the image's relay account for `RELAY_UID`.
The example uses [DNS round-robin](https://docs.docker.com/reference/compose-file/deploy/#endpoint_mode) with a shared alias on the peer network and an individual alias on each service.
For B, change the service name, the individual alias to `relay-b.internal` and both member secret sources, retaining the same cluster alias, target paths and trust bundle.
Keep the [proxy and Public link settings](docker.md#several-relay-instances) consistent.

```yaml
version: "3.8"
services:
  relay-a:
    image: ${RELAY_IMAGE}
    command: [relay, --peers, relays.internal,
              --peer-tls-cert, /run/secrets/peer.crt,
              --peer-tls-key, /run/secrets/peer.key,
              --peer-tls-ca, /run/secrets/ca.crt]
    networks:
      relay-peers:
        aliases: [relays.internal, relay-a.internal]
      relay-proxy: {}
    secrets:
      - {source: relay-ca-v1, target: ca.crt}
      - {source: relay-a-cert-v1, target: peer.crt}
      - {source: relay-a-key-v1, target: peer.key, uid: "${RELAY_UID}", mode: 0400}
    stop_grace_period: 15s
    deploy:
      replicas: 1
      endpoint_mode: dnsrr
      update_config: {order: stop-first, failure_action: rollback}
networks:
  relay-peers: {external: true}
  relay-proxy: {external: true}
secrets:
  relay-ca-v1: {external: true}
  relay-a-cert-v1: {external: true}
  relay-a-key-v1: {external: true}
```

Set `RELAY_IMAGE` to a pinned build that supports the new flags and create the restricted proxy network separately.
Update one service at a time so the same key never runs on two tasks at once.
A start-first replacement needs its own fresh key and a distinct discoverable address.

## Migrate from the shared secret

The earlier HMAC-only binary sends plaintext and cannot join this cluster.
Prepare the new cluster behind a separate discovery name, verify its peer counts and a cross-instance connection, then switch the proxy to the whole new group and drain the old group.
Alternatively, drain the old group before a coordinated restart.
Do not balance new connections across both groups because their rooms are independent.
A paired sync reconnects and resumes, while a one-time sync may need to be restarted.

The existing `--peer-secret FILE` is deprecated.
It still requires the HMAC-SHA256 challenge **inside mTLS** when configured.
You can reuse the same random secret file of at least 16 bytes across the new group during cutover.
To retire it without splitting that group, first roll out `--peer-secret-optional` alongside `--peer-secret FILE` to **every** member.
Once they all accept peers that have retired HMAC, roll out a second change removing both flags and the secret mount.
Two members configured with a secret always check it, even in the optional stage.
A required-secret member refuses a member with no secret.
No setting permits plaintext.

## Rotate credentials

The relay reads one set of files at startup.
Renew before expiration, deploy new versions of both member secrets together and drain and restart that member.
Leave the others running and check their peer counts after each replacement.

```sh
istaryo relay pki rotate ca-v1 a-v1 a-v2
docker secret create relay-a-cert-v2 a-v2/peer.crt
docker secret create relay-a-key-v2 a-v2/peer.key
```

Run the first command on the signing machine with the old public certificate in `a-v1/peer.crt`.
Import the outputs on the manager and change both sources in the service definition, keeping their targets fixed.
Retire the old secrets after verification and the rollback window.

For a planned CA rotation, use three passes over the cluster.

1. Run `istaryo relay pki init ca-v2` and distribute a bundle made with `cat ca-v1/ca.crt ca-v2/ca.crt > overlap.crt` as the new CA secret on every member.
2. Run `istaryo relay pki rotate ca-v2 a-v2 a-v3` and the equivalent for each member, deploying each new pair separately with the overlap bundle.
3. After all members present new certificates, roll out only `ca-v2/ca.crt` and retire the old trust bundle.

Issuing a replacement does not revoke a still-valid certificate.
For a compromised identity, isolate the member and stop existing connections immediately.
If the old authority must no longer be trusted, cut over to a fresh CA and fresh keys without a trust overlap.
