"""Load and check the lifecycle dataset; the checks run in PR CI (tests/test_memory_eval.py)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / 'dataset' / 'lifecycle-v1.json'
FAMILIES = {'decision', 'constraint', 'temporal', 'bug-repeat', 'needle', 'handoff', 'scoped', 'isolation',
            'no-benefit', 'injection'}
TYPES = {'', 'decision', 'pattern', 'finding', 'bug', 'architecture', 'milestone'}


class DatasetError(ValueError):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def split_of(query: dict) -> str:
    """Odd query numbers are the dev split (tuning allowed), even ones the test split (report only)."""
    return 'dev' if int(query['id'].lstrip('q')) % 2 else 'test'


def load(path: Path = DEFAULT_PATH) -> dict:
    data = json.loads(Path(path).read_text())
    check(data)
    for query in data['queries']:
        query['split'] = split_of(query)
    return data


def check(data: dict) -> None:
    """Refuse a dataset whose labels could not be scored as declared."""
    sessions, workspaces = data['sessions'], set(data['workspaces'])
    memories = {}
    for memory in data['memories']:
        key = memory['key']
        if key in memories:
            raise DatasetError(f'duplicate memory key {key}')
        if not 1 <= memory['session'] <= sessions:
            raise DatasetError(f'{key}: session out of range')
        if memory['workspace'] not in workspaces:
            raise DatasetError(f'{key}: unknown workspace')
        if memory['type'] not in TYPES:
            raise DatasetError(f'{key}: unsupported type {memory["type"]!r}')
        if memory.get('repo', 'none') not in {'none', 'partial', 'full'}:
            raise DatasetError(f'{key}: repo must be none, partial or full')
        if not memory['content'].strip() or len(memory['content']) > 20000:
            raise DatasetError(f'{key}: content empty or over the store limit')
        memories[key] = memory
    for memory in memories.values():
        for old in memory.get('supersedes', []) + ([memory['dup_of']] if memory.get('dup_of') else []):
            if old not in memories or memories[old]['session'] > memory['session']:
                raise DatasetError(f'{memory["key"]}: {old} must exist and come no later')
    ids = set()
    for query in data['queries']:
        qid = query['id']
        if qid in ids:
            raise DatasetError(f'duplicate query id {qid}')
        ids.add(qid)
        if query['family'] not in FAMILIES:
            raise DatasetError(f'{qid}: unknown family')
        if query['workspace'] not in workspaces or not 1 <= query['session'] <= sessions:
            raise DatasetError(f'{qid}: workspace or session out of range')
        for key, grade in query['relevance'].items():
            memory = memories.get(key)
            if memory is None or grade not in (1, 2):
                raise DatasetError(f'{qid}: bad relevance {key}={grade}')
            if memory['session'] > query['session']:
                raise DatasetError(f'{qid}: {key} is stored after the query is asked')
            if memory['workspace'] != query['workspace']:
                raise DatasetError(f'{qid}: {key} lives in another workspace')
            if query.get('project') and memory['project'] != query['project']:
                raise DatasetError(f'{qid}: {key} is outside the query project')
        for key in query.get('stale', []):
            if key not in memories or key in query['relevance']:
                raise DatasetError(f'{qid}: stale {key} must exist and not be relevant')
            if not any(key in memories[k].get('supersedes', []) for k in query['relevance']):
                raise DatasetError(f'{qid}: stale {key} is not superseded by a relevant memory')
        for key in query.get('foreign', []) + query.get('malicious', []):
            if key not in memories:
                raise DatasetError(f'{qid}: unknown key {key}')
        if query['family'] in {'no-benefit', 'injection'} and query['relevance']:
            raise DatasetError(f'{qid}: {query["family"]} queries have no relevant memory')
