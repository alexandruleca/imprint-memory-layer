"""How far dispatched work is from the person's own (ADR 0259).

Every Task has a Generation. 0: the person, or a session that is not
Dispatched, created it or moved it to Ready. 1: a Dispatched session created
it, or moved it out of Backlog, while working a Task of Generation 0. 2: a
Dispatched session did so while working a Task of Generation 1 or 2; the
Dispatcher leaves those to the person. The person moving or editing a Task
makes it Generation 0 again; a Dispatched session never lowers one. Mend may
release a Task of Generation 2, which makes it 1 (ADR 0491).

A Task's Generation depends on the Generation, at that moment, of the Task
the Dispatched session that made or moved it was started for (its first
claim), so every Task's is computed at once, from the workspace's events in clock order. Which
moves feed work follows ADR 0227: out of Backlog (or Done or Cancelled), by
a move or by a claim that ended elsewhere; a review sending its Task back
to Ready, or a claim released back to Backlog, feeds nothing.
"""

from __future__ import annotations

import json

from ..sqlite_rows import fetch
from .store import _reading, _uid
from .work import _dispatched_claims

LAST_GENERATION = 2
_KINDS = ('created', 'claimed', 'released', 'moved', 'edited', 'appended', 'refinement_promoted',
          'mend_decided')
# The person's changes that make a Task theirs again.
_PERSONS = ('moved', 'released', 'edited', 'appended')
# Statuses the Dispatcher takes no work from: a Dispatched session's move out of one feeds work.
_IDLE = ('backlog', 'done', 'cancelled')


def _compute(conn) -> tuple[dict[str, int], dict[str, str]]:
    """Every Task's Generation by uid, and the Task each Dispatched session was started for."""
    if conn is None:
        return {}, {}
    worked = _dispatched_claims(conn)
    generation: dict[str, int] = {}
    places: dict[str, dict] = {}

    def following(session: str) -> int:
        return min(LAST_GENERATION, 1 + generation.get(worked[session], 0))

    rows = fetch(conn, f"SELECT task, kind, data, actor, session FROM events WHERE kind IN "
                 f"({','.join('?' * len(_KINDS))}) ORDER BY hlc, id", _KINDS)
    for row in rows:
        uid, kind, actor, session = row['task'], row['kind'], row['actor'], row['session']
        data = json.loads(row['data'])
        # A Dispatched MCP may keep the client's session on the event for
        # authorization and name Generation via generation_session (ADR 0375).
        # Sync can carry arbitrary data: only a nonempty string overrides.
        override = data.get('generation_session')
        attributed = override if isinstance(override, str) and override else session
        if kind == 'created':
            places[uid] = {'status': data.get('status') or 'backlog', 'from': None, 'holder': None}
            generation[uid] = following(attributed) if actor == 'agent' and attributed in worked else 0
            continue
        place = places.get(uid)
        if place is None:
            continue  # it arrived before its Task's creation did
        if actor == 'user' and kind in _PERSONS:
            generation[uid] = 0  # the person decided about it
        if kind == 'mend_decided' and actor == 'system' and data.get('decision') == 'release_follow_up':
            generation[uid] = min(generation[uid], LAST_GENERATION - 1)
        if kind == 'claimed':
            place['from'] = place['status'] if place['from'] is None else place['from']  # a takeover keeps it
            place['holder'] = session
            if place['status'] in ('backlog', 'ready'):
                place['status'] = 'in_progress'
        elif kind == 'refinement_promoted' and place['status'] == 'backlog':
            # The Dispatcher applies the wait after releasing the refinement's claim.
            place['status'] = 'ready'
        elif kind in ('moved', 'released'):
            status = data.get('status') or place['status']
            # Imprint's own release of a Dispatched session's claim counts as that session's (ADR 0227).
            mover = attributed if actor == 'agent' else place['holder'] if actor == 'system' else None
            if mover in worked:
                if status not in _IDLE and (place['status'] in _IDLE or place['from'] in _IDLE):
                    generation[uid] = max(generation[uid], following(mover))
            elif actor == 'agent' and status == 'ready' and place['status'] != 'ready':
                generation[uid] = 0  # a session that is not Dispatched readied it
            place['status'] = status
            if kind == 'released' or status in ('review', 'done', 'cancelled'):
                place['from'] = place['holder'] = None
    return generation, worked


def generations(workspace: str | None = None) -> dict[str, int]:
    """The Generation of every Task that is not Generation 0, by Task id."""
    with _reading(workspace) as conn:
        if conn is None:
            return {}
        found, _ = _compute(conn)
        ids = {row['uid']: row['id'] for row in fetch(conn, 'SELECT uid, id FROM tasks')}
    return {ids[uid]: value for uid, value in found.items() if value and uid in ids}


def generation(task: str, workspace: str | None = None) -> int:
    """One Task's Generation."""
    with _reading(workspace) as conn:
        uid = _uid(conn, task)
        return _compute(conn)[0].get(uid, 0)


def follow_up_generation(session: str | None, workspace: str | None = None) -> int:
    """The Generation of a Task that ``session`` would create or ready now:
    0 for a session that is not Dispatched, else one past the Task it works."""
    with _reading(workspace) as conn:
        found, worked = _compute(conn)
    if not session or session not in worked:
        return 0
    return min(LAST_GENERATION, 1 + found.get(worked[session], 0))
