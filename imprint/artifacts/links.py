"""Public links (ADR 0412): the person shares one Version for a limited
time through an independent viewer or an explicitly trusted relay.

A link has a synced ``shared`` or ``shared_external`` event (the person's, with the
link's key and proof), ``unshared`` (the person's revocation, or Imprint's
note that it expired) and ``share_views`` (each answering device's count).
The fold (``state.py``) lists them without the key and proof; only
``addresses`` and ``secrets_of`` read those, for the person and for the
device that answers.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import logging
import re
import threading
import time
import urllib.request

from .. import config, public_link
from ..tasks.actors import SYSTEM, USER, _actor
from .bundle import b64, link_id, new_secrets
from .state import version_of
from .store import append, artifact_ref, events, has_file, project, reading, \
    remove_unneeded, state_of, states, uid_of, workspace_name, writing

log = logging.getLogger(__name__)
# The share connections' own logger, never at DEBUG: there websockets logs
# every request header, the share token's Authorization among them.
SOCKET_LOG = logging.getLogger('imprint.artifacts.share_socket')
SOCKET_LOG.setLevel(logging.INFO)

DEFAULT_HOURS = 24
MAX_HOURS = 7 * 24
# How long a relay's answer to whether it serves Public links is trusted.
HOST_TTL = 600.0
# How soon a relay that did not answer is asked again.
HOST_RETRY = 30.0
# How long after a link ends its device still answers it, with 410, so a
# visitor learns it ended rather than that its device is offline.
ENDED_ANSWERED = 86400.0
HEALTH_TIMEOUT = 5.0
# Cloudflare's Browser Integrity Check, on by default, refuses Python-urllib's
# own User-Agent with 403 (error 1010) before the request reaches the relay.
HEALTH_USER_AGENT = 'imprint/1.0'

# A share host as a relay reports it and a link event carries it: a
# lower-case DNS name of at least two labels, or localhost for a relay on
# this computer, with an optional port. Sync refuses any other form, so a
# link is only ever made for a host every device takes (ADR 0412).
SHARE_HOST = re.compile(r'(?=[^:]{1,253}(?::|$))(?:localhost|[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
                        r'(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)'
                        r'(?::(?:6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[1-9][0-9]{0,3}))?')

_hosts: dict[str, tuple[float, str | None, str, str, dict]] = {}  # each relay's last answer, with its access
_failed: dict[str, tuple[float, str]] = {}  # when each relay last did not answer, and why
# Each relay's last answer to this device's share token (ADR 0413): the
# token's SHA-256, never the token, and whether the relay took it.
_verdicts: dict[str, tuple[bytes, bool]] = {}
_hosts_lock = threading.Lock()


# Why Share is unavailable, shown as plain text by the dashboard's Share.
def token_missing(host: str) -> str:
    return (f"Your relay {host} shares Public links only for people its operator gave a share token: ask them "
            f"for one, then set a share token for {host} in Settings, Public links, or with "
            f"istaryo config set share.token {host}/<token>")


def token_refused(host: str) -> str:
    return (f"Your relay {host} refused this device's share token: ask its operator for a current one, then set "
            f"it in Settings, Public links, or with istaryo config set share.token {host}/<token>")


def token_unprotected(host: str) -> str:
    return (f"This device reaches your relay {host} without TLS, so it does not send it your share token: "
            f"pair through wss://{host}")


class Unavailable(RuntimeError):
    """No relay this device syncs through serves Public links."""


def _person(actor: dict | None) -> dict:
    actor = _actor(actor)
    if actor['kind'] != 'user':
        raise PermissionError('Only the person shares a Version, from the dashboard')
    return actor


# ── The relay ──

def _relays(workspace: str) -> list:
    """The relays (``sync_ws.Relay``) this device syncs the workspace
    through, in the order its pairs were made."""
    from .. import sync_pairs, sync_ws
    found: list = []
    for pair in sync_pairs.pairs():
        if pair.get('workspace') != workspace or pair.get('enabled') is False:
            continue
        try:
            relay = sync_ws.parse_relay(pair.get('relay'))
        except ValueError:
            continue
        if relay not in found:
            found.append(relay)
    return found


def health_url(relay) -> str:
    return f'{"https" if relay.scheme == "wss" else "http"}://{relay.host}/health'


def _asked(url: str) -> tuple[str | None, str, bool, str, dict]:
    """The share host a relay reports, or None and why not, whether the
    relay answered at all, and who may share through it: ``token`` when only
    holders of its operator's tokens may (ADR 0413), else ``open``."""
    try:
        request = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': HEALTH_USER_AGENT})
        with urllib.request.urlopen(request, timeout=HEALTH_TIMEOUT) as response:  # noqa: S310 - a relay the person paired through
            body = json.loads(response.read(64 * 1024))
    except (OSError, ValueError, http.client.HTTPException) as error:
        return None, f'Your relay did not answer ({error})', False, 'open', {}
    host = body.get('public_links') if isinstance(body, dict) else None
    if isinstance(body, dict) and body.get('public_links_api_version') == 2:
        host = body.get('public_links_scope', host)
    # A relay built before ADR 0413 reports no access and takes every device.
    access = 'token' if isinstance(body, dict) and body.get('public_links_access') == 'token' else 'open'
    if isinstance(host, str) and host:
        host = host.lower()
        if SHARE_HOST.fullmatch(host):
            caps = {k: body[k] for k in ('public_links_api_version', 'public_links_viewer_hosts',
                                         'public_links_embedded_viewer') if k in body}
            return host, '', True, access, caps
        return None, f"Your relay reports the share host {host[:80]!r}, which is not a host name", True, access, {}
    return None, "Your relay does not serve Public links: its operator starts it with --public-links <share host>", True, access, {}


def share_url(relay) -> str:
    """Where a device's share provider connects to the relay."""
    return f'{relay.scheme}://{relay.host}/_share'


def share_headers(token: str) -> dict[str, str]:
    """The headers of a share connection: a share token, when there is one
    for the relay (``token_for``). Never an Origin: the relay refuses web
    pages."""
    return {'Authorization': f'Bearer {token}'} if token else {}


def _setting() -> tuple[str, str] | None:
    """The person's share token as (relay host, token): ``share.token`` is
    ``<relay host>/<token>``, bound to the relay whose operator issued it. A
    token set for a host the default relay moved from is the default
    relay's now, as pairings saved with that host are (``sync_ws.current_host``)."""
    from .. import sync_ws
    host, _, token = config.share_token().rpartition('/')
    return (sync_ws.current_host(host.lower()), token) if host and token else None


def _protected(relay) -> bool:
    """Whether a token can travel to the relay: over TLS, or to a relay on
    this computer, named as links name one (``address``)."""
    if relay.scheme == 'wss':
        return True
    name = relay.host.lower().rsplit(':', 1)[0] if relay.host.count(':') == 1 else relay.host.lower()
    return name == 'localhost' or name.endswith('.localhost')


def forget_relay(relay) -> None:
    """Ask the relay what it serves at the next look, sooner than HOST_TTL."""
    with _hosts_lock:
        _hosts.pop(health_url(relay), None)


def _access(relay) -> str | None:
    with _hosts_lock:
        cached = _hosts.get(health_url(relay))
    return cached[3] if cached is not None else None


def token_for(relay, access: str | None = None) -> str:
    """The share token to present to a relay, or '': only to the relay it
    was issued for, only protected (``_protected``) and only when the
    relay's /health asks for one (ADR 0413). Any other relay the person
    syncs through is untrusted (ADR 0018) and must not collect it."""
    if (access if access is not None else _access(relay)) != 'token' or not _protected(relay):
        return ''
    setting = _setting()
    if setting is None or setting[0] != relay.host.lower():
        return ''
    return setting[1]


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def token_verdict(relay, token: str, accepted: bool) -> None:
    """Record whether the relay took this device's share token, as a share
    connection or a check found it."""
    if not token:
        return
    with _hosts_lock:
        _verdicts[health_url(relay)] = (_digest(token), accepted)


def _verdict(relay, token: str) -> bool | None:
    with _hosts_lock:
        kept = _verdicts.get(health_url(relay))
    if kept is None or not hmac.compare_digest(kept[0], _digest(token)):
        return None  # never asked, or asked about another token
    return kept[1]


def _check_token(relay, token: str) -> bool | None:
    """Ask the relay whether it takes the token: a share connection that
    closes as soon as it opens. None when the relay could not be asked."""
    from websockets.exceptions import InvalidStatus, WebSocketException
    from websockets.sync.client import connect
    try:
        with connect(share_url(relay), additional_headers=share_headers(token), open_timeout=HEALTH_TIMEOUT,
                     close_timeout=2, compression=None, max_size=64 * 1024, logger=SOCKET_LOG):
            pass
    except InvalidStatus as error:
        if error.response.status_code == 401:
            return False
        log.info('Could not check the share token with %s: HTTP %s', relay, error.response.status_code)
        return None
    except (OSError, TimeoutError, WebSocketException) as error:
        log.info('Could not check the share token with %s: %s', relay, error)
        return None
    return True


def _token_problem(relay, access: str, *, check: bool, fresh: bool) -> tuple[bool, str]:
    """Why this device cannot share through a relay that serves Public
    links, or '': a relay that asks for a token has none for it from this
    device, is not reached protected, or refused the token; with whether it
    refused it. ``check`` asks the relay about a token it has not answered
    for yet, or again when ``fresh``."""
    if access != 'token':
        return False, ''
    token = token_for(relay, access)
    if not token:
        setting = _setting()
        if setting is not None and setting[0] == relay.host.lower() and not _protected(relay):
            return False, token_unprotected(relay.host)
        return False, token_missing(relay.host)
    verdict = _verdict(relay, token)
    if check and (verdict is None or fresh):
        checked = _check_token(relay, token)
        if checked is not None:
            token_verdict(relay, token, checked)
            verdict = checked
    return (True, token_refused(relay.host)) if verdict is False else (False, '')


def share_relay(workspace: str | None = None, *, fresh: bool = False,
                answering: bool = False, pinned: str | None = None, viewer: str | None = None) -> tuple[object | None, str | None, str]:
    """The first relay this device syncs the workspace through that serves
    Public links to it, and its share host, or (None, None, why there is
    none). A relay that asks for a share token serves this device only with
    one it took (ADR 0413).

    ``answering`` is the share provider asking which relay to answer
    through: it falls back to a relay that refused the token, so that its
    connections, spaced out, notice when the operator lists the token again;
    and it leaves checking the token to those connections."""
    ws = workspace_name(workspace)
    relays = _relays(ws)
    if not relays:
        return None, None, 'Public links go through the relay your devices sync with; pair a device first'
    reason = ''
    refused = None
    now = time.monotonic()
    for relay in relays:
        url = health_url(relay)
        if pinned:
            try:
                if public_link.origin(url.removesuffix('/health')) != pinned:
                    continue
            except ValueError:
                continue
        with _hosts_lock:
            cached, failed = _hosts.get(url), _failed.get(url)
        due = cached is None or now - cached[0] > HOST_TTL
        if fresh or (due and (failed is None or now - failed[0] > HOST_RETRY)):
            host, why, answered, access, caps = _asked(url)
            with _hosts_lock:
                if answered:
                    cached = _hosts[url] = (now, host, why, access, caps)
                    _failed.pop(url, None)
                else:
                    failed = _failed[url] = (now, why)
        # A relay that does not answer now keeps what it last said: a moment
        # offline must not withdraw every link it serves (ADR 0412).
        if cached is not None and cached[1]:
            refusal, why = _token_problem(relay, cached[3], check=not answering, fresh=fresh)
            caps = cached[4]
            if viewer:
                allowed = caps.get('public_links_viewer_hosts')
                try:
                    public_link.origin(url.removesuffix('/health'))
                    if caps.get('public_links_api_version') != 2:
                        raise ValueError('Please upgrade your relay to Public links API v2 or explicitly trust '
                                         'its embedded viewer in Settings, Public links.')
                    if allowed is not None and (not isinstance(allowed, list) or viewer not in allowed):
                        raise ValueError('This relay does not allow your chosen viewer host.')
                except ValueError as error:
                    reason = reason or why or str(error)
                    continue
            elif not answering and caps.get('public_links_embedded_viewer') is False:
                reason = reason or 'This relay requires an external viewer.'
                continue
            if not why:
                return relay, cached[1], ''
            if refusal and refused is None:
                refused = (relay, cached[1])
            reason = reason or why
            continue
        reason = reason or (cached[2] if cached is not None else failed[1] if failed is not None else '')
    if answering and refused is not None:
        return refused[0], refused[1], ''
    return None, None, reason


def share_host(workspace: str | None = None, *, fresh: bool = False) -> tuple[str | None, str]:
    """The share host links made now go through, or None and why there is
    none."""
    viewer = config.viewer_host() if config.viewer_mode() == 'external' else None
    _, host, why = share_relay(workspace, fresh=fresh, viewer=viewer)
    return host, why


# ── The person's links ──

def address(host: str, link: str, key: str, *, link_format: int = 1, relay_origin: str = '',
            viewer_host: str = '', preview: dict | None = None) -> str:
    """The link to give out: the key rides in the fragment, which browsers
    never send."""
    if link_format == 2:
        return public_link.external(link, key, relay_origin, viewer_host, preview)
    if link_format != 1 or relay_origin or viewer_host:
        raise ValueError('Unsupported Public link format')
    query = '?' + urllib.parse.urlencode(public_link.preview_fields(preview)) if preview else ''
    name = host.partition(':')[0]
    scheme = 'http' if name == 'localhost' or name.endswith('.localhost') else 'https'
    return f'{scheme}://{link}.{host}/{query}#{key}'


def create(artifact: str, version: str | None = None, hours: float = DEFAULT_HOURS, *,
           actor: dict | None = USER, workspace: str | None = None, host: str | None = None,
           preview: dict | None = None) -> dict:
    """Share one Version for ``hours`` (24 by default, 7 days at most): the
    link's id, address and expiry. Refused when no relay this device syncs
    through serves Public links."""
    who = _person(actor)
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        raise ValueError('hours is a number of hours, at most 168') from None
    if not 0 < hours <= MAX_HOURS:
        raise ValueError(f'A Public link lasts more than 0 and at most {MAX_HOURS} hours (7 days)')
    ws = workspace_name(workspace)
    route = {}
    if preview is not None:
        route['preview'] = public_link.preview_fields(preview)
    if host is None:
        if config.viewer_mode() == 'external':
            viewer = config.viewer_host()
            relay, host, why = share_relay(ws, viewer=viewer)
            if relay is None:
                raise Unavailable(why)
            route.update(link_format=2, viewer_host=viewer,
                         relay_origin=public_link.origin(health_url(relay).removesuffix('/health')))
        else:
            host, why = share_host(ws)
        if host is None:
            raise Unavailable(why)
    key, proof = new_secrets()
    link = link_id(proof)
    url = address(host, link, b64(key), **route)
    expires_at = time.time() + hours * 3600
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact_ref(artifact))
        found = version_of(state_of(conn, uid), version)
        if found['pruned']:
            raise ValueError(f'v{found["number"]} was pruned; its files are gone, so it cannot be shared')
        kind = 'shared_external' if route.get('link_format') == 2 else 'shared'
        append(conn, uid, kind, {'version': found['id'], 'link': link, 'proof': b64(proof), 'key': b64(key),
                                 'host': host, 'expires_at': expires_at, **route}, who)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    _wake_provider()
    return {'link': link, 'url': url, 'version': found['id'], 'number': found['number'],
            'expires_at': expires_at, 'artifact': state['id']}


def _end(artifact: str, link: str, reason: str, who: dict, workspace: str | None) -> dict:
    ws = workspace_name(workspace)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact_ref(artifact))
        found = next((item for item in state_of(conn, uid).get('links') or [] if item['link'] == link), None)
        if found is None:
            raise LookupError(f'{artifact} has no Public link {link}')
        if found['ended'] is None:
            append(conn, uid, 'unshared', {'link': link, 'reason': reason}, who)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    _wake_provider()
    return state


def _wake_provider() -> None:
    """The share provider (ADR 0412) announces or withdraws the link now,
    not at its next reading."""
    from . import share_provider
    share_provider.wake()


def revoke(artifact: str, link: str, *, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """Stop serving the link on this device now, allowing its Version to be pruned again.

    Other devices stop when they receive the ``unshared`` event through
    Artifact sync or the link expires.
    """
    return _end(artifact, link, 'revoked', _person(actor), workspace)


def end_expired(workspace: str | None = None, now: float | None = None) -> list[tuple[str, str]]:
    """Record, as Imprint, every link past its expiry as ended, so every
    device stops answering for it and prunes alike. (Artifact id, link) of
    each one ended."""
    ws = workspace_name(workspace)
    now = time.time() if now is None else now
    with reading(ws) as conn:
        due = [(state['id'], link['link']) for state in (states(conn) if conn is not None else [])
               for link in state.get('links') or [] if link['ended'] is None and link['expires_at'] <= now]
    for artifact, link in due:
        _end(artifact, link, 'expired', _actor(SYSTEM), ws)
    return due


def live(state: dict, now: float | None = None) -> list[dict]:
    """The links of an Artifact that show their Version now."""
    now = time.time() if now is None else now
    return [link for link in state.get('links') or [] if link['ended'] is None and link['expires_at'] > now]


def shared_until(state: dict, version: str, now: float | None = None) -> float | None:
    """When the last live link of a Version ends, or None when none shows it:
    what MCP tools and the CLI say about a shared Version, never its key."""
    return max((link['expires_at'] for link in live(state, now) if link['version'] == version), default=None)


def _shared_events(conn, uid: str) -> dict[str, dict]:
    found = {}
    for event in events(conn, uid):
        if event['kind'] in ('shared', 'shared_external') and event['actor'] == 'user':
            data = event['data']
            if event['kind'] == 'shared_external':
                from .sync import valid_external_event
                if not valid_external_event(event):
                    continue
            elif not public_link.valid_route(data, False):
                continue
            found.setdefault(data['link'], data)
    return found


def addresses(artifact: str, *, actor: dict | None = USER, workspace: str | None = None) -> list[dict]:
    """The person's view of an Artifact's links, with each one's address:
    the only reading of their keys outside the device that answers."""
    _person(actor)
    ws = workspace_name(workspace)
    with reading(ws) as conn:
        if conn is None:
            raise LookupError(f'No Artifact {artifact}')
        uid = uid_of(conn, artifact_ref(artifact))
        state = state_of(conn, uid)
        secrets = _shared_events(conn, uid)
    shown = []
    for link in state.get('links') or []:
        data = secrets.get(link['link'])
        url = None
        if data and ('viewer_host' not in data or data['viewer_host'] == config.viewer_host()):
            route = {k: data[k] for k in ('link_format', 'relay_origin', 'viewer_host', 'preview') if k in data}
            url = address(data['host'], link['link'], data['key'], **route)
        shown.append({**link, 'url': url})
    return shown


def _ended_at(link: dict) -> float:
    return min(link['ended']['at'], link['expires_at']) if link['ended'] else link['expires_at']


def answerable(workspace: str, host: str | None = None, now: float | None = None) -> list[dict]:
    """For the device that answers: each live link (made for ``host``, when
    given) whose Version this device holds whole, and each link that ended
    within ENDED_ANSWERED, which it answers with 410; with its Artifact, key
    and proof."""
    now = time.time() if now is None else now
    found = []
    with reading(workspace) as conn:
        for state in states(conn) if conn is not None else []:
            shown = [link for link in state.get('links') or []
                     if (host is None or link['host'] == host) and now < _ended_at(link) + ENDED_ANSWERED]
            if not shown:
                continue
            secrets = _shared_events(conn, state['uid'])
            versions = {version['id']: version for version in state['versions']}
            for link in shown:
                version, data = versions.get(link['version']), secrets.get(link['link'])
                over = link['ended'] is not None or link['expires_at'] <= now
                if data is None or (not over and (version is None or version['pruned'] or not all(
                        has_file(workspace, item['sha256']) for item in version['files']))):
                    continue
                found.append({'workspace': workspace, 'artifact': state['id'], 'uid': state['uid'], **data})
    return found


def record_views(workspace: str, artifact: str, link: str, served: int) -> None:
    """Add ``served`` bundles to this device's count of a link: each device
    records its own running total, and the fold keeps each one's highest."""
    if served <= 0:
        return
    imprint = _actor(SYSTEM)
    device = imprint['device']
    released: set[str] = set()
    with writing(workspace) as conn:
        uid = uid_of(conn, artifact_ref(artifact))
        counted = max((event['data']['count'] for event in events(conn, uid)
                       if event['kind'] == 'share_views' and event['data']['link'] == link
                       and event['data']['device'] == device), default=0)
        append(conn, uid, 'share_views', {'link': link, 'device': device, 'count': counted + served}, imprint)
        project(conn, uid, released)
    remove_unneeded(workspace, released)


def secrets_of(workspace: str, link: str) -> dict | None:
    """For the device that answers (ADR 0412): the Artifact, Version, key
    and proof of a link, or None when this device knows no such link."""
    with reading(workspace) as conn:
        if conn is None:
            return None
        for state in states(conn):
            if any(item['link'] == link for item in state.get('links') or []):
                data = _shared_events(conn, state['uid']).get(link)
                if data is not None:
                    return {'artifact': state['id'], 'uid': state['uid'], **data}
    return None


__all__ = ['DEFAULT_HOURS', 'MAX_HOURS', 'Unavailable', 'share_relay', 'share_host', 'health_url', 'answerable',
           'record_views', 'address', 'create', 'revoke', 'end_expired', 'live',
           'shared_until',            'addresses', 'secrets_of']
