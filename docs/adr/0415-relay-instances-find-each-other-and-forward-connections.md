---
title: ADR 0415 — Relay instances find each other and forward connections
description: Several relay instances act as one by discovering each other through DNS and forwarding each connection, byte for byte, to the instance where its sync room or Public link lives; a room or link in use never moves, and one instance alone behaves as before.
---

- Status: Amended
- Date: 2026-12-13
- Amended by:
  - [ADR 0506](0506-public-links-open-in-an-independent-viewer.md) — routing a visitor by path
  - [ADR 0507](0507-relay-peers-require-mutual-tls.md) — peer authentication, transport and discovery authorization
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
  - At most 32 connections may be proving themselves at once, and 4 from one address; one whose first bytes take more than 2 seconds is closed. Anything on the network can connect to the peer port, and without these limits a few idle connections would keep real instances from reaching each other.
  - Without `--peers` an instance is alone, and everything works as before this record.
- **Each room and each link has a home instance.** The home of a sync or live-link room is chosen from its room name, and the home of a Public link from its id, by rendezvous hashing over the members.
- **A room or link in use never moves.**
  - The home knows where each of its rooms and links is live.
  - When a client reaches an instance, that instance asks the key's home where the key lives and forwards the connection there; a key not yet live anywhere opens at its home.
  - A key that opened elsewhere, during a change of members, registers with its home as soon as the home appears.
  - A change of members never closes a room or link in use. Only an instance that drains hands them off ([ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md)).
  - A room can still open on two instances when its two clients arrive while the members change. The home then answers the instance that registers it second with a conflict, and that instance closes its client with 1012 if it waits there alone; the client reconnects and meets the other. A room whose two clients both joined is never closed.
  - An instance that does not answer, or says it drains, leaves the members at once, and every instance then picks the next in each key's rank alike.
  - A home keeps what an instance that stopped answering registered, passing it over meanwhile, until it has been silent for longer than a registration round (1 minute) or answers as a new instance: one missed call must not cut its links off or split its rooms until its next registration. A draining instance's keys are forgotten at once.
- **Forwarding is byte for byte.**
  - The instance a client reached proxies the whole HTTP request or WebSocket to the instance that holds the key, over the peer port, so flow control holds end to end and frames arrive whole and in order.
  - It passes on the client's address, and an instance trusts `X-Forwarded-For` from its peers only.
  - The peer port speaks HTTP over the connection once both sides proved the secret: forwarded requests, and the few calls between instances (who is there, where a room lives, which keys an instance holds, that it drains). A request is passed on by at most two instances: the one it reached and the key's home.
- **Public links follow their home.**
  - A device's `/_share` connection stays on the instance it reached: it carries up to 1000 links, which have different homes.
  - That instance registers each link the device announces with the link's home, and withdraws it when the device leaves.
  - A visitor's viewer, `/bundle` and the Presentation channel are routed to the link's home, which forwards each request, or each Presentation frame, to the instance holding an announcing device, over the peer port.
  - The share token check ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)) and the block list ([ADR 0414](0414-a-relays-operator-can-take-a-public-link-down.md)) are applied where they are today: on the instance the device or visitor reached.
- **Limits stay per instance.** Per-address and per-room limits are counted by each instance, and the docs say they multiply with the number of instances. With `--peers`, `/health` adds `instance`, a random id drawn at start, and `peers`, the number of other members it sees; a relay without `--peers` reports what it reported before.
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

Built in Task T-skbxh, on Linux (WSL2) with Go 1.27.5 and Python 3.12.

- `cmd/relay_cluster_test.go`:
  - `TestRelayPeersProveTheSecretWithoutSendingIt`: two sides holding the same secret both pass the challenge, the secret's bytes never cross the connection, a wrong secret is refused by both sides, and plain HTTP on the peer port is refused.
  - `TestRelayPeerPortServesOnlyInstancesHoldingTheSecret`: an instance with another secret gets no answer and is treated as unreachable, and no unproven connection reaches the relay behind the peer port.
  - `TestRelayPeerPortKeepsRoomForPeersWhileAStrangerWaits`: while another address holds 32 silent connections to an instance's peer port, a real peer's calls are still answered and it stays a member, and every silent connection is closed within 2 seconds of its first bytes being due. It failed before the per-address limit and the shorter first wait.
  - `TestRelayHomesFollowRendezvousHashing`: a key's home does not depend on the order of the members, a home that leaves passes its keys to the next in their rank, keys move only to or from the member that came or left, and a fourth member takes about a quarter of them.
  - `TestRelayMembersAreTheListedInstancesThatAnswer`: a draining and a silent instance are left out, and a room whose home stops answering opens at the next in its rank.
  - `TestRelayHomeKnowsWhereItsKeysLive`: a holder's registration of rooms and links at their home, a client sent to the instance where its room lives, a new room sent to its home, a room open on two instances closed on the side that waits alone, a room in use not moved, and what a holder withdrew or a draining holder held forgotten, with the clients forwarded through the draining one closed.
  - `TestRelayHomeKeepsAHoldersKeysThroughAMissedCall`: after one failed call to a holder and a refresh that finds it answering, its home still sends a waiting room's second client and a link's visitors to it; a holder that stays silent is passed over at once and forgotten after a registration round. It failed while a missed call forgot the holder's keys.
  - `TestRelayForwardsWebSocketsAndRequestsByteForByte`: a 6 MiB WebSocket echo and an 8 MiB streamed response arrive whole through a peer, a client's forged `Imprint-Relay-*` headers are stripped, and forwarding to a closed peer falls back and leaves the peer out.
  - `TestRelayClientAddressTrustsForwardingOnlyFromPeers`: a client's own `X-Forwarded-For` and route headers are ignored, a proven peer's are used.
  - `TestSharePublicLinksWorkAcrossInstances`: three instances in one process; a link homed at another instance than the device's and one homed at the device's own are both served to a visitor on the third, the viewer comes with the link's policy, the visitor's instance takes a link it lists down without the device being asked, and a link the device withdrew answers 503.
- `cmd/relay_drain_test.go` `TestRelayHealthNamesTheInstanceOnlyAmongSeveral`: `/health` adds `instance` and `peers` with `--peers` only.
- `tests/test_relay_cluster.py`, three relay processes built from the checkout on loopback, with the test-only `IMPRINT_RELAY_TEST_PEERS` list in place of DNS:
  - a paired sync whose two devices reach different instances completes on both;
  - an instance killed while a room homed at another passes 200 messages of 4 KiB each way leaves that exchange whole, and rooms homed at the killed instance and at a surviving one open afterwards;
  - a Public link whose device shares through one instance opens on all three, its revocation reaches a visitor on another instance as 410, and once the device leaves it answers 503.
  - The file passed in 6 runs on their own, 8 runs one after another and 12 runs four at a time. One earlier run failed the kill test after 30 seconds without captured output, and it did not happen again; a failure now carries the instances' logs.
- The existing relay tests, Go and Python, pass unchanged.
- Before the per-address handshake limit and the kept registrations, `go build ./...`, `go vet ./...` and `go test ./...` passed (215 tests, 1 skipped), and so did `python scripts/run-tests.py` (3,752 tests, 20 skipped, no failures).
  With them, `go build ./...`, `go vet ./...` and `go test ./...` pass (217 tests, 1 skipped), and so do the relay's Python modules, `test_relay_cluster`, `test_artifacts_share_relay`, `test_sync_pairs`, `test_live_link` and `test_artifacts_share_provider` (102 tests); the full Python suite was not run again.

Not run: resolving `--peers` through real DNS (`tasks.<service>` on Swarm or a Kubernetes headless Service), a deployed Swarm stack with several replicas, the production stack's two replicas, which its operator sets up, and `go test -race`, which needs cgo this machine lacks.
The Presentation channel ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)) is not built yet; every request on a link's names takes the same route, so it will follow its link's home.
