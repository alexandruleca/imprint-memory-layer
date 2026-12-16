"""The Board through Imprint's MCP server: what the ``tasks`` and
``task_edit`` tools reply (ADR 0208). The tools' functions in ``server.py``
pass the session's project and client; everything else is here, so the CLI
and the tools word the Board the same way."""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path

from . import board_device, client_session, tasks
from .tasks.text import indented, one_line

STATUS_LABELS = tasks.STATUS_LABELS
COLUMN_LINES = 20


def session() -> str:
    """The agent session this call is for (ADR 0210): the client's own
    conversation where the server knows it (``client_session``), else this
    server's process."""
    conversation = client_session.conversation()
    if conversation:
        return tasks.sessions.conversation(conversation)
    return _process()


def _process() -> str:
    from . import agent_activity
    return tasks.sessions.process(agent_activity.current().get('session') or os.getpid())


def call_begins(client: str | None, meta: dict, tool: str) -> bool:
    """Settle which conversation a tool call is for, before the tool can
    claim or name anything for it. Returns whether the client's hook tells
    that session what waits, so the reply need not; ``client_session.ended``
    must follow."""
    known = client_session.conversation()
    if client_session.begin(tasks.client_id(client), meta, tool):
        _learned(client, first=known is None)
    for subagent in client_session.joined():
        _hears_for(tasks.sessions.conversation(subagent))
    return client_session.hears_by_hook()


def _learned(client: str | None, first: bool) -> None:
    """Show the conversation this server now serves on the Agents page, which
    finds its transcript by it (ADR 0233), and let it hear what the person
    wrote to this process before it was known."""
    if first:
        _hears_for(_process())
    try:
        from . import agent_activity
        agent_activity.set_board(session(), actor(client).get('name'))
    except Exception:  # It may not cost the agent its call.
        pass


def _hears_for(former: str) -> None:
    """Let this session hear what the person wrote to ``former``, the name
    this server had for it, or for its subagent, until now."""
    try:
        from . import agent_messages
        agent_messages.follow(former, session())
    except Exception:  # It may not cost the agent its call.
        pass


def actor(client: str | None = None, workspace: str = '') -> dict:
    """The agent session this MCP server serves, as the actor of its
    changes, with the name it chose on the workspace's Board."""
    from . import agent_activity
    me = session()
    try:
        name = tasks.name_of(me, workspace=workspace or None)
    except ValueError:
        name = None
    return tasks.agent(me, name=name, client=tasks.client_id(client or agent_activity.current().get('client')))


def choose_name(name: str, *, actor: dict, workspace: str = '') -> str:
    chosen = tasks.choose_name(actor['session'], name, client=actor.get('client'), workspace=workspace or None)
    _mirror(actor['session'], chosen)
    return (f'You are {chosen} on this Board: your claims, checkpoints and comments show it, and others '
            f'address you as @{chosen}.')


def _mirror(board_session: str, name: str) -> None:
    """Show the name on the dashboard's Agents page."""
    try:
        from . import agent_activity
        agent_activity.set_board(board_session, name)
    except Exception:
        pass


def _named(actor: dict, workspace: str) -> tuple[dict, str]:
    """The actor with a name, giving it a fallback when it has none, and
    what to tell it about that."""
    if actor.get('name'):
        return actor, ''
    name = tasks.ensure_name(actor['session'], client=actor.get('client'), workspace=workspace or None)
    _mirror(actor['session'], name)
    return {**actor, 'name': name}, (f'You had no name, so you are {name} on this Board; choose your own with '
                                     'task_edit(action="name", name="…").\n')


# ── The holder's Imprint keeps its claims alive ──────────────────

_active_at: dict[str, float] = {}  # session -> its last call


def touch() -> None:
    """The session just called Istaryo: activity that counts as progress."""
    _active_at[session()] = time.time()


def renew_now() -> int:
    """Renew the claim leases of the sessions this server serves; past a
    Dispatched deadline, stop the run.

    The holder's MCP server renews without the dashboard. When
    ``IMPRINT_DISPATCH_DEADLINE`` has passed, renewals stop and this process's
    Dispatched run is requested to stop, so a dead watcher with the dashboard
    off still ends the session (ADR 0376 / T-ytc4j).
    """
    from .tasks import claims as claim_leases
    client_session.announce()
    renewed = 0
    if board_device.enabled():
        for conversation in client_session.served():
            with client_session.acting_as(conversation):
                renewed += tasks.renew(session(), active_at=_active_at.get(session()))
    if claim_leases.past_dispatch_deadline():
        _stop_dispatch_run_past_deadline()
    for conversation in client_session.served():
        with client_session.acting_as(conversation):
            try:
                refresh_prompt_notices()
            except Exception:  # A busy store or a full disk must not stop the renewals.
                pass
    return renewed


def _stop_dispatch_run_past_deadline() -> None:
    """End this process's Dispatched run once its wall-clock limit has passed."""
    run_id = (os.environ.get('IMPRINT_DISPATCH_RUN') or '').strip()
    if not run_id:
        return
    try:
        from .dispatch import dispatched, store
        run = store.get(run_id)
        if run is None or run.get('ended_at') is not None:
            return
        dispatched.request_stop(run_id, reason='reached its session time limit')
    except (LookupError, ValueError, OSError):
        pass
    except Exception:  # A stop failure must not kill the renew thread.
        pass


_renewing: dict = {'thread': None, 'stop': None}


def start_renewing(interval: float = 60) -> None:
    """Renew the leases of this server's sessions now and then every
    ``interval`` seconds, until ``stop_renewing``, and prepare a session's
    notices again within ``POKE_SECONDS`` of its poke (ADR 0240)."""
    import threading
    stop = threading.Event()

    def loop():
        renewed = None
        while not stop.is_set():
            try:  # The person's messages go to Claude Code's inbox first, when it has one (ADR 0245).
                from . import agent_messages
                agent_messages.by_inbox(session())
            except Exception:  # The notice path still tells them.
                pass
            try:
                if renewed is None or time.monotonic() - renewed >= interval:
                    renewed = time.monotonic()
                    renew_now()
                else:
                    _refresh_poked()
            except Exception:  # A busy or missing store must not end the renewals.
                pass
            stop.wait(min(POKE_SECONDS, interval))
    client_session.announce()  # before the first call, whose hook looks for it
    thread = threading.Thread(target=loop, name='imprint-task-leases', daemon=True)
    _renewing.update(thread=thread, stop=stop)
    thread.start()


def stop_renewing(timeout: float = 10.0) -> None:
    """Stop the renewals and wait for a pass under way to end: the server's
    exit closes the activity database next, which a pass still reading it
    would crash on."""
    stop, thread = _renewing['stop'], _renewing['thread']
    if stop is None or thread is None:
        return
    stop.set()
    thread.join(timeout)
    client_session.withdraw()
    _renewing.update(thread=None, stop=None)


def project(given: str = '', session_project: str | None = None) -> str:
    """The project a new Task belongs to: the one named, else the session's."""
    if given.strip():
        return given.strip()
    if session_project:
        return session_project
    from .projects import derive_project
    found = derive_project(os.getcwd())
    if not found:
        raise ValueError('No project found for this directory: name the project')
    return found


NOTICE_COMMENTS = 3
NOTICE_CHARS = 300


# Why a claim went Stale, as a takeover notice says it (ADR 0317).
STALE_WHY = {'idle': 'with no progress from you for tasks.stale_minutes',
             'lease': 'its lease was not renewed for tasks.lease_minutes',
             'ended': 'its process had ended',
             None: 'with no progress from you or no renewal of its lease'}


def _pending(me: dict, workspace: str | None) -> tuple[list[str], list[str]]:
    """What this session has not been told yet, without marking it told:
    the keys that settle it and the lines that say it."""
    keys, lines = [], []
    lost = {f"lost:{item['claim']}": item for item in tasks.lost_claims(me['session'], workspace=workspace)}
    for key in tasks.unseen(me['session'], list(lost), workspace=workspace):
        item = lost[key]
        keys.append(key)
        lines.append(f"You lost your claim on {item['task']} ({one_line(item['title'])}) to {tasks.label(item['to'])}, "
                     'who claimed it first on another device. Stop working on it.')
    taken = {f"taken:{item['claim']}": item for item in tasks.taken_over(me['session'], workspace=workspace)}
    for key in tasks.unseen(me['session'], list(taken), workspace=workspace):
        item = taken[key]
        keys.append(key)
        lines.append(f"{tasks.label(item['by'])} took over your claim on {item['task']} ({one_line(item['title'])}) "
                     f"at {time.strftime('%Y-%m-%d %H:%M', time.localtime(item['at']))}: it was Stale, "
                     f"{STALE_WHY.get(item['why'], STALE_WHY[None])}. Stop working on it; "
                     'comment on the Task if you still have work there.')
    unread = {f"notified:{item['id']}": item
              for item in tasks.inbox(me['session'], name=me.get('name'), client=me.get('client'),
                                      device=tasks.device_name(), mark=False, workspace=workspace)}
    fresh = tasks.unseen(me['session'], list(unread), workspace=workspace)
    keys += fresh
    for key in fresh[:NOTICE_COMMENTS]:
        item = unread[key]
        text = one_line(item['text'])
        text = text if len(text) <= NOTICE_CHARS else text[:NOTICE_CHARS] + '…'
        lines.append(f"New comment on {item['task']} ({one_line(item['title'])}) from {_who(item['by'])}: {text}")
    if len(fresh) > NOTICE_COMMENTS:
        lines.append(f'And {len(fresh) - NOTICE_COMMENTS} more: tasks(action="inbox").')
    held = [state for state in tasks.listing(workspace=workspace)
            if (state.get('holder') or {}).get('session') == me['session'] and state.get('stalling')]
    stalling = {f"stalling:{state['id']}:{int(state['holder']['progress_at'])}": state for state in held}
    for key in tasks.unseen(me['session'], list(stalling), workspace=workspace):
        state = stalling[key]
        keys.append(key)
        lines.append(f"{state['id']} has had no progress from you for a while: record a checkpoint with "
                     f'task_edit(action="checkpoint", task="{state["id"]}", text="…"), or release it if you stopped.')
    return keys, lines


def _board_section(me: dict, workspace: str | None):
    """The Board's part of a notice (ADRs 0212, 0240); nothing on a
    workspace without a Board."""
    from . import notices as registry
    if not board_device.enabled() or not board_exists(workspace or ''):
        return None
    keys, lines = _pending(me, workspace)
    return registry.Section('From the Istaryo Board:', keys, lines,
                            more='More waits on the Istaryo Board: tasks(action="inbox").') if keys else None


def _board_settle(keys: list[str], session: str, via: str, at: float, *, workspace: str | None = None) -> list[str]:
    return tasks.take_unseen(session, keys, workspace=workspace)


def _register() -> None:
    from . import notices as registry
    registry.register_provider('board', _board_section)
    for prefix in BOARD_KEYS:
        registry.register_settler(prefix, _board_settle)


# The prefixes of what the Board tells a session: claims it lost or that were taken over, comments, Stalling claims.
BOARD_KEYS = ('lost', 'taken', 'notified', 'stalling')
_register()


def notices(workspace: str | None = None, client: str | None = None) -> str:
    """What this session should hear on its next reply, each thing once,
    from every source in the registry (ADR 0240): claims it lost, new
    comments addressed to it, its Stalling claims, other sessions'
    messages. What its notice file held, unless a hook printed it first,
    is told here instead."""
    from . import notices as registry
    me = actor(client, workspace or '')
    workspace = workspace or None
    with registry.deciding(registry.files(me['session'])):
        _settle_prompt_file(me['session'], workspace)
        keys, text = registry.gather(me, workspace)
        if not keys or not registry.settle(keys, me['session'], 'reply', workspace=workspace):
            return ''  # Nothing waits, or another session was told it meanwhile.
        return text


# ── The clients' notice hooks (ADRs 0212, 0240, 0275, 0475) ──────
#
# After each tool call, and on each prompt where the client takes it, a shell
# script (prompt_notices.sh) or OpenCode's plugin prints
# `<conversation>.notice` from data/prompt-notices as the hook's reply,
# without starting Python; the hook of Codex on Windows asks this server for
# it (hook_reply). This server keeps the file current on each renewal, when
# poked and after each call whose reply leaves the telling to the hook
# (imprint/notices.py).

POKE_SECONDS = 2.0
# Each conversation's poke file's mtime at its last refresh, compared as file
# state to file state. Wall clock vs filesystem time is a different pair of
# clocks: on Windows a last-write can sit ahead of a later time.time() (T-p93xa).
_poke_seen: dict[str, int | None] = {}


def _settle_prompt_file(board_session: str, workspace: str | None) -> None:
    """Take back the notice file, or, if a hook printed it, mark told what
    it said, by the hook's path and when."""
    from . import notices as registry
    found = registry.files(board_session)
    if found is None:
        return
    said, via, at = registry.take_back(found)
    if said:
        registry.settle(said, board_session, via or 'prompt', at, workspace=workspace)


def refresh_prompt_notices(workspace: str | None = None, client: str | None = None) -> None:
    """Prepare what this conversation's hooks should print next."""
    from . import notices as registry
    found = registry.files(session())
    if found is None:
        return
    with registry.deciding(found):
        _prepare(found, workspace, client)


def _prepare(found, workspace: str | None, client: str | None) -> None:
    """``refresh_prompt_notices`` for who already holds ``registry.deciding``."""
    from . import notices as registry
    _poke_seen[session()] = _poke_time(found)
    registry.sweep(found.folder)
    # Not only the Board speaks: the person's messages reach sessions on any workspace (ADR 0245).
    me = actor(client, workspace or '')
    workspace = workspace or None
    _settle_prompt_file(me['session'], workspace)
    keys, text = registry.gather(me, workspace, registry.HOOK_CAPS.get(me.get('client'), registry.CAP))
    if keys:
        registry.write(found, keys, text)


def hook_reply(event: object, conversation: object, client: str | None = None) -> str:
    """Answer a client's hook that calls this server instead of a script:
    what waits for the session, once, as the hook's JSON; '' when nothing
    does. It opens no database unless something arrived."""
    from . import notices as registry
    if event not in registry.EVENTS or not isinstance(conversation, str):
        return ''
    if client_session.introduce(conversation):
        _learned(client, first=True)
    found = registry.files(session())
    if found is None:
        return ''
    registry.leave_stamp(session().partition(':')[2], event)
    with registry.deciding(found):
        if poked():
            _prepare(found, None, client)
        text = registry.take(found, event)
    return json.dumps({'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}) if text else ''


def _poke_time(found) -> int | None:
    try:
        return found.poke.stat().st_mtime_ns
    except OSError:
        return None


def poked() -> bool:
    """Whether a comment or a message for this conversation arrived since the
    notice file was last prepared (its ``.poke`` mtime differs from the one
    that refresh recorded)."""
    from . import notices as registry
    found = registry.files(session())
    now = _poke_time(found) if found else None
    return now is not None and now != _poke_seen.get(session())


def _refresh_poked() -> None:
    """Prepare the notices of the sessions something arrived for."""
    for conversation in client_session.served():
        with client_session.acting_as(conversation):
            if poked():
                refresh_prompt_notices()


def persons_comments(task: str, board_session: str, workspace: str | None) -> str:
    """The person's comments on ``task`` this session has not been told or
    read, whole, newest kept within the notice cap, marked told (ADR 0240):
    what a new holder must hear first. '' when there are none."""
    from . import notices as registry
    items = [e for e in tasks.history(task, workspace=workspace)
             if e['kind'] == 'comment' and e['actor'] == 'user' and e['data'].get('text')]
    if not items:
        return ''
    told = set(tasks.unseen(board_session, [f"notified:{e['id']}" for e in items], workspace=workspace))
    read = set(tasks.unseen(board_session, [f"read:{e['id']}" for e in items], workspace=workspace))
    items = [e for e in items if f"notified:{e['id']}" in told and f"read:{e['id']}" in read]
    shown, used = [], 0
    for event in reversed(items):  # the newest first, within the cap
        line = f"- {_when(event['recorded_at'])}: {indented(event['data']['text'])}"
        if used + len(line) > registry.CAP and shown:
            break
        shown.insert(0, (event, line))
        used += len(line) + 1
    if not shown:
        return ''
    tasks.take_unseen(board_session, [f"notified:{e['id']}" for e, _ in shown], workspace=workspace)
    earlier = len(items) - len(shown)
    return ("From the person on this Task, which outranks your plan: act on it and reply on the Task before going on."
            + (f' ({earlier} earlier: tasks(action="get"))' if earlier else '') + '\n'
            + '\n'.join(line for _, line in shown) + '\n')


def inbox_text(items: list[dict]) -> str:
    if not items:
        return 'No unread comments.'
    return '\n'.join(f"{item['task']} ({one_line(item['title'])}), {_when(item['at'])}, from {_who(item['by'])}"
                     f"{' to ' + ', '.join(item['to']) if item['to'] else ''}: {indented(item['text'])}"
                     for item in items)


SESSION_START_LINES = 6


def session_start(cwd: str, workspace: str, conversation: str | None, project_name: str | None = None,
                  client: str | None = None) -> str:
    """The Board's part of the session-start context: the project's Ready
    and Stale Tasks, the session's unread comments, its name, and what it
    may take unasked. Nothing when the project has no Tasks."""
    if not board_device.enabled() or not board_exists(workspace):
        return ''
    if not project_name:
        from .projects import derive_project
        project_name = derive_project(cwd) if cwd else ''
    if not project_name:
        return ''
    states = [s for s in tasks.listing(project=project_name, workspace=workspace) if s['kind'] != 'feature']
    if not states:
        return ''
    open_ones = [s for s in states if s['status'] == 'ready' or s.get('stale')]
    counts = {label: sum(1 for s in states if test(s)) for label, test in (
        ('Ready', lambda s: s['status'] == 'ready'), ('Stale', lambda s: s.get('stale')),
        ('in progress', lambda s: s['status'] == 'in_progress' and not s.get('stale')),
        ('in review', lambda s: s['status'] == 'review'))}
    summary = ', '.join(f'{n} {label}' for label, n in counts.items() if n) or 'nothing open'
    lines = [f"Istaryo Board, workspace {workspace}, project {project_name}: {summary}."]
    lines += [f'- {line(state)}' for state in open_ones[:SESSION_START_LINES]]
    me = tasks.sessions.conversation(conversation) if conversation else None
    name = tasks.name_of(me, workspace=workspace) if me else None
    if me:
        unread = tasks.inbox(me, name=name, client=tasks.client_id(client), device=tasks.device_name(), mark=False,
                             workspace=workspace)
        if unread:
            lines.append(f"You have {len(unread)} unread comment{'s' if len(unread) != 1 else ''}: tasks(action=\"inbox\").")
    lines.append(f'You are {name} on this Board.' if name else
                 'Choose the name you go by on the Board with task_edit(action="name", name="…") before your '
                 'first claim or comment.')
    mode = tasks.autonomy(workspace)
    if mode != 'off' and open_ones:
        lines.append(f'When you have finished what you were asked, you may take the next Task: tasks(action="next") '
                     f'(autonomy: {mode}).')
    return '\n'.join(lines)


def board_exists(workspace: str) -> bool:
    from . import config
    try:
        return config.tasks_db_path(workspace).exists()
    except ValueError:
        return False


# ── Wording ──────────────────────────────────────────────────────

def _who(person: dict) -> str:
    if person.get('kind') == 'user':
        return 'the user'
    if person.get('kind') == 'system':
        return person.get('name') or 'Istaryo'  # Mend signs what it decides (ADR 0491)
    name = person.get('name') or 'an agent'
    client = person.get('client')
    return f'{name} ({client})' if client else name


def _when(seconds: float) -> str:
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(seconds))


def _ago(seconds: float) -> str:
    minutes = max(0, int((time.time() - seconds) // 60))
    return f'{minutes} min ago' if minutes < 120 else f'{minutes // 60} h ago'


def line(state: dict) -> str:
    """One Task on one line: id, priority, title, project, tags, assignees and
    what holds it up."""
    text = f"{state['id']} {state['priority']} {one_line(state['title'])} · {state['project']}"
    progress = state.get('progress') if state.get('kind') == 'feature' else None
    if progress is not None:
        text += (f" (Feature, {STATUS_LABELS[state['status']]}: {progress['done']} of {progress['total']} done"
                 f"{', ' + str(progress['working']) + ' in progress' if progress['working'] else ''})")
    if state.get('tags'):
        text += ' ' + ' '.join(f'#{tag}' for tag in state['tags'])
    if state.get('assignees'):
        text += ' → ' + ', '.join(state['assignees'])
    if state.get('platform'):
        text += f" [platform: {tasks.platform_label(state['platform'])}]"
    if state.get('holder'):
        text += f" [{'stalling, ' if state.get('stalling') else ''}held by {tasks.label(state['holder'])}]"
    elif state.get('stale'):
        text += f" [stale: {tasks.label(state['previous_holder'])} stopped]"
    if state.get('blocked'):
        text += ' [blocked]'
    if state.get('ready_at') is not None:
        text += f" [ready to go: moves to Ready at {_when(state['ready_at'])}]"
    if state.get('open_blockers'):
        text += f" [waits on {', '.join(state['open_blockers'])}]"
    landing = state.get('landing')
    if landing and state.get('status') == 'done':
        text += f" [{landing.get('label') or ('landed' if landing.get('landed') else 'not landed')}]"
    return text


def question_lines(asked: dict) -> list[str]:
    """A Question waiting for the person (ADR 0256), with its options."""
    lines = [f"Question for the person ({asked.get('category')}, {_who(asked['by'])}): {indented(asked['text'])}"]
    for number, option in enumerate(asked['options'], 1):
        lines.append(f"  {number}. {one_line(option)}" + (' (recommended)' if number - 1 == asked.get('recommendation') else ''))
    return lines


def question_note(state: dict, workspace: str | None = None) -> str:
    """What happens to a Question just asked: assumed after the wait, which
    only a device whose Dispatcher has Work on does (Land too, for a landing
    Question; ADR 0256), or never."""
    asked = tasks.pending_question(state) or {}
    if asked.get('category') != 'decision':
        return (f"A {asked.get('category')} Question waits for the person's answer however long it takes; "
                'end your run, or work on what does not depend on it.')
    from .tasks import questions
    hours = questions.wait_hours()
    if hours <= 0:
        return "It waits for the person's answer: this device assumes no recommendation."
    if not questions.assumed_here(workspace, asked):
        roles = ' or '.join(sorted(role.capitalize() for role in questions.assumers(asked)))
        return (f"It waits for the person's answer: no device's Dispatcher has {roles} on in this workspace, so "
                'nothing assumes your recommendation. End your run, or work on what does not depend on it.')
    return (f'If nobody answers within {hours:g} hours, Istaryo assumes your recommendation and offers the Task '
            'again; the session that takes it goes ahead and records it as an Assumption.')


def generation_text(generation: int) -> str:
    """What a Task's Generation means (ADR 0259); Generation 0, the person's own work, goes unsaid."""
    if generation >= tasks.LAST_GENERATION:
        return (f'Generation {generation}: a Dispatched session working on a follow-up made or moved it, so the '
                'Dispatcher leaves it to the person until they move or edit it')
    return (f'Generation {generation}: a follow-up a Dispatched session made or moved while working on the '
            "person's work; the Dispatcher works it, and what its sessions make waits for the person")


def with_platform_note(state: dict, workspace: str | None = None) -> dict:
    """``state``, marked ``platform_unserved`` when no device that shares
    the Board, nor this one, runs the platform it needs (ADR 0438)."""
    from .tasks import platforms
    if state.get('platform'):
        match = platforms.availability(state['platform'], workspace)
        if match == 'off':
            state['platform_board_off'] = True
        elif match == 'unknown':
            state['platform_unserved'] = True
    return state


def detail(state: dict, *, guide: bool = False, workspace: str | None = None) -> str:
    from .tasks.branch_guide import instructions
    from .tasks.feature_trials import lines as branch_warnings
    lines = [f"{state['id']} · {one_line(state['title'])}",
             f"Status: {STATUS_LABELS[state['status']]} · Priority: {state['priority']} · Project: {state['project']}"]
    if guide:
        lines.extend(instructions(state, workspace))
    if state.get('platform'):
        lines.append(f"Platform: {tasks.platform_label(state['platform'])}")
        if state.get('platform_board_off'):
            lines.append('Board work is off on every device that matches this platform.')
        elif state.get('platform_unserved'):
            lines.append(f"No paired device runs {one_line(state['platform'])} yet.")
    if state.get('ready_at') is not None:
        lines.append(f"Ready to go: moves to Ready at {_when(state['ready_at'])}")
    if state.get('feature'):
        lines.append(f"Feature: {state['feature']} {one_line(state.get('feature_title') or '')}".rstrip())
    if state.get('kind') == 'feature':
        lines.append('A Feature: its status follows its Tasks' + ('' if state.get('tasks') else ', and it has none yet'))
        for project, entry in (state.get('branches') or {}).items():
            check = entry.get('verification')
            if entry.get('branch') and (state['status'] == 'cancelled' or not check):
                lines.append(f"{one_line(project)} · {one_line(entry['branch'])} · {state['status']}")
            elif check:
                lines.append(f"{one_line(project)} · {one_line(entry.get('branch') or '')} "
                             f"@ {one_line(check.get('head') or '')[:12]} · {entry.get('landing')} · "
                             f"review {check.get('review')} · {one_line(check.get('detail') or '')}")
                if check.get('pull') and entry.get('landing') != 'landed':
                    label = 'Waiting for your merge' if check.get('manual') and entry['landing'] == 'queued' else 'Pull request'
                    lines.append(f"{label} · {one_line(check['pull'])}")
    if state.get('tasks'):
        lines.append('Tasks: ' + ', '.join(state['tasks']))
    lines.extend(branch_warnings(state))
    if state.get('tags'):
        lines.append('Tags: ' + ', '.join(state['tags']))
    if state.get('assignees'):
        lines.append('Assignees: ' + ', '.join(state['assignees']))
    if state.get('blockers'):
        open_ones = set(state.get('open_blockers') or [])
        lines.append('Blocked by: ' + ', '.join(f"{b} ({'open' if b in open_ones else 'done'})"
                                                for b in state['blockers']))
    if state.get('blocking'):
        lines.append('Blocks: ' + ', '.join(state['blocking']))
    landing = state.get('landing')
    if landing and state.get('status') == 'done':
        lines.append(f"Landing: {landing.get('label') or ('landed' if landing.get('landed') else 'not landed')}")
        if landing.get('action') and not landing.get('landed'):
            lines.append(f"Next: {landing['action']}")
    asked = tasks.pending_question(state)
    if asked:
        lines.extend(question_lines(asked))
    elif state.get('blocked'):
        lines.append(f"Blocked: {indented(state['blocked']['reason'])} ({_who(state['blocked']['by'])})")
    assumed = tasks.assumption(state)
    if assumed and not asked:
        held = assumed['answer']
        lines.append(f"Assumption: Mend settled \"{one_line(assumed['text'])}\" with \"{one_line(held['text'])}\" "
                     f"({one_line(held['why'])}); the person may still answer" if 'why' in held else
                     f"Assumption: nobody answered \"{one_line(assumed['text'])}\" in time, so Istaryo assumed "
                     f"\"{one_line(held['text'])}\" (the recommendation); the person may still answer")
    if state.get('generation'):
        lines.append(generation_text(state['generation']))
    holder = state.get('holder')
    if holder:
        lines.append(f"Held by {tasks.label(holder)} on {holder['device']} since {_when(holder['since'])}, "
                     f"last progress {_ago(holder['progress_at'])}")
        if state.get('stalling'):
            lines.append('Stalling: no progress for a while; checkpoint, or release it if you stopped')
    elif state.get('stale'):
        lines.append(f"Stale: {tasks.label(state['previous_holder'])} stopped working on it; "
                     'take it over with task_edit(action="claim")')
    checkpoint = state.get('last_checkpoint')
    if checkpoint:
        where = ' @ '.join(part for part in (checkpoint.get('branch'), checkpoint.get('commit')) if part)
        lines.append(f"Last checkpoint ({_who(checkpoint['by'])}, {_when(checkpoint['at'])}"
                     f"{', ' + where if where else ''}): {indented(checkpoint['text'])}")
        if checkpoint.get('next'):
            lines.append(f"Next: {indented(checkpoint['next'])}")
        if checkpoint.get('files'):
            lines.append('Files: ' + ', '.join(checkpoint['files'][:20]))
    if state.get('worked_by') and state['status'] == 'review':
        lines.append('Waiting for review by the user or another session')
    lines.append(f"Created by {_who(state['created_by'])}, {_when(state['created_at'])}")
    if state.get('ended_at'):
        lines.append(f"Ended {_when(state['ended_at'])}")
    if state.get('acceptance'):
        lines.append('Acceptance criteria:')
        lines.extend(f'- {indented(criterion)}' for criterion in state['acceptance'])
    if state.get('description'):
        lines.extend(['Description:', '  ' + indented(state['description'])])
    comments = state.get('comments') or []
    if comments:
        more = state.get('comment_count', len(comments)) - len(comments[-5:])
        lines.append(f"Comments{f' (last 5 of {len(comments[-5:]) + more})' if more > 0 else ''}:")
        lines.extend(f"- {_when(c['at'])} {_who(c['by'])}{' to ' + ', '.join(c['to']) if c['to'] else ''}: "
                     f"{indented(c['text'])}" for c in comments[-5:])
    return '\n'.join(lines)


def board_text(board: dict, project: str | None = None) -> str:
    total = sum(len(column) for column in board['columns'].values())
    scope = f" (project {project})" if project else ''
    if not total and not board.get('features'):
        return (f"No tasks yet on workspace {board['workspace']}'s Board{scope}. "
                'Create one with task_edit(action="create", title="...").')
    from . import landing
    for column in board['columns'].values():
        landing.attach(column, board.get('workspace'))
    lines = [f"Board of workspace {board['workspace']}{scope}: {total} tasks"]
    for status, column in board['columns'].items():
        lines.append(f'{STATUS_LABELS[status]} ({len(column)})')
        lines.extend(f'- {line(state)}' for state in column[:COLUMN_LINES])
        if len(column) > COLUMN_LINES:
            lines.append(f'- and {len(column) - COLUMN_LINES} more: tasks(action="list", status="{status}")')
    features = [f for f in board.get('features', []) if f['status'] not in ('done', 'cancelled')]
    if features:
        # A Feature's status follows its Tasks (ADR 0242): listed apart, with how far it is.
        lines.append(f'Features ({len(features)})')
        lines.extend(f'- {line(state)}' for state in features[:COLUMN_LINES])
        if len(features) > COLUMN_LINES:
            lines.append(f'- and {len(features) - COLUMN_LINES} more: tasks(action="progress")')
    return '\n'.join(lines)


def list_text(states: list[dict]) -> str:
    if not states:
        return 'No tasks match.'
    return '\n'.join(line(state) for state in states)


def history_text(events: list[dict]) -> str:
    lines = []
    for event in events:
        who = ('the user' if event['actor'] == 'user'
               else 'Mend' if event['actor'] == 'system' and event['data'].get('by') == 'mend'
               else 'Istaryo' if event['actor'] == 'system'
               else (event.get('agent') or event.get('client') or 'an agent'))
        data = {k: v for k, v in event['data'].items() if k != 'id'}
        lines.append(f"{_when(event['recorded_at'])} {event['kind']} by {who}" + (f': {data}' if data else ''))
    return '\n'.join(lines)


# ── The tools ────────────────────────────────────────────────────

def filters(*, project='', feature='', tag='', status='', priority='', assignee='', holder='', text='') -> dict:
    """The filters given, in the tasks module's form."""
    return {key: value for key, value in {
        'project': project or None, 'feature': feature or None, 'tag': tag or None,
        'status': tasks.status_ref(status) if status else None, 'priority': priority or None,
        'assignee': assignee or None, 'holder': holder or None, 'text': text or None}.items() if value}


def frontier_text(feature: dict, states: list[dict]) -> str:
    head = f"Frontier of {feature['id']} ({one_line(feature['title'])}): {len(states)} to take now"
    return '\n'.join([head, *(f'- {line(state)}' for state in states)])


def next_text(state: dict | None, project: str, mode: str, platform: tuple[str, str] | None = None) -> str:
    if state is None:
        other = (f'Tasks that need a platform other than this session\'s ({platform[0]}-{platform[1]}) are left out. '
                 if platform else '')
        return (f'Nothing on the Board for you to take unasked in project {project} (autonomy: {mode}). '
                f"{other}A Feature's Tasks are taken only when the user asks for that Feature. "
                'Ask the user, or look at tasks(action="board").')
    task = state['id']
    start_from = (f'start from its handoff: tasks(action="handoff", task="{task}")' if state.get('stale')
                  else 'work to its acceptance criteria')
    return (f"Take {task} next: {line(state)}\n"
            f'Claim it with task_edit(action="claim", task="{task}"), say so in your reply, and {start_from}.\n'
            + detail(state))


def estimate_text(days_left: float | None) -> str:
    """How long is left, in words, from ``tasks.progress``."""
    if days_left is None:
        return 'not enough finished work to estimate yet'
    if days_left == 0:
        return 'finished'
    if days_left < 1:
        return 'less than a day left'
    days = math.ceil(days_left)
    return f"about {days} day{'s' if days != 1 else ''} left"


def _progress_line(entry: dict) -> str:
    share = round(100 * entry['done'] / entry['total']) if entry['total'] else 0
    parts = [f"{entry['done']} of {entry['total']} done ({share}%)"]
    counts = entry['counts']
    parts += [f'{counts[status]} {label}' for status, label in (('in_progress', 'in progress'), ('review', 'in review'))
              if counts[status]]
    if entry['blocked']:
        parts.append(f"{entry['blocked']} blocked")
    if entry['stale']:
        parts.append(f"{entry['stale']} stale")
    parts.append(estimate_text(entry['days_left']))
    return ' · '.join(parts)


def progress_text(report: dict) -> str:
    if not report['projects'] and not report['features']:
        return 'No tasks to measure yet.'
    lines = []
    if report['projects']:
        lines.append('Projects:')
        lines += [f"- {p['name']}: {_progress_line(p)}" for p in report['projects']]
    if report['features']:
        lines.append('Features:')
        lines += [f"- {f['id']} {one_line(f['title'])} ({f['project']}): {_progress_line(f)}" for f in report['features']]
    lines.append('Estimates follow the pace of the last 14 days, once 3 Tasks were finished in them.')
    return '\n'.join(lines)


def handoff_text(handoff: dict, workspace: str | None = None) -> str:
    state = handoff['task']
    lines = [f"Handoff for {state['id']} · {one_line(state['title'])}"]
    previous = handoff['previous_holder']
    if previous:
        lines.append(f"Previous holder: {tasks.label(previous)} on {previous.get('device')}, since {_when(previous['since'])}")
    else:
        lines.append('Nobody has held it yet.')
    last = handoff['last_checkpoint']
    if last:
        lines.append(f"Last checkpoint ({_when(last['at'])}): {indented(last['text'])}")
        if last.get('next'):
            lines.append(f"Next: {indented(last['next'])}")
    if handoff['branch'] or handoff['commit']:
        lines.append('Work: ' + ' @ '.join(p for p in (handoff['branch'], handoff['commit']) if p))
    if handoff['files']:
        lines.append('Files: ' + ', '.join(handoff['files'][:30]))
    earlier = handoff['checkpoints'][:-1]
    if earlier:
        lines.append('Earlier checkpoints:')
        lines.extend(f"- {_when(c['at'])}: {indented(c['text'])}" for c in earlier)
    if handoff['conversation']:
        lines.append(f'Conversation: read_source(source="{handoff["conversation"]}", project="{state["project"]}"), '
                     'if Istaryo Imprint has learned it')
    lines.append(f'Take it over with task_edit(action="claim", task="{state["id"]}").')
    lines.extend(['', detail(state, guide=True, workspace=workspace)])
    return '\n'.join(lines)


def read(action: str, *, task: str = '', archived: bool = False, workspace: str = '', session_project: str | None = None,
         client: str | None = None, **given) -> str:
    workspace = workspace or None
    if action == 'progress':
        return progress_text(tasks.progress(project=given.get('project') or None, feature=given.get('feature') or None,
                                            workspace=workspace))
    if action == 'inbox':
        me = actor(client, workspace or '')
        return inbox_text(tasks.inbox(me['session'], name=me.get('name'), client=me.get('client'),
                                      device=tasks.device_name(), workspace=workspace))
    if action == 'next':
        # Only Tasks this session's platform can do (ADR 0438): a session in WSL is Linux.
        from . import platform_profile
        here = platform_profile.task_platform()
        if given.get('feature'):
            feature = tasks.get(given['feature'], workspace=workspace)
            return frontier_text(feature, tasks.frontier(given['feature'], workspace=workspace, platform=here))
        # Unasked work comes from the session's own project alone (ADR 0211), whatever project is named.
        try:
            where = project('', session_project)
        except ValueError:
            return ('This session runs in no project folder, so there is nothing to take unasked. '
                    'Ask the user, or look at tasks(action="board").')
        found = tasks.next_task(project=where, client=tasks.client_id(client), device=tasks.device_name(),
                                workspace=workspace, platform=here)
        text = next_text(found, where, tasks.autonomy(workspace), here)
        named = (given.get('project') or '').strip()
        if named and named != where:
            text = f"Unasked work comes only from this session's project, {where}, not {named}.\n{text}"
        return text
    found = filters(**given)
    if action == 'board':
        return board_text(tasks.board(workspace=workspace, **found), found.get('project'))
    if action == 'list':
        states = tasks.listing(archived=archived, workspace=workspace, **found)
        from . import landing
        landing.attach(states, workspace)
        return list_text(states)
    if not task:
        raise ValueError(f'Name the task: task="T-…"')
    if action == 'get':
        state = {**tasks.get(task, workspace=workspace), 'generation': tasks.generation(task, workspace=workspace)}
        from . import landing
        landing.attach([state], workspace)
        return detail(with_platform_note(state, workspace), guide=True, workspace=workspace)
    if action == 'history':
        return history_text(tasks.history(task, workspace=workspace))
    if action == 'handoff':
        return handoff_text(tasks.handoff(task, workspace=workspace), workspace)
    raise ValueError(f'Unknown action {action!r}')


def _dispatch_generation_session(actor: dict, workspace: str = '') -> str | None:
    """The run's ``dispatch:<id>`` session for Generation when this server was
    started for a Dispatched run and the client has not taken the claim over
    yet (ADR 0259 / 0375). The caller's own session stays on the event for
    authorization; Generation reads this field in replay. After takeover the
    client's session is already a Dispatched claim, so no override is needed."""
    run_id = os.environ.get('IMPRINT_DISPATCH_RUN')
    if not run_id:
        return None
    session = actor.get('session')
    if session and tasks.follow_up_generation(session, workspace or None):
        return None
    from .dispatch.dispatched import session_of
    return session_of(run_id)


def _follow_up(actor: dict, workspace: str) -> int:
    """The Generation of a Task this agent creates or readies now (ADR 0259):
    0 for a session that is not Dispatched, else one past the Task it works.
    A server started for a Dispatched run uses that run's Board session even
    before the client takes the claim over; an unknown run counts as working
    on a follow-up."""
    attributed = _dispatch_generation_session(actor, workspace) or actor.get('session')
    generation = tasks.follow_up_generation(attributed, workspace or None)
    if not generation and os.environ.get('IMPRINT_DISPATCH_RUN'):
        return tasks.LAST_GENERATION
    return generation


def create(*, title: str, project: str, description: str = '', status: str = '', priority: str = '',
           acceptance=None, tags=None, assignees=None, feature: str = '', blockers=None, kind: str = '',
           platform: str = '', actor: dict, workspace: str = '') -> str:
    note = ''
    if status and tasks.status_ref(status) == 'ready' and _follow_up(actor, workspace) >= tasks.LAST_GENERATION:
        # A follow-up's own follow-ups wait for the person: dispatched work cannot feed itself without end.
        status, note = 'backlog', ("This session works on a follow-up of the person's work, so the Tasks it creates "
                                   'start in Backlog; the person moves them to Ready (ADR 0259).\n')
    made = tasks.create(title, project=project, description=description or '',
                        status=tasks.status_ref(status) if status else 'backlog', priority=priority or 'P2',
                        acceptance=acceptance or (), tags=tags or (), assignees=assignees or (),
                        feature=feature or None, blockers=blockers or (), kind=kind or 'task',
                        platform=platform or None, actor=actor, workspace=workspace or None,
                        generation_session=_dispatch_generation_session(actor, workspace))
    made['generation'] = tasks.generation(made['id'], workspace=workspace or None)
    _note_filed(made['id'], workspace)
    return f"{note}Created {made['id']}.\n{detail(with_platform_note(made, workspace or None))}"


def _mending() -> bool:
    """Whether this server runs for a Mend session (ADRs 0311, 0496)."""
    if not os.environ.get('IMPRINT_DISPATCH_RUN'):
        return False
    from .dispatch import repairs
    return repairs.running_mending() is not None


def _note_filed(task: str, workspace: str) -> None:
    """A mending's Imprint server records the Tasks it files, for the Mend log
    and its digest (ADR 0315); any other session's call records nothing."""
    run_id = os.environ.get('IMPRINT_DISPATCH_RUN')
    if not run_id:
        return
    try:
        from .dispatch import mend_log
        from .workspace_policy import workspace_name
        mend_log.note_filed(run_id, task, workspace_name(workspace or None))
    except Exception:  # the Task is made; the Mend log finds it again when the mending ends
        pass


def change(action: str, task: str, *, actor: dict, workspace: str = '', title=None, description=None,
           project=None, status='', priority=None, position=None, acceptance=None, feature=None,
           add=None, remove=None, text='', token='', branch='', commit='', files=None, next_step='', to=None,
           kind=None, options=None, recommendation='', category='', platform=None) -> str:
    """Every task_edit action but create, on one existing Task."""
    if not task:
        raise ValueError('Name the task: task="T-…"')
    where = {'actor': actor, 'workspace': workspace or None}
    if action == 'claim':
        actor, told = _named(actor, workspace)
        claimed = tasks.claim(task, actor=actor, token=token or None, workspace=workspace or None)
        state = claimed['task']
        said = persons_comments(state['id'], actor['session'], workspace or None)
        shown = detail(state, guide=True, workspace=workspace or None)
        if not claimed['token']:
            return f"{told}You already hold {state['id']}.\n{said}{shown}"
        return (f"{told}Claimed {state['id']}. Your claim token: {claimed['token']}\n"
                'Keep the token in this conversation, not on the Board; if your session restarts, take the '
                f'claim back with task_edit(action="claim", task="{state["id"]}", token="…"). Record a '
                'checkpoint at each step and at least every 30 minutes.\n' + said + shown)
    if action == 'comment':
        actor, told = _named(actor, workspace)
        state = tasks.comment(task, text, to=to or (), **{**where, 'actor': actor})
        return told + detail(state)
    if action == 'checkpoint':
        state = tasks.checkpoint(task, text, branch=branch or None, commit=commit or None, files=files or (),
                                 next_step=next_step or None, check_git=True, **where)
        if (state.get('holder') or {}).get('landing'):
            return 'Recorded landing checkpoint.\n' + detail(state)
        checkpoint = state['last_checkpoint']
        warnings = []
        if checkpoint.get('commit_missing'):
            warnings.append(f"Warning: checkpoint commit {checkpoint['commit']} is missing from this device's project "
                            'repository. Checkpoint the output of `git rev-parse HEAD`.')
        if checkpoint.get('pushed') is False:
            warnings.append(f"Warning: not pushed. Push {checkpoint['branch']} so others and Land can see it.")
        if stacked_on := checkpoint.get('stacked_on'):
            warnings.append(f"Warning: stacked on {', '.join(stacked_on)}. Land that work in the base first.")
        return '\n'.join([*warnings, detail(state)])
    elif action == 'release':
        state = tasks.release(task, status=tasks.status_ref(status) if status else None, **where)
    elif action == 'edit':
        fields = {k: v for k, v in {'title': title, 'description': description, 'project': project,
                                    'priority': priority, 'acceptance': acceptance, 'position': position,
                                    'kind': kind or None, 'platform': platform}.items()
                  if v is not None}
        state = with_platform_note(tasks.edit(task, **fields, **where), workspace or None)
    elif action == 'append':
        state = tasks.append(task, text, **where)
    elif action in ('move', 'cancel') and _mending():
        raise PermissionError('A mending moves no Task: ask for a checked repair or, when the person lets you, a '
                              'decision, and put the rest in your diagnosis')
    elif action == 'move':
        if not status:
            raise ValueError('Name the status to move to')
        # Generation may follow the Dispatched run via generation_session while
        # the caller's session stays for holder and permission checks (ADR 0375).
        state = tasks.move(task, tasks.status_ref(status), position=position,
                           generation_session=_dispatch_generation_session(actor, workspace), **where)
    elif action == 'cancel':
        state = tasks.move(task, 'cancelled', **where)
    elif action == 'tag':
        state = tasks.tag(task, add=add or (), remove=remove or (), **where)
    elif action == 'assign':
        state = tasks.assign(task, add=add or (), remove=remove or (), **where)
    elif action == 'link':
        links = {'add_blockers': add or (), 'remove_blockers': remove or ()}
        if feature is not None:
            links['feature'] = feature
        state = tasks.link(task, **links, **where)
    elif action == 'block':
        if options or recommendation or category:
            state = tasks.block(task, text, options=options or [], recommendation=recommendation, category=category,
                                **where)
            return f"Asked the person. {question_note(state, workspace or None)}\n{detail(state)}"
        state = tasks.block(task, text, **where)
    elif action == 'unblock':
        state = tasks.unblock(task, **where)
    else:
        raise ValueError(f'Unknown action {action!r}')
    return detail(state)
