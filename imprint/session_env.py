"""The session variables a client's MCP entry forwards to Imprint's server (ADR 0264).

Cursor CLI starts stdio MCP servers with a reduced environment, so Imprint's
Cursor entries forward ``IMPRINT_WORKSPACE`` and ``IMPRINT_DISPATCH_RUN``
from the session through ``${env:NAME}`` references. Cursor CLI 2026.11.22
leaves a reference to an unset variable as written: an interactive session's
server would see ``IMPRINT_WORKSPACE=${env:IMPRINT_WORKSPACE}``, an unknown
workspace, and ``IMPRINT_DISPATCH_RUN`` would mark it as a Dispatched
session. Such a value, or an empty one, means the variable is unset.
"""

from __future__ import annotations

import os
import re
from collections.abc import MutableMapping

FORWARDED = ('IMPRINT_WORKSPACE', 'IMPRINT_DISPATCH_RUN')
# ${env:NAME} or ${NAME}, the two forms Cursor expands in mcp.json.
_REFERENCE = re.compile(r'\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*\}')


def unexpanded(value: str) -> bool:
    """Whether ``value`` is empty or a client's reference it did not expand."""
    value = value.strip()
    return not value or bool(_REFERENCE.fullmatch(value))


def drop_unexpanded(environ: MutableMapping[str, str] = os.environ) -> list[str]:
    """Remove the forwarded variables that hold no value, so every reader and
    child process sees them unset; the names removed."""
    dropped = [name for name in FORWARDED if name in environ and unexpanded(environ[name])]
    for name in dropped:
        del environ[name]
    return dropped
