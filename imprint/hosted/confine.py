"""A hosted session's confinement: Cursor's own sandbox helper (ADR 0321).

In ACP mode Cursor ignores its sandbox (ADR 0278), so Imprint starts the
whole ``cursor-agent acp`` process under ``cursorsandbox``, the helper Cursor
ships beside its real binary (the one ADR 0247's probe runs). Everything the
agent starts inherits it: its worker-server, its language server, the shell
commands it runs and the MCP servers of ``~/.cursor/mcp.json``.

A confined session writes only in its project, ``/tmp``, ``~/.cursor`` and
Cursor's sign-in folder; inside ``~/.cursor`` the files that steer the
person's other, unconfined sessions stay read-only. Reads and the network
stay open. From WSL no Windows program starts, so Imprint's own server,
which on a Windows runtime is a Windows program, does not run inside, and
natively it could not write Imprint's data folder: a session started from a
Task, which needs Imprint's tools to claim it (ADR 0297), is not confined.

Each start checks the helper's preflight with the session's own policy.
The check verifies that it can create and remove a canary in the home folder
before asking the helper to deny that write and allow a marker in ``/tmp``.
If any check fails, the session runs as before and its notice says why
(the person's choice on T-2v0wr, 2026-12-02).
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

HELPER = 'cursorsandbox'
# In ~/.cursor, what Cursor or Imprint reads to decide what the person's other
# sessions run: held read-only. The helper protects only paths that exist.
LOCKED = ('mcp.json', 'hooks.json', 'rules', 'skills', 'agents', 'commands', 'imprint-wsl')
CONFINED_NOTICE = ("Confined: writes only in this project, /tmp and Cursor's folders; reads and the network are "
                   "open, and Imprint's tools do not run inside. Commands outside your allowlist ask you")
FORM_NOTICE = ("Confined where Cursor's sandbox runs: writes only in the project, /tmp and Cursor's folders. "
               "Commands outside your allowlist ask you")
TASK_REASON = "a session for a Task needs Imprint's tools, which do not run inside Cursor's sandbox"

# Run where the session runs, as ``sh -c CHECK <binary> <policy> <canary>``.
# 0: confined; 2: the helper cannot confine here (no Landlock, Seatbelt
# refused); 3: no helper beside the binary; 5: the canary was written;
# 6: the command inside did not run; 7: no temporary file could be made;
# 8: the canary could not be created and removed outside the helper.
# The helper deletes each policy file once it has read it.
CHECK = ('helper="$(dirname "$(readlink -f "$0")")/cursorsandbox"; [ -x "$helper" ] || exit 3; '
         'p=$(mktemp) || exit 7; printf %s "$1" > "$p"; '
         '"$helper" --policy "$p" --preflight-only -- /bin/sh -c : >/dev/null; code=$?; rm -f "$p"; '
         '[ "$code" = 0 ] || exit 2; '
         '(set -C; echo canary > "$2") 2>/dev/null && rm -f "$2" || exit 8; '
         'p=$(mktemp) && ok=$(mktemp /tmp/imprint-hosted-ok.XXXXXX) || exit 7; rm -f "$ok"; '
         'printf %s "$1" > "$p"; '
         '"$helper" --policy "$p" -- /bin/sh -c \'(set -C; echo canary > "$2") 2>/dev/null; echo ok > "$1"\' sh "$ok" "$2"; '
         'rm -f "$p"; '
         'if [ -e "$2" ]; then rm -f "$2" "$ok"; exit 5; fi; '
         '[ -s "$ok" ] || exit 6; rm -f "$ok"')
# Run as ``sh -c LAUNCH <binary> <policy> <argv…>``: the checked command line
# under the helper beside the binary, with a fresh policy file.
LAUNCH = ('helper="$(dirname "$(readlink -f "$0")")/cursorsandbox"; '
          'p=$(mktemp) && printf %s "$1" > "$p" && shift && exec "$helper" --policy "$p" -- "$@"')

REASONS = {
    2: "Cursor's sandbox cannot run here (on Linux it needs Landlock; on macOS, Seatbelt)",
    3: "Cursor's sandbox helper, cursorsandbox, is not beside its binary",
    5: "Cursor's sandbox let a test write outside the project through",
    6: "Cursor's sandbox did not run its test command",
    7: 'no temporary file could be made for its policy',
    8: 'the sandbox test path could not be created and removed before confinement',
}


@dataclass(frozen=True)
class Confinement:
    confined: bool
    reason: str | None = None    # why not, when not
    policy: str | None = None    # the helper's policy, as JSON, when confined

    def notice(self) -> str:
        if self.confined:
            return CONFINED_NOTICE
        return f'No sandbox ({self.reason}): commands outside your allowlist ask you'

    def wrap(self, argv: list[str]) -> list[str]:
        """``argv`` (already checked, its binary first) under the helper
        beside that binary; ``argv`` as it is when not confined."""
        if not self.confined:
            return list(argv)
        return ['sh', '-c', LAUNCH, argv[0], self.policy, *argv]

    def as_meta(self) -> dict:
        return {'confined': self.confined, 'reason': self.reason}


def unconfined(reason: str) -> Confinement:
    return Confinement(False, reason)


def policy(cwd: str, home: str, sign_in: str) -> str:
    """The helper's policy for a session in ``cwd``: writes in it, in /tmp,
    ``~/.cursor`` and Cursor's sign-in folder, with ``LOCKED`` read-only
    inside ``~/.cursor``; reads and the network open. The helper takes
    read-only paths as ``{root: [paths under it]}`` (observed, 2026-12-02)."""
    cursor = f'{home.rstrip("/")}/.cursor'
    return json.dumps({'sandbox': {
        'type': 'workspace_readwrite', 'cwd': cwd, 'networkAccess': True,
        'additionalReadwritePaths': [cursor, sign_in],
        'additionalReadonlyPaths': {cursor: list(LOCKED)},
    }}, separators=(',', ':'))


def _sign_in(home: str, distro: str | None) -> str:
    """Cursor's sign-in folder: ``$XDG_CONFIG_HOME/cursor``, else ``~/.config/cursor``."""
    xdg = '' if distro else os.environ.get('XDG_CONFIG_HOME', '').strip()
    return f'{xdg.rstrip("/")}/cursor' if xdg else f'{home.rstrip("/")}/.config/cursor'


def _home(distro: str | None) -> str:
    if distro:
        from ..dispatch import wsl
        return wsl.home(distro)
    return str(Path.home())


def check(binary: str, cwd: str, distro: str | None, call=None) -> Confinement:
    """Whether a session of ``binary`` in ``cwd`` (as the client sees it) can
    run confined at its place: its policy when it can, the reason when not."""
    if call is None:
        from ..dispatch import clients as dispatch_clients
        call = dispatch_clients._call
    try:
        home = _home(distro)
    except Exception as error:  # noqa: BLE001 - without the home folder there is no policy to check
        return unconfined(f'its home folder could not be found: {error}')
    if not home or not home.startswith('/'):
        return unconfined('its home folder could not be found')
    text = policy(cwd, home, _sign_in(home, distro))
    canary = f'{home.rstrip("/")}/.imprint-hosted-canary-{secrets.token_hex(6)}'
    try:
        code, output = call(['sh', '-c', CHECK, binary, text, canary], distro)
    except (OSError, RuntimeError, ValueError) as error:
        return unconfined(f"Cursor's sandbox could not be checked: {error}")
    if code == 0:
        return Confinement(True, None, text)
    detail = ' '.join(str(output).split())[:200]
    reason = REASONS.get(code, f"Cursor's sandbox check failed (exit {code})")
    if detail and code not in (3, 5, 7):   # what the helper said, where it said something
        reason = f'{reason}: {detail}'
    return unconfined(reason)
