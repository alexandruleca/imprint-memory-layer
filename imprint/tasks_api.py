"""The dashboard's /api/tasks: the workspace's Board on the Agents page
(ADRs 0208-0212). Every change here is the user's; the rules are the tasks
module's, which refuses what breaks them."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import config, tasks, tasks_tool
from .page_reading import page_reading

router = APIRouter(prefix="/api/tasks")

# A null platform clears it: any platform can do the work (ADR 0438).
EDITABLE = ('title', 'description', 'project', 'priority', 'acceptance', 'position', 'kind', 'platform')


def _refused(error: Exception) -> JSONResponse:
    status = 404 if isinstance(error, LookupError) else 403 if isinstance(error, PermissionError) else 400
    return JSONResponse({"error": str(error)}, status_code=status)


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ValueError("A JSON object is required.")
    return body


def _list(body: dict, key: str) -> list:
    value = body.get(key) or []
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    return value


def _options(states: list[dict]) -> dict:
    """What the Board's filters offer: every value the Tasks hold."""
    features = {s['feature']: s['feature_title'] for s in states if s.get('feature')}
    features.update({s['id']: s['title'] for s in states if s['kind'] == 'feature'})
    return {
        'projects': sorted({s['project'] for s in states}),
        'tags': sorted({t for s in states for t in s['tags']}),
        'assignees': sorted({a for s in states for a in s['assignees']}),
        'holders': sorted({s['holder']['name'] for s in states if s.get('holder') and s['holder'].get('name')}),
        'features': [{'id': i, 'title': t} for i, t in sorted(features.items(), key=lambda item: item[1].lower())],
    }


@router.get("/board")
def board(project: str = "", feature: str = "", tag: str = "", status: str = "", priority: str = "",
          assignee: str = "", holder: str = "", text: str = "", archived: bool = False):
    """The Board by status, filtered, with the values every filter offers."""
    try:
        found = tasks_tool.filters(project=project, feature=feature, tag=tag, status=status, priority=priority,
                                   assignee=assignee, holder=holder, text=text)
        with page_reading():
            shown = tasks.listing(archived=archived, **found)
            every = tasks.listing(archived=archived) if found else shown
        workspace = config.get_active_workspace()
        mode = tasks.autonomy()
    except (ValueError, LookupError) as error:
        return _refused(error)
    # A Feature's status follows its Tasks, so it has no column: the Features tab shows it (ADR 0242).
    shown = [state for state in shown if state['kind'] != 'feature']
    from . import landing
    landing.attach(shown, workspace)  # Done Tasks carry landed / not landed (ADR 0288)
    columns = {name: [] for name in tasks.STATUSES}
    for state in shown:
        columns[state['status']].append(state)
    return {'workspace': workspace, 'columns': columns, 'total': len(shown), 'options': _options(every),
            'autonomy': mode}


@router.get("/features")
def features(project: str = "", archived: bool = False):
    """Every Feature with its progress and its Tasks in working order, for
    the Features tab (ADR 0242)."""
    try:
        from .dispatch import feature_status
        workspace = config.get_active_workspace()
        with page_reading():
            found = tasks.features(project=project or None, archived=archived, workspace=workspace)
            feature_status.attach(found, workspace)
    except (ValueError, LookupError) as error:
        return _refused(error)
    return {'workspace': workspace, 'features': found}


@router.get("/progress")
def progress(project: str = "", feature: str = ""):
    """How far each project and Feature is, and how long is left at the
    pace of the last 14 days."""
    try:
        return tasks.progress(project=project or None, feature=feature or None)
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.get("/inbox")
def inbox():
    """Comments agents addressed to the user, unread, and the Tasks waiting
    in Review: what the dashboard notifies about (ADR 0212)."""
    from . import board_device
    active = config.get_active_workspace()
    if not board_device.enabled():
        return {'workspace': active, 'comments': [], 'review': []}
    try:
        # Comments from every workspace, each saying which (a Dispatcher's switch-off or hand-off
        # elsewhere still tells); Tasks in Review from the workspace on show.
        comments = [{**comment, 'workspace': workspace}
                    for workspace in [active, *(w for w in config.get_known_workspaces() if w != active)]
                    for comment in tasks.user_inbox(mark=False, workspace=workspace)]
        review = tasks.listing(status='review')
    except (ValueError, LookupError) as error:
        return _refused(error)
    return {'workspace': active, 'comments': comments, 'review': review}


@router.get("/needs-you")
def needs_you():
    """What waits for the person, each row with its reason (ADR 0241): the
    list on Home and atop the Board."""
    from . import needs_you as listing, shared_reads
    try:
        return shared_reads.shared('needs-you', listing.rows)
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.post("/needs-you/dismiss")
async def needs_you_dismiss(request: Request):
    """Dismiss one row (``id``), several of one workspace (``ids``) or any
    rows of any workspaces (``rows``: ``{id, workspace}`` each): a comment is
    marked read, any other row is hidden until its Task changes; the mark
    reaches paired devices (ADRs 0241, 0248)."""
    from . import needs_you as listing
    try:
        body = await _body(request)
        if 'rows' in body:
            return {'dismissed': listing.dismiss_rows(body['rows'])}
        workspace = str(body.get('workspace') or '') or None
        if 'ids' in body:
            return {'dismissed': listing.dismiss_many(body['ids'], workspace=workspace)}
        return {'dismissed': listing.dismiss(str(body.get('id') or ''), workspace=workspace)}
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.post("/inbox/read")
async def inbox_read(request: Request):
    try:
        body = await _body(request)
        workspace = str(body.get('workspace') or '') or None
        return {'read': tasks.mark_user_read(_list(body, 'ids'), workspace=workspace)}
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.put("/autonomy")
async def set_autonomy(request: Request):
    try:
        body = await _body(request)
        return {'autonomy': tasks.set_autonomy(str(body.get('value') or ''))}
    except ValueError as error:
        return _refused(error)


@router.get("/dispatch")
def dispatch_status():
    """This device's Dispatcher for the active workspace (ADR 0220): the
    Board's strip, from the clients' last check. Client probes share the
    2 s budget (ADR 0369)."""
    return _dispatch_status(refresh=False)


@router.post("/dispatch/refresh")
def dispatch_refresh():
    """The strip's status after checking the clients again (ADR 0222), which
    runs each client, so only as a POST (ADR 0367). Client probes share the
    2 s budget so a first open cannot wait on every CLI (ADR 0369)."""
    return _dispatch_status(refresh=True)


def _dispatch_status(*, refresh: bool):
    from . import shared_reads
    from .dispatch import status
    try:
        return shared_reads.shared(f'dispatch refresh={refresh}', lambda: status.status(
            config.get_active_workspace(), projects=False, refresh=refresh,
            client_check_seconds=status.CLI_CLIENT_CHECK_SECONDS,
        ))
    except (ValueError, LookupError, OSError) as error:
        return _refused(error)


@router.get("/dispatch/github")
def dispatch_github():
    """This device's gh calls in the last hour and the GitHub budget left,
    as the gate last read it (ADR 0326): Settings' Dispatcher section."""
    from .dispatch import github
    try:
        return github.summary()
    except (ValueError, OSError) as error:
        return _refused(error)


@router.put("/dispatch")
async def dispatch_switch(request: Request):
    """Switch this device's Dispatcher for the active workspace; the person's
    choice, made on the Board (agents have no tool for it). ``roles`` sets
    exactly the roles on (ADR 0237); ``role_clients`` pins a client per
    session-starting role; ``mend_decides`` lets Mend decide for the person
    (ADR 0491); ``on`` and ``refine`` are the older switches, kept as
    shortcuts. With ``roles``, ``until_tasks``, ``until_commits`` or
    ``until_date`` marks the switch temporary (a stopgap, ADR 0331).

    It answers with the switch alone, and switches in a worker thread: on a
    busy device the whole status takes seconds, and built on the event loop
    it held every other request, the dashboard's ping included (ADR 0337)."""
    try:
        body = await _body(request)
    except ValueError as error:
        return _refused(error)
    return await run_in_threadpool(_switch_dispatch, body)


def _switch_dispatch(body: dict):
    from .dispatch import status
    try:
        given = [key for key in ('on', 'refine', 'keep', 'mend_decides') if key in body]
        if any(not isinstance(body[key], bool) for key in given):
            raise ValueError('on, refine, keep and mend_decides are true or false')
        roles = body.get('roles')
        if roles is not None and (not isinstance(roles, list) or not all(isinstance(r, str) for r in roles)):
            raise ValueError('roles is a list of role names')
        role_clients = body.get('role_clients')
        if role_clients is not None and (not isinstance(role_clients, dict)
                                         or not all(isinstance(k, str) and isinstance(v, str)
                                                    for k, v in role_clients.items())):
            raise ValueError('role_clients is a map of role name to client name or ""')
        if not given and roles is None and role_clients is None:
            raise ValueError('give roles, role_clients, on, refine, keep or mend_decides')
        until = {key: body.get(key) for key in ('until_tasks', 'until_commits', 'until_date') if body.get(key)}
        if until and roles is None:
            raise ValueError('until_tasks, until_commits and until_date mark a roles change temporary: give roles')
        workspace = config.get_active_workspace()
        if roles is not None:
            status.set_roles(workspace, roles, **until)  # until_*: a stopgap (ADR 0331)
        if role_clients is not None:
            status.set_role_clients(workspace, role_clients)
        if 'on' in body:
            status.switch(workspace, body['on'])
        if 'refine' in body:
            status.switch_refining(workspace, body['refine'])  # Backlog refinement (ADR 0230)
        if 'keep' in body:
            tasks.set_keep_to_device(body['keep'], workspace=workspace)  # this device keeps to itself (ADR 0272)
        if 'mend_decides' in body:
            status.set_mend_decides(workspace, body['mend_decides'])
        return status.switch_state(workspace)
    except (ValueError, LookupError, PermissionError, OSError) as error:
        return _refused(error)


@router.get("/mend-log")
def mend_log_page(offset: int = 0, limit: int = 20):
    """This device's Mend log for the workspace on show, newest first, one
    page at a time (ADR 0315): the Agents page's Mend tab."""
    from .dispatch import mend_log
    try:
        return mend_log.page(config.get_active_workspace(), offset=offset, limit=limit)
    except (ValueError, LookupError, OSError) as error:
        return _refused(error)


@router.get("/decisions")
def decisions(offset: int = 0, limit: int = 20):
    """What Mend settled for the person in the workspace on show, on any
    paired device, newest first and one page at a time, each with its reason,
    what it changed and how the person may change it (ADR 0497)."""
    from .tasks import settled
    try:
        return settled.decisions(config.get_active_workspace(), offset=offset, limit=limit)
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.post("/{task_id}/decisions/{decision}")
async def change_decision(task_id: str, decision: str, request: Request):
    """The person changes one of Mend's decisions: ``how`` is ``answer``
    (with ``option`` or ``text``), ``undo``, ``take`` or ``follow_up`` (with
    ``text``). Agents have no tool for it."""
    from .tasks import settled
    try:
        body = await _body(request)
        return await run_in_threadpool(settled.change, task_id, decision, str(body.get('how') or ''),
                                       option=body.get('option'), text=str(body.get('text') or ''))
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)


@router.post("/{task_id}/mend")
def mend(task_id: str):
    """The person's "Mend this Task" (ADR 0314): a mending of the Task on
    this device now, with or without a symptom, watched by this server's
    Dispatcher. Agents have no tool for it."""
    from .dispatch import dispatched, loop
    try:
        run = loop.mend_now(task_id, config.get_active_workspace())
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)
    except (dispatched.Cancelled, RuntimeError, OSError) as error:
        return JSONResponse({"error": str(error)}, status_code=503)
    return {'run': {key: run.get(key) for key in ('id', 'task', 'client', 'role', 'started_at', 'worktree')}}


@router.post("/dispatch/{run_id}/stop")
def dispatch_stop(run_id: str):
    """Stop a running Dispatched session, as `istaryo tasks dispatch stop` does."""
    from .dispatch import dispatched
    try:
        return {'run': dispatched.request_stop(run_id)}
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.post("")
async def create(request: Request):
    try:
        body = await _body(request)
        made = tasks.create(str(body.get('title') or ''), project=str(body.get('project') or ''),
                            description=str(body.get('description') or ''),
                            status=tasks.status_ref(body['status']) if body.get('status') else 'backlog',
                            priority=str(body.get('priority') or 'P2'), acceptance=_list(body, 'acceptance'),
                            tags=_list(body, 'tags'), assignees=_list(body, 'assignees'),
                            feature=str(body.get('feature') or '') or None, blockers=_list(body, 'blockers'),
                            kind=str(body.get('kind') or 'task'), platform=body.get('platform'))
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)
    return {'task': made}


@router.get("/{task_id}")
def details(task_id: str):
    """One Task with its Generation (ADR 0259), its history, its handoff and the Tasks it links to."""
    try:
        state = {**tasks.get(task_id), 'generation': tasks.generation(task_id)}
        from . import landing
        landing.attach([state])
        tasks_tool.with_platform_note(state)
        return {'task': state, 'history': tasks.history(task_id),
                'handoff': tasks.handoff(task_id), 'related': tasks.related(task_id)}
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.delete("/{task_id}")
def delete(task_id: str):
    try:
        return tasks.delete(task_id)
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)


@router.post("/{task_id}/{action}")
async def change(task_id: str, action: str, request: Request):
    """move, edit, append, comment, tags, assignees, link, block (a Question
    with ``options``), answer (a Question, ADR 0256), unblock, release, pickup (Ready for pickup, ADR 0266), branch or dispatch (a Feature, ADR
    0258), as the user."""
    try:
        body = await _body(request) if action not in ('unblock', 'release', 'pickup') else {}
        if action == 'move':
            position = body.get('position')
            state = tasks.move(task_id, tasks.status_ref(str(body.get('status') or '')),
                               position=float(position) if position is not None else None)
        elif action == 'edit':
            fields = {key: body[key] for key in EDITABLE if key in body}
            state = tasks.edit(task_id, **fields)
        elif action == 'append':
            state = tasks.append(task_id, str(body.get('text') or ''))
        elif action == 'comment':
            state = tasks.comment(task_id, str(body.get('text') or ''), to=_list(body, 'to'))
            # Replying reads what was written to the person on this Task (ADR 0241).
            unread = [c['id'] for c in tasks.user_inbox(mark=False) if c['task'] == state['id']]
            if unread:
                tasks.mark_user_read(unread)
        elif action == 'tags':
            state = tasks.tag(task_id, add=_list(body, 'add'), remove=_list(body, 'remove'))
        elif action == 'assignees':
            state = tasks.assign(task_id, add=_list(body, 'add'), remove=_list(body, 'remove'))
        elif action == 'link':
            links = {'add_blockers': _list(body, 'add_blockers'), 'remove_blockers': _list(body, 'remove_blockers')}
            if 'feature' in body:
                links['feature'] = str(body.get('feature') or '')
            state = tasks.link(task_id, **links)
        elif action == 'block':
            if body.get('options') is not None:
                state = tasks.block(task_id, str(body.get('reason') or ''), options=_list(body, 'options'),
                                    recommendation=body.get('recommendation'), category=str(body.get('category') or ''))
            else:
                state = tasks.block(task_id, str(body.get('reason') or ''))
        elif action == 'answer':
            # The person's answer to its Question (ADR 0256), from Needs you or the Task.
            option = body.get('option')
            done = tasks.answer(task_id, str(body.get('text') or ''), option=option,
                                question=str(body.get('question') or '') or None,
                                workspace=str(body.get('workspace') or '') or None)
            return {'task': done['task'], 'reopened': done['reopened'], 'follow_up': done['follow_up']}
        elif action == 'unblock':
            state = tasks.unblock(task_id)
        elif action == 'release':
            state = tasks.release(task_id)
        elif action == 'pickup':
            done = tasks.ready_for_pickup(task_id)
            return {'task': done['task'], 'read': done['read']}
        elif action == 'branch':
            from .dispatch import feature_status
            state = await run_in_threadpool(feature_status.change, task_id, body)
            return {'task': state}
        elif action == 'dispatch':
            state = tasks.dispatch_feature(task_id, body.get('on'))
        else:
            return JSONResponse({"error": f"Unknown action {action!r}"}, status_code=404)
        state = {**state, 'generation': tasks.generation(state['id'])}
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)
    return {'task': state}
