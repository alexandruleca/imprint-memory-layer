"""Grok and OpenCode as hosted sessions, inside Istaryo's sandbox (ADR 0477).

Both run confined as their Dispatched sessions do (``dispatch/grok.py``,
``dispatch/opencode.py``), and only where the sandbox holds, which each
start checks. What differs is that the person watches: the client asks them
what it would ask in a terminal, and the model is theirs to choose.

A session works in a folder of its own, ``~/.imprint/tmp/<its id>``, which
holds copies of the person's settings and, for OpenCode, of sign-ins. When
it ends the folder is put away: only what reopening needs stays, and the
whole folder goes after ``KEPT_DAYS``. By then an agent could write there,
so nothing in it is read, run or followed outside the sandbox.
"""

from __future__ import annotations

import json
import posixpath
import re
import shlex
import sys
from dataclasses import replace
from datetime import datetime

from .. import sandbox
from ..dispatch import confined, grok, opencode, run_temp, runners
from .clients import CANCELLED, MODES, Asked, HostedClient, Start, binary, remembered

KEPT_DAYS = 30
LEAST_MINUTES = 15         # that Grok's sign-in must still last when a session starts
EXPORT_MOST = 64_000_000   # bytes of a conversation that is kept for reopening
# ``sh -c AT_MOST sh <bytes> <command>...``: the start of what the command prints.
AT_MOST = 'most=$1; shift; "$@" | head -c "$most"'
NOTICE = ("In Istaryo's sandbox: it writes only in this project, and your key files and other sign-ins are hidden from it; "
          'it can read other files, API keys in environment variables too, and use the network')
NO_COMMITS = 'it cannot commit here, since the git folder is read-only'
BESIDE_MAIN = 'it cannot commit on this branch: one without a slash in its name lies beside main and every other, which it may not write'
ONLY_OURS = "of MCP servers it has only Istaryo's"
NO_TOOLS = ("it has no MCP servers, Istaryo's neither, because Istaryo is not connected to {client} in this WSL distribution: "
            'run `istaryo wsl setup --target {client}`')
# ``sh -c KEEP sh <folder> <path in it>...``: empties the folder but for these paths; one with a ``?`` before it need
# not be there. None of them, nor a folder on the way there, may be a link: it was the agent's to write.
KEEP = r'''set -f; umask 077; top=$1; shift
kept=$top/.kept
[ -d "$top" ] && [ ! -L "$top" ] || exit
chmod -R u+rwx -- "$top" 2>/dev/null; rm -rf -- "$kept" && mkdir -- "$kept" || exit
for way in "$@"; do
  case $way in '?'*) way=${way#?}; [ -e "$top/$way" ] || [ -L "$top/$way" ] || continue ;; esac
  at=$top rest=$way
  while [ -n "$rest" ]; do
    at=$at/${rest%%/*}
    case $rest in */*) rest=${rest#*/} ;; *) rest= ;; esac
    [ ! -L "$at" ] && { [ -d "$at" ] || { [ -z "$rest" ] && [ -f "$at" ]; }; } || { echo "$way is not there" >&2; exit 1; }
  done
  case $way in */*) mkdir -p -- "$kept/${way%/*}" || exit ;; esac
  mv -- "$top/$way" "$kept/$way" || exit
done
find "$top" -mindepth 1 -maxdepth 1 ! -name .kept -exec rm -rf -- {} + || exit
find "$kept" -mindepth 1 -maxdepth 1 -exec mv -- {} "$top/" \; && rmdir -- "$kept"'''


def _repository(path: str) -> tuple[str, str]:
    """(the git folder that commits made in ``path`` write to, why the sandbox
    lets none be made, if so): only a linked worktree's parts of it can be
    written, and of the branches only those in the folder of its own."""
    from ..dispatch import git
    try:
        own, common = git.run(path, 'rev-parse', '--path-format=absolute', '--git-dir', '--git-common-dir').splitlines()
    except (git.GitError, ValueError):
        return '', ''   # no repository: nothing to commit to
    if own == common:
        return common, NO_COMMITS
    _, branch, _ = git.result(path, 'symbolic-ref', '-q', 'HEAD')
    together = git.result(path, 'config', 'extensions.refStorage')[1].strip() == 'reftable'   # all its branches are in one place
    return common, BESIDE_MAIN if branch.strip().count('/') == 2 and not together else ''


class Inside(HostedClient):
    """What Grok and OpenCode share: the sandbox and the session's own folder."""
    shown: tuple[str, ...] = ()   # what its sandbox shows of the home folder

    def unsupported(self, distro: str | None) -> str | None:
        if why := super().unsupported(distro):
            return why
        if sys.platform == 'darwin':
            return f'{self.label} on macOS requires a Dispatched worktree. Hosted sessions are unavailable.'
        why = sandbox.unsupported(distro)
        return f'{self.label} cannot be started from here: {why}' if why else None

    def form_notice(self) -> str:
        return f'{NOTICE}; {ONLY_OURS}'

    def start(self, found, place, *, session_id, model, task, again) -> Start:
        from ..dispatch import clients as dispatch_clients
        distro, cwd = place['distro'], place['cwd']
        git_dir, closed = _repository(place['path'])
        try:
            person = self._person(found, distro, model)
            if task and not person.server:
                raise confined.Unready('connect Istaryo’s Board tools before starting a Task')
            if task and (closed or not git_dir):
                raise confined.Unready(closed or 'the Task needs a linked Git worktree')
            tmp = run_temp.make(session_id, distro)
            if why := sandbox.check(lambda argv: dispatch_clients._call(argv, distro), home=confined.home(distro), cwd=cwd, tmp=tmp,
                                    git_dir=git_dir, shown=self.shown):
                raise confined.Unready(why)
            argv, ends, more = self._ready(person, cwd, tmp, distro, git_dir, session_id, again)
        except (RuntimeError, OSError, ValueError) as error:
            raise LookupError(f'{self.label} cannot start here: {error}') from None
        tools = ONLY_OURS if person.server else NO_TOOLS.format(client=self.client)
        said = [NOTICE, *([closed] if closed else []), tools, *more]
        return Start(runners.check(argv), True, '; '.join(said), None, ends)

    def _server(self, person, session_id: str) -> str:
        """Istaryo's server for the session. Neither client names its
        conversation to it, so the session's own id does, also after it is
        reopened: its name and its claims on the Board go on."""
        return f'IMPRINT_CLIENT={self.client} IMPRINT_CLIENT_SESSION={shlex.quote(f"hosted-{session_id}")} {person.server}' if person.server else ''

    def offer(self, distro: str | None) -> dict:
        from ..dispatch import clients as dispatch_clients
        found, listed = binary(self, distro), []

        def attempt(work: str, tmp: str) -> str | None:
            listed.extend(self._models(found, work, tmp, distro))
            return None if listed else f'it can use no model here: sign in with `{self.runner.login}`'

        def ask() -> list[dict]:
            why = self.unsupported(distro) or confined.tried(lambda argv: dispatch_clients._call(argv, distro), self.shown, attempt)
            if why:
                raise confined.Unready(why)
            return listed
        try:
            said = [dict(model) for model in remembered(self, distro, ask)]
        except confined.Unready as error:  # it would not start either
            return {'models': [], 'choice': False, 'reason': f'{self.label} cannot start here: {error}'}
        return {'models': said, 'choice': not any(model['current'] for model in said), 'reason': None}

    def put_away(self, place: dict, session_id: str, acp_session: str | None) -> str:
        if acp_session:
            try:
                self._keep(place, session_id, acp_session)
                return 'kept'
            except (RuntimeError, OSError, ValueError, LookupError):
                pass
        return 'gone' if self.forget(place.get('distro'), session_id) else 'open'

    def _only(self, distro: str | None, session_id: str, *paths: str) -> None:
        confined.run(distro, ['sh', '-c', KEEP, 'sh', run_temp.path(session_id, distro), *paths])

    def forget(self, distro: str | None, session_id: str) -> bool:
        return run_temp.remove(session_id, distro)


def _option(opened: dict, name: str):
    """What an opened session has chosen for one of its options."""
    options = [o for o in opened.get('configOptions') or [] if isinstance(o, dict)]
    return next((o.get('currentValue') for o in options if o.get('id') == name), None)


class Grok(Inside):
    """``grok agent stdio``, in its own sandbox too and with its own checks
    of each action: the person's permission mode, never one that approves
    everything. Its sign-in is shown, not copied, and never renewed here
    (ADR 0463), so a session is over when its sign-in is."""
    shown = grok.SHOWN
    MODE_IDS = {'agent': 'default', 'plan': 'plan', 'ask': 'ask'}   # ACP's names for Istaryo's modes
    # The conversation and the model it is on; what was allowed for the session is asked again.
    KEPT = ('.grok/sessions', f'.grok/daemon/run/{grok.PROFILE}/sessions', f'.grok/daemon/run/{grok.PROFILE}/data.sqlite',
            *(f'?.grok/daemon/run/{grok.PROFILE}/data.sqlite-{part}' for part in ('wal', 'shm')))
    BUILD, CHANGE, DROP = 'Start building', 'Change it', 'Drop it'

    def _person(self, found, distro, model):
        person = grok.read(found, distro)
        if why := grok.outlasted(person, minutes=LEAST_MINUTES, spare=0):
            raise confined.Unready(why)
        return person

    def _ready(self, person, cwd, tmp, distro, git_dir, session_id, again):
        grok.lay_out(person, cwd, tmp, distro, git_dir, watched=True)
        own = person.settings.get('ui') if isinstance(person.settings.get('ui'), dict) else {}
        asks = (own.get('permission_mode') or own.get('approval_mode')) in ('default', 'ask')   # auto is what Grok's terminal starts with
        words = [person.binary, '--sandbox', grok.PROFILE, '--permission-mode', 'default' if asks else 'auto', '--no-memory',
                 '--allow', 'MCPTool(imprint__*)', 'agent', '--no-leader', 'stdio']
        more = [f'its sign-in ends on {person.ends:%Y-%m-%d at %H:%M}, and this session with it'] if person.ends else []
        return (grok.confine(person, words, cwd=cwd, tmp=tmp, server=self._server(person, session_id)),
                person.ends.timestamp() if person.ends else None, more)

    def _models(self, found, work, tmp, distro) -> list[dict]:
        person = self._person(found, distro, None)
        grok.lay_out(person, work, tmp, distro, watched=True)
        said = confined.run(distro, grok.confine(person, [person.binary, '--sandbox', grok.PROFILE, 'models'], cwd=work, tmp=tmp))
        if any(mark in said for mark in grok.SIGNED_OUT):
            raise confined.Unready(f'it is not signed in here: run `{self.runner.login}`')
        rows = re.findall(r'^\s*[*-]\s+(\S+)(\s+\(default\))?\s*$', said, re.MULTILINE)
        return [{'id': name, 'name': name, 'current': bool(default)} for name, default in rows]

    def settle(self, opened, session, model, mode, again):
        now = (opened.get('modes') or {}).get('currentModeId', self.MODE_IDS['agent'])
        wanted = self.MODE_IDS[mode]
        asked = [('session/set_config_option', {'sessionId': session, 'configId': 'model', 'value': model})] if (
            model and _option(opened, 'model') != model) else []
        return asked + ([('session/set_mode', {'sessionId': session, 'modeId': wanted})] if now != wanted else [])

    def mode_of(self, update):
        now = update.get('currentModeId') if update.get('sessionUpdate') == 'current_mode_update' else None
        return next((mode for mode, name in self.MODE_IDS.items() if name == now), None)

    def asks(self, method, params):
        if method == '_x.ai/exit_plan_mode':
            replies = {self.BUILD: 'approved', self.CHANGE: 'cancelled', self.DROP: 'abandoned'}
            options = [{'label': self.BUILD, 'description': 'It leaves plan mode and carries the plan out'},
                       {'label': self.CHANGE, 'description': 'It stays in plan mode and asks what to change'},
                       {'label': self.DROP, 'description': 'It leaves plan mode without doing it'}]
            return Asked('Its plan is ready', [{'prompt': 'What should it do with this plan?', 'options': options}],
                         lambda chosen: {'outcome': replies[options[chosen[0][0]]['label']]}, {'outcome': 'cancelled'},
                         {'outcome': 'cancelled'})
        if method != '_x.ai/ask_user_question':
            return None
        questions = [{'prompt': q['question'], 'allowMultiple': bool(q.get('multiSelect')),
                      'options': [o for o in q.get('options') or [] if isinstance(o, dict) and isinstance(o.get('label'), str)]}
                     for q in params.get('questions') or [] if isinstance(q, dict) and isinstance(q.get('question'), str)]
        return Asked('', questions, lambda chosen: {'outcome': 'accepted', 'answers': {
            q['prompt']: [q['options'][place]['label'] for place in places] for q, places in zip(questions, chosen)}},
            {'outcome': 'cancelled'}, {'outcome': 'cancelled'})

    def plan(self, method, params):
        if method != '_x.ai/exit_plan_mode':
            return ''
        text = str(params.get('planContent') or '')
        head = re.match(r'---\n(.*?)\n---\n', text, re.DOTALL)
        name = re.search(r'^name: *(.+)$', head[1], re.MULTILINE) if head else None
        return '\n\n'.join(part for part in (f'**Plan: {name[1]}**' if name else '', text[head.end():].strip() if head else text) if part)

    def _keep(self, place, session_id, acp_session) -> None:
        self._only(place.get('distro'), session_id, *self.KEPT)


class OpenCode(Inside):
    """``opencode acp``, which asks what the person's own rules have it ask.
    Its database holds their sign-ins, and logging out leaves their text in
    it, so it is never kept: OpenCode exports the conversation when the
    session ends, and imports it into a new folder to go on."""
    shown = opencode.SHOWN
    CONVERSATION = 'conversation.json'
    MODE_IDS = {'agent': opencode.SESSION_AGENT, 'plan': 'plan'}

    def _person(self, found, distro, model):
        person = opencode.read(found, distro)
        return replace(person, model=model) if model else person

    def _ready(self, person, cwd, tmp, distro, git_dir, session_id, again):
        if not person.model:
            raise confined.Unready('no model is set for it: choose one, or put "model": "provider/model" in OpenCode\'s opencode.json')
        ends = opencode.lay_out(person, cwd, tmp, distro, watched=True)
        if again:
            try:
                confined.run(distro, opencode.confine(person, ['session', 'import', posixpath.join(tmp, self.CONVERSATION),
                                                               '--directory', cwd], cwd=cwd, tmp=tmp))
            except confined.Unready as error:
                raise confined.Unready(f'its conversation could not be opened again: {error}') from None
        more = [f'its sign-in to {person.provider} ends on {datetime.fromtimestamp(ends):%Y-%m-%d at %H:%M}, and this session with it'] if ends else []
        return opencode.confine(person, ['acp'], cwd=cwd, tmp=tmp, server=self._server(person, session_id)), ends, more

    def _models(self, found, work, tmp, distro) -> list[dict]:
        person = self._person(found, distro, None)
        opencode.borrow(person, tmp, distro, watched=True)
        said = confined.run(distro, opencode.confine(person, ['models'], cwd=work, tmp=tmp))
        own = person.model.partition('#')[0]
        return [{'id': name, 'name': name, 'current': name == own} for name in said.split() if '/' in name]

    def settle(self, opened, session, model, mode, again):
        usual = {'model': None, 'mode': self.MODE_IDS['agent']}   # where it does not say
        wanted = {'model': model.partition('#')[0] if model else None, 'mode': self.MODE_IDS[mode]}
        return [('session/set_config_option', {'sessionId': session, 'configId': name, 'value': value})
                for name, value in wanted.items() if value and (_option(opened, name) or usual[name]) != value]

    def mode_of(self, update):
        now = _option(update, 'mode') if update.get('sessionUpdate') == 'config_option_update' else None
        return next((mode for mode, name in self.MODE_IDS.items() if name == now), None)

    def _keep(self, place, session_id, acp_session) -> None:
        distro = place.get('distro')
        tmp = run_temp.path(session_id, distro)
        self._only(distro, session_id, '?.opencode', f'?{self.CONVERSATION}')   # nothing else of it is there when it exports
        try:
            person = self._person(binary(self, distro), distro, None)
            said = confined.run(distro, ['sh', '-c', AT_MOST, 'sh', str(EXPORT_MOST + 1),
                                         *opencode.confine(person, ['session', 'export', acp_session], cwd=place['cwd'], tmp=tmp)])
            whole = len(said) <= EXPORT_MOST and json.loads(said)['info']['id'] == acp_session
        except (RuntimeError, LookupError, ValueError, TypeError):
            whole = False
        if not whole:  # one that was reopened still has the conversation up to then
            self._only(distro, session_id, self.CONVERSATION)
            return
        self._only(distro, session_id)
        confined.run(distro, ['sh', '-c', confined.STORE, 'sh', posixpath.join(tmp, self.CONVERSATION)], said)


GROK = Grok('grok', 'Grok', runners.GROK, modes=MODES, always_ends=True, confined=True, raw_repeats=True)
OPENCODE = OpenCode('opencode', 'OpenCode', runners.OPENCODE, modes=('agent', 'plan'), always_ends=True, confined=True, raw_repeats=True)
