"""Per-launch secret for routes that act for the person (ADR 0320).

The dashboard API already refuses remote peers and foreign Origins
(``reject_remote_origin``). A loopback request with no Origin still reaches
every handler, so an agent that can ``curl`` 127.0.0.1 could answer its own
prompts, start a hosted session or switch the Dispatcher. These routes require
the per-launch secret that only the desktop app or ``imprint ui open`` holds and
hands to the page out-of-band (URL fragment); no HTTP route issues it.
Read-only routes stay open.
"""
from __future__ import annotations

import hmac
import os
import re
import secrets
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

HEADER = "X-Imprint-Dashboard"
ENV = "IMPRINT_DASHBOARD_SECRET"
# Path to a one-shot 0600 file that holds the secret (ADR 0320 / T-qr0ww). The
# path may appear in argv or the environment; the secret itself must not.
FILE_ENV = "IMPRINT_DASHBOARD_SECRET_FILE"
FRAGMENT = "dashboard"

# Person-acting writes named by T-ew8n2 / ADR 0320 and ADR 0344. Path is matched after the
# query string is stripped; hosted session ids and prompt ids are opaque.
# Remote ``message`` and ``stop`` mirror hosted send and Dispatcher stop on a
# paired device (live_link._act), so they take the same gate as the local routes.
_WRITES = ("POST", "PUT", "PATCH", "DELETE")
_PERSON_ACTIONS = (
    ("POST", re.compile(r"^/api/agents/prompts/[^/]+/answer$")),
    ("POST", re.compile(r"^/api/agents/remote/[^/]+/[^/]+/actions/(answer|message|stop)$")),
    ("POST", re.compile(r"^/api/agents/hosted$")),
    ("POST", re.compile(r"^/api/agents/hosted/[^/]+/(messages|cancel|stop|reopen)$")),
    # The person's message to a running session on this device (ADR 0245).
    ("POST", re.compile(r"^/api/agents/[^/]+/messages$")),
    ("POST", re.compile(r"^/api/agents/remote-control$")),
    # Controllers (ADR 0510): only the person lists, pairs, changes and
    # revokes one, and a pairing's state shows the code to compare.
    (_WRITES, re.compile(r"^/api/remote(/.*)?$")),
    ("GET", re.compile(r"^/api/remote/(controllers|pairings/[^/]+)$")),
    # ADR 0344 adds what else acts for the person: every Board write, which the
    # API makes as the person (the Dispatcher's switch and Ready for pickup
    # among them); the person's core memories, Organize decisions and skills;
    # pairing and sync; settings, but for the desktop app's own ``desktop.*``
    # keys it writes from the tray; and updates. ADR 0367 adds the export the
    # dashboard downloads, which hands over the whole workspace.
    (_WRITES, re.compile(r"^/api/tasks(/.*)?$")),
    ("POST", re.compile(r"^/api/core(/[^/]+/resolve)?$")),
    ("PATCH", re.compile(r"^/api/core/[^/]+$")),
    ("POST", re.compile(r"^/api/organize/(decide|undo|reopen)$")),
    ("POST", re.compile(r"^/api/skills(/adopt|/[^/]+/(fork|reset))?$")),
    ("PATCH", re.compile(r"^/api/skills/[^/]+$")),
    ("POST", re.compile(r"^/api/sync/(serve|receive|approve|cancel|import|import/upload|export|export/download)$")),
    ("POST", re.compile(r"^/api/sync/peers/[^/]+$")),
    (("PUT", "DELETE"), re.compile(r"^/api/config/(?!desktop\.).+$")),
    ("PUT", re.compile(r"^/api/settings/simple/.+$")),
    # Model connections: a change names where questions go, and the test sends a saved key.
    (_WRITES, re.compile(r"^/api/connections(/.*)?$")),
    ("POST", re.compile(r"^/api/update$")),
    # ADR 0386: approving or declining an agent's request to approve a project
    # folder for a workspace, and adding, removing or restoring a workspace's
    # roots, which ADR 0344 had left open while agents approved them through MCP.
    (_WRITES, re.compile(r"^/api/workspace/requests(/.*)?$")),
    ("POST", re.compile(r"^/api/workspace/roots$")),
    # ADR 0407: what the person does to Artifacts (delete, Keep, restore,
    # rename, describe, tag, pin, move); agents change them through MCP.
    ("POST", re.compile(r"^/api/artifacts/.+$")),
    # The person's Notes: only they change them, and reading needs the secret
    # too, since a Note holds their exact words. Agents read the redacted copy.
    (("GET", "HEAD", *_WRITES), re.compile(r"^/api/notes(/.*)?$")),
)


# Queued commands that act for the person (POST /api/commands/<command>): any
# other settings command than reading them, any sync command but writing an
# export, the dashboard's wipe, migrate, workspace and WSL dialogs, and
# connecting or disconnecting clients. The jobs the CLI queues itself when the
# lock is busy (cmd/queuelock.go: ingest, refresh, learn, retag, ...) carry no
# secret and act on nothing only the person decides.
_PERSON_COMMANDS = frozenset({"wipe", "migrate", "workspace", "wsl", "connect", "disconnect"})


def command_acts_for_person(command: str, args: list[str]) -> bool:
    """Whether the queued ``command`` with its effective ``args`` acts for the person."""
    if command in _PERSON_COMMANDS:
        return True
    if command == "config":
        return bool(args) and args[0] not in ("get", "list")
    if command == "sync":
        return not args or args[0] != "export"
    return False


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def write_secret_file(directory: str | Path, secret: str) -> Path:
    """Write ``secret`` to a new 0600 file under ``directory`` and return its path.

    The launcher passes only this path to the child; the child deletes the file
    after reading (ADR 0320 / T-qr0ww).
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='dashboard-secret.', dir=directory)
    path = Path(name)
    try:
        os.write(fd, secret.encode('utf-8'))
        if os.name != 'nt':  # Windows: mkstemp already restricts the file to this user
            os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    return path


def consume_launch_secret() -> str:
    """Take the launcher secret from a one-shot file or the environment, or mint one.

    Prefer ``IMPRINT_DASHBOARD_SECRET_FILE`` (deleted after read). The plain
    ``IMPRINT_DASHBOARD_SECRET`` env remains for containers that intentionally
    pin a secret across restarts ([docker.md](../docs/docker.md)).
    """
    path = os.environ.pop(FILE_ENV, "").strip()
    if path:
        try:
            got = Path(path).read_text(encoding='utf-8').strip()
        except OSError:
            got = ""
        try:
            os.unlink(path)
        except OSError:
            pass
        # Drop a legacy env secret too so a launcher that set both leaves neither.
        os.environ.pop(ENV, None)
        if got:
            return got
    got = os.environ.pop(ENV, "").strip()
    return got or new_secret()


def open_url(base: str, secret: str) -> str:
    """``base`` with the secret in the fragment (never sent on HTTP requests)."""
    parts = urlparse(base)
    params = parse_qs(parts.fragment, keep_blank_values=True)
    params[FRAGMENT] = [secret]
    flat = [(key, value) for key, values in params.items() for value in values]
    return urlunparse(parts._replace(fragment=urlencode(flat)))


def secret_from_fragment(fragment: str) -> str | None:
    """The secret carried in a location hash, or None."""
    raw = fragment[1:] if fragment.startswith("#") else fragment
    if not raw:
        return None
    values = parse_qs(raw).get(FRAGMENT) or []
    got = values[0] if values else ""
    return got or None


def person_action(method: str, path: str) -> bool:
    path = path.split("?", 1)[0]
    return any((method == want if isinstance(want, str) else method in want) and pattern.fullmatch(path)
               for want, pattern in _PERSON_ACTIONS)


def authorized(headers, secret: str) -> bool:
    got = headers.get(HEADER) or headers.get(HEADER.lower())
    return bool(got and secret and hmac.compare_digest(got, secret))
