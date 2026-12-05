"""How far ahead of this device's clock the times a paired device sends may
be (ADR 0384).

A paired device stamps what it sends with its own clock: when it deleted a
memory, when it recorded one, when a Board event happened, when a claim was
renewed. A clock a little ahead is normal. Where such a time meets this
device's clock it counts as at most ``AHEAD`` ahead: a deletion's own time is
lowered to that bound as it arrives, a copy counts as recorded at most that
long after it was first stored here, and the Board's clock never moves past
it. Times compared only with each other stay as sent, so the same copy or
lease carries the same time on every device.
"""

from __future__ import annotations

import time

# A day: more than any clock set to the wrong time zone, far less than forever.
AHEAD = 24 * 3600.0


def latest(now: float | None = None) -> float:
    """The latest time this device takes from another, now."""
    return (time.time() if now is None else now) + AHEAD


def bounded(value: float, now: float | None = None) -> float:
    """``value``, or the latest time this device takes when it is later."""
    return min(float(value), latest(now))
