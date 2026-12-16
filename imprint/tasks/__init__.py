"""The Board: each workspace's Tasks, kept as a log of events (ADRs 0208, 0209).

Every change to a Task is an event that is never changed afterwards: what
changed, the device and agent session that changed it, and a hybrid logical
clock timestamp. A Task's current state is computed from its events in clock
order, then event id, so every device that holds the same events computes the
same state. The computed state is kept beside the events as a projection that
any write to the Task rebuilds from them.

The store is per workspace (``data/tasks.sqlite3`` for the default one,
``data/tasks_<name>.sqlite3`` for others) and shared by every process of the
installation: the MCP servers of all connected clients, the CLI and the
dashboard. Writes take SQLite's write lock for the clock tick, the event and
the projection together.

Text is redacted before it is stored (ADR 0060).

The package is split by reason to change: ``store`` (events, clock,
projection), ``state`` (folding events into a Task's state), ``view``
(reading the Board), ``changes`` (the user's and agents' changes),
``claims``, ``names``, ``comments``, ``pickup`` (the person's hand-back,
ADR 0266), ``questions`` (Questions to the person, ADR 0256), ``work`` (what to take next, handoffs),
``generations`` (how far dispatched work is from the person's, ADR 0259),
``platforms`` (where a Task's work can be done, ADR 0438),
``feature_branches`` (a Feature's branch and landing state per repository) and
``merge`` (events from another device). Callers use the names below.
"""

from __future__ import annotations

from .actors import CLIENTS, USER, agent, client_id, device_name, label
from .store import STATUSES, PRIORITIES, ID_ALPHABET, ID_LENGTH, task_ref
from .validation import ASSIGNEES, CRITERIA, PLATFORMS, QUESTION_CATEGORIES, STATUS_LABELS, TAGS, status_ref
from .view import ARCHIVE_DAYS, get, get_uid, listing, board, history, histories, related, claimed_by
from .changes import KINDS, create, edit, dispatch_feature, append, move, tag, assign, link, block, unblock, delete
from .claims import claim, checkpoint, system_checkpoint, release, renew, lost_claims, taken_over, take_unseen, unseen
from .names import RESERVED_NAMES, choose_name, name_of, ensure_name
from .comments import comment, inbox, user_inbox, mark_user_read
from .generations import LAST_GENERATION, generations, generation, follow_up_generation
from .pickup import ready_for_pickup
from .questions import answer, assume_due, assumption, pending as pending_question, recommended
from .work import KEEP, set_keep_to_device, keeping, kept_away, AUTONOMY, autonomy, set_autonomy, announce_dispatching, dispatching, dispatched_sessions, takeable, next_task, frontier, handoff, clean_remote, clean_branch, record_project_source, project_source
from .platforms import (announce as announce_platform, announce_everywhere as announce_platform_everywhere,
                        devices as device_platforms, label as platform_label, matches as platform_matches,
                        served as platform_served)
from . import feature_branches
from .merge import import_events, sync_export, sync_import, sync_manifest
from .progress import features, progress
from . import sessions

__all__ = ['CLIENTS', 'USER', 'agent', 'client_id', 'device_name', 'label', 'STATUS_LABELS', 'status_ref', 'sessions', 'STATUSES', 'PRIORITIES', 'ID_ALPHABET', 'ID_LENGTH', 'task_ref', 'ASSIGNEES', 'CRITERIA', 'PLATFORMS', 'QUESTION_CATEGORIES', 'TAGS', 'ARCHIVE_DAYS', 'KINDS', 'get', 'listing', 'board', 'history', 'histories', 'related', 'claimed_by', 'create', 'edit', 'dispatch_feature', 'append', 'move', 'tag', 'assign', 'link', 'block', 'unblock', 'delete', 'claim', 'checkpoint', 'system_checkpoint', 'release', 'renew', 'lost_claims', 'taken_over', 'take_unseen', 'unseen', 'RESERVED_NAMES', 'choose_name', 'name_of', 'ensure_name', 'comment', 'inbox', 'user_inbox', 'mark_user_read', 'ready_for_pickup', 'answer', 'assume_due', 'assumption', 'pending_question', 'recommended', 'KEEP', 'set_keep_to_device', 'keeping', 'kept_away', 'AUTONOMY', 'autonomy', 'set_autonomy', 'clean_remote', 'clean_branch', 'record_project_source', 'project_source', 'announce_dispatching', 'dispatching', 'dispatched_sessions', 'LAST_GENERATION', 'generations', 'generation', 'follow_up_generation', 'takeable', 'next_task', 'frontier', 'handoff', 'announce_platform', 'announce_platform_everywhere', 'device_platforms', 'platform_label', 'platform_matches', 'platform_served', 'feature_branches', 'import_events', 'sync_export', 'sync_import', 'sync_manifest', 'features', 'progress']
