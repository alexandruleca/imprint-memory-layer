"""Switching the Dispatcher and saying what it does, for the CLI and the dashboard (ADR 0220).

Only the person switches it: ``imprint tasks dispatch roles|on|off|refine|client``
and the role checkboxes on the Board's strip call ``set_roles`` (ADR 0237);
agents get no tool for it.
"""

from __future__ import annotations

from contextlib import nullcontext

from .. import landing, tasks
from ..device import current
from ..page_reading import page_reading
from . import base_ci, claimcheck, clients, folders, git, github, guards, loop, setup, store, symptoms, worktrees


def set_roles(workspace: str, roles, *, legacy: set[str] | None = None, review_branches: bool = False,
              failure: dict | None = None, until_tasks=None, until_commits=None, until_date=None) -> set[str]:
    """Switch exactly ``roles`` on for ``workspace`` on this device (ADR
    0237), tell paired devices through the Board, and have a running
    Dispatcher look at once. Returns the roles now on.

    With an until_* condition, each role this call switches is a stopgap
    (ADR 0331): this device records its earlier state to restore. Without
    one, a role the person switches by hand ends its stopgap."""
    from . import stopgaps
    from .. import board_device
    if roles and not board_device.enabled():
        raise ValueError(board_device.OFF)
    previous = store.roles(workspace)
    condition = None
    if failure is None:
        condition = stopgaps.parse_until(until_tasks=until_tasks, until_commits=until_commits,
                                         until_date=until_date)
    if condition is not None:
        stopgaps.refuse_dispatched('recording a stopgap')
    now = store.set_roles(workspace, roles, legacy=legacy, review_branches=review_branches, failure=failure)
    switched = sorted(previous ^ now)
    if condition is not None:
        if not switched:
            raise ValueError('No role changed, so there is nothing to mark temporary')
        for role in switched:
            stopgaps.record(workspace, stopgaps.KIND_ROLE, role,
                            'on' if role in previous else 'off', 'on' if role in now else 'off',
                            condition[0], condition[1])
    elif failure is None:
        for role in switched:
            stopgaps.resolve_key(stopgaps.KIND_ROLE, role, workspace=workspace)
    _announce(workspace)
    loop.poke()
    return now


def _announce(workspace: str) -> None:
    """Tell paired devices through the Board what is switched on here."""
    here, roles = current(), store.roles(workspace)
    tasks.announce_dispatching(here['id'], here['name'], bool(roles), workspace=workspace, roles=roles,
                               review_branches=store.review_branches(workspace),
                               decides=store.mend_decides(workspace))


def switch_state(workspace: str) -> dict:
    """The part of the status the person's switches change: the roles on,
    the client pinned to each, Keep to this device and the stopgaps. Read
    from the stores alone, so a switch answers at once and the Board's strip
    fetches the rest of the status in the background (ADR 0337)."""
    from .. import board_device
    roles = store.roles(workspace) if board_device.enabled() else set()
    kept = tasks.keeping(workspace)
    here = current()['id']
    return {
        'workspace': workspace, 'on': bool(roles), 'roles': [r for r in store.ROLES if r in roles],
        'refine': 'refine' in roles,
        # Optional client per session-starting role; '' is Any (Rotation). Land's Git merge has none.
        'role_clients': store.role_clients(workspace),
        # Whether the person lets Mend decide for them here, the switch beside Mend (ADR 0491).
        'mend_decides': store.mend_decides(workspace),
        # Whether this device keeps to itself, and the paired devices that do (ADR 0272).
        'keep': here in kept,
        'keeping': sorted(kept - {here}),
        # Role switches marked temporary on this device, shown beside each role (ADR 0331).
        'stopgaps': _role_stopgaps(workspace),
    }


def _role_stopgaps(workspace: str) -> list[dict]:
    from . import stopgaps
    return [{'role': entry['key'], 'previous': entry['previous'], 'current': entry['current'],
             'until_kind': entry['until_kind'], 'until_value': entry['until_value'],
             'condition': stopgaps.condition_text(entry)}
            for entry in stopgaps.active(workspace) if entry['kind'] == stopgaps.KIND_ROLE]


def switch(workspace: str, on: bool) -> bool:
    """The old switch, as a shortcut: on adds Work and Review, off switches every role off."""
    set_roles(workspace, store.roles(workspace) | set(store.SWITCH_ROLES) if on else set(), review_branches=on)
    return on


def switch_refining(workspace: str, on: bool) -> bool:
    """Switch the Refine role (Backlog refinement, ADR 0230) on or off."""
    current_roles = store.roles(workspace)
    set_roles(workspace, current_roles | {'refine'} if on else current_roles - {'refine'})
    return on


def set_mend_decides(workspace: str, on: bool) -> bool:
    """Let Mend decide for the person in ``workspace`` on this device, or stop
    it (ADR 0491). The person's choice alone: a Dispatched session is refused
    either way. A mending under way reads it at each decision."""
    from . import stopgaps
    stopgaps.refuse_dispatched('letting Mend decide')
    store.set_mend_decides(workspace, on)
    _announce(workspace)  # every device's Needs you marks what Mend looks at first
    loop.poke()
    return on


def set_role_client(workspace: str, role: str, client: str) -> dict[str, str]:
    """Pin ``client`` for a session-starting ``role`` in ``workspace``, or
    clear it with any / ''. Returns every role's pin."""
    store.set_role_client(workspace, role, client)
    loop.poke()
    return store.role_clients(workspace)


def set_role_clients(workspace: str, wanted: dict) -> dict[str, str]:
    """Set several role pins at once (the Board's strip)."""
    now = store.set_role_clients(workspace, wanted)
    loop.poke()
    return now


def _landings(workspace: str) -> tuple[list[dict], list[dict]]:
    """The Tasks Land would take next (ADR 0239), as the strip lists them,
    and those it leaves while blocked or waiting for their Blockers to land."""
    from . import deploy
    ready, held_back = deploy.lined_up(workspace)
    return ([{**state, 'client': 'imprint', 'role': 'land'} for state in ready],
            [{'id': s['id'], 'title': s['title'], 'project': s['project'], 'role': 'land',
              'waits_for': s['waits_for'], 'waits': s['waits']} for s in held_back])


def _display_roles(device: dict) -> list[str]:
    roles = set(device.get('roles') or ())
    if roles & store.LEGACY_ROLES:
        roles.add('land')
    if 'shepherd' in roles:
        roles.add('review')
    return [role for role in store.ROLES if role in roles]


def _display_run(run: dict) -> dict:
    role = {'deploy': 'land', 'landing': 'land', 'shepherd': 'review'}.get(run['role'], run['role'])
    return {**run, 'role': role}


# How old a project's folder resolution or worktree listing the status may show (T-r2w21).
REUSE_FOR = folders.RUNNING_TTL
CLI_CLIENT_CHECK_SECONDS = 2.0


def status(workspace: str, *, projects: bool = True, refresh: bool = False,
           client_check_seconds: float | None = None) -> dict:
    """This device's Dispatcher for ``workspace``: whether it is on, whether
    the dashboard server that runs it is up, the sessions running and the
    last results, the Tasks it would take next, the other devices whose
    Dispatcher is on, and (with ``projects``) where each project with open
    Tasks lives here.

    It asks git nothing about Done Tasks: landing answers come from what
    this device already knows, the rest from the background refresh; and,
    unless ``refresh``, a project's folder and worktrees as resolved within
    ``REUSE_FOR`` seconds (T-r2w21). A client check budget permits a partial
    status and reports locations whose checks did not finish."""
    max_age = 0.0 if refresh else REUSE_FOR
    with folders.reuse(max_age), landing.cached_only(), page_reading():
        places = folders.distributions(workspace, max_age=max_age)
        snapshot = (nullcontext([]) if client_check_seconds is None else
                    clients.status_snapshot(places, refresh=refresh, seconds=client_check_seconds))
        with snapshot as pending:
            found = _status(workspace, projects=projects, refresh=refresh, places=places, pending=pending)
        if pending:
            found['client_checks_pending'] = pending
        return found


def _status(workspace: str, *, projects: bool, refresh: bool, places: list[str], pending: list[str]) -> dict:
    from .. import board_device
    here = current()['id']
    kept = tasks.keeping(workspace)
    roles = store.roles(workspace) if board_device.enabled() else set()
    shown = roles or set(store.SWITCH_ROLES)
    listed = clients.listing(refresh=refresh, workspace=workspace, places=places)
    landings, waiting = _landings(workspace) if 'land' in roles else ([], [])
    from . import mending
    mendings = []
    if 'mend' in roles:
        for s in mending.due(workspace):
            task_id = s.get('id') or (s.get('symptom') or {}).get('task') or ''
            mendings.append({
                'id': task_id,  # empty for a device symptom: the strip must not link a fake Task
                'title': s.get('title') or (s.get('symptom') or {}).get('kind') or 'mend',
                'project': s.get('project'), 'client': s['client'], 'role': 'mend',
                'symptom_id': (s.get('symptom') or {}).get('id'),
            })
    next_states = [*mendings,
                   *(loop.reviews(workspace) if 'review' in shown and store.review_branches(workspace) else []),
                   *(loop.candidates(workspace) if 'work' in shown else []),
                   *(loop.handbacks(workspace) if 'review' in roles and store.review_handbacks(workspace) else []),
                   *(loop.refinements(workspace) if 'refine' in shown else []),
                   *landings]
    next_tasks, skipped = [], []
    projects_here = {}
    for state in next_states:
        candidate = {key: state[key] for key in ('id', 'title', 'project', 'client', 'role')}
        if state.get('handback'):
            candidate['handback'] = True
        occupied = None
        if state['role'] in ('work', 'review') and not state.get('handback'):
            project = state['project']
            try:
                if project not in projects_here:
                    folder = folders.resolve(project, workspace)
                    projects_here[project] = (folder, worktrees.listing(folder) if folder['ok'] else None)
                folder, listed_trees = projects_here[project]
                if listed_trees is not None:
                    occupied = worktrees.occupied(folder, state['id'], state['title'], listed=listed_trees)
            except (git.GitError, OSError):
                pass  # Status is advisory; the actual start checks again.
        if occupied:
            skipped.append({**candidate, **occupied})
        elif len(next_tasks) < 5:
            next_tasks.append(candidate)
    choices_by_place: dict[str | None, list[str]] = {}
    for row in listed:
        choices_by_place.setdefault(row.get('where'), [])
        if row.get('allowed'):
            choices_by_place[row.get('where')].append(row['client'])
    found = {
        # The roles, role clients, Keep to this device and stopgaps: what a switch answers (ADR 0337).
        **switch_state(workspace),
        'server': loop.server_running(),
        # Only this workspace's runs: the Board shows one workspace.
        'autonomy': tasks.autonomy(workspace),
        'running': [_display_run(r) for r in loop.running_runs() if r.get('workspace') in (workspace, None)],
        'recent': [_display_run(r) for r in store.recent(40) if r.get('workspace') in (workspace, None)][:8],
        'held': guards.held(),
        # Only while a role is on: a backup/receive-only device with roles off
        # must not show a permanent "claims on hold" amber (T-dam8y).
        'claim_hold': claimcheck.hold_reason(workspace, server=loop.server_running()) if roles else None,
        # Today's starts against the limits the person set in Settings (T-pngn6).
        'limits': {'today': guards.started_today(), 'daily': guards.limit('dispatch.daily_limit'),
                   'concurrency': guards.limit('dispatch.concurrency')},
        'clients': listed,
        # Projects this device is setting up, failed to set up, or set up (ADR 0253).
        'setup': setup.status(workspace),
        # The client every unassigned Task goes to, or '' when they go to the clients in turn (ADR 0261).
        'default_client': clients._setting('dispatch.default_client'),
        'client_roles': list(store.CLIENT_ROLES),
        # Unavailable pins and Review independence: the strip says each once while it holds.
        'role_client_notes': [] if pending else clients.role_notes(workspace, choices_by_place, next_reviews=next_states),
        # The person's exclusions as set, including clients this device cannot start right now.
        'excluded': sorted(clients.excluded()),
        # With no role on, what Work and Review would take: what switching on would start first.
        'next': next_tasks,
        'skipped': skipped,
        # Reviewed Tasks held by a block or by unlanded Blockers.
        'waiting': waiting,
        'base_ci_notes': base_ci.status_notes(workspace),
        # Projects where Work starts no new Ready Task while reviewed work waits to land (ADR 0289).
        'paused': (landing.paused(workspace) if 'work' in roles else []),
        'board_off': [d['name'] for d in tasks.device_platforms(workspace)
                      if d['device'] != here and d.get('board') is False],
        'devices': [{**d, 'roles': _display_roles(d), 'keep': d['device'] in kept} for d in tasks.dispatching(workspace)
                    if d['on'] and d['device'] != here],
        # Deterministic flow-health signs, shown whether or not Mend is on (ADR 0299).
        # The strip shows the last CI answer and checks again in the background; the CLI asks.
        'symptoms': symptoms.compute(workspace, ci=symptoms.ASK if refresh else symptoms.SOON,
                                     show_unknown_landing=True, show_merge_waits=True),
        # This device's gh calls in the last hour, the budget left and what the gate holds (ADR 0326).
        'github': github.summary(),
    }
    if projects:
        found['projects'] = folders.open_projects(workspace)
    return found
