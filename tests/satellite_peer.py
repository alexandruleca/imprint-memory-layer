"""The satellite end of test_satellite_sync, run in a fresh interpreter.

It refuses Qdrant's client, numpy and llama.cpp, as a phone without them
would, makes a Task of its own, and runs a paired exchange with the test's
desktop over a local socket (ADR 0508). It prints what it received, what it
holds afterwards, what the desktop's manifest listed, and every refused
import, as one line of JSON.

    python -I tests/satellite_peer.py <port> <repository folder>
"""
import asyncio
import importlib.abc
import json
import os
import sys
import traceback

BLOCKED = ('qdrant_client', 'numpy', 'llama_cpp')
attempted: list[str] = []


class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.partition('.')[0] in BLOCKED:
            attempted.append(name + ' from ' + ' < '.join(
                f'{frame.filename.rpartition("/")[2]}:{frame.lineno}' for frame in traceback.extract_stack()[:-1]
                if 'importlib' not in frame.filename))
            raise ImportError(f'a satellite must not import {name}')
        return None


sys.meta_path.insert(0, Refuse())
sys.path.insert(0, sys.argv[2])
os.environ['IMPRINT_SYNC_SATELLITE'] = 'true'

from imprint import person_notes, schedule, sync_delta, tasks  # noqa: E402


class End:
    """One end of the paired channel, as JSON lines over a socket."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.shown: dict = {}  # how many keys of each dataset the desktop's manifest listed

    async def send(self, frame):
        await self.send_line(json.dumps(frame))

    async def send_line(self, line):
        self.writer.write(line.encode('utf-8') + b'\n')
        await self.writer.drain()

    async def recv(self, timeout=None):
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        if not line:
            raise ConnectionResetError('the desktop closed the connection')
        frame = json.loads(line)
        if isinstance(frame, dict) and frame.get('kind') == 'manifest':
            self.shown = {dataset: len(keys) for dataset, keys in sync_delta.decode(frame['data']).items()}
        return frame


async def main():
    tasks.create(title='Made on the phone', project='istaryo', workspace='default')
    reader, writer = await asyncio.open_connection('127.0.0.1', int(sys.argv[1]), limit=1 << 26)
    end = End(reader, writer)
    # The handshake's snapshot, as sync_pairs.exchange swaps it.
    await end.send(sync_delta.extras_offered())
    theirs = sync_delta.extras_of(await end.recv(timeout=60))
    result: dict = {}
    async for _ in sync_delta.reconcile(end, 'default', sync_delta.manifest('default'), provider=False,
                                        provider_sends=True, consumer_sends=True, cancel=asyncio.Event(),
                                        result=result, extras=theirs, pair='pair-desktop'):
        pass
    writer.close()
    held = sync_delta.manifest('default')
    print(json.dumps({
        'received': result.get('received') or {},
        'tasks': sorted(task['title'] for task in tasks.listing(workspace='default')),
        'notes': sorted(person_notes.get(note['id'], 'default')['body'] for note in person_notes.list_notes('default')['notes']),
        'reminders': sorted(entry['title'] for entry in schedule.list_entries('upcoming', limit=100)['entries']),
        'held': {dataset: len(keys) for dataset, keys in held.items()},
        'shown': end.shown,
        'attempted': attempted,
        'loaded': sorted(name for name in sys.modules if name.partition('.')[0] in BLOCKED),
    }))


asyncio.run(main())
