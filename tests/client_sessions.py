"""Grok and OpenCode sessions for tests, as the clients' own databases.

The files in ``fixtures/client_sessions`` were recorded from lab sessions with
a scripted model (Grok 2.0.21, OpenCode 2.5.1) on 2026-12-16: their content is
made up, and folder names, the system prompt and the machine's details are
replaced. A recording has the states a session went through, so a test can
read one while it runs."""
import base64
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from imprint import session_log

FIXTURES = Path(__file__).parent / 'fixtures' / 'client_sessions'
WORK = '/home/person/work/shop-front'


def runs_below(test, root):
    """Make ``session_log.of_run`` judge only the part of a path below
    ``root``, the test's own temp folder, until the test ends. A Dispatched
    run gives its commands a temp folder in ``.imprint/tmp/<id>`` (ADR 0324),
    which would make every profile a test keeps there look like the run's
    own. A run profile the test makes below ``root`` is still one."""
    of_run = session_log.of_run
    roots = {str(root), str(Path(root).resolve())}

    def below(source):
        text = str(source)
        for prefix in roots:
            if text == prefix or text.startswith(prefix + os.sep):
                return of_run(text[len(prefix):])
        return of_run(source)

    patcher = patch.object(session_log, 'of_run', below)
    patcher.start()
    test.addCleanup(patcher.stop)


def recorded(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


class GrokSession:
    """A recorded Grok session in a Grok home, shown as it was at one of its states."""

    def __init__(self, home, recording='grok-tools.json', *, session=None, store='agent-host/sessions', cwd=None):
        self.recording = recorded(recording)
        self.id = session or self.recording['id']
        self.folder = Path(home) / store / self.id
        self.folder.mkdir(parents=True)
        self.meta = {**self.recording['meta'], 'sessionId': self.id}
        if cwd:
            self.meta['workspacePaths'] = [str(cwd)]
        with self._open() as conn:
            conn.executescript('CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB);'
                               'CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB);')
            for name, blob in self.recording['blobs'].items():
                value = base64.b64decode(blob[7:]) if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False).encode()
                conn.execute('INSERT INTO cursorDiskKV VALUES (?,?)', (f'agentKv:blob:{name}', value))
            conn.commit()
        self.notes = Path(home) / 'agent-host' / 'sessions' / self.id  # also for a session in a profile's folder
        self.notes.mkdir(parents=True, exist_ok=True)
        (self.notes / 'grok-session-model').write_text(self.recording['model'] or '', encoding='utf-8')
        (self.notes / 'grok-last-active-at').write_text('1797430001160', encoding='utf-8')
        self.show(len(self.recording['roots']) - 1)

    def _open(self):
        return closing(sqlite3.connect(self.folder / 'session.sqlite'))

    def root(self, blob, more=()):
        """Make ``blob`` the newest root, with ``more`` blobs it may name."""
        names = [hashlib.sha256(value).hexdigest() for value in (blob, *more)]
        with self._open() as conn:
            conn.executemany('INSERT OR REPLACE INTO cursorDiskKV VALUES (?,?)',
                             [(f'agentKv:blob:{name}', value) for name, value in zip(names, (blob, *more))])
            conn.commit()
        self._show(names[0])

    def show(self, state, at=None):
        """Make a state the newest; ``at``: when Grok wrote it, in seconds."""
        return self._show(self.recording['roots'][state], at if at is not None else 1_797_430_000 + state)

    def _show(self, root, at=None):
        with self._open() as conn:
            conn.execute("INSERT OR REPLACE INTO ItemTable VALUES ('agentHost:sessionManifest', ?)",
                         (json.dumps({'latestRootBlobIdHex': root}),))
            conn.commit()
        meta = self.folder / 'meta.json'
        meta.write_text(json.dumps({**self.meta, 'latestRootBlobIdHex': root}), encoding='utf-8')
        if at is not None:
            os.utime(meta, (at, at))
        return self


class OpenCodeStore:
    """An OpenCode data directory with recorded sessions in its database."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.database = self.folder / 'opencode.db'
        self.recording = recorded('opencode-tools.json')
        self.session = self.recording['states'][0][0][1]['id']
        with closing(sqlite3.connect(self.database)) as conn:
            for statement in self.recording['schema']:
                conn.execute(statement)
            conn.commit()

    def show(self, state=-1, *, session=None, cwd=None, shift=0, turn=0):
        """Bring a session to a state, with those before it; ``shift`` moves
        its times, in ms, and another ``turn`` adds the same messages anew."""
        states = self.recording['states']
        name = session or self.session
        tail = f"{name[-4:] if name != self.session else ''}{turn or ''}"
        with closing(sqlite3.connect(self.database)) as conn:
            for rows in states[:state % len(states) + 1]:
                for table, row in rows:
                    row = json.loads(json.dumps(row).replace(self.session, name)) if name != self.session else dict(row)
                    if tail and table != 'session_v2':
                        column = 'id' if table == 'session_message' else 'message_id'
                        row[column] += tail
                        if 'seq' in row:
                            row['seq'] += 100 * turn
                    if cwd and table == 'session_v2':
                        row['directory'] = str(cwd)
                    for column, value in row.items():
                        if column.startswith('time_') and value:
                            row[column] = value + shift
                    if shift and 'data' in row:
                        data = json.loads(row['data'])
                        data['time'] = {key: value + shift for key, value in (data.get('time') or {}).items()}
                        row['data'] = json.dumps(data)
                    conn.execute(f"INSERT OR REPLACE INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            conn.commit()
        return name
