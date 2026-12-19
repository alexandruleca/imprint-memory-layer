"""The browsers paired with this device as controllers, and the pairings
under way (ADR 0510). Never synced: a controller pairs with one device.

A pairing starts from Devices → Add a controller or ``istaryo rc pair``: it
holds a one-time token, shown only in the QR, valid for ``PAIRING_SECONDS``.
The first browser that proves it holds the token takes it: the pairing
``arrived``, with the 6-character code both screens show. A hello alone
does not take it. The person compares the codes and confirms on this
device, naming the controller and choosing its permissions and workspaces;
only then is it a controller. A token that a browser took, or that
expired, opens nothing.

A controller keeps its public key, never a private one: its key stays in
the browser. Within ``PASSKEY_SECONDS`` of pairing it registers the passkey
that every Allow and Allow always needs. Revoke takes effect at once, since
the remote host reads the controller again for each request, and a
controller unused for ``EXPIRES_AFTER`` expires.

The file also keeps this device's own remote key, from which controllers
know it is this device.
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

from . import config, remote_crypto

PAIRING_SECONDS = 600
PASSKEY_SECONDS = 600
EXPIRES_AFTER = 30 * 86400
NAME_CHARS = 60
PERMISSIONS = ('see', 'write', 'approve', 'stop', 'start')
# Starting sessions needs its own grant on each device (ADR 0513); a new controller does not start any.
DEFAULT_PERMISSIONS = ('see', 'write', 'approve', 'stop')
_ID_ALPHABET = 'abcdefghijkmnpqrstuvwxyz23456789'

SCHEMA = """
    CREATE TABLE IF NOT EXISTS device (
        id  INTEGER PRIMARY KEY CHECK (id = 1),
        key TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS controllers (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        key         TEXT NOT NULL UNIQUE,
        key_hash    TEXT NOT NULL UNIQUE,
        relay       TEXT NOT NULL,
        origin      TEXT NOT NULL,
        permissions TEXT NOT NULL,
        workspaces  TEXT NOT NULL,
        passkey     TEXT,
        push        TEXT,
        paired_at   REAL NOT NULL,
        last_seen   REAL,
        revoked_at  REAL
    );
    CREATE TABLE IF NOT EXISTS pairings (
        id          TEXT PRIMARY KEY,
        token       TEXT,
        key_hash    TEXT NOT NULL UNIQUE,
        relay       TEXT NOT NULL,
        origin      TEXT NOT NULL,
        started_by  TEXT NOT NULL,
        created_at  REAL NOT NULL,
        expires_at  REAL NOT NULL,
        state       TEXT NOT NULL CHECK (state IN ('waiting', 'arrived', 'paired', 'cancelled', 'expired')),
        key         TEXT,
        code        TEXT,
        suggested   TEXT,
        controller  TEXT REFERENCES controllers(id)
    );
"""


def path() -> Path:
    return config.get_data_dir() / 'remote_controllers.sqlite3'


@contextlib.contextmanager
def connection():
    """The store, made private to this user when it is created."""
    where = path()
    where.parent.mkdir(parents=True, exist_ok=True)
    if not where.exists():
        with contextlib.suppress(FileExistsError):
            os.close(os.open(where, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    conn = sqlite3.connect(where, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def _writing():
    with connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        conn.execute('COMMIT')
    _changed()


def _changed() -> None:
    """Tell this process's remote host to read the store again now. Another
    process's change reaches it at its next look."""
    from . import remote_host
    remote_host.wake()


def _new_id(prefix: str) -> str:
    return prefix + ''.join(secrets.choice(_ID_ALPHABET) for _ in range(6))


# ── This device ─────────────────────────────────────────────────

def device_key():
    """This device's remote key, made the first time it is needed."""
    with connection() as conn:
        row = conn.execute('SELECT key FROM device WHERE id = 1').fetchone()
        if row is None:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT key FROM device WHERE id = 1').fetchone()
            if row is None:
                pem = remote_crypto.private_pem(remote_crypto.new_private()).decode('ascii')
                conn.execute('INSERT INTO device (id, key) VALUES (1, ?)', (pem,))
                row = {'key': pem}
            conn.execute('COMMIT')
    return remote_crypto.load_private(row['key'].encode('ascii'))


def device_hash() -> str:
    return remote_crypto.key_hash(remote_crypto.public_raw(device_key()))


# ── Pairing ─────────────────────────────────────────────────────

def default_relay() -> str:
    """The relay a new pairing goes through: the first this device syncs
    through, else the default relay."""
    from . import sync_pairs, sync_ws
    for pair in sync_pairs.pairs():
        if pair.get('enabled') is False:
            continue
        with contextlib.suppress(ValueError):
            relay = sync_ws.parse_relay(pair.get('relay'))
            return f'{relay.scheme}://{relay.host}'
    relay = sync_ws.parse_relay(None)
    return f'{relay.scheme}://{relay.host}'


def viewer_origin() -> str:
    """Where the controller page lives: the independent viewer's origin
    (ADR 0506), never the relay (ADR 0510)."""
    from .public_link import authority
    host = authority(config.viewer_host())
    local = host.split(':')[0] in ('localhost', '127.0.0.1') or host.split(':')[0].endswith('.localhost')
    return f"{'http' if local else 'https'}://{host}"


def pairing_url(origin: str, relay: str, device: str, token: bytes) -> str:
    """The controller page with the pairing in its fragment, which browsers
    send to no server."""
    return (f'{origin}/remote#v={remote_crypto.VERSION}&r={quote(relay, safe="")}&d={device}'
            f'&t={remote_crypto.b64(token)}')


def start_pairing(started_by: str, *, relay: str | None = None, now: float | None = None) -> dict:
    """A new pairing and its QR's URL. Any earlier one still waiting ends:
    one QR at a time is valid."""
    if started_by not in ('dashboard', 'cli'):
        raise ValueError('Only the person pairs a controller, from the dashboard or the CLI')
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError('Pairing a controller is refused inside a Dispatched session: only the person pairs one')
    now = time.time() if now is None else now
    relay = relay or default_relay()
    origin = viewer_origin()
    device = device_hash()
    token = remote_crypto.new_token()
    pairing = _new_id('p-')
    with _writing() as conn:
        conn.execute("UPDATE pairings SET state = 'cancelled', token = NULL WHERE state IN ('waiting', 'arrived')")
        conn.execute('INSERT INTO pairings (id, token, key_hash, relay, origin, started_by, created_at, expires_at, state)'
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting')",
                     (pairing, remote_crypto.b64(token), remote_crypto.pairing_hash(token), relay, origin, started_by,
                      now, now + PAIRING_SECONDS))
    return {**pairing_state(pairing, now=now), 'url': pairing_url(origin, relay, device, token)}


def _pairing_view(row, now: float) -> dict:
    state = row['state']
    if state in ('waiting', 'arrived') and now >= row['expires_at']:
        state = 'expired'
    return {'id': row['id'], 'state': state, 'code': row['code'] if state == 'arrived' else None,
            'suggested_name': row['suggested'], 'relay': row['relay'], 'expires_at': row['expires_at'],
            'controller': row['controller']}


def pairing_state(pairing: str, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with connection() as conn:
        row = conn.execute('SELECT * FROM pairings WHERE id = ?', (pairing,)).fetchone()
    if row is None:
        raise LookupError('No such pairing')
    return _pairing_view(row, now)


def pairing_secret(key_hash: str, *, now: float | None = None) -> dict | None:
    """The remote host's view of a pairing a browser joined by: its id,
    token and state, or None when the token opens nothing any more."""
    now = time.time() if now is None else now
    with connection() as conn:
        row = conn.execute('SELECT * FROM pairings WHERE key_hash = ?', (key_hash,)).fetchone()
    if row is None or row['token'] is None or row['state'] != 'waiting' or now >= row['expires_at']:
        return None
    return {'id': row['id'], 'token': remote_crypto.unb64(row['token']), 'relay': row['relay'],
            'origin': row['origin'], 'expires_at': row['expires_at']}


def arrive(pairing: str, controller_key: bytes, code: str, suggested: str | None = None, *,
           now: float | None = None) -> bool:
    """The first browser to finish the handshake by a pairing's token takes
    it; the token then opens nothing more. False when another got there first
    or it expired."""
    now = time.time() if now is None else now
    name = _name(suggested, required=False)
    with _writing() as conn:
        taken = conn.execute("UPDATE pairings SET state = 'arrived', token = NULL, key = ?, code = ?, suggested = ?"
                             " WHERE id = ? AND state = 'waiting' AND token IS NOT NULL AND expires_at > ?",
                             (remote_crypto.b64(controller_key), code, name, pairing, now)).rowcount
    return taken == 1


def _name(value, *, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        if required:
            raise ValueError('Name the controller')
        return None
    text = ' '.join(value.split())
    return text[:NAME_CHARS]


def _permissions(value) -> list[str]:
    if not isinstance(value, (list, tuple)) or not all(isinstance(p, str) for p in value):
        raise ValueError(f'Permissions are some of {", ".join(PERMISSIONS)}')
    unknown = sorted(set(value) - set(PERMISSIONS))
    if unknown:
        raise ValueError(f'Unknown permission: {", ".join(unknown)}')
    return [p for p in PERMISSIONS if p in value]


def _workspaces(value) -> list[str]:
    if not isinstance(value, (list, tuple)) or not value or not all(isinstance(w, str) and w for w in value):
        raise ValueError('Choose at least one workspace for the controller')
    known = set(config.get_known_workspaces())
    unknown = sorted(set(value) - known)
    if unknown:
        raise ValueError(f'No such workspace: {", ".join(unknown)}')
    return sorted(set(value))


def confirm(pairing: str, code: str, name: str, *, permissions=DEFAULT_PERMISSIONS, workspaces=None,
            now: float | None = None) -> dict:
    """The person confirms the code both screens show: the browser becomes a
    controller of this device."""
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError('Pairing a controller is refused inside a Dispatched session: only the person pairs one')
    now = time.time() if now is None else now
    name = _name(name)
    permissions = _permissions(list(permissions))
    workspaces = _workspaces(workspaces if workspaces is not None else [config.get_active_workspace()])
    controller = _new_id('c-')
    with _writing() as conn:
        row = conn.execute('SELECT * FROM pairings WHERE id = ?', (pairing,)).fetchone()
        if row is None:
            raise LookupError('No such pairing')
        view = _pairing_view(row, now)
        if view['state'] != 'arrived':
            raise LookupError({'waiting': 'No browser has scanned the code yet', 'paired': 'This pairing is done',
                               'expired': 'This pairing expired: start a new one'}.get(view['state'],
                                                                                        'This pairing was cancelled'))
        if not isinstance(code, str) or code.strip().upper() != row['code']:
            raise ValueError('That is not the code this pairing shows: compare both screens again')
        raw = remote_crypto.unb64(row['key'], size=remote_crypto.PUBLIC_BYTES)
        hashed = remote_crypto.key_hash(raw)
        existing = conn.execute('SELECT * FROM controllers WHERE key_hash = ?', (hashed,)).fetchone()
        if existing is not None:
            # The browser keeps its key. A revoked or expired controller pairs
            # again with that key; a usable one is refused.
            if _view(existing, now)['usable']:
                raise ValueError('That browser is a controller already')
            controller = existing['id']
            conn.execute('UPDATE controllers SET name = ?, key = ?, relay = ?, origin = ?, permissions = ?,'
                         ' workspaces = ?, passkey = NULL, push = NULL, paired_at = ?, last_seen = ?, revoked_at = NULL'
                         ' WHERE id = ?',
                         (name, row['key'], row['relay'], row['origin'], json.dumps(permissions),
                          json.dumps(workspaces), now, now, controller))
        else:
            conn.execute('INSERT INTO controllers (id, name, key, key_hash, relay, origin, permissions, workspaces,'
                         ' paired_at, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (controller, name, row['key'], hashed, row['relay'], row['origin'], json.dumps(permissions),
                          json.dumps(workspaces), now, now))
        conn.execute("UPDATE pairings SET state = 'paired', controller = ? WHERE id = ?", (controller, pairing))
    return get(controller, now=now)


def cancel(pairing: str) -> dict:
    with _writing() as conn:
        changed = conn.execute("UPDATE pairings SET state = 'cancelled', token = NULL"
                               " WHERE id = ? AND state IN ('waiting', 'arrived')", (pairing,)).rowcount
        if not changed and conn.execute('SELECT 1 FROM pairings WHERE id = ?', (pairing,)).fetchone() is None:
            raise LookupError('No such pairing')
    return pairing_state(pairing)


# ── Controllers ─────────────────────────────────────────────────

def _view(row, now: float) -> dict:
    expired = row['revoked_at'] is None and (row['last_seen'] or row['paired_at']) <= now - EXPIRES_AFTER
    return {'id': row['id'], 'name': row['name'], 'permissions': json.loads(row['permissions']),
            'workspaces': json.loads(row['workspaces']), 'relay': row['relay'], 'paired_at': row['paired_at'],
            'last_seen': row['last_seen'], 'revoked_at': row['revoked_at'], 'expired': expired,
            'passkey': row['passkey'] is not None, 'usable': row['revoked_at'] is None and not expired}


def controllers(*, now: float | None = None) -> list[dict]:
    """Every controller this device paired, newest first, revoked and
    expired ones too, so Devices can say why one no longer works."""
    now = time.time() if now is None else now
    with connection() as conn:
        rows = conn.execute('SELECT * FROM controllers ORDER BY paired_at DESC').fetchall()
    return [_view(row, now) for row in rows]


def get(controller: str, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with connection() as conn:
        row = conn.execute('SELECT * FROM controllers WHERE id = ?', (controller,)).fetchone()
    if row is None:
        raise LookupError('No such controller')
    return _view(row, now)


def secret(controller: str, *, now: float | None = None) -> dict | None:
    """What the remote host needs to check a request: the controller as it
    is now, with its key and passkey, or None when it may not act."""
    now = time.time() if now is None else now
    with connection() as conn:
        row = conn.execute('SELECT * FROM controllers WHERE id = ?', (controller,)).fetchone()
    if row is None:
        return None
    view = _view(row, now)
    if not view['usable']:
        return None
    return {**view, 'key': remote_crypto.unb64(row['key']), 'key_hash': row['key_hash'], 'origin': row['origin'],
            'passkey_record': json.loads(row['passkey']) if row['passkey'] else None}


def by_hash(key_hash: str) -> str | None:
    with connection() as conn:
        row = conn.execute('SELECT id FROM controllers WHERE key_hash = ?', (key_hash,)).fetchone()
    return row['id'] if row else None


def change(controller: str, *, name=None, permissions=None, workspaces=None) -> dict:
    """The person changes a controller's name, permissions or workspaces."""
    fields = {}
    if name is not None:
        fields['name'] = _name(name)
    if permissions is not None:
        fields['permissions'] = json.dumps(_permissions(permissions))
    if workspaces is not None:
        fields['workspaces'] = json.dumps(_workspaces(workspaces))
    if not fields:
        raise ValueError('Change its name, permissions or workspaces')
    with _writing() as conn:
        changed = conn.execute(f"UPDATE controllers SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                               (*fields.values(), controller)).rowcount
    if not changed:
        raise LookupError('No such controller')
    return get(controller)


def revoke(controller: str, *, now: float | None = None) -> dict:
    """At once: the remote host refuses its next request, closes its join
    and stops announcing it."""
    now = time.time() if now is None else now
    with _writing() as conn:
        changed = conn.execute('UPDATE controllers SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL',
                               (now, controller)).rowcount
        if not changed and conn.execute('SELECT 1 FROM controllers WHERE id = ?', (controller,)).fetchone() is None:
            raise LookupError('No such controller')
    return get(controller, now=now)


def seen(controller: str, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    with connection() as conn:
        conn.execute('UPDATE controllers SET last_seen = ? WHERE id = ? AND revoked_at IS NULL', (now, controller))


def register_passkey(controller: str, passkey: dict, *, now: float | None = None) -> None:
    """Keep the passkey a controller registered right after pairing. A
    controller replaces none later: whoever holds its key alone must not
    swap in a passkey of their own, so a lost passkey means pairing again."""
    now = time.time() if now is None else now
    with _writing() as conn:
        row = conn.execute('SELECT passkey, paired_at FROM controllers WHERE id = ? AND revoked_at IS NULL',
                           (controller,)).fetchone()
        if row is None:
            raise LookupError('No such controller')
        if row['passkey'] is not None:
            raise PermissionError('This controller has a passkey already: pair it again to use another')
        if now > row['paired_at'] + PASSKEY_SECONDS:
            raise PermissionError('Register the passkey right after pairing: pair this browser again')
        conn.execute('UPDATE controllers SET passkey = ? WHERE id = ?', (json.dumps(passkey), controller))


def passkey_used(controller: str, count: int) -> bool:
    """Record a passkey's new signature count; False when another request
    took that count first, as a copied passkey's would."""
    with _writing() as conn:
        row = conn.execute('SELECT passkey FROM controllers WHERE id = ?', (controller,)).fetchone()
        if row is None or row['passkey'] is None:
            return False
        passkey = json.loads(row['passkey'])
        if (count or passkey.get('sign_count')) and count <= passkey.get('sign_count', 0):
            return False
        passkey['sign_count'] = count
        conn.execute('UPDATE controllers SET passkey = ? WHERE id = ?', (json.dumps(passkey), controller))
    return True


def label(controller: dict) -> str:
    """How an action names a controller, in the conversation, on the Task and
    in the prompt's record."""
    return f"{controller['name']} (remote control)"


# ── The remote host's view ──────────────────────────────────────

def announced(*, now: float | None = None) -> dict[str, dict[str, tuple[str, str]]]:
    """What each relay must hear: for each relay, each key hash to announce
    and whose it is, ``('controller', id)`` or ``('pairing', id)``.
    Revoked and expired controllers, and pairings no browser can take any
    more, are left out, so the relay stops joining them."""
    now = time.time() if now is None else now
    wanted: dict[str, dict[str, tuple[str, str]]] = {}
    with connection() as conn:
        for row in conn.execute('SELECT * FROM controllers WHERE revoked_at IS NULL').fetchall():
            if _view(row, now)['usable']:
                wanted.setdefault(row['relay'], {})[row['key_hash']] = ('controller', row['id'])
        for row in conn.execute("SELECT * FROM pairings WHERE state = 'waiting' AND token IS NOT NULL"
                                ' AND expires_at > ?', (now,)).fetchall():
            wanted.setdefault(row['relay'], {})[row['key_hash']] = ('pairing', row['id'])
    return wanted


def pairing_alive(pairing: str, *, now: float | None = None) -> str | None:
    """A pairing's state as the remote host keeps its join: ``arrived``
    while the person may still confirm, ``paired`` with its controller, or
    None once it ended."""
    view = pairing_state(pairing, now=now)
    return view['state'] if view['state'] in ('arrived', 'paired') else None
