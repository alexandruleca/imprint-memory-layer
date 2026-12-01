"""Per-launch secret for routes that act for the person (ADR 0305).

The dashboard API already refuses remote peers and foreign Origins
(``reject_remote_origin``). A loopback request with no Origin still reaches
every handler, so an agent that can ``curl`` 127.0.0.1 could answer its own
prompts, start a hosted session or switch the Dispatcher. These routes require
the per-launch secret the dashboard UI receives from ``POST /api/ui/dashboard``
when its Origin is a local dashboard origin (browsers send Origin on POST, not
on same-origin GET); read-only routes stay open.
"""
from __future__ import annotations

import hmac
import re
import secrets

HEADER = "X-Imprint-Dashboard"

# Person-acting writes named by T-ew8n2 / ADR 0305. Path is matched after the
# query string is stripped; hosted session ids and prompt ids are opaque.
# Remote ``message`` and ``stop`` mirror hosted send and Dispatcher stop on a
# paired device (live_link._act), so they take the same gate as the local routes.
_PERSON_ACTIONS = (
    ("PUT", re.compile(r"^/api/tasks/dispatch$")),
    ("POST", re.compile(r"^/api/tasks/dispatch/[^/]+/stop$")),
    ("POST", re.compile(r"^/api/tasks/[^/]+/(pickup|dispatch)$")),
    ("POST", re.compile(r"^/api/agents/prompts/[^/]+/answer$")),
    ("POST", re.compile(r"^/api/agents/remote/[^/]+/[^/]+/actions/(answer|message|stop)$")),
    ("POST", re.compile(r"^/api/agents/hosted$")),
    ("POST", re.compile(r"^/api/agents/hosted/[^/]+/(messages|cancel|stop|reopen)$")),
)


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def person_action(method: str, path: str) -> bool:
    path = path.split("?", 1)[0]
    return any(method == want and pattern.fullmatch(path) for want, pattern in _PERSON_ACTIONS)


def authorized(headers, secret: str) -> bool:
    got = headers.get(HEADER) or headers.get(HEADER.lower())
    return bool(got and secret and hmac.compare_digest(got, secret))
