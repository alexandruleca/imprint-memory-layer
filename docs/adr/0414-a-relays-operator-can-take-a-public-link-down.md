---
title: ADR 0414 — A relay's operator can take a Public link down
description: A relay serving Public links reads a block list of link ids its operator keeps; a blocked link answers its visitors 410 with a takedown notice and no device is asked for it, so an abuse report can be acted on without the sharer.
---

- Status: Accepted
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
  - `--public-links-block <file>` lists link ids (the first label of a link's address), one per line; lines starting with `#` are comments. An id may be followed by `# note`, and `<id>-p`, the page's label, names the same link.
  - The relay reads the file again whenever it changes (another file, modification time or size), without a restart: at each visitor's `/bundle` request and every 10 seconds, once it has not changed for 2 seconds. A list rewritten in place is empty for a moment, and reading it then would lift every takedown; the operator's docs say to move a new file over the list, which is atomic. A file that cannot be read keeps the ids last read; one that cannot be read at start stops the relay.
  - A malformed line is reported in the relay's log and skipped, never treated as blocking everything.
- **A blocked link is gone for its visitors.**
  - Its viewer's `/bundle` answers 410 with `Imprint-Share-Ended: taken-down`, and the viewer says the relay's operator took it down.
  - Its page's origin is cleared as for any 410.
  - No device is asked for a blocked link, however often it is announced, and requests running for it when it is listed are cut.
- **A link leaves the list as easily.** Once its id is removed and the file is reread, the link works again for as long as it has left. The relay keeps which device announced a blocked link, as for any other, so the link comes back without the device announcing it again: devices announce a link only when they connect or make it.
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

Built in Task T-5qmxp.

- `cmd/relay_share_block_test.go`: the list's format, with `<id>-p`, upper case and notes read and every malformed line skipped by its line number; a listed link answering 410 with `Imprint-Share-Ended: taken-down` at the next visit while the device gets no request for it, even announced again, and its other link goes on; a list that cannot be read keeping the ids last read; the id removed and the link served again without a new announcement; a visitor mid-bundle cut by the periodic check and the device told to cancel; a list truncated and then written in place, with checks and visits in between, lifting no takedown, and a removal written that way applied at the first check after it settled.
- `tests/test_artifacts_share_relay.py`: the relay built from the checkout with a block list and the dashboard's share provider, the list changed by moving a new file over it: a link served, taken down (410 with the header, the sharer's link still live), and served again once its id leaves the list; and the relay refusing to start with a block list but no `--public-links`, with a block list that is missing in either spelling, or with a mistyped `--public-links-blocks`.
- `cmd/share/testdata/browser.mjs` in headless Chromium: after a visit, the link taken down shows "This link was taken down by the relay's operator", the page's origin is left with no caches or service worker, and the link shows again once taken off the list; all 37 checks pass.

Not yet run: a block list moved over the old one in a bind-mounted folder on a deployed relay.
