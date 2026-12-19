"""Stdlib launcher for WSL clients using a Windows-installed Istaryo.

Invoked by an executable shell script installed inside the chosen WSL profile.
No network listener, Linux Python installation or second memory store is used.
"""
import argparse
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys

# Absolute script execution works before PYTHONPATH is established. Remove the
# script directory: imprint/queue.py must never shadow Python's stdlib queue.
_script_dir = str(Path(__file__).resolve().parent)
_project_dir = str(Path(__file__).resolve().parent.parent)
sys.path[:] = [_project_dir] + [entry for entry in sys.path if entry not in {_script_dir, _project_dir}]
from imprint.wsl_paths import linux_to_windows


def cli_arguments(arguments, distribution, mounts=''):
    """Translate filesystem operands, leaving logical source keys/content alone."""
    result = list(arguments)
    indexes = []
    if result and (result[0] in {'ingest', 'refresh'} or
                   result[0] == 'purge' and '--source' not in result or
                   result[:2] == ['workspace', 'roots']):
        indexes = range(1, len(result))
    elif result[:2] == ['workspace', 'map']:
        indexes = [3] if len(result) > 3 else []
    elif result[:2] == ['config', 'set'] and len(result) > 3 and result[2] in {'chat.model_path', 'chat.local_model', 'tagger.local.model_path'}:
        indexes = [3]
    elif result and result[0] == 'learn':
        indexes = [i + 1 for i, arg in enumerate(result[:-1]) if arg == '--path']
    for index in indexes:
        if result[index].startswith('/'):
            result[index] = linux_to_windows(result[index], distribution, mounts)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('--distribution', required=True)
    parser.add_argument('--cwd', required=True)
    parser.add_argument('--home', required=True)
    parser.add_argument('--cli', default=str(Path(__file__).resolve().parent.parent / 'bin' / 'imprint.exe'))
    parser.add_argument('--mounts', default='')
    # OpenCode's data directory inside the distribution (probe's OpenCodeData),
    # so idle learn opens the same store istaryo learn uses (ADR 0447).
    parser.add_argument('--opencode-data', default='')
    # Claude Code's conversation id, or that of a Dispatched OpenCode session, when there is one (ADRs 0210, 0455).
    parser.add_argument('--client-session', default='')
    # The launcher's own process in the distribution, whose ancestors hold
    # the client's command line (Cursor's flags, ADR 0277).
    parser.add_argument('--client-pid', default='')
    # The process that started the launcher: the client, which its hooks look
    # for among their ancestors (ADR 0475).
    parser.add_argument('--client-parent', default='')
    parser.add_argument('action', choices=['mcp', 'hook', 'cli', 'probe'])
    parser.add_argument('args', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    project = str(Path(__file__).resolve().parent.parent)
    cwd = linux_to_windows(args.cwd, args.distribution, args.mounts)
    if not args.cwd.startswith('/') or not args.home.startswith('/'):
        parser.error('WSL working directory and home must be absolute Linux paths')
    if args.opencode_data and not args.opencode_data.startswith('/'):
        parser.error('WSL OpenCode data directory must be an absolute Linux path')
    if sys.platform != 'win32':
        parser.error('This bridge must run with the Windows Istaryo interpreter')
    os.environ.update(PYTHONPATH=project, IMPRINT_DATA_DIR=args.data_dir,
                      IMPRINT_WSL_DISTRO=args.distribution, IMPRINT_WSL_CWD=args.cwd,
                      IMPRINT_WSL_HOME=args.home, IMPRINT_WSL_PYTHON=sys.executable,
                      IMPRINT_WSL_MOUNTS=args.mounts)
    if args.opencode_data:
        os.environ['IMPRINT_OPENCODE_DATA'] = args.opencode_data
    if re.fullmatch(r'[A-Za-z0-9._-]{1,128}', args.client_session):
        os.environ['IMPRINT_CLIENT_SESSION'] = args.client_session
    if re.fullmatch(r'[0-9]{1,10}', args.client_pid):
        try:  # the distribution's /proc, read from Windows
            os.environ['IMPRINT_CLIENT_PROC'] = linux_to_windows('/proc', args.distribution, args.mounts)
            os.environ['IMPRINT_CLIENT_PID'] = args.client_pid
        except ValueError:
            pass
    if re.fullmatch(r'[0-9]{1,10}', args.client_parent):
        os.environ['IMPRINT_CLIENT_PARENT'] = args.client_parent
    os.chdir(cwd)
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    if args.action == 'probe':
        print(json.dumps({'runtime': sys.platform, 'data_dir': args.data_dir,
                          'working_directory': os.getcwd(), 'client_working_directory': args.cwd}))
        return 0
    if args.action == 'mcp':
        runpy.run_module('imprint', run_name='__main__')
        return 0
    if args.action == 'cli':
        supported = ['status', 'doctor', 'ingest', 'refresh', 'learn', 'ingest-url', 'refresh-urls',
                     'retag', 'purge', 'workspace', 'config', 'device']
        if not args.args or args.args[0] not in supported:
            # People type these at the WSL imprint command, so no bridge usage.
            print('In WSL, istaryo runs: ' + ', '.join(supported) + '.\n'
                  'Run setup, installation, updates and desktop commands with Windows Istaryo.', file=sys.stderr)
            return 2
        # CLI commands accept filesystem paths as individual arguments. Never
        # interpolate a command string or alter URLs, flags or relative keys.
        translated = cli_arguments(args.args, args.distribution, args.mounts)
        return subprocess.call([args.cli, *translated])
    allowed = {'session-start', 'copilot-session-start', 'stop', 'pre-compact', 'post-search', 'pre-read',
               'cursor-post-read', 'permission-request', 'cursor-approval', 'codex-permission-request', 'opencode-idle'}
    if len(args.args) != 1 or args.args[0] not in allowed:
        parser.error('Unknown bridge hook')
    from imprint.hook_entry import read_payload
    payload = read_payload()
    if not isinstance(payload, dict):
        payload = {}
    # Only filesystem metadata is translated. Transcript messages themselves
    # remain unchanged, and policy checks translate their recorded cwd values.
    for key in ('cwd', 'transcript_path'):
        if isinstance(payload.get(key), str):
            payload[key] = linux_to_windows(payload[key], args.distribution, args.mounts)
    if isinstance(payload.get('workspace_roots'), list):  # Cursor's, in place of a cwd (ADR 0236)
        roots = []
        for root in payload['workspace_roots']:
            try:
                roots.append(linux_to_windows(root, args.distribution, args.mounts))
            except ValueError:
                pass  # no Windows representation: it cannot stand for the session's directory
        payload['workspace_roots'] = roots
    if args.args[0] == 'stop' and payload.get('transcript_path'):
        # All Stop consumers must share the same scope check, including the
        # extraction/summarization modules that do not inspect roots themselves.
        # The check and the hook use the session's workspace (ADR 0072).
        from imprint.hook_entry import pin_session
        from imprint.workspace_policy import transcript_allowed
        try:
            pin_session(payload)
            approved = transcript_allowed(payload['transcript_path'])
        except (OSError, ValueError):
            approved = False
        if not approved:
            payload.pop('transcript_path', None)
            print('Istaryo skipped a conversation that belongs to another workspace or records no working directory.', file=sys.stderr)
    sys.stdin = io.StringIO(json.dumps(payload))
    sys.argv = ['hook_entry.py', args.args[0], args.data_dir]
    from imprint.hook_entry import main as hook_main
    return hook_main()


if __name__ == '__main__':
    sys.exit(main())
