---
title: ADR 0414 — A relay's operator can take a Public link down
description: A relay serving Public links reads a block list of link ids its operator keeps; a blocked link answers its visitors 410 with a takedown notice and its device's announcements are ignored, so an abuse report can be acted on without the sharer.
---

- Status: Proposed
- Date: 2026-12-12
- Amends: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — how a link ends: besides its sharer revoking it and its expiry, the relay's operator may block it
- Related: [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) (only token holders may share through a relay)

## Context

Under [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) a link ends when it expires, after at most 7 days, or when its sharer revokes it. The relay keeps no record of links beyond which connection announced which link id.
The relay's operator answers for the share domain. When someone reports a link, for phishing, malware or a copyright claim, the operator can see the link's id in the reported address but has no way to stop serving it.
Waiting for the sharer, or for the link to expire, risks the whole domain being flagged and every other link with it.
On 2026-12-12 Alex, who operates the public relay, decided that the operator must be able to take a link down.

## Decision

- **The operator keeps a block list.**
  - `--public-links-block <file>` lists link ids (the first label of a link's address), one per line; lines starting with `#` are comments.
  - The relay reads the file again whenever its modification time changes, without a restart.
  - A malformed line is reported in the relay's log and skipped, never treated as blocking everything.
- **A blocked link is gone for its visitors.**
  - Its viewer's `/bundle` answers 410 with a header that marks it as taken down, and the viewer says the relay's operator took it down.
  - Its page's origin is cleared as for any 410.
  - Announcements of a blocked link are ignored, so no device answers for it.
- **A link leaves the list as easily.** Once its id is removed and the file is reread, the link works again for as long as it has left.
- **The relay needs nothing else.** It still keeps no copy, key or record of the page. The block list holds only ids the operator chose.

## Rejected alternatives

- **The relay tells the sharer's device, which ends the link.** That needs a new frame and a new reason for a link's end. The device still learns nothing today: the sharer's Links list shows the link as live until it expires, and its visitors get 410. This can be added later without changing the block list.
- **Blocking whoever shared it.** Under [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) the operator withdraws a person's share token for that. This record covers the single link the report names.
- **Scanning shared pages.** The relay cannot read a page, by design, and that stays true.

## Consequences

An operator acts on an abuse report by adding the link's id to a file, within seconds and without a restart.
The sharer is not told: their dashboard shows the link as live while its visitors see that it was taken down.
Ids in the block list stay there until the operator removes them. A blocked link expires within 7 days anyway, so the list may be pruned after that.

## Invalidation conditions

- If sharers need to learn of a takedown, add a relay frame and a link end reason, and keep the block list as the operator's control.
- If operators need to know whose link it was, record the token label ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)) with each announcement and report it with the block.

## Validation

Not implemented yet: Task T-5qmxp builds it, with Go tests for blocking, unblocking, rereading the file and a malformed line.
