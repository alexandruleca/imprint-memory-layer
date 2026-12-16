"""The Dispatcher's loop in the dashboard server (ADR 0220).

While the dashboard server runs, a thread watches the Dispatched sessions
this device started and, every pass, starts one more for a workspace the
person switched on when fewer than ``dispatch.concurrency`` run. It takes
Tasks by the Board's own rules for taking work unasked (``tasks.takeable``)
across every project with a folder on this device.

Sessions started elsewhere, such as by ``imprint tasks dispatch run``, are
counted against the limit and left to the process watching them; one whose
watcher went away is adopted by its pid, while that pid is still the
process the session started as. When the server stops, the
sessions it watches are stopped and their claims released.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

from .. import config, platform_profile, processes, tasks
from ..tasks import refinement
from ..tasks.view import _order as board_order
from . import (claimcheck, clients, dispatched, feature_review, folders, guards, landing_session, mend_work, mending, pr_ci, releases,
               runners, store, symptoms, worktrees)

PASS_SECONDS = 30.0
CLEANUP_SECONDS = 600.0
# How often the device records its projects' sources and sets up the ones it lacks (ADR 0253).
SETUP_SECONDS = 300.0
POLL_SECONDS = 2.0


def _setting(key: str):
    from ..config_schema import resolve
    return resolve(key)[0]


def server_running() -> bool:
    """Whether a dashboard server serves this data directory now: the Dispatcher runs only in it."""
    try:
        registered = json.loads((config.get_data_dir() / 'imprint_ui.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return processes.is_alive(registered.get('pid'))


# What gave a pass-over its reason (ADR 0299): a check made before any start (the project's
# folder, the work a review or takeover needs), which a held pass makes again, or a start attempt.
GUARD_CHECK, START_CHECK = 'guard', 'start'


def running_runs() -> list[dict]:
    """Runs on this device whose client still runs, whoever started them."""
    return [run for run in store.unfinished() if dispatched.alive(run)]


class _Places:
    """Where the sessions of each project's Tasks would run on this device,
    for one list of Tasks: the WSL distribution the project's folder is in
    (None: this system, or no folder here, which the pass skips anyway), the
    clients allowed there, and the platform a Task's own is matched against.
    Each project's folder is resolved once a list (one git call), and this
    device's platform read once."""

    def __init__(self, workspace: str, choices: list[str] | None = None):
        self.workspace, self.choices = workspace, choices
        self._places: dict[str, str | None] = {}
        self._missing: set[str] = set()
        self._setup: tuple[str | None] | None = None
        self._allowed: dict[str, list[str]] = {}
        self._device: tuple[str, str] | None = None

    def place(self, project: str) -> str | None:
        if project not in self._places:
            folder = folders.resolve(project, self.workspace)
            self._places[project] = folder.get('distro') if folder['ok'] else None
            if folder.get('missing'):
                self._missing.add(project)
        return self._places[project]

    def _setup_place(self) -> str | None:
        """Where this device would set up a project it has no folder for
        (``setup.place``, ADR 0253), read once a list."""
        if self._setup is None:
            from . import setup
            try:
                self._setup = (setup.place(self.workspace),)
            except Exception as error:  # this system, as when no distribution holds the projects
                print(f'[imprint] dispatcher could not tell where projects are set up: {error}', file=sys.stderr,
                      flush=True)
                self._setup = (None,)
        return self._setup[0]

    def _in_wsl(self, project: str) -> bool:
        """Whether ``project``'s sessions would run in a WSL distribution:
        where its folder is, or, with none here yet, where setup would clone
        it, so a Linux Task's project is cloned into WSL and a Windows Task's
        is not (ADR 0438)."""
        if self.place(project):
            return True
        return project in self._missing and self._setup_place() is not None

    def choices_for(self, project: str) -> tuple[list[str], str | None]:
        """The clients allowed for ``project``'s Tasks, here or inside its
        distribution (ADR 0222), and that place, whose Rotation picks among
        them (ADR 0261); ``choices`` instead, when the list was given them."""
        if self.choices is not None:
            return self.choices, None
        if project not in self._allowed:
            self._allowed[project] = clients.allowed(where=self.place(project))
        return self._allowed[project], self.place(project)

    def fits(self, state: dict) -> bool:
        """Whether ``state``'s platform is where its session would run (ADR
        0438): Linux on this device's architecture in a WSL distribution,
        else this device's own OS and architecture. A Task without one fits
        anywhere, and its folder is not looked up for it."""
        need = state.get('platform')
        if not need:
            return True
        if self._device is None:
            try:
                facts = platform_profile.current()
                self._device = facts['os'], facts['arch']
            except Exception as error:  # a platform this device cannot read matches no Task's
                print(f'[imprint] dispatcher could not read this device\'s platform: {error}', file=sys.stderr,
                      flush=True)
                self._device = '', ''
        where = ('linux', self._device[1]) if self._in_wsl(state['project']) else self._device
        return tasks.platform_matches(need, where)


def _under_way(workspace: str) -> set[str]:
    """The Tasks of ``workspace`` with an unfinished run on this device: one
    session a Task, so a reviewer never shares a worker's worktree (T-2tsmh)."""
    return {run['task'] for run in store.unfinished() if run['workspace'] == workspace}


def candidates(workspace: str, *, choices: list[str] | None = None) -> list[dict]:
    """The Tasks the Dispatcher would take in ``workspace``, in the Board's
    order, each with the ``client`` that would work it: Ready, standalone or
    of a Feature the person lets it work (ADR 0258), open to one of the
    clients allowed where its project lives
    (``choices`` instead, when given), as the workspace's autonomy allows,
    not a follow-up of a follow-up waiting for the person (ADR 0259), and
    for the platform its session would run on there (ADR 0438).

    When a project has ``dispatch.unlanded_limit`` or more Done Tasks that
    have not landed, Work skips new Ready Tasks there (ADR 0289); Stale
    takeovers and landing rework (a Task that was Done and came back) still
    run, as do Review, Land and other projects."""
    from .. import landing
    device = tasks.device_name()
    where = _Places(workspace, choices)
    found, seen = [], set()
    for client in (choices if choices is not None else runners.RUNNERS):
        # A cached base could be behind its upstream. Start checks against a fresh fetch.
        for state in tasks.takeable(client=client, device=device, workspace=workspace, features=True,
                                   check_base=False):
            if state['id'] not in seen and (state['stale'] or state['status'] == 'ready'):
                seen.add(state['id'])
                found.append(state)
    if not found:
        return []
    # Stale Tasks before Ready ones (ADR 0220), each in the Board's order across the clients' lists.
    found.sort(key=lambda state: (not state['stale'], board_order(state)))
    generations = tasks.generations(workspace)
    busy = _under_way(workspace)
    gated = {entry['project']: entry for entry in landing.paused(workspace)}
    chosen = []
    for state in found:
        if state['id'] in busy:
            continue
        if landing.work_gated(state, workspace, paused_projects=gated):
            continue
        if not where.fits(state):
            continue  # it needs a platform its session would not run on here (ADR 0438)
        here, place = where.choices_for(state['project'])
        client = clients.for_task(state, here, device, workspace=workspace, place=place, role='work')
        if client and not guards.waits_for_person(state['id'], generations):
            chosen.append({**state, 'client': client, 'role': 'work'})
    return chosen


def assume_due(workspace: str, *, landing_only: bool = False) -> list[str]:
    """Answer the decision Questions nobody answered within
    ``dispatch.decision_wait_hours`` by their recommendation, so this pass
    offers their Tasks again (ADR 0256). Never raises: a pass goes on."""
    try:
        assumed = tasks.assume_due(workspace, landing_only=landing_only)
    except Exception as error:
        print(f'[imprint] dispatcher could not assume overdue Questions in {workspace}: {error}',
              file=sys.stderr, flush=True)
        return []
    for task in assumed:
        print(f"[imprint] dispatcher assumed the recommendation of {task}'s Question", file=sys.stderr, flush=True)
    return assumed


def _switched_on_features(workspace: str) -> set[str]:
    """The Features the person lets the Dispatcher work (ADR 0258)."""
    return {s['id'] for s in tasks.listing(workspace=workspace)
            if s.get('kind') == 'feature' and s.get('dispatch') is True and s['status'] != 'cancelled'}


def reviews(workspace: str, *, choices: list[str] | None = None) -> list[dict]:
    """Tasks in Review the Dispatcher would review (ADR 0221), in the
    Board's order, each with its reviewer's ``client``: standalone or of a
    Feature the person lets it work (ADR 0258), not the person's, not held,
    not Blocked or waiting on another Task, not for another device or
    another platform (ADR 0438), not a follow-up of a follow-up waiting for
    the person (ADR 0259), with no session of its own still running here,
    as autonomy allows."""
    if tasks.autonomy(workspace) == 'off':
        return []
    device = tasks.device_name()
    where = _Places(workspace, choices)
    found = []
    generations = tasks.generations(workspace)
    busy = _under_way(workspace)
    switched_on = _switched_on_features(workspace)
    kept = tasks.keeping(workspace)
    for state in tasks.listing(status='review', workspace=workspace):
        if 'user' in state['assignees'] or state.get('kind') == 'feature' or state.get('holder'):
            continue
        if tasks.kept_away(state, kept):
            continue  # made on, or for, a device that keeps to itself (ADR 0272)
        if state.get('feature') and state['feature'] not in switched_on:
            continue  # a Feature's Task is reviewed while the person lets the Dispatcher work it (ADR 0258)
        if state.get('blocked') or state.get('open_blockers') or state['id'] in busy:
            continue
        if guards.waits_for_person(state['id'], generations):
            continue  # a follow-up's follow-up, even one put straight in Review (ADRs 0227, 0259)
        devices = [a for a in state['assignees'] if '@' in a]
        if devices and not any(a.split('@', 1)[1].lower() == device for a in devices):
            continue
        if not where.fits(state):
            continue  # its review needs the platform the work needs (ADR 0438)
        here, place = where.choices_for(state['project'])
        client = guards.reviewer(state, here, workspace, place)
        if client:
            found.append({**state, 'client': client, 'role': 'review'})
    found.extend(feature_review.candidates(workspace, where, busy))
    return sorted(found, key=board_order)


def handbacks(workspace: str, *, choices: list[str] | None = None) -> list[dict]:
    """Ready Tasks the review-round limit handed to the person that a
    Shepherd would judge in ``workspace`` (ADR 0271), in the Board's order,
    each with its ``client``: not held, not under way, not for another device
    or another platform (ADR 0438)."""
    device = tasks.device_name()
    where = _Places(workspace, choices)
    found = []
    busy = _under_way(workspace)
    kept = tasks.keeping(workspace)
    for state in tasks.listing(status='ready', workspace=workspace):
        if state.get('holder') or state['id'] in busy or tasks.kept_away(state, kept) \
                or not guards.awaits_shepherd(state, workspace):
            continue
        devices = [a for a in state['assignees'] if '@' in a]
        if devices and not any(a.split('@', 1)[1].lower() == device for a in devices):
            continue
        if not where.fits(state):
            continue
        here, place = where.choices_for(state['project'])
        client = clients.for_task(state, here, device, workspace=workspace, place=place, role='review')
        if client:
            found.append({**state, 'client': client, 'role': 'review', 'handback': True})
    return sorted(found, key=board_order)


def refinements(workspace: str, *, choices: list[str] | None = None) -> list[dict]:
    """Backlog Tasks a refinement would groom in ``workspace`` (ADR 0230),
    in the Board's order, each with its ``client``: no acceptance criteria,
    not a Feature, not the person's, not held, not for another device, and
    not refined since the person's last change to it, nor for another
    platform (ADR 0438)."""
    device = tasks.device_name()
    where = _Places(workspace, choices)
    found = []
    busy = _under_way(workspace)
    kept = tasks.keeping(workspace)
    for state in tasks.listing(status='backlog', workspace=workspace):
        # A Feature, with Tasks or not yet, is worked through its Tasks (ADR 0242).
        if (state['acceptance'] or state['blocked'] or 'user' in state['assignees']
                or state.get('kind') == 'feature' or state.get('holder')):
            continue
        if tasks.kept_away(state, kept):
            continue
        if state['id'] in busy:
            continue
        devices = [a for a in state['assignees'] if '@' in a]
        if devices and not any(a.split('@', 1)[1].lower() == device for a in devices):
            continue
        if guards.refined_since_change(state['id'], workspace):
            continue
        if not where.fits(state):
            continue
        here, place = where.choices_for(state['project'])
        client = clients.for_task(state, here, device, workspace=workspace, place=place, role='refine')
        if client:
            found.append({**state, 'client': client, 'role': 'refine'})
    return sorted(found, key=board_order)


def cleanup() -> int:
    """Remove the worktrees of Tasks that reached Done or Cancelled, or are
    gone, keeping their branches (ADR 0223). A worktree still in use (on
    Windows, a process may keep it as its folder for a while after the
    session ends) is tried again on a later pass. Returns how many went."""
    removed = 0
    known_workspaces = set(config.get_known_workspaces())
    for run in store.uncleaned(known_workspaces):
        if any(r['task'] == run['task'] for r in running_runs()):
            continue
        if run['workspace'] not in known_workspaces:
            deleted = worktrees.remove_recorded(run['worktree'], run['distro'])
            store.mark_run_cleaned(run['id'])
            removed += 1
            result = 'removed its worktree' if deleted else 'skipped its worktree'
            print(f"[imprint] dispatcher cleaned run {run['id']} of {run['task']} in deleted workspace "
                  f"{run['workspace']}: {result}", file=sys.stderr, flush=True)
            continue
        if run['role'] == landing_session.ROLE:
            state = dispatched._state_for_run(run)
            if run['outcome'] == 'prepared' or state is None or state['status'] == 'cancelled':
                if worktrees.remove_recorded(run['worktree'], run['distro']):
                    removed += 1
                    store.mark_run_cleaned(run['id'])
                elif not os.path.exists(worktrees.wsl_native(run, run['worktree'])):
                    store.mark_run_cleaned(run['id'])
            continue
        if dispatched.read_only(run):  # its throwaway copy goes whatever the Task's status (ADR 0230)
            try:
                folder = folders.resolve(run['project'], run['workspace'])
                scratch_id = dispatched.scratch_of(run)
                if folder['ok'] and scratch_id:
                    worktrees.remove_scratch(folder, scratch_id)
                store.mark_run_cleaned(run['id'])
                removed += 1
            except Exception as error:
                print(f"[imprint] dispatcher could not remove the copy refinement used for {run['task']} yet: {error}",
                      file=sys.stderr, flush=True)
            continue
        state = dispatched._state_for_run(run)  # None: deleted, or its workspace is gone
        if state is not None and state['status'] not in ('done', 'cancelled'):
            continue
        try:
            folder = folders.resolve(run['project'], run['workspace'])
            # Prefer the path recorded at start: after a sync id collision the
            # public Task id may change while the worktree stays under the old
            # folder name (ADR 0376 / T-ytc4j). Mark cleaned only when removal
            # succeeds or the path is already gone, so a busy Windows worktree retries.
            if run.get('worktree'):
                deleted = worktrees.remove_recorded(run['worktree'], run['distro'])
                if deleted or not os.path.exists(worktrees.wsl_native(run, run['worktree'])):
                    store.mark_cleaned(run['workspace'], run['task'])
                    if deleted:
                        removed += 1
            elif folder['ok']:
                if worktrees.remove(folder, run['task']):
                    store.mark_cleaned(run['workspace'], run['task'])
                    removed += 1
                elif not os.path.exists(worktrees.location(folder, run['task'])):
                    store.mark_cleaned(run['workspace'], run['task'])
        except Exception as error:  # in use, or git is unavailable now: next time
            print(f"[imprint] dispatcher could not remove the worktree of {run['task']} yet: {error}",
                  file=sys.stderr, flush=True)
    return removed


class Dispatcher:
    def __init__(self, *, interval: float = PASS_SECONDS, poll: float = POLL_SECONDS):
        self.interval, self.poll = interval, poll
        self.sessions: dict[str, dispatched.Session] = {}
        self.skipped: dict[str, str] = {}  # project -> why it was passed over on the last pass
        # (workspace, task) -> (role, reason, since, check): the same reason kept until it changes,
        # and what gave it (ADR 0299). Loaded from and written through to dispatch.sqlite3 so CLI
        # status shares them.
        self._pass_over_reasons: dict[tuple[str, str], tuple[str, str, float, str]] = {
            (row['workspace'], row['task']): (row['role'], row['reason'], float(row['since']), row['check'])
            for row in store.list_pass_overs()
        }
        # workspace -> the kinds of start whose claim last did not reach a paired device, and those
        # this pass leaves out because of it: the others go first, once (ADR 0452).
        self._waited: dict[str, set[str]] = {}
        self._skip: dict[str, set[str]] = {}
        self._stopping, self._wake = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._next_pass = self._next_cleanup = self._next_setup = 0.0
        self._lock = threading.Lock()

    # ── Lifecycle ──────────────────────────────────────────────

    def start(self) -> None:
        self.recover()  # never raises: one run's trouble must not keep the dashboard server from starting
        threading.Thread(target=clients.detected, kwargs={'refresh': True}, daemon=True).start()
        self._thread = threading.Thread(target=self._run, name='imprint-dispatcher', daemon=True)
        self._thread.start()

    def begin_shutdown(self) -> None:
        """Stop accepting work and preserve the reason before HTTP requests drain."""
        self._stopping.set()
        self._wake.set()
        pid = os.getpid()
        store.stop_watched(pid, processes.started(pid), store.DASHBOARD_SHUTDOWN)

    def stop(self, reason: str = store.DASHBOARD_SHUTDOWN) -> None:
        self._stopping.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)
        with self._lock:
            for session in list(self.sessions.values()):
                session.stop(reason)
            self.watch()

    def poke(self) -> None:
        """Run a pass now, after the switch changed."""
        self._next_pass = 0.0
        self._wake.set()

    def busy(self) -> bool:
        return bool(self.sessions)

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                with self._lock:
                    self.tick()
            except Exception as error:  # The loop outlives any one pass.
                print(f'[imprint] dispatcher pass failed: {error}', file=sys.stderr, flush=True)
            self._wake.wait(self.poll)
            self._wake.clear()

    # ── Passes ─────────────────────────────────────────────────

    def recover(self) -> None:
        """Take on runs nobody watches: adopt a running one by its pid, and
        record how a gone one ended. One run's error is logged and the
        others are still taken on."""
        try:
            unfinished = store.unfinished()
        except Exception as error:
            print(f'[imprint] dispatcher could not read its runs: {error}', file=sys.stderr, flush=True)
            return
        for run in unfinished:
            try:
                if run['id'] in self.sessions or (run['watcher'] != os.getpid() and dispatched.watching(run)):
                    continue
                if dispatched.alive(run):  # its own process, never one that got its pid later
                    mine = {'watcher': os.getpid(), 'watcher_started': processes.started(os.getpid())}
                    store.update(run['id'], **mine)
                    session = dispatched.Session({**run, **mine})
                    self.sessions[run['id']] = session
                    if run.get('stop_reason') == store.DASHBOARD_SHUTDOWN:
                        session.stop(store.DASHBOARD_SHUTDOWN)
                else:
                    dispatched.finish(run['id'], None, reason='ended while no Dispatcher watched it')
            except Exception as error:
                print(f"[imprint] dispatcher could not take on run {run['id']}: {error}", file=sys.stderr, flush=True)

    def tick(self) -> None:
        from .. import board_device
        if not board_device.enabled():
            # Keep watching through finish() to push and release stopped work.
            # A separate CLI watcher stops its own session in step() too.
            self.recover()
            self.watch()
            return
        try:
            dispatched.stop_past_deadline()
        except Exception as error:
            print(f'[imprint] dispatcher could not stop sessions past their time limit: {error}',
                  file=sys.stderr, flush=True)
        self.watch()
        if time.monotonic() >= self._next_pass:
            self._next_pass = time.monotonic() + self.interval
            self.recover()
            self.dispatch()
        if time.monotonic() >= self._next_cleanup:
            self._next_cleanup = time.monotonic() + CLEANUP_SECONDS
            cleanup()
        if time.monotonic() >= self._next_setup:
            self._next_setup = time.monotonic() + SETUP_SECONDS
            from . import setup
            setup.start()  # on a thread of its own: a clone can take minutes (ADR 0253)

    def watch(self) -> None:
        for run_id, session in list(self.sessions.items()):
            try:
                ended = session.step()
            except Exception as error:  # one session's trouble must not stop the others being watched
                print(f'[imprint] dispatcher could not check run {run_id}: {error}', file=sys.stderr, flush=True)
                continue
            if ended is None:
                continue
            del self.sessions[run_id]
            if ended['outcome'] == 'failed':
                guards.switch_off_after_failures(ended)

    def dispatch(self) -> dict | None:
        """Start one Dispatched session when there is room and work: a due
        mending first when Mend is on (ADR 0311), then landing (not held by the
        session concurrency gate, ADR 0239), then Reviews where the Review role
        is on, then Stale and Ready Tasks where Work is on; only when none of
        them started, a Backlog refinement where Refine is on (ADRs 0230, 0237).
        A start whose claim did not reach a paired device holds its workspace
        for a while (``claimcheck.defer``); after that the kinds that come later
        in this order go before it there, or one slow device would keep them
        from ever being tried."""
        from .. import board_device
        if not board_device.enabled():
            return None
        claimcheck.report_links()
        workspaces = store.switched_on_workspaces()
        for workspace in workspaces:
            if store.roles(workspace) & {'work', 'refine'}:
                try:
                    refinement.promote_due(workspace)
                except Exception as error:
                    print(f'[imprint] dispatcher could not move ready-to-go Tasks in {workspace}: {error}',
                          file=sys.stderr, flush=True)
            try:  # Tasks Mend sent to work as often as it may wait for the person (ADR 0496)
                mend_work.leave_spent(workspace)
            except Exception as error:
                print(f'[imprint] dispatcher could not leave Tasks from Mend with the person in {workspace}: {error}',
                      file=sys.stderr, flush=True)
        self.skipped = {}
        self._retain_workspaces(workspaces)
        for workspace in releases.pending_workspaces():
            try:  # the person's answer to a prerelease offer, and the run it started (ADR 0332)
                releases.follow(workspace)
            except Exception as error:
                print(f'[imprint] dispatcher could not follow release offers in {workspace}: {error}',
                      file=sys.stderr, flush=True)
        for workspace in store.workspaces_with(mending.ROLE):
            try:  # a base failure's fix landed: rerun the runs that waited for it (ADR 0327)
                pr_ci.after_fixes(workspace)
            except Exception as error:
                print(f'[imprint] dispatcher could not rerun runs after a base fix in {workspace}: {error}',
                      file=sys.stderr, flush=True)
        room = (len(running_runs()) < max(0, guards.limit('dispatch.concurrency'))
                and not guards.held())
        # Counted as a turn only in a pass that can start something; what it brings is forgotten after it.
        self._skip = {workspace: self._waited.pop(workspace) for workspace in list(self._waited)
                      if room and not claimcheck.hold_reason(workspace)}
        # Mend first among session starts when there is room (Mend 2 / ADR 0311).
        if room:
            mended = self.mend()
            if mended is not None:
                return mended
        # Land is not held by the session concurrency/daily gate (ADR 0239); it checks its own.
        landing = self.land()
        if landing and landing['role'] == landing_session.ROLE:
            return landing
        if not room:
            # Nothing else starts, but what the Dispatcher passed over is looked at again (ADR 0299).
            self._recheck(workspaces)
            return None
        eligible = []
        for workspace in workspaces:
            roles = store.roles(workspace)
            if roles & {'work', 'land'}:
                assume_due(workspace, landing_only='work' not in roles)
            if claimcheck.hold_reason(workspace):
                continue
            eligible.append(workspace)
            # Reviews first among the flow roles (ADR 0221). Build both lists before attempting a start.
            review_tasks, work_tasks = self._listed(workspace, 'review'), self._listed(workspace, 'work')
            if self._skips(workspace, 'review'):
                review_tasks = []
            for state in review_tasks + work_tasks:
                started = self._start(state, workspace)
                if started is not _PASSED:
                    return started
        # Hand-back reviews follow ordinary reviews and work, before refinement (ADR 0271).
        for role in ('handback', 'refine'):
            for workspace in eligible:
                for state in self._listed(workspace, role):
                    started = self._start(state, workspace)
                    if started is not _PASSED:
                        return started
        return None

    def _skips(self, workspace: str, kind: str) -> bool:
        return kind in self._skip.get(workspace, ())

    def _waits(self, workspace: str, kind: str) -> None:
        """``kind``'s claim did not reach a paired device: it and what this pass left out go
        after the others. Work comes last, so its turn ends the round."""
        if kind in (mending.ROLE, landing_session.ROLE, 'review'):
            self._waited.setdefault(workspace, set()).update(self._skip.get(workspace, ()), {kind})

    def mend(self) -> dict | None:
        """Start one mending for a due symptom when Mend is on, or None."""
        if mending.one_at_a_time() or mending.held() or guards.held():
            return None
        if len(running_runs()) >= max(0, guards.limit('dispatch.concurrency')):
            return None
        candidates = [(workspace, state) for workspace in store.workspaces_with(mending.ROLE)
                      for state in mending.due(workspace)]
        candidates.sort(key=lambda entry: entry[1]['symptom']['kind'] != symptoms.SWITCH_OFF)
        for workspace, state in candidates:
            if mending.reserves(state['symptom']) and (
                    self._skips(workspace, mending.ROLE) or claimcheck.hold_reason(workspace)):
                continue
            started = self._start_mend(state, workspace)
            if started is not _PASSED:
                return started
        return None

    def mend_asked(self, task: str, workspace: str | None = None, *, client: str | None = None) -> dict:
        """Start the person's mending of ``task`` now (Mend 5, ADR 0314) and
        watch it with the sessions this Dispatcher started. Between passes, so
        its limits are read as a pass reads them; switched on or not."""
        from . import mend_ask
        with self._lock:
            run, proc = mend_ask.start(
                task, workspace, client=client, on_wait=self.watch,
                cancelled=lambda: 'the dashboard server is stopping' if self._stopping.is_set() else None)
            self.sessions[run['id']] = dispatched.Session({**run, 'watcher': os.getpid()}, proc)
        print(f"[imprint] dispatcher started the mending {run['task']} the person asked for",
              file=sys.stderr, flush=True)
        return run

    def _start_mend(self, state: dict, workspace: str):
        """Start a mending for ``state`` (carries ``symptom``); ``_PASSED`` when skipped."""
        if mending.one_at_a_time() or mending.held():
            return _PASSED
        symptom = state['symptom']
        key = workspace, f"mend:{symptom['id']}"
        try:
            run, proc = dispatched.start(
                state.get('id') or '', workspace=workspace, client=state['client'],
                role=mending.ROLE, symptom=symptom, live_holder=state.get('live_holder'),
                folder=state.get('folder'),
                on_wait=self.watch,
                cancelled=lambda: self._called_off(workspace, mending.ROLE))
        except (dispatched.Cancelled, dispatched.ClaimUnconfirmed) as called_off:
            self._clear_pass_over(key)
            if isinstance(called_off, dispatched.ClaimUnconfirmed):
                self._waits(workspace, mending.ROLE)
            print(f"[imprint] dispatcher did not start mending {symptom.get('task') or symptom['kind']}: {called_off}",
                  file=sys.stderr, flush=True)
            return None
        except dispatched.StartFailed as failed:
            print(f"[imprint] dispatcher {failed}", file=sys.stderr, flush=True)
            # Mend failures do not switch roles off (Mend 3); still end the pass on a failed start.
            return None
        except (PermissionError, ValueError) as error:
            print(f"[imprint] dispatcher did not start mending {symptom.get('task') or symptom['kind']}: {error}",
                  file=sys.stderr, flush=True)
            return _PASSED
        except (LookupError, OSError, RuntimeError) as error:
            # No folder / runtime, or the Task is now left to another device (mending.due skips it from
            # the next pass): nothing to remember; never record mend:… as a pass-over (not a Task id).
            print(f"[imprint] dispatcher did not start mending {symptom.get('task') or symptom['kind']}: {error}",
                  file=sys.stderr, flush=True)
            return _PASSED
        self.sessions[run['id']] = dispatched.Session({**run, 'watcher': os.getpid()}, proc)
        if key in self._pass_over_reasons:
            self._clear_pass_over(key)
        print(f"[imprint] dispatcher started mending {symptom.get('task') or symptom['kind']}",
              file=sys.stderr, flush=True)
        return run

    def _listed(self, workspace: str, role: str) -> list[dict]:
        """The Tasks ``role`` would take in ``workspace`` now, forgetting the pass-overs of
        Tasks no longer among them."""
        roles = store.roles(workspace)
        if role == 'review':
            states = reviews(workspace) if 'review' in roles and store.review_branches(workspace) else []
        elif role == 'work':
            states = candidates(workspace) if 'work' in roles else mend_work.candidates(workspace)
        elif role == 'handback':
            states = handbacks(workspace) if 'review' in roles and store.review_handbacks(workspace) else []
        else:
            states = refinements(workspace) if 'refine' in roles else []
        self._forget_departed(workspace, role, states)
        return states

    def _recheck(self, workspaces: list[str]) -> None:
        """While concurrency is full or a limit holds the Dispatcher, a pass starts nothing,
        but what it recorded as passed over stays true (ADR 0299). A Task its role no longer
        lists is forgotten. One whose reason came from a check made before any start (its
        project's folder, or the work a review or takeover needs) has that check made again:
        gone when it now passes, kept with its clock while the same reason holds. A reason only
        a start can give waits for the next start. Lists are read only for the roles that
        have something recorded."""
        for workspace in workspaces:
            recorded = {entry[0] for key, entry in self._pass_over_reasons.items() if key[0] == workspace}
            for role in ('review', 'work', 'handback', 'refine'):
                if role not in recorded:
                    continue
                for state in self._listed(workspace, role):
                    key = workspace, state['id']
                    entry = self._pass_over_reasons.get(key)
                    if entry is None or entry[3] != GUARD_CHECK:
                        continue
                    reason, _ = self._preflight(state, workspace)
                    if reason is None:
                        self._clear_pass_over(key)
                    else:
                        self._remember_pass_over(workspace, state, reason, handback=state.get('handback', False),
                                                 check=GUARD_CHECK)

    def _retain_workspaces(self, workspaces: list[str]) -> None:
        kept = set(workspaces)
        for key in [key for key in self._pass_over_reasons if key[0] not in kept]:
            self._clear_pass_over(key)

    def _forget_departed(self, workspace: str, role: str, states: list[dict]) -> None:
        # A pass may end early. Only prune roles whose candidate lists were checked.
        present = {state['id'] for state in states}
        for key, (last_role, *_) in list(self._pass_over_reasons.items()):
            if key[0] == workspace and last_role == role and key[1] not in present:
                self._clear_pass_over(key)

    def _clear_pass_over(self, key: tuple[str, str]) -> None:
        if self._pass_over_reasons.pop(key, None) is not None:
            store.forget_pass_over(key[0], key[1])

    def _remember_pass_over(self, workspace: str, state: dict, reason: str, *, handback: bool = False,
                            check: str = START_CHECK) -> None:
        """Keep the first time ``state`` was passed over for ``reason``, and what gave it
        (ADR 0299); written only when it changes. A landing is left out: Land's waits are
        the not-landed symptom."""
        if state.get('landing'):
            return
        key = workspace, state['id']
        role = 'handback' if handback else state['role']
        previous = self._pass_over_reasons.get(key)
        if previous is not None and previous[1] == reason:
            since = previous[2]
        else:
            print(f"[imprint] dispatcher passed over {state['id']}: {reason}", file=sys.stderr, flush=True)
            since = time.time()
        entry = role, reason, since, check
        if entry != previous:
            self._pass_over_reasons[key] = entry
            store.remember_pass_over(workspace, state['id'], role, reason, since, check=check)

    def land(self) -> dict | None:
        """Land one Task in a workspace with Land on, returning its run record."""
        from . import base_ci, deploy, feature_queue
        ci_deferred: set[tuple[str, str, str]] = set()
        workspaces = list(store.workspaces_with('land'))
        for workspace in workspaces:
            base_ci.refresh(workspace)
        for workspace in workspaces:
            if claimcheck.hold_reason(workspace):
                continue  # same pre-claim hold as Work/Review (ADR 0352 / T-dam8y)
            pr_only = store.pr_only(workspace)
            for state in deploy.candidates(workspace, pull_requests=True, probe=True):
                if self._stopping.is_set():
                    return None
                if state['id'] in _under_way(workspace):
                    continue
                try:
                    run = deploy.deploy(state, workspace, pr_only=pr_only, ci_deferred=ci_deferred,
                                        start_landing=lambda plan: self._start_landing(state, workspace, plan))
                except (LookupError, PermissionError, ValueError, OSError, RuntimeError) as error:
                    print(f"[imprint] dispatcher did not deploy {state['id']}: {error}", file=sys.stderr, flush=True)
                    continue
                if run is not None:
                    if state.get('feature') and run.get('outcome') == 'deployed':
                        feature_review.refresh(workspace, only=state['feature'])
                    return run
            feature_review.refresh(workspace)
            if not self._stopping.is_set():
                run = feature_queue.land(workspace, pr_only=pr_only, deferred=ci_deferred,
                                         start_landing=lambda state, plan: self._start_landing(state, workspace, plan))
                if run:
                    return run
        return None

    def _start_landing(self, state: dict, workspace: str, plan: dict) -> dict | None:
        if ('user' in state['assignees'] or state['id'] in _under_way(workspace)
                or len(running_runs()) >= max(0, guards.limit('dispatch.concurrency')) or guards.held()
                or self._skips(workspace, landing_session.ROLE) or claimcheck.hold_reason(workspace)):
            return None
        started = self._start({**state, 'role': landing_session.ROLE, 'client': None, 'landing': plan}, workspace)
        return None if started is _PASSED else started

    def _preflight(self, state: dict, workspace: str) -> tuple[str | None, dict | None]:
        """Why ``state`` cannot start on this device before any session is tried, or None,
        with its project's folder: the folder (resolved once a pass for a project), then the
        work a review or a Stale takeover needs (ADRs 0223, 0238; a review's work may still
        be on its way, ADR 0340). Starts nothing: a held pass makes these checks again (ADR 0299)."""
        if not state.get('landing') and state['project'] in self.skipped:
            return self.skipped[state['project']], None
        folder = folders.resolve(state['project'], workspace)
        if not folder['ok']:
            self.skipped[state['project']] = folder['reason']
            return folder['reason'], folder
        checks = ([{'doing': 'review this Task', 'wait_for_push': True}]
                  if state['role'] == 'review' and not state.get('handback') and not state.get('combined') else []) \
            + ([{}] if state.get('stale') else [])
        for extra in checks:
            ok, handoff = guards.takeover(state, folder, workspace, **extra)
            if not ok:
                if handoff.get('fetch_error'):
                    return handoff['fetch_error'], folder
                commit = (handoff.get('commit') or '')[:12]
                return (f"{commit} {guards.MISSING_WORK}" if commit else "its last commit is not on this device"), folder
        return None, folder

    def _start(self, state: dict, workspace: str):
        """Start a session for ``state``: its run; None when the pass must
        end (a failed start, ADR 0228); ``_PASSED`` when it was passed over."""
        handback = state.get('handback', False)
        if state.get('stale') and not state.get('combined'):  # before its work is looked for: its holder may be at work on another device
            try:
                state = {**dispatched.still_stale(state, workspace, on_wait=self.watch),
                         **{key: state[key] for key in ('client', 'role', 'handback', 'landing', 'ordered')
                            if key in state}}
            except dispatched.ClaimUnconfirmed as unconfirmed:
                print(f"[imprint] dispatcher did not start {state['id']}: {unconfirmed}", file=sys.stderr, flush=True)
                self._waits(workspace, state['role'])
                return None
            except (LookupError, PermissionError) as error:
                self._remember_pass_over(workspace, state, str(error), handback=handback)
                return _PASSED
        reason, _ = self._preflight(state, workspace)
        if reason is not None:
            self._remember_pass_over(workspace, state, reason, handback=handback, check=GUARD_CHECK)
            return _PASSED
        key = workspace, state['id']
        try:
            run, proc = dispatched.start(state['id'], workspace=workspace, client=state['client'],
                                         role=state['role'], **({'handback': True} if handback else {}),
                                         **({'combined': state['combined']} if state.get('combined') else {}),
                                         **({'landing': state['landing']} if state.get('landing') else {}),
                                         on_wait=self.watch,  # its sessions are watched while the claim travels
                                         cancelled=lambda: self._called_off(
                                             workspace, state['role'], handback=handback,
                                             ordered=state['id'] if state.get('ordered') else None))
        except (dispatched.Cancelled, dispatched.ClaimUnconfirmed) as called_off:
            self._clear_pass_over(key)
            if isinstance(called_off, dispatched.ClaimUnconfirmed) and not handback:
                self._waits(workspace, state['role'])
            print(f"[imprint] dispatcher did not start {state['id']}: {called_off}", file=sys.stderr, flush=True)
            return None  # a device or workspace hold ends the pass before any other claim
        except dispatched.StartFailed as failed:
            # A claimed Task that would not start: it counts toward switching off, and ends
            # the pass, so a broken setup fails one Task a pass, not every one (ADR 0228).
            self._clear_pass_over(key)
            print(f"[imprint] dispatcher {failed}", file=sys.stderr, flush=True)
            guards.switch_off_after_failures(failed.run)
            return failed.run if state['role'] == landing_session.ROLE else None
        except (LookupError, PermissionError, ValueError, OSError, RuntimeError) as error:
            self._remember_pass_over(workspace, state, str(error), handback=handback)
            return _PASSED
        self.sessions[run['id']] = dispatched.Session({**run, 'watcher': os.getpid()}, proc)
        if key in self._pass_over_reasons:
            self._clear_pass_over(key)
            print(f"[imprint] dispatcher started {state['id']}", file=sys.stderr, flush=True)
        return run


    def _called_off(self, workspace: str, role: str, *, handback: bool = False,
                    ordered: str | None = None) -> str | None:
        """Why a run waiting for its claim to travel must not start after all (T-2tsmh).
        ``ordered`` names the Task Mend sent to work here while Work is off (ADR 0496)."""
        if self._stopping.is_set():
            return 'the dashboard server is stopping'
        roles = store.roles(workspace)
        if ('land' if role == landing_session.ROLE else role) in roles and (
                role != 'review' or (store.review_handbacks(workspace) if handback else store.review_branches(workspace))):
            return None
        if ordered and role == 'work':
            return None if mend_work.still_ordered(ordered, workspace) else 'Mend no longer sends it to work here'
        if role == 'refine':
            return 'Backlog refinement was switched off'
        if role == mending.ROLE:
            return 'Mend was switched off'
        if not roles:
            return 'the Dispatcher was switched off'
        if handback:
            return 'review hand-backs were switched off'
        return {'review': 'reviews were switched off',
                'work': 'work on Tasks was switched off'}.get(role, f'its role ({role}) was switched off')


_PASSED = object()  # a Task the pass went past, unlike None, which ends the pass


_dispatcher: Dispatcher | None = None


def start() -> Dispatcher:
    """Start the dashboard server's Dispatcher."""
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = Dispatcher()
        _dispatcher.start()
    return _dispatcher


def begin_shutdown() -> None:
    if _dispatcher is not None:
        _dispatcher.begin_shutdown()


def stop() -> None:
    global _dispatcher
    if _dispatcher is not None:
        _dispatcher.stop()
        _dispatcher = None


def poke() -> None:
    if _dispatcher is not None:
        _dispatcher.poke()


def mend_now(task: str, workspace: str | None = None, *, client: str | None = None) -> dict:
    """The person's "Mend this Task" from the dashboard (ADR 0314): its run,
    watched by this server's Dispatcher."""
    if _dispatcher is None:
        raise RuntimeError('The Dispatcher is not running in this dashboard server: restart it with `istaryo ui restart`')
    return _dispatcher.mend_asked(task, workspace, client=client)


def busy() -> bool:
    """Whether Dispatched sessions this server watches still run: an
    auto-shutdown server waits for them."""
    return _dispatcher is not None and _dispatcher.busy()


def pass_overs(workspace: str | None = None) -> list[dict]:
    """Tasks this device's Dispatcher has been passing over, each with its
    reason and when that reason started (ADR 0299).

    Read from ``dispatch.sqlite3`` so ``imprint tasks dispatch status`` and
    Needs you see them outside the dashboard process. A live Dispatcher keeps
    the same rows in memory and writes through on every change.
    """
    return store.list_pass_overs(workspace)
