---
title: ADR 0415 — Relay instances find each other and forward connections
description: Several relay instances act as one by discovering each other through DNS and forwarding each connection, byte for byte, to the instance where its sync room or Public link lives; a room or link in use never moves, and one instance alone behaves as before.
---

- Status: Proposed
- Date: 2026-12-13
- Related: [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md) (relays are untrusted and see only ciphertext), [ADR 0031](0031-website-analytics-and-public-relay-status.md) (two relays run during a rolling update), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (live links use the relay's rooms), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (Public links), [ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md) (drain and dead roles), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentations)

## Context

Every piece of the relay's state lives in maps inside one process: sync rooms (`cmd/relay.go:50`), which Public link each device announced, and the requests running for links (`cmd/relay_share.go:173-178`).
Both sides of a room must therefore reach the same process, and so must a link's visitor and the device that answers for it.
With two instances behind a proxy that balances connections, they meet only by chance.
That already happens during a start-first rolling update, when two relays run at once ([ADR 0031](0031-website-analytics-and-public-relay-status.md)): a pair whose two sides land apart reports that the other device has not answered, and a live link stays dark until the old instance ends.
On 2026-12-13 Alex decided that the relay must scale across instances without breaking sync rooms, live links or Public links (Task T-k7g9x, grilled that day, Q20-Q22, Q25 and Q26).
Presentations ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)) add a channel from one device to many visitors of one link, which also has to meet in one place.

## Decision

- **Instances find each other through DNS.**
  - `--peers <name>` names a DNS name that resolves to every instance's address: `tasks.<service>` on Docker Swarm, a headless service on Kubernetes. Each instance resolves it every 10 seconds; the instances it lists, itself included, are the members.
  - Instances talk to each other on a separate port, `--peer-port` (8431 by default), which no proxy exposes.
  - A peer proves itself with a secret both read from `--peer-secret <file>`: each side answers the other's random challenge with an HMAC-SHA256 of it under the secret, so the secret never crosses the network. A connection that fails the challenge is closed.
  - Without `--peers` an instance is alone, and everything works as before this record.
- **Each room and each link has a home instance.** The home of a sync or live-link room is chosen from its room name, and the home of a Public link from its id, by rendezvous hashing over the members.
- **A room or link in use never moves.**
  - The home knows where each of its rooms and links is live.
  - When a client reaches an instance, that instance asks the key's home where the key lives and forwards the connection there; a key not yet live anywhere opens at its home.
  - A key that opened elsewhere, during a change of members, registers with its home as soon as the home appears.
  - A change of members never closes a room or link in use. Only an instance that drains hands them off ([ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md)).
- **Forwarding is byte for byte.**
  - The instance a client reached proxies the whole HTTP request or WebSocket to the instance that holds the key, over the peer port, so flow control holds end to end and frames arrive whole and in order.
  - It passes on the client's address, and an instance trusts `X-Forwarded-For` from its peers only.
- **Public links follow their home.**
  - A device's `/_share` connection stays on the instance it reached: it carries up to 1000 links, which have different homes.
  - That instance registers each link the device announces with the link's home, and withdraws it when the device leaves.
  - A visitor's viewer, `/bundle` and the Presentation channel are routed to the link's home, which forwards each request, or each Presentation frame, to the instance holding an announcing device, over the peer port.
  - The share token check ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)) and the block list ([ADR 0414](0414-a-relays-operator-can-take-a-public-link-down.md)) are applied where they are today: on the instance the device or visitor reached.
- **Limits stay per instance.** Per-address and per-room limits are counted by each instance, and the docs say they multiply with the number of instances. `/health` adds `instance`, a random id drawn at start, and `peers`, the number of other members it sees.
- **The public relay runs two instances.** Once this ships, the production stack on sys.cloud runs 2 replicas with start-first updates.

## Rejected alternatives

- **Routing by room at the proxy.** Traefik, which serves the public relay, has no load-balancing strategy that picks a backend from a room name in the path or a link id in the host. Every operator would have to change proxy.
- **A shared message broker (NATS or Redis).** It adds a service every operator has to run. Their core publish/subscribe drops messages for a slow subscriber, and a sync stream is lost at its first dropped frame. A broker that stores messages to avoid that, such as NATS JetStream, breaks [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md)'s rule that the relay keeps nothing.
- **Moving rooms when the members change.** That closes live transfers and live links whenever an instance is added. Only a draining instance moves what it holds.
- **Counting limits across instances.** That needs constant traffic between instances for every connection, for limits that operators can divide by the number of instances themselves.

## Consequences

Adding, removing or redeploying an instance makes only the clients of a draining instance reconnect.
A forwarded connection costs a second hop inside the cluster.
An operator who runs several instances sets `--peers`, `--peer-port` and `--peer-secret`, and gives every instance the same share tokens and block list.
A single instance, which is what most self-hosters run, needs no change.

## Invalidation conditions

- If the proxies operators use can route by a path segment or a host label, consistent hashing at the proxy could replace forwarding between instances, and this record would be superseded.
- If one instance's connections, or its peer traffic, saturate a node before the per-instance limits are reached, revisit the forwarding hop.
- If the relay ever needs to keep messages for a device that is offline, a broker with storage becomes possible, and that also reopens [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md).

## Validation

Proposed: not built yet. It will be built under Feature T-k7g9x.
