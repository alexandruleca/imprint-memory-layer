"""Standalone hook entry point; launched by absolute path on every platform.

Keep imports stdlib-only, Imprint's own included (``workspace_policy`` is), so
session reminders also work during dependency repair.
"""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# Set in a session Istaryo hosts (imprint/hosted/sessions.py MARKER): Istaryo records and learns its conversation
# itself, so the hooks of the client it runs (Claude Code, Codex) do not record it as a terminal session too.
HOSTED = 'IMPRINT_HOSTED_SESSION'
REMINDER = 'Istaryo Imprint memory is available. Search prior context before exploring; verify source files before making changes.'


def _cwd(payload):
    """The session's directory. Cursor's payloads name none, and its hooks
    run in their configuration folder, so its first workspace root stands for
    it (ADR 0236)."""
    cwd = payload.get('cwd')
    if isinstance(cwd, str) and cwd:
        return cwd
    roots = payload.get('workspace_roots')
    root = roots[0] if isinstance(roots, list) and roots else None
    return root if isinstance(root, str) and root else None


def is_grok(payload):
    """Whether Grok sent this payload (ADR 0446). Grok runs Claude Code's
    hooks beside its own, and its payloads carry Claude Code's fields, its own
    camelCase ones and no version; ``workspaceRoot`` is only Grok's."""
    return isinstance(payload, dict) and 'workspaceRoot' in payload and 'hookEventName' in payload


def _client_of(payload):
    """The client whose hook this is, as the client table names it, or None:
    Cursor and Grok say it in their payload, Codex and Claude Code by the
    folder that holds the transcript."""
    if 'cursor_version' in payload:
        return 'cursor'
    if is_grok(payload):
        return 'grok'
    transcript = str(payload.get('transcript_path') or '').replace('\\', '/')
    return 'codex' if '/.codex/' in transcript else 'claude-code' if '/.claude/' in transcript else None


def read_payload():
    """The hook's JSON payload, or None. Cursor on Windows puts UTF-8 byte
    order marks before it, one or two depending on the computer (ADR 0236)."""
    try:
        stream = getattr(sys.stdin, 'buffer', None)
        text = stream.read().decode('utf-8') if stream is not None else sys.stdin.read()
        return json.loads(text.lstrip('\ufeff'))
    except (ValueError, OSError):
        return None


ONCE_SECONDS = 60
ONCE_KEEP_SECONDS = 86400


@contextmanager
def _claims_locked(claims):
    """Hold the lock under which an event's claim is checked, taken and
    swept, so that no hook decides on a claim another is changing (ADR 0236).
    The lock file sits beside the claims folder, never swept with them."""
    with open(claims.parent / 'once.lock', 'a+b') as file:
        # A Windows byte-range lock also denies reading that byte to other
        # openers: check the size without reading, and lock byte 0.
        if os.fstat(file.fileno()).st_size == 0:
            file.write(b'0')
            file.flush()
        file.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)  # retries for 10 s, then OSError
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file, fcntl.LOCK_UN)


def _claim_event(claim, now):
    """Claim one occurrence of an event, holding ``_claims_locked``: False
    when a claim younger than ONCE_SECONDS is there (the other copy of this
    occurrence has it), else the claim is written now and this hook acts. An
    older claim belongs to an earlier occurrence and is renewed."""
    try:
        if now - claim.stat().st_mtime < ONCE_SECONDS:
            return False
    except FileNotFoundError:
        pass
    with open(claim, 'ab'):
        pass
    os.utime(claim, (now, now))
    return True


def _sweep_claims(claims, now):
    """Remove claims older than ONCE_KEEP_SECONDS, holding ``_claims_locked``."""
    for claim in claims.iterdir():
        try:
            if now - claim.stat().st_mtime > ONCE_KEEP_SECONDS:
                claim.unlink()
        except OSError:
            pass


def first_hook(payload, data_dir):
    """Whether this is the first of Imprint's hooks to answer this event of a
    Cursor or Grok turn. Both also run Claude Code's hooks, so where Claude
    Code is connected too Imprint's hook for an event can run twice; the first
    one acts and the other stays silent (ADRs 0236, 0446). The claim names
    the session, event and turn (Cursor's generation, Grok's prompt); one
    older than ONCE_SECONDS belongs to an earlier occurrence, so a resumed
    session is told again. Claims are checked, renewed and swept under one
    lock. Other clients' payloads, and anything that cannot be told apart,
    always act."""
    if not isinstance(payload, dict) or not ('cursor_version' in payload or is_grok(payload)):
        return True
    session = payload.get('session_id') or payload.get('conversation_id')
    event = payload.get('hook_event_name')
    if not (isinstance(session, str) and session and isinstance(event, str) and event):
        return True
    now = time.time()
    key = '\n'.join((session, event, str(payload.get('generation_id') or payload.get('promptId') or '')))
    claims = Path(data_dir) / '.sessions' / 'once'
    try:
        claims.mkdir(parents=True, exist_ok=True)
        with _claims_locked(claims):
            if not _claim_event(claims / hashlib.sha256(key.encode()).hexdigest(), now):
                return False
            if event.lower() == 'sessionstart':
                _sweep_claims(claims, now)
    except OSError:
        return True  # a second reminder is better than none
    return True


def pin_session(payload):
    """Run the Stop hook's steps in the workspace an MCP session in the
    payload's cwd uses (ADR 0072)."""
    from imprint import workspace_policy as policy
    if not os.environ.get('IMPRINT_WORKSPACE'):
        os.environ['IMPRINT_WORKSPACE'] = policy.resolve(_cwd(payload), session=True)['workspace']


def learn_later(transcript, *options, **variables):
    """Start the conversation's learner and return without waiting (ADR 0077).

    The learner is detached on purpose: it may wait behind other jobs for the
    queue lock, and clients stop a hook that outlives its timeout but not the
    processes it started. It inherits the session's workspace and paths, but
    not a Dispatched run's marker: stopping the run ends what carries it, and
    the learner is meant to outlive the session (ADR 0247), which it says to
    the keeper the session's client runs under (ADR 0501).

    It loads no code from the folder it starts in: in a session's folder that
    holds another version of Istaryo, that version learned, against this one's
    data (ADR 0450). ``variables`` are set in its environment, for a caller
    that is not the session's own hook (ADR 0478)."""
    project = Path(__file__).resolve().parent.parent
    detach = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
              if os.name == 'nt' else {'start_new_session': True})
    env = {key: value for key, value in os.environ.items() if key != 'IMPRINT_DISPATCH_RUN'} | {'IMPRINT_OUTLIVES_SESSION': '1'}
    subprocess.Popen([sys.executable, '-P', '-m', 'imprint.session_learn', *options, transcript], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**env, **variables, 'PYTHONPATH': str(project)},
                     cwd=project, **detach)


def remember_transcript(payload):
    """Record where the client keeps this conversation's transcript, for the
    Agents page's Live view (ADR 0233). One small write; it never fails the
    hook. A WSL client's path is kept as this runtime reads it.

    Cursor and Grok name no transcript when a session starts: the
    conversation is recorded then without one, so the record's time is the
    session's start, and its first stop names the path (ADRs 0262, 0446)."""
    try:
        session = payload.get('session_id') or payload.get('conversation_id')
        transcript = payload.get('transcript_path')
        client = _client_of(payload)
        if not (isinstance(session, str) and session
                and (client in ('cursor', 'grok') or isinstance(transcript, str) and transcript)):
            return
        transcript = transcript if isinstance(transcript, str) else ''
        from imprint import agent_activity
        from imprint.wsl_paths import native_path
        cwd = _cwd(payload)
        agent_activity.record_transcript(session, client, native_path(cwd) if cwd else None,
                                         native_path(transcript) if transcript else '')
        agent_activity.close()
    except Exception:  # noqa: BLE001 - the session's reminder matters more
        pass


def session_context(payload):
    """The session-start reminder, with the session's workspace or the
    question the agent should ask the user about it. A payload that names no
    directory says nothing about it, so neither does the hook."""
    from imprint import workspace_policy as policy
    if not _cwd(payload):
        return REMINDER
    try:
        resolution = policy.resolve(_cwd(payload), session=True)
    except (OSError, ValueError, sqlite3.Error) as error:
        return f"{REMINDER} Istaryo could not resolve this directory's workspace: {error}"
    from imprint.config_schema import full_mcp_tools
    told = policy.notice(resolution, workspace_tool=full_mcp_tools()) or (
        f"This session's Istaryo workspace is '{resolution['workspace']}' ({policy.describe(resolution)}).")
    board = ''
    try:  # The project's Board (ADRs 0211, 0212); it must never cost the session its reminder.
        from imprint import tasks_tool
        session = payload.get('session_id') or payload.get('conversation_id')
        board = tasks_tool.session_start(_cwd(payload), resolution['workspace'],
                                         session if isinstance(session, str) else None, resolution.get('project'),
                                         _client_of(payload))
    except Exception:
        board = ''
    return f'{REMINDER} {told}' + (f'\n\n{board}' if board else '')


def main():
    action, data_dir = sys.argv[1:3]
    project_dir = str(Path(__file__).resolve().parent.parent)
    os.environ['PYTHONPATH'] = project_dir
    os.environ['IMPRINT_DATA_DIR'] = data_dir
    payload = read_payload()  # A malformed hook payload must not prevent normal tool use.
    if action in {'session-start', 'pre-compact', 'cursor-pre-compact', 'stop'} and not first_hook(payload, data_dir):
        print('{}')  # Another of Imprint's hooks answers this event (ADR 0236).
        return 0
    if action in {'pre-compact', 'cursor-pre-compact'}:
        # Cursor reads user_message from preCompact (cursor-pre-compact is
        # what its hooks ran before ADR 0236); Claude Code shows systemMessage.
        cursor = action == 'cursor-pre-compact' or isinstance(payload, dict) and 'cursor_version' in payload
        key = 'user_message' if cursor else 'systemMessage'
        print(json.dumps({key: 'Save durable decisions and findings with Istaryo Imprint before compaction.'}))
        return 0
    hosted = bool(os.environ.get(HOSTED))
    if action in {'session-start', 'copilot-session-start'}:
        if isinstance(payload, dict) and not hosted:
            remember_transcript(payload)
        context = session_context(payload if isinstance(payload, dict) else {})
        # Claude Code and Codex read the context from hookSpecificOutput;
        # GitHub Copilot reads only a top-level additionalContext.
        if action == 'copilot-session-start':
            print(json.dumps({'additionalContext': context}))
        else:
            print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': context}}))
        return 0
    if not isinstance(payload, dict):
        return 0
    if action == 'permission-request':
        return permission_request(payload, data_dir)
    if action == 'cursor-approval':
        return cursor_approval(payload, data_dir)
    if action == 'codex-permission-request':
        return codex_permission_request(payload, data_dir)
    if action == 'opencode-idle':
        # Imprint's OpenCode plugin: {"session_id", "cwd"} when a session goes
        # idle. The learner exports the session from OpenCode's database
        # (ADR 0124); an id that is not OpenCode's is ignored.
        session_id = payload.get('session_id')
        if isinstance(session_id, str) and re.fullmatch(r'ses_[A-Za-z0-9]+', session_id):
            try:
                pin_session(payload)
            except (OSError, ValueError, sqlite3.Error) as error:
                print(f'Istaryo skipped this conversation: {error}', file=sys.stderr)
                return 0
            learn_later(session_id, '--opencode')
        return 0
    if action == 'stop':
        if hosted:  # its record is learned when the hosted session ends (ADR 0283)
            print('{}')
            return 0
        remember_transcript(payload)  # sessions that started before Imprint recorded transcripts
        if payload.get('stop_hook_active'):
            return 0
        transcript = payload.get('transcript_path')
        if transcript:
            try:
                pin_session(payload)
            except (OSError, ValueError, sqlite3.Error) as error:
                print(f'Istaryo skipped this conversation: {error}', file=sys.stderr)
                transcript = None
        if transcript:
            learn_later(transcript)
        print('{}')  # Valid Stop output for clients requiring a JSON object.
        return 0
    # Hash untrusted session identifiers instead of treating them as paths.
    # Cursor names its session conversation_id.
    key = payload.get('session_id') or payload.get('conversation_id') or 'default'
    session = hashlib.sha256(str(key).encode()).hexdigest()
    sentinel = Path(data_dir) / '.sessions' / session
    if action == 'post-search':
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.touch()
    elif action in {'pre-read', 'cursor-post-read'}:
        return read_reminder(action, payload, sentinel)
    return 0


def permission_request(payload, data_dir):
    """Claude Code's PermissionRequest (ADR 0249): offer the prompt to the
    dashboard and wait beside the terminal's own dialog. Prints a decision
    only when the person answered from the dashboard; otherwise nothing, and
    Claude Code goes on as it would without the hook. Dispatched runs, print
    mode and Cursor leave at once."""
    from imprint import permission_prompts
    if not permission_prompts.applies(payload):
        return 0
    try:
        decided = permission_prompts.wait(payload, data_dir)
    except Exception as error:  # noqa: BLE001 - the terminal's dialog still answers
        print(f'Istaryo could not offer this prompt to the dashboard: {error}', file=sys.stderr)
        return 0
    if decided is not None:
        print(json.dumps(decided))
    return 0


def cursor_approval(payload, data_dir):
    """Cursor CLI's beforeShellExecution and beforeMCPExecution (ADR 0277):
    for a call Cursor will ask about, offer it to the dashboard for a short
    wait before Cursor's own prompt. Prints a deny only when the person
    refused it there; otherwise nothing, and Cursor asks in its terminal.
    Dispatched runs, print mode, Run Everything and calls Cursor settles by
    itself leave at once."""
    from imprint import permission_prompts
    try:
        if not permission_prompts.cursor_applies(payload):
            return 0
        decided = permission_prompts.cursor_wait(payload, data_dir)
    except Exception as error:  # noqa: BLE001 - Cursor's own prompt still asks
        print(f'Istaryo could not offer this call to the dashboard: {error}', file=sys.stderr)
        return 0
    if decided is not None:
        print(json.dumps(decided))
    return 0


def codex_permission_request(payload, data_dir):
    """Codex's PermissionRequest (ADR 0515): Codex runs it before its own
    approval prompt and waits for it, so for a request in a terminal session
    the hook offers it to the dashboard for a short wait. Prints allow or
    deny only when the person answered there; otherwise nothing, and Codex
    asks in its terminal. Dispatched runs, exec mode, editor and app-server
    sessions and automatic review leave at once."""
    from imprint import permission_prompts
    try:
        if not permission_prompts.codex_applies(payload):
            return 0
        decided = permission_prompts.codex_wait(payload, data_dir)
    except Exception as error:  # noqa: BLE001 - Codex's own prompt still asks
        print(f'Istaryo could not offer this request to the dashboard: {error}', file=sys.stderr)
        return 0
    if decided is not None:
        print(json.dumps(decided))
    return 0


READ_REMINDER = ("Istaryo Imprint may already hold context for this: earlier decisions, findings and conversations. "
                 "Prefer searching it with Imprint's search tool before reading or grepping further; "
                 "if Imprint is unavailable, carry on.")


def read_reminder(action, payload, sentinel):
    """Remind a session that reads before searching Imprint, once; never
    refuse the read (ADR 0142). Claude Code shows the reminder beside the
    read's result; Cursor's permission hook can only allow or deny, so
    there it comes from a postToolUse hook instead."""
    reminded = sentinel.with_name(sentinel.name + '.reminded')
    if sentinel.exists():
        return 0
    cursor = action == 'cursor-post-read' or payload.get('hook_event_name') == 'preToolUse' or 'cursor_version' in payload
    if action == 'pre-read' and cursor:
        return 0
    try:
        reminded.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive: of two hooks answering one read (first_hook), one reminds.
        reminded.touch(exist_ok=False)
    except FileExistsError:
        return 0
    except OSError:
        pass
    if cursor:
        print(json.dumps({'additional_context': READ_REMINDER}))
    else:
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': READ_REMINDER}}))
    return 0


if __name__ == '__main__':
    # Run by path, Python puts imprint/ first on sys.path, where imprint/queue.py
    # would shadow the standard library's; import Imprint from its parent.
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
    sys.exit(main())
