"""One pull request per reviewed Task where Deploy may not push (ADR 0290).

When the branch a Task a Dispatched review passed would be merged into is
one the merging role may not push to (the remote's default branch that
``dispatch.deploy_branches`` does not list for Deploy, or any default
branch for the Shepherd), the device has ``gh``, and the remote is on
GitHub, Imprint opens one pull request for the Task into that branch, and
the person merges it on GitHub. Nothing is merged or forced.

Its head is the Task's own branch, unless that branch is stacked: made from
another Task's branch, or carrying another Task's last checkpoint commit
that the base does not have. Then the head is ``land/<task-id>-<slug>``,
cut from the base, with only the commits naming the Task cherry-picked onto
it (``-x``). When they do not apply cleanly, no pull request is opened and
the Task says which files conflict with the base, on Needs you. A branch
that is not stacked but conflicts with the base goes back to Ready as a
Deploy conflict does.

One pull request per Task, found by its head. An open one is left alone
until the Task changes (a checkpoint, a move, the person); then the Task's
new commits reach its branch and their list its body. One merged whose
merge commit is in the base makes the Task landed, with Deploy's
"Deployed" note naming the pull request and the merge commit. One closed
without merging goes back to the person, and the next change of the Task
opens a new one.
"""

from __future__ import annotations

import re
import time
import uuid

from .. import tasks
from ..tasks.actors import SYSTEM
from . import git, guards, prs, worktrees

LAND = 'land/'
# What Imprint's notes about the pull request say, for Needs you and the holds in deploy.candidates.
WAITS = 'waits for you to merge it on GitHub'
CLOSED = 'was closed without merging'
CONFLICTS = 'conflicts with the base'
UNNAMED = 'none of its own commits name'
MARKERS = (WAITS, CLOSED, CONFLICTS, UNNAMED)
LASTING = (CLOSED, CONFLICTS, UNNAMED)
_HEAD = re.compile(r'\(head (\S+)\)')
_NUMBER = re.compile(r'pull request #(\d+)')
_PICKED = re.compile(r'\(cherry picked from commit ([0-9a-f]{40,64})\)')
# The dashboard's address on the device that wrote the note (cli_viz.DEFAULT_PORT).
BOARD = 'http://127.0.0.1:8420/agents/?task={}#board'
SHOWN_COMMITS = 30
QUOTED_CHARS = 1500
# By Task id: the Task's change stamp when Deploy last found its open pull request up to date.
_checked: dict[str, float] = {}


def possible(state: dict, remote_url: str | None) -> bool:
    """Whether Deploy opens a pull request for the Task instead of only
    commenting: a Done Task a Dispatched review passed, a GitHub remote and
    ``gh`` on this device."""
    return (state.get('via') or 'review') == 'review' and state.get('status') == 'done' \
        and bool(remote_url) and prs.github_repo(remote_url or '') is not None and prs.available()


def land_branch(task_id: str, branch: str | None, title: str) -> str:
    """``land/<task-id>-<slug>``: the slug of the Task's own branch, else of its title."""
    prefix = worktrees.branch_prefix(task_id)
    tail = branch[len(prefix):] if branch and branch.startswith(prefix) else worktrees.slug(title)
    return f'{LAND}{task_id}-{tail or "work"}'


def stacked_on(path: str, state: dict, workspace: str, base: str, work: str, target: str) -> list[str]:
    """What the Task's branch carries beyond ``target`` that is another
    Task's: the Task whose branch it was made from (or that branch, when no
    Task has it), and every other Task of the project whose last checkpoint
    commit is in ``target..work``. Empty when the branch is the Task's own."""
    others = [s for s in tasks.listing(project=state['project'], workspace=workspace)
              if s['project'] == state['project'] and s['id'] != state['id']]
    found: list[str] = []
    if guards.is_task_branch(base):
        owner = next((s['id'] for s in others if (s.get('last_checkpoint') or {}).get('branch') == base), None)
        found.append(owner or base)
    beyond = git.run(path, 'rev-list', f'{target}..{work}').split()
    full = set(beyond)
    for other in others:
        commit = ((other.get('last_checkpoint') or {}).get('commit') or '').lower()
        if other['id'] in found or len(commit) < 7:
            continue
        if commit in full or any(sha.startswith(commit) for sha in beyond):
            found.append(other['id'])
    return found


def commits(path: str, target: str, work: str) -> list[dict]:
    """The commits in ``target..work`` that are not merges, oldest first, each ``{sha, subject, message}``."""
    out = git.run(path, 'log', '--reverse', '--no-merges', '--format=%H%x1f%s%x1f%B%x1e', f'{target}..{work}')
    found = []
    for record in out.split('\x1e'):
        parts = record.strip('\n').split('\x1f')
        if len(parts) == 3 and parts[0].strip():
            found.append({'sha': parts[0].strip(), 'subject': parts[1], 'message': parts[2]})
    return found


def naming(found: list[dict], task_id: str, branch: str | None) -> tuple[list[dict], list[dict]]:
    """``found`` split into the commits whose message names the Task (its id,
    its branch, ``Task/<id>``) and the rest."""
    needles = [needle.lower() for needle in guards._evidence_needles(task_id, branch)]
    own, rest = [], []
    for commit in found:
        (own if any(needle in commit['message'].lower() for needle in needles) else rest).append(commit)
    return own, rest


def conflicts(path: str, target: str, work: str) -> list[str]:
    """The files merging ``work`` into ``target`` would leave conflicted; empty when it merges cleanly."""
    code, out, err = git.result(path, 'merge-tree', '--write-tree', '--name-only', '--no-messages', target, work)
    if code == 0:
        return []
    if code == 1:
        return [line for line in out.splitlines()[1:] if line.strip()] or ['(unknown files)']
    raise git.GitError(git.diagnostic(out, err, f'git merge-tree exited with {code}'))


def _picked(path: str, target: str, tip: str) -> set[str]:
    """The commits already cherry-picked onto a land branch, by the ``-x`` lines of its own commits."""
    return set(_PICKED.findall(git.run(path, 'log', '--format=%B', f'{target}..{tip}')))


def _pick(folder: dict, task_id: str, start: str, picks: list[dict]) -> tuple[str, str, list[str]]:
    """Cherry-pick ``picks`` onto ``start`` in a throwaway detached worktree:
    ('picked', the new tip, []) or ('conflict', the commit that did not
    apply, its conflicted files)."""
    from . import deploy
    path = folder['path']
    worktree = worktrees.location(folder, task_id) + '.land'
    if worktrees._exists(folder, worktree):
        deploy._remove(folder, worktree)
    worktrees._make_parent(folder, worktree)
    git.run(path, 'worktree', 'add', '--detach', worktree, start)
    where = worktrees.wsl_native(folder, worktree)
    try:
        for commit in picks:
            code, out, err = git.result(where, 'cherry-pick', '-x', '--keep-redundant-commits', commit['sha'])
            if code:
                _, conflicted, _ = git.result(where, 'diff', '--name-only', '--diff-filter=U')
                git.result(where, 'cherry-pick', '--abort')
                if conflicted:
                    return ('conflict', commit['sha'], conflicted.split())
                raise git.GitError(git.diagnostic(out, err, f'git cherry-pick exited with {code}'))
        return ('picked', git.run(where, 'rev-parse', 'HEAD'), [])
    finally:
        deploy._remove(folder, worktree)


def _remote_tip(path: str, remote: str, branch: str) -> str | None:
    """``branch``'s commit on ``remote`` after fetching it; None when the remote has no such branch."""
    try:
        git.fetch_branch(path, remote, branch)
    except git.GitError as error:
        if "couldn't find remote ref" in str(error):
            return None
        raise
    return git.tip_of(path, f'refs/remotes/{remote}/{branch}')


def _push(path: str, remote: str, commit: str, branch: str, *, replace_spent: bool = False) -> None:
    """Put ``commit`` on ``remote``'s ``branch``, never forced: nothing to do
    when it is there already, a fast-forward when the branch is behind it.
    ``replace_spent``: a land branch no open pull request uses is deleted
    and pushed again when it went another way. GitError otherwise."""
    tip = _remote_tip(path, remote, branch)
    if tip == commit:
        return
    if tip and not git.is_ancestor(path, tip, commit):
        if git.is_ancestor(path, commit, tip):
            raise git.GitError(f'{remote}/{branch} has commits after the reviewed {commit[:12]}')
        if not replace_spent:
            raise git.GitError(f'{remote}/{branch} went another way than the reviewed {commit[:12]}')
        git.run(path, 'push', '--quiet', remote, '--delete', branch, timeout=git.NETWORK_TIMEOUT, network=True)
    git.run(path, 'push', '--quiet', remote, f'{commit}:refs/heads/{branch}', timeout=git.NETWORK_TIMEOUT,
            network=True)


def _review(history: list[dict]) -> tuple[dict | None, dict | None]:
    """The last passing review's note, and the reviewing agent's own last comment before it."""
    passed = None
    for index in range(len(history) - 1, -1, -1):
        event = history[index]
        tag = event['data'].get('dispatch') if event['kind'] == 'comment' and event['actor'] == 'system' else None
        if isinstance(tag, dict) and tag.get('role') == 'review' and tag.get('outcome') == 'passed':
            passed = index
            break
    if passed is None:
        return None, None
    said = next((e for e in reversed(history[:passed])
                 if e['kind'] == 'comment' and e['actor'] not in ('system', 'user') and e['data'].get('text')), None)
    return history[passed], said


def _when(at: float) -> str:
    return time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(at))


def body(state: dict, history: list[dict], *, into: str, head: str, branch: str | None, brought: list[dict],
         left: list[dict], stacked: list[str]) -> str:
    """The pull request's description: the Task, the review that passed it,
    the commits it brings and, from a stacked branch, what it leaves out and why."""
    task = state['id']
    lines = [f"Imprint's Dispatcher opened this pull request for **{task} · {state['title']}**, a Task of the "
             f"project {state['project']} that a Dispatched review passed. Merging it lands the Task in `{into}`; "
             'Imprint notes the merge on the Task.', '',
             f'Board: [{task}]({BOARD.format(task)}) (on a device running Imprint\'s dashboard).', '']
    passed, said = _review(history)
    if passed is not None:
        reviewer = (said or {}).get('agent') or (said or {}).get('client') or 'a Dispatched review'
        lines += ['## Review', '', f"Passed by {reviewer} on {_when(passed['recorded_at'])}."
                  + (f" Its comment ({said['id']}):" if said else ''), '']
        if said:
            text = said['data']['text']
            text = text if len(text) <= QUOTED_CHARS else text[:QUOTED_CHARS].rstrip() + ' …'
            lines += ['> ' + line if line else '>' for line in text.splitlines()]
            lines.append('')
    lines += ['## Commits', '']
    lines += [f"- `{c['sha'][:12]}` {c['subject']}" for c in brought[:SHOWN_COMMITS]]
    if len(brought) > SHOWN_COMMITS:
        lines.append(f'- … and {len(brought) - SHOWN_COMMITS} more')
    lines.append('')
    if stacked:
        lines += ['## Left out', '',
                  f"`{branch or 'The Task branch'}` is stacked on {', '.join(stacked)}, whose work is not in "
                  f"`{into}`. This pull request's branch `{head}` is cut from `{into}` and brings only the commits "
                  f'naming {task}, cherry-picked; it leaves out:', '']
        lines += [f"- `{c['sha'][:12]}` {c['subject']}" for c in left[:SHOWN_COMMITS]]
        if len(left) > SHOWN_COMMITS:
            lines.append(f'- … and {len(left) - SHOWN_COMMITS} more')
        if not left:
            lines.append('- nothing beyond merges')
        lines.append('')
    return '\n'.join(lines)


def _covers(pr: dict, own: list[dict]) -> bool:
    """Whether a pull request Imprint opened lists every one of ``own`` in its body."""
    text = pr.get('body') or ''
    return bool(own) and all(f"`{c['sha'][:12]}`" in text for c in own)


def _merge_commit(path: str, pr: dict, target: str) -> str | None:
    """A merged pull request's merge commit, when it is in ``target``."""
    merge = pr.get('mergeCommit') if isinstance(pr.get('mergeCommit'), dict) else None
    oid = (merge or {}).get('oid')
    return oid if oid and git.has_commit(path, oid) and git.is_ancestor(path, oid, target) else None


def _said(history: list[dict], marker: str, number: int | None = None) -> dict | None:
    """Imprint's last note carrying ``marker`` (about pull request ``number`` when given)."""
    for event in reversed(history):
        text = event['data'].get('text', '') if event['kind'] == 'comment' and event['actor'] == 'system' else ''
        if marker in text and (number is None or f'pull request #{number}' in text):
            return event
    return None


def noted_head(history: list[dict]) -> tuple[dict, str] | None:
    """Imprint's last note that the Task's pull request waits for the person, and its head branch."""
    note = _said(history, WAITS)
    found = _HEAD.search(note['data'].get('text', '')) if note else None
    return (note, found.group(1)) if found else None


def merged(path: str, remote_url: str | None, history: list[dict], target: str) -> dict | None:
    """The Task's own pull request, as Imprint noted it, when it is merged
    with its merge commit in ``target``: ``{number, url, merge}``."""
    noted = noted_head(history)
    if not noted or not remote_url:
        return None
    pr = prs.pull_request(remote_url, noted[1])
    oid = _merge_commit(path, pr, target) if pr and pr.get('state') == 'MERGED' else None
    return {'number': pr.get('number'), 'url': pr.get('url'), 'merge': oid} if oid else None


def held(state: dict, history: list[dict], remote_url: str | None, stamp: float) -> bool:
    """Whether the Task waits on its open pull request and nothing changed:
    Imprint's note says one waits for the person, the Task did not change
    since (or Deploy found it up to date at this change), and GitHub, asked
    at most every ``prs.TTL``, still has it open, or could not be asked."""
    noted = noted_head(history)
    if noted is None or not remote_url:
        return False
    note, head = noted
    from .deploy import _changed_since
    if _changed_since(history, note['recorded_at']) and _checked.get(state['id']) != stamp:
        return False
    pr = prs.pull_request(remote_url, head)
    if pr is None and prs.unanswered(remote_url, head):
        return True  # gh could not say: asked again after prs.TTL
    return bool(pr) and pr.get('state') == 'OPEN'


def _comment(task: str, workspace: str, text: str) -> None:
    tasks.comment(task, text, to=['user'], actor=SYSTEM, workspace=workspace)


def land(folder: dict, state: dict, workspace: str, history: list[dict], *, remote: str, remote_url: str,
         into: str, target: str, base: str, branch: str | None, work: str) -> dict | None:
    """Open, update or settle the Task's pull request into ``into``: a run
    record when Imprint opened, updated or saw it merged (or sent the Task
    back for a conflict), None when there was nothing to do now or the
    person was told why not. GitError or ``prs.GitHubError`` when git or
    GitHub failed, for ``deploy`` to record."""
    from . import deploy
    path, task = folder['path'], state['id']
    stacked = stacked_on(path, state, workspace, base, work, target)
    head = land_branch(task, branch, state['title']) if stacked or not branch else branch
    every = commits(path, target, work)
    own, rest = naming(every, task, branch) if stacked else (every, [])
    pr = prs.find(remote_url, head)
    covered: list[dict] = []
    if pr and pr.get('state') == 'MERGED':
        merge = _merge_commit(path, pr, target)
        if stacked and merge and _covers(pr, own):
            return _deployed(folder, state, workspace, remote, into, branch, head, work, pr, merge)
        if stacked and merge:
            covered = [c for c in own if f"`{c['sha'][:12]}`" in (pr.get('body') or '')]
        pr = None  # merged before the Task's newest commits: those get a pull request of their own
    if pr and pr.get('state') == 'CLOSED':
        said = _said(history, CLOSED, pr.get('number'))
        if said is None:
            _comment(task, workspace, f"Imprint's pull request #{pr.get('number')} for this Task into {remote}/{into} "
                     f"{CLOSED}, so the Task is back with you: reopen and merge it on GitHub, merge {head} yourself, "
                     'or act on the Task (a comment, a move or Ready for pickup) and Deploy opens a new one. '
                     f"{pr.get('url') or ''}".rstrip())
            return None
        if not deploy._changed_since(history, said['recorded_at']):
            return None
        pr = None  # the person acted since: a new one
    started, run_id = time.time(), uuid.uuid4().hex[:12]
    if not stacked:
        clash = conflicts(path, target, work)
        if clash:
            return deploy._conflict(state, workspace, run_id, started, branch, into, remote, clash)
        _push(path, remote, work, head)
        brought, left = every, []
    else:
        todo = [c for c in own if c not in covered]
        if pr and pr.get('state') == 'OPEN':
            tip = _remote_tip(path, remote, head)
            done = _picked(path, target, tip) if tip else set()
            todo = [c for c in todo if c['sha'] not in done]
            start = tip or target
        else:
            start, tip = target, None
        if not own:
            said = _said(history, UNNAMED)
            if said is None or deploy._changed_since(history, said['recorded_at']):
                _comment(task, workspace, f"Imprint cannot open a pull request for this Task into {remote}/{into}: "
                         f"{branch or 'its branch'} is stacked on {', '.join(stacked)}, and {UNNAMED} {task}, so "
                         "Imprint cannot tell its work from the rest. Bring it onto "
                         f"{into} yourself and record the landing commit in a checkpoint, or name {task} in its "
                         'commits and move it to Review again.')
            return None
        if todo:
            outcome, tip_or_sha, files = _pick(folder, task, start, todo)
            if outcome == 'conflict':
                shown = ', '.join(files[:8]) + (f' and {len(files) - 8} more' if len(files) > 8 else '')
                _comment(task, workspace, f"Imprint cannot {'update' if pr else 'open'} a pull request for this Task: "
                         f"what it brings {CONFLICTS}, {remote}/{into}, in {shown} (cherry-picking "
                         f"{tip_or_sha[:12]} from {branch or 'its branch'}, which is stacked on "
                         f"{', '.join(stacked)}). Bring its commits onto {into} yourself, or act on the Task to "
                         'have Deploy try again.')
                return None
            new_tip = tip_or_sha
        else:
            new_tip = tip or target
        if pr is None and git.tree_id(path, new_tip) == git.tree_id(path, target):
            return _deployed(folder, state, workspace, remote, into, branch, None, work, None, None,
                             how=f'its own commits ({len(own)}) were already in {remote}/{into}')
        if new_tip != target:
            _push(path, remote, new_tip, head, replace_spent=pr is None)
        brought, left = own, rest
    text = body(state, history, into=into, head=head, branch=branch, brought=brought, left=left, stacked=stacked)
    stamp = deploy._task_stamp(history)
    if pr and pr.get('state') == 'OPEN':
        if all(f"`{c['sha'][:12]}`" in (pr.get('body') or '') for c in brought):
            _checked[task] = stamp  # up to date: held until the Task changes again
            return None
        prs.edit(remote_url, pr['number'], head=head, body=text)
        _comment(task, workspace, f"Imprint updated pull request #{pr['number']} for this Task into {remote}/{into} "
                 f"(head {head}) with its new commits; it {WAITS}: {pr.get('url') or ''}".rstrip())
        detail = f"updated pull request #{pr['number']} into {remote}/{into}"
    else:
        pr = prs.create(remote_url, base=into, head=head, title=f"{task}: {state['title']}", body=text)
        why = f" It brings only the Task's own commits: {branch} is stacked on {', '.join(stacked)}." if stacked else ''
        _comment(task, workspace, f"Imprint opened pull request #{pr.get('number')} for this Task into {remote}/{into} "
                 f"(head {head}), since Deploy may not push there.{why} It {WAITS}: {pr.get('url') or ''}".rstrip())
        detail = f"opened pull request #{pr.get('number')} into {remote}/{into}"
    _checked[task] = deploy._task_stamp(tasks.history(task, workspace=workspace))
    return deploy._record(run_id, state, workspace, started, 'pull-request', detail, branch, into)


def _deployed(folder: dict, state: dict, workspace: str, remote: str, into: str, branch: str | None,
              head: str | None, work: str, pr: dict | None, merge: str | None, *, how: str = '') -> dict:
    """The Task is landed: Deploy's note, its run, and its spent branches off the remote."""
    from . import deploy
    path, task = folder['path'], state['id']
    started, run_id = time.time(), uuid.uuid4().hex[:12]
    if pr is not None:
        how = f"pull request #{pr.get('number')} merged as {merge[:12]}" + (f" ({pr['url']})" if pr.get('url') else '')
    for spent in dict.fromkeys(b for b in (head, branch) if b and b != into and b.startswith(('task/', LAND))):
        git.result(path, 'push', '--quiet', remote, '--delete', spent, timeout=git.NETWORK_TIMEOUT, network=True)
    deploy._note(task, workspace, run_id, 'deployed', f'Deployed {work[:12]} to {remote}/{into}: {how}.')
    return deploy._record(run_id, state, workspace, started, 'deployed', f'{how}; {remote}/{into}',
                          branch, into)


def reset() -> None:
    """Forget which open pull requests were found up to date (tests)."""
    _checked.clear()
