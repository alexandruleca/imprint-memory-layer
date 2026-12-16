"""``imprint tasks``: the workspace's Board from a terminal (ADR 0208).

Usage:
    python -m imprint.cli_tasks [board] [FILTERS] [--json]
    python -m imprint.cli_tasks list [FILTERS] [--archived] [--json]
    python -m imprint.cli_tasks show TASK [--json]
    python -m imprint.cli_tasks history TASK [--json]
    python -m imprint.cli_tasks create TITLE [--project P] [--description D] [--ready] [--priority P0-P3]
                                      [--criterion C]... [--tag T]... [--assign A]... [--feature F] [--blocker B]...
                                      [--kind task|feature] [--platform PLATFORM]
    python -m imprint.cli_tasks edit TASK [--title T] [--description D] [--project P] [--priority P]
                                    [--criterion C]... [--position N] [--kind task|feature] [--platform PLATFORM]
    python -m imprint.cli_tasks append TASK TEXT
    python -m imprint.cli_tasks move TASK STATUS [--position N]
    python -m imprint.cli_tasks tag|assign TASK [--add X]... [--remove X]...
    python -m imprint.cli_tasks link TASK [--feature F | --no-feature] [--blocker B]... [--unblocker B]...
    python -m imprint.cli_tasks next [--project P] [--feature F] [--client C] [--device D]
    python -m imprint.cli_tasks handoff TASK
    python -m imprint.cli_tasks progress [--project P] [--feature F]
    python -m imprint.cli_tasks autonomy [off|stale|ready]
    python -m imprint.cli_tasks comment TASK TEXT [--to A]...
    python -m imprint.cli_tasks inbox [--read]
    python -m imprint.cli_tasks block TASK REASON [--option O --option O... --recommend O --category C]
    python -m imprint.cli_tasks answer TASK [ANSWER] [--option N]
    python -m imprint.cli_tasks unblock|cancel|release TASK
    python -m imprint.cli_tasks pickup TASK
    python -m imprint.cli_tasks delete TASK --yes
    python -m imprint.cli_tasks dispatch on|off|status
    python -m imprint.cli_tasks dispatch client ROLE client|any
    python -m imprint.cli_tasks dispatch feature TASK on|off
    python -m imprint.cli_tasks dispatch keep on|off
    python -m imprint.cli_tasks dispatch run TASK [--client claude-code] [--minutes N] [--review]
    python -m imprint.cli_tasks dispatch stop RUN
    python -m imprint.cli_tasks branches FEATURE opt-out|branch|pause|resume [--project P]

FILTERS: --project P --feature F --tag T --status S --priority P --assignee A --holder H --text T.
Every command takes ``--workspace W`` (default: the active workspace) and
``--json``. Changes made here are the user's.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import tasks, tasks_tool


def _utf8_output() -> None:
    """Titles and descriptions are Unicode, and Windows gives redirected
    output its ANSI code page."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def _print(value, as_json: bool, text: str) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2) if as_json else text, flush=True)


_PLATFORM_HELP = ('The only platform its work can be done or checked on (ADR 0438): windows, linux or macos, '
                  'optionally -x64 or -arm64, such as macos-arm64 (apple-silicon)')


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='istaryo tasks', description="The workspace's Board of Tasks.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--workspace', help='Workspace (default: the active one)')
    common.add_argument('--json', action='store_true', help='Print JSON')
    filtered = argparse.ArgumentParser(add_help=False)
    for name in ('project', 'feature', 'tag', 'status', 'priority', 'assignee', 'holder', 'text'):
        filtered.add_argument(f'--{name}', default='')
    commands = parser.add_subparsers(dest='command')
    commands.add_parser('board', parents=[common, filtered], help='Tasks by status (the default)')
    listing = commands.add_parser('list', parents=[common, filtered], help='Tasks matching filters')
    listing.add_argument('--archived', action='store_true', help='Include Tasks that ended over 14 days ago')
    for name, help_text in (('show', 'One Task'), ('history', "One Task's changes"),
                            ('unblock', 'Clear the Blocked mark'), ('cancel', 'Move it to Cancelled'),
                            ('release', "End an agent's claim on it"),
                            ('pickup', 'Ready for pickup: hand it back to agents and clear what waits for you on it')):
        commands.add_parser(name, parents=[common], help=help_text).add_argument('task')
    create = commands.add_parser('create', parents=[common], help='Put a new Task on the Board')
    create.add_argument('title')
    create.add_argument('--project', help="Default: this directory's project")
    create.add_argument('--description', default='')
    create.add_argument('--ready', action='store_true', help='Start in Ready (needs --criterion)')
    create.add_argument('--priority', default='P2')
    create.add_argument('--criterion', action='append', default=[], help='An acceptance criterion (repeatable)')
    create.add_argument('--tag', action='append', default=[], help='A tag (repeatable)')
    create.add_argument('--assign', action='append', default=[], help='An assignee (repeatable)')
    create.add_argument('--feature', help='The Feature it belongs to')
    create.add_argument('--blocker', action='append', default=[], help='A Task that must be Done first (repeatable)')
    create.add_argument('--kind', choices=tasks.KINDS, default='task',
                        help='feature: a Feature, which groups Tasks and whose status follows theirs (ADR 0242)')
    create.add_argument('--platform', help=_PLATFORM_HELP)
    edit = commands.add_parser('edit', parents=[common], help='Replace some of its fields')
    edit.add_argument('task')
    for name in ('title', 'description', 'project', 'priority'):
        edit.add_argument(f'--{name}')
    edit.add_argument('--criterion', action='append', help='Replaces the acceptance criteria (repeatable)')
    edit.add_argument('--position', type=float)
    edit.add_argument('--kind', choices=tasks.KINDS, help='Make it a Feature, or a Feature without Tasks a Task')
    edit.add_argument('--platform', help=_PLATFORM_HELP + '; "" for any')
    append = commands.add_parser('append', parents=[common], help='Add text to its description')
    append.add_argument('task')
    append.add_argument('text')
    move = commands.add_parser('move', parents=[common], help='Move it to a status')
    move.add_argument('task')
    move.add_argument('status')
    move.add_argument('--position', type=float)
    for name, what in (('tag', 'tags'), ('assign', 'assignees')):
        command = commands.add_parser(name, parents=[common], help=f'Add or remove {what}')
        command.add_argument('task')
        command.add_argument('--add', action='append', default=[])
        command.add_argument('--remove', action='append', default=[])
    link = commands.add_parser('link', parents=[common], help='Set its Feature and blockers')
    link.add_argument('task')
    link.add_argument('--feature')
    link.add_argument('--no-feature', action='store_true', help='Take it out of its Feature')
    link.add_argument('--blocker', action='append', default=[], help='Add a blocking Task (repeatable)')
    link.add_argument('--unblocker', action='append', default=[], help='Remove a blocking Task (repeatable)')
    nxt = commands.add_parser('next', parents=[common], help="What an agent may take unasked; a Feature's frontier")
    nxt.add_argument('--project', help="Default: this directory's project")
    nxt.add_argument('--feature', help="List this Feature's frontier instead")
    nxt.add_argument('--client', help='As an agent of this client')
    nxt.add_argument('--device', help='As an agent on this device')
    commands.add_parser('handoff', parents=[common], help="Where a Task's work stands").add_argument('task')
    progress = commands.add_parser('progress', parents=[common], help='How far each project and Feature is, and how long is left')
    progress.add_argument('--project')
    progress.add_argument('--feature')
    autonomy = commands.add_parser('autonomy', parents=[common], help='What agents take unasked here')
    autonomy.add_argument('value', nargs='?', choices=tasks.AUTONOMY)
    comment = commands.add_parser('comment', parents=[common], help='Comment on it')
    comment.add_argument('task')
    comment.add_argument('text')
    comment.add_argument('--to', action='append', default=[], help='Address it (repeatable): a name, a client, '
                         '"@device", "client@device" or "holder"')
    inbox = commands.add_parser('inbox', parents=[common], help='Unread comments agents addressed to you')
    inbox.add_argument('--read', action='store_true', help='Mark them read')
    block = commands.add_parser('block', parents=[common],
                                help='Mark it Blocked; with --option, a Question to the person (ADR 0256)')
    block.add_argument('task')
    block.add_argument('reason', help='Why it is blocked, or the question')
    block.add_argument('--option', action='append', default=[], help="A Question's option (2 to 4, repeatable)")
    block.add_argument('--recommend', default='', help='The recommended option: its text or number, from 1')
    block.add_argument('--category', default='',
                       help='decision (assumed as recommended after dispatch.decision_wait_hours), security, '
                            'data-loss, spending or access (these always wait)')
    answer = commands.add_parser('answer', parents=[common],
                                 help="Answer a Task's Question: an option or your own words (ADR 0256)")
    answer.add_argument('task')
    answer.add_argument('text', nargs='?', default='', help='Your answer in your own words')
    answer.add_argument('--option', default='', help='The option you choose: its number, from 1, or its text')
    delete = commands.add_parser('delete', parents=[common], help='Delete it, leaving only a tombstone')
    delete.add_argument('task')
    delete.add_argument('--yes', action='store_true', help='Confirm the deletion')
    mend = commands.add_parser('mend', parents=[common],
                               help='Ask for a mending of a Task on this device now, with or without a symptom, '
                                    'and wait for it to end (ADR 0314)')
    mend.add_argument('task')
    mend.add_argument('--client', default=None,
                      help="The client to start (default: Mend's pinned client, else this device's choice)")
    mend.add_argument('--minutes', type=float, help='Its time limit (default: dispatch.session_minutes)')
    dispatch = commands.add_parser('dispatch', help='Start agent sessions for Tasks (ADR 0220)')
    actions = dispatch.add_subparsers(dest='dispatch_command', required=True)
    run = actions.add_parser('run', parents=[common],
                             help='Start a Dispatched session on a Task now and wait for it to end')
    run.add_argument('task')
    run.add_argument('--client', default=None,
                     help="The client to start (default: the one it is assigned to, else this device's default)")
    run.add_argument('--minutes', type=float, help='Its time limit (default: dispatch.session_minutes)')
    run.add_argument('--review', action='store_true', help='Review a Task in Review instead of working on it')
    roles = actions.add_parser('roles', parents=[common],
                               help="Choose what this device's Dispatcher does for the workspace (ADR 0237)")
    roles.add_argument('roles', help='Comma-separated roles to switch on, the rest off: refine, work, review, land, mend; '
                       'or none. Legacy deploy and shepherd names are accepted for this release.')
    until = roles.add_mutually_exclusive_group()
    until.add_argument('--until-tasks', default=None, metavar='T-…,T-…',
                       help='Mark the roles this switches as a temporary stopgap until the installed release '
                            'carries these Tasks (ADR 0331)')
    until.add_argument('--until-commits', default=None, metavar='SHA,…',
                       help='A stopgap until the installed release carries these commits')
    until.add_argument('--until-date', default=None, metavar='YYYY-MM-DD', help='A stopgap until this date')
    actions.add_parser('on', parents=[common], help="Switch the Work and Review roles on for the workspace")
    actions.add_parser('off', parents=[common], help="Switch every role of this device's Dispatcher off for the "
                       'workspace')
    refine = actions.add_parser('refine', parents=[common],
                                help="Switch the Refine role, Backlog refinement, on or off for the workspace (ADR 0230)")
    refine.add_argument('state', choices=('on', 'off'))
    client = actions.add_parser('client', parents=[common],
                                help="Pin a client for a session-starting role, or any for Rotation "
                                     "(work, review, refine, land, mend)")
    client.add_argument('role', help='The role: work, review, refine, land or mend')
    client.add_argument('client', help='A client (claude-code, codex, cursor, opencode, grok) or any')
    keep = actions.add_parser('keep', parents=[common],
                              help='Keep to this device: take only Tasks made on it, and have paired devices leave '
                                   'those alone (ADR 0272)')
    keep.add_argument('state', choices=('on', 'off'))
    feature = actions.add_parser('feature', parents=[common],
                                 help="Let every device's Dispatcher work a Feature's Tasks, or stop it (ADR 0258)")
    feature.add_argument('task', help='The Feature, e.g. T-gx3ck')
    feature.add_argument('state', choices=('on', 'off'))
    release = actions.add_parser('release-workflow', parents=[common],
                                 help="Name the workflow that builds a project's releases, which Mend's prerelease "
                                      'offers run on your yes (ADR 0332); without a file, show it')
    release.add_argument('project')
    release.add_argument('file', nargs='?', default=None, help='A file in .github/workflows (default release.yml)')
    repoint = actions.add_parser('repoint-base', parents=[common],
                                 help="Use the project base for an idle Task whose branch was ported and pushed")
    repoint.add_argument('task')
    repoint.add_argument('tip', help='Full commit hash of the ported Task branch on its remote')
    actions.add_parser('status', parents=[common], help='What the Dispatcher does on this device')
    actions.add_parser('stop', parents=[common], help='Stop a running Dispatched session').add_argument('run')
    branches = commands.add_parser('branches', parents=[common],
                                   help="Opt a Feature out of Feature branches, back in, or pause its landing "
                                        '(person only; refused inside a Dispatched session)')
    branches.add_argument('task', help='The Feature, e.g. T-79pqc')
    branches.add_argument('state', choices=('opt-out', 'branch', 'pause', 'resume', 'delete'),
                          help='opt-out: each Task lands on the base; branch: use a Feature branch; '
                               'pause/resume: hold or continue landing; delete: retire a cancelled Feature branch')
    branches.add_argument('--confirm', help='For delete, type the full Feature branch name')
    branches.add_argument('--project', help="The repository's project name when the Feature spans several "
                                            '(default: the Feature\'s first Task\'s project, or the Feature\'s)')
    return parser


def _filters(args) -> dict:
    return tasks_tool.filters(project=args.project, feature=args.feature, tag=args.tag, status=args.status,
                              priority=args.priority, assignee=args.assignee, holder=args.holder, text=args.text)


def _age(seconds: float) -> str:
    """How long a symptom has lasted, in the largest two units (ADR 0299)."""
    minutes = int(max(0.0, seconds) // 60)
    if minutes < 1:
        return 'under a minute'
    if minutes < 60:
        return f'{minutes} min'
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f'{hours} h {minutes} min' if minutes else f'{hours} h'
    days, hours = divmod(hours, 24)
    return f'{days} d {hours} h' if hours else f'{days} d'


def _dispatch_status_text(status: dict) -> str:
    roles = status.get('roles') or []
    lines = [f"Dispatcher for {status['workspace']} on this device: {', '.join(roles) if roles else 'off'}"
             f"{'' if status['server'] or not status['on'] else ' (the dashboard server is not running: nothing is dispatched until it is)'}",
             f"Agents take unasked here: {status['autonomy']}"]
    if status['on'] and status['held']:
        lines.append(f"Starting nothing now: {status['held']}")
    if status.get('on') and (hold := status.get('claim_hold')):
        lines.append(f'Dispatched claims on hold: {hold}')
    for pause in status.get('paused') or []:
        lines.append(pause['message'] if isinstance(pause, dict) else str(pause))
    if status.get('keep'):
        lines.append('Keeps to this device: takes only Tasks made here, and paired devices leave those alone')
    if status['devices']:
        lines.append('Also on: ' + ', '.join(f"{d['name']} ({', '.join(d.get('roles') or [])})"
                                            f"{', keeps to itself' if d.get('keep') else ''}"
                                            for d in status['devices']))
    lines.append('Clients:')
    lines += [f"  {c['label']}: {'default' if c['default'] else 'allowed' if c['allowed'] else 'unticked' if c['available'] else c['reason']}"
              f"{' (' + c['version'] + ')' if c['version'] else ''}" for c in status['clients']]
    if pending := status.get('client_checks_pending'):
        lines.append('Client checks incomplete: ' + ', '.join(pending))
    pins = status.get('role_clients') or {}
    if any(pins.values()):
        lines.append('Role clients: ' + ', '.join(f"{role}={client or 'any'}" for role, client in pins.items()
                                                  if client or role in (status.get('roles') or [])))
    for note in status.get('role_client_notes') or ():
        lines.append(note['text'])
    lines.append('Running:' if status['running'] else 'Running: none')
    lines += [f"  {r['id']}  {r['task']} {r['title']} ({r['client']}, since "
              f"{time.strftime('%H:%M', time.localtime(r['started_at']))})" for r in status['running']]
    if status['next']:
        lines.append('Next to take: ' + ', '.join(s['id'] for s in status['next']))
    lines += [f"Passed over {s['id']}: {s['reason']}" for s in status.get('skipped', [])]
    if status.get('waiting'):
        lines.append('Waiting to land:')
        lines += [f"  {s['id']} {s['title']}: {s['waits']}" for s in status['waiting']]
    lines.extend(status.get('base_ci_notes') or ())
    if status.get('github'):
        from .dispatch import github
        if status['github']['calls'] or status['github']['budget'] or status['github']['notes']:
            lines.append(github.summary_text(status['github']))
        lines.extend(status['github']['notes'])
    if status.get('symptoms'):
        lines.append('Symptoms:')
        for s in status['symptoms']:
            who = s.get('task') or s.get('title') or s.get('kind')
            since = s.get('since')
            when = ''
            if since:
                shape = '%H:%M' if (s.get('age') or 0) < 86400 else '%Y-%m-%d %H:%M'
                when = f" (for {_age(s.get('age') or 0)}, since {time.strftime(shape, time.localtime(since))})"
            lines.append(f"  {who}: {s.get('facts') or s.get('reason')}{when}")
    projects = status.get('projects')
    if projects is not None:
        lines.append('Projects with open Tasks:' if projects else 'Projects with open Tasks: none')
        lines += [f"  {p['project']}: {p['path']} ({p['branch'] or 'detached'})" if p['ok'] else f"  {p['project']}: {p['reason']}"
                  for p in projects]
    if status['recent']:
        lines.append('Recent:')
        lines += [f"  {r['id']}  {r['task']} {r['outcome'] or 'running'}"
                  f"{': ' + r['detail'] if r['detail'] and r['outcome'] != 'review' else ''}" for r in status['recent']]
    return '\n'.join(lines)


def _refuse_inside_dispatched(action: str) -> None:
    """A Dispatched session never switches the Dispatcher on or starts more
    sessions: only the person does (ADR 0229)."""
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError(f'`istaryo tasks dispatch {action}` is refused inside a Dispatched session: only the '
                              'person switches the Dispatcher on or starts Dispatched sessions')


# The commands that change the Board. The CLI writes them as the person.
_WRITES = frozenset({'create', 'delete', 'edit', 'append', 'move', 'cancel', 'tag', 'assign', 'link', 'block',
                     'answer', 'comment', 'release', 'pickup', 'unblock', 'branches'})


def _refuse_person_inside_dispatched(args) -> None:
    """Inside a Dispatched session nobody is the person: the CLI's writes,
    which the Board records as the person's (an answer, a move to Done that
    Land merges, taking user off a Task), are refused there. The session
    changes the Board as itself through task_edit (ADR 0346)."""
    if not os.environ.get('IMPRINT_DISPATCH_RUN'):
        return
    command = args.command
    if (command in _WRITES or (command == 'autonomy' and args.value)
            or (command == 'inbox' and getattr(args, 'read', False))):
        raise PermissionError(f'`istaryo tasks {command}` is refused inside a Dispatched session: the CLI acts as '
                              'the person. Change the Board as your session with the task_edit tool')


def _dispatch(args, workspace: str | None, as_json: bool) -> None:
    from .dispatch import dispatched, guards, loop, status as dispatch_status
    from .workspace_policy import workspace_name
    action, name = args.dispatch_command, workspace_name(workspace)
    if action in ('on', 'run', 'client', 'keep') or (action in ('refine', 'feature') and args.state == 'on'):
        _refuse_inside_dispatched({'refine': 'refine on', 'feature': f'feature {getattr(args, "task", "")} on',
                                   'client': f'client {getattr(args, "role", "")}',
                                   'keep': f'keep {getattr(args, "state", "")}'}.get(action, action))
    if action == 'repoint-base':
        if os.environ.get('IMPRINT_DISPATCH_RUN'):
            raise PermissionError('Only the person can re-point a Task base')
        from .dispatch import git
        try:
            state = guards.repoint_base(args.task, args.tip, name)
        except git.GitError as error:
            raise ValueError(str(error)) from error
        _print(state, as_json, state['last_checkpoint']['text'])
        return
    if action == 'release-workflow':
        from .dispatch import releases
        name_now = (releases.set_workflow(args.project, args.file, workspace=name) if args.file is not None
                    else releases.workflow(args.project, workspace=name))
        _print({'project': args.project, 'workflow': name_now}, as_json,
               f"{args.project}'s releases are built by {name_now}.")
        return
    if action == 'client':
        role = args.role.strip().lower()
        pins = dispatch_status.set_role_client(name, role, args.client.strip())
        pinned = pins.get(role, '')
        _print({'workspace': name, 'role': role, 'client': pinned or 'any', 'role_clients': pins}, as_json,
               f"{role} for {name} on this device: {pinned or 'any (Rotation)'}.")
        return
    if action == 'feature':
        state = tasks.dispatch_feature(args.task, args.state == 'on', workspace=name)
        _print({'task': state['id'], 'dispatch': state.get('dispatch') is True}, as_json,
               f"{state['id']} {state['title']}: the Dispatcher {'works' if args.state == 'on' else 'does not work'} "
               f"its Tasks{' on every device with the Work or Review role on' if args.state == 'on' else ''}.")
        return
    if action == 'roles':
        wanted = set() if args.roles.strip().lower() == 'none' else \
            {role.strip().lower() for role in args.roles.split(',') if role.strip()}
        from .dispatch import store as dispatch_store
        review_branches = 'review' in wanted
        legacy = wanted & dispatch_store.LEGACY_ROLES
        if legacy:
            wanted = (wanted - legacy) | {'land'} | ({'review'} if 'shepherd' in legacy else set())
        if legacy or wanted - dispatch_store.roles(name):  # switching a role on (ADR 0229)
            _refuse_inside_dispatched(f'roles {args.roles}')
        now = dispatch_status.set_roles(name, wanted, legacy=legacy,
                                        review_branches=bool(legacy and review_branches),
                                        until_tasks=args.until_tasks, until_commits=args.until_commits,
                                        until_date=args.until_date)
        shown = [role for role in dispatch_store.ROLES if role in now]
        note = ('' if not now or loop.server_running() else
                ' It dispatches while the dashboard server runs: start it with `istaryo ui start`.')
        if args.until_tasks or args.until_commits or args.until_date:
            from .dispatch import stopgaps
            marked = [entry for entry in stopgaps.active(name) if entry['kind'] == stopgaps.KIND_ROLE]
            note += ''.join(f" Stopgap: {entry['key']} back {entry['previous']} "
                            f"{stopgaps.condition_text(entry)}." for entry in marked)
        if legacy:
            print('Legacy Dispatcher roles map to Land and, for shepherd, Review hand-backs.',
                  file=sys.stderr)
        _print({'workspace': name, 'roles': shown, 'on': bool(now)}, as_json,
               f"Dispatcher for {name} on this device: {', '.join(shown) if shown else 'off'}.{note}")
        return
    if action == 'keep':
        tasks.set_keep_to_device(args.state == 'on', workspace=name)
        _print({'workspace': name, 'keep': args.state == 'on'}, as_json,
               f"This device keeps to itself in {name}: {args.state}. "
               + ('It takes only Tasks made on it, and paired devices leave those alone.' if args.state == 'on'
                  else 'It takes any Task, and paired devices may take its Tasks.'))
        return
    if action == 'refine':
        dispatch_status.switch_refining(name, args.state == 'on')
        _print({'workspace': name, 'refine': args.state == 'on'}, as_json,
               f"Backlog refinement for {name} on this device: {args.state}.")
        return
    if action in ('on', 'off'):
        dispatch_status.switch(name, action == 'on')
        note = ('' if action == 'off' or loop.server_running() else
                ' It dispatches while the dashboard server runs: start it with `istaryo ui start`.')
        _print({'workspace': name, 'on': action == 'on'}, as_json,
               f"Dispatcher for {name} on this device: {action}.{note}")
        return
    if action == 'status':
        budget = dispatch_status.CLI_CLIENT_CHECK_SECONDS if sys.platform == 'win32' else None
        status = dispatch_status.status(name, refresh=True, client_check_seconds=budget)
        _print(status, as_json, _dispatch_status_text(status))
        return
    if action == 'stop':
        stopped = dispatched.request_stop(args.run)
        _print(stopped, as_json, f"Stopped Dispatched session {stopped['id']} on {stopped['task']}.")
        return

    def started(run):
        if not as_json:
            print(f"Dispatched {run['task']} to {run['client']}: worktree {run['worktree']} on {run['branch']}.\n"
                  f"Its log: {dispatched.store.log_path(run['id'])}\nWaiting for the session to end "
                  '(Ctrl+C stops it)...', flush=True)

    # The person's one-off start, switched on or not, within the same limits as the loop (ADR 0229).
    held = guards.held()
    if held:
        raise PermissionError(f'Not started: {held}')
    limit = max(0, guards.limit('dispatch.concurrency'))
    if len(loop.running_runs()) >= limit:
        raise PermissionError(f'Not started: {limit} Dispatched session{"s" if limit != 1 else ""} already run on this '
                              'device, the limit (dispatch.concurrency)')
    run = dispatched.run(args.task, workspace=workspace, client=args.client, minutes=args.minutes, on_start=started,
                         role='review' if args.review else 'work')
    verdicts = {'review': 'reached Review', 'passed': 'passed its review: Done',
                'returned': 'was sent back to Ready by its review'}
    verdict = verdicts.get(run['outcome']) or f"{run['outcome']}: the session {run['detail']}"
    _print(run, as_json, f"{run['task']} {verdict}.")
    if run['outcome'] not in verdicts:
        raise SystemExit(1)


def _branches_project(args, workspace: str | None) -> str:
    """The project a Feature-branches CLI action applies to."""
    if args.project:
        return args.project
    state = tasks.get(args.task, workspace=workspace)
    if state.get('kind') != 'feature':
        raise ValueError(f"{state['id']} is not a Feature")
    for child_id in state.get('tasks') or ():
        child = tasks.get(child_id, workspace=workspace)
        if child.get('project'):
            return child['project']
    if state.get('project'):
        return state['project']
    raise ValueError(f"{state['id']} has no project yet: pass --project")


def _delete_cancelled(task: str, project: str, confirm: str | None, workspace: str | None) -> dict:
    """The person has named the exact cancelled branch to retire on this project."""
    from .dispatch import feature_work, folders, git

    state = tasks.get(task, workspace=workspace)
    entry = tasks.feature_branches.repo_entry(state, project)
    name = entry.get('branch')
    if state['kind'] != 'feature' or state['status'] != 'cancelled':
        raise ValueError('Only a cancelled Feature can have its branch deleted')
    if (not tasks.feature_branches.is_feature_branch(name) or not name.startswith(f"feature/{state['id'][2:]}-")
            or not tasks.work._project_base(entry.get('base')) or entry.get('landing') == 'landed'):
        raise ValueError('No unlanded managed Feature branch for this project')
    if confirm != name:
        raise ValueError(f'To delete this branch, pass --confirm {name}')
    folder = folders.resolve(project, workspace)
    if not folder['ok']:
        raise ValueError(folder['reason'])
    path = folder['path']
    try:
        remote = git.upstream_remote(path, entry['base'])
        default = git.default_branch(path, remote, refresh=True) if remote else None
        if not default or name == default or name == feature_work.project_upstream(path, entry['base']):
            raise ValueError('Cannot safely delete this remote branch')
        tip = git.remote_tip(path, remote, name)
        if not tip:
            raise ValueError(f'Cannot verify the remote tip of {name}')
        current = tasks.get(task, workspace=workspace)
        if current['status'] != 'cancelled' or tasks.feature_branches.repo_entry(current, project) != entry:
            raise ValueError('The Feature changed before deletion')
        feature_work.retire(path, remote, name, tip)
    except git.GitError as error:
        raise ValueError(str(error)) from error
    return current


def _branches(args, workspace: str | None, as_json: bool) -> None:
    """Opt out, opt back in, pause or resume a Feature's branch landing."""
    project = _branches_project(args, workspace)
    action = args.state
    if action == 'delete':
        state = _delete_cancelled(args.task, project, args.confirm, workspace)
        note = f"{state['id']}: deleted {args.confirm} for {project}."
    elif action == 'opt-out':
        state = tasks.feature_branches.opt_out(args.task, project, workspace=workspace)
        note = f"{state['id']}: each Task lands on the base for {project} (opted out of Feature branches)."
    elif action == 'branch':
        state = tasks.feature_branches.set_mode(args.task, project, 'branch', workspace=workspace)
        note = f"{state['id']}: uses a Feature branch for {project}."
    elif action == 'pause':
        state = tasks.feature_branches.pause(args.task, project, workspace=workspace)
        note = f"{state['id']}: Feature landing paused for {project}."
    else:
        state = tasks.feature_branches.resume(args.task, project, workspace=workspace)
        note = f"{state['id']}: Feature landing resumed for {project}."
    entry = (state.get('branches') or {}).get(project) or {}
    _print({'task': state['id'], 'project': project, 'branches': entry}, as_json, note)


def _mend(args, workspace: str | None, as_json: bool) -> None:
    """The person's mending of one Task on this device (ADR 0314): refused
    inside a Dispatched session, as switching roles on is (ADR 0229)."""
    from .dispatch import mend_ask, store as dispatch_store

    def started(run):
        if not as_json:
            print(f"Mending {run['task']} with {run['client']} on this device: a read-only copy at {run['worktree']}.\n"
                  f"Its log: {dispatch_store.log_path(run['id'])}\nWaiting for the session to end "
                  '(Ctrl+C stops it)...', flush=True)

    run = mend_ask.run(args.task, workspace, client=args.client, minutes=args.minutes, on_start=started)
    if run['outcome'] == 'mended':
        from .dispatch import mending
        entry = next(iter(mending.list_log(workspace=run['workspace'], limit=1)), None)
        said = f": {entry['diagnosis']}" if entry and entry.get('run_id') == run['id'] else ''
        _print(run, as_json, f"{run['task']} mended{said}")
        return
    _print(run, as_json, f"{run['task']} {run['outcome']}: the mending {run['detail']}")
    raise SystemExit(1)


def _run(args, workspace: str | None, as_json: bool) -> None:
    command = args.command or 'board'
    if command == 'dispatch':
        _dispatch(args, workspace, as_json)
        return
    if command == 'mend':
        _mend(args, workspace, as_json)
        return
    if command == 'branches':
        _refuse_person_inside_dispatched(args)
        _branches(args, workspace, as_json)
        return
    _refuse_person_inside_dispatched(args)
    user = {'actor': tasks.USER, 'workspace': workspace}
    if command == 'board':
        found = _filters(args) if args.command else {}
        board = tasks.board(workspace=workspace, **found)
        _print(board, as_json, tasks_tool.board_text(board, found.get('project')))
        return
    if command == 'list':
        states = tasks.listing(archived=args.archived, workspace=workspace, **_filters(args))
        from . import landing
        landing.attach(states, workspace)
        _print(states, as_json, tasks_tool.list_text(states))
        return
    if command == 'show':
        state = {**tasks.get(args.task, workspace=workspace), 'generation': tasks.generation(args.task, workspace=workspace)}
        if state['status'] == 'done':
            from . import landing
            landing.attach([state], workspace)
        _print(state, as_json, tasks_tool.detail(tasks_tool.with_platform_note(state, workspace), guide=True, workspace=workspace))
        return
    if command == 'history':
        events = tasks.history(args.task, workspace=workspace)
        _print(events, as_json, tasks_tool.history_text(events))
        return
    if command == 'next':
        if args.feature:
            feature = tasks.get(args.feature, workspace=workspace)
            states = tasks.frontier(args.feature, workspace=workspace)
            _print(states, as_json, tasks_tool.frontier_text(feature, states))
            return
        from .projects import derive_project
        project = args.project or derive_project(os.getcwd())
        found = tasks.next_task(project=project, client=args.client, device=args.device, workspace=workspace)
        _print(found, as_json, tasks_tool.next_text(found, project, tasks.autonomy(workspace)))
        return
    if command == 'progress':
        report = tasks.progress(project=args.project, feature=args.feature, workspace=workspace)
        _print(report, as_json, tasks_tool.progress_text(report))
        return
    if command == 'handoff':
        handoff = tasks.handoff(args.task, workspace=workspace)
        _print(handoff, as_json, tasks_tool.handoff_text(handoff, workspace))
        return
    if command == 'inbox':
        items = tasks.user_inbox(mark=args.read, workspace=workspace)
        _print(items, as_json, tasks_tool.inbox_text(items))
        return
    if command == 'autonomy':
        value = tasks.set_autonomy(args.value, workspace=workspace) if args.value else tasks.autonomy(workspace)
        _print({'autonomy': value}, as_json, f'Agents take unasked here: {value}')
        return
    if command == 'create':
        from .projects import derive_project
        project = args.project or derive_project(os.getcwd())
        if not project:
            raise ValueError('No project found for this directory: pass --project')
        state = tasks.create(args.title, project=project, description=args.description,
                             status='ready' if args.ready else 'backlog', priority=args.priority,
                             acceptance=args.criterion, tags=args.tag, assignees=args.assign,
                             feature=args.feature, blockers=args.blocker, kind=args.kind, platform=args.platform,
                             **user)
        _print(state, as_json, f"Created {state['id']}.\n{tasks_tool.detail(tasks_tool.with_platform_note(state, workspace))}")
        return
    if command == 'delete':
        if not args.yes:
            raise ValueError(f'Deleting {tasks.task_ref(args.task)} removes its content for good: '
                             'pass --yes to confirm, or cancel it instead')
        gone = tasks.delete(args.task, **user)
        _print(gone, as_json, f"Deleted {gone['id']}.")
        return
    if command == 'edit':
        fields = {k: v for k, v in {'title': args.title, 'description': args.description, 'project': args.project,
                                    'priority': args.priority, 'acceptance': args.criterion,
                                    'position': args.position, 'kind': args.kind, 'platform': args.platform}.items()
                  if v is not None}
        state = tasks.edit(args.task, **fields, **user)
    elif command == 'append':
        state = tasks.append(args.task, args.text, **user)
    elif command == 'move':
        state = tasks.move(args.task, tasks.status_ref(args.status), position=args.position, **user)
    elif command == 'cancel':
        state = tasks.move(args.task, 'cancelled', **user)
    elif command == 'tag':
        state = tasks.tag(args.task, add=args.add, remove=args.remove, **user)
    elif command == 'assign':
        state = tasks.assign(args.task, add=args.add, remove=args.remove, **user)
    elif command == 'link':
        links = {'add_blockers': args.blocker, 'remove_blockers': args.unblocker}
        if args.no_feature or args.feature:
            links['feature'] = '' if args.no_feature else args.feature
        state = tasks.link(args.task, **links, **user)
    elif command == 'block':
        if args.option or args.recommend or args.category:
            state = tasks.block(args.task, args.reason, options=args.option, recommendation=args.recommend,
                                category=args.category, **user)
        else:
            state = tasks.block(args.task, args.reason, **user)
    elif command == 'answer':
        done = tasks.answer(args.task, args.text, option=args.option or None, **user)
        state = done['task']
        said = (' It goes back to Ready: the work followed a different assumption.' if done['reopened'] else '') + \
            (f" {done['follow_up']} changes what was done on the assumption." if done['follow_up'] else '')
        _print(done, as_json, f"Answered {state['id']}.{said}\n{tasks_tool.detail(state)}")
        return
    elif command == 'comment':
        state = tasks.comment(args.task, args.text, to=args.to, **user)
    elif command == 'release':
        state = tasks.release(args.task, **user)
    elif command == 'pickup':
        done = tasks.ready_for_pickup(args.task, **user)
        state, read = done['task'], done['read']
        said = f" {read} comment{'s' if read != 1 else ''} to you marked read." if read else ''
        _print(done, as_json, f"{state['id']} is ready for pickup.{said}\n{tasks_tool.detail(state)}")
        return
    else:  # unblock
        state = tasks.unblock(args.task, **user)
    _print(state, as_json, tasks_tool.detail(state))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    _utf8_output()
    try:
        _run(args, getattr(args, 'workspace', None) or None, getattr(args, 'json', False))
    except (ValueError, LookupError, PermissionError, OSError) as error:
        print(f'istaryo tasks: {error}', file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
