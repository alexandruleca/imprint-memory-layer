"""Distractors: public text that is not about the dataset's projects.

Two pools, each shuffled with a fixed seed:

- **engineering**: this repository at a pinned commit, read from git objects
  (commit messages, ADRs, docs, Python and Go sources), in passages of about
  1,200 characters. It shares much of the scenarios' vocabulary (queues,
  locks, retries, config precedence) without answering their questions.
- **chat**: user and assistant turns from LongMemEval-S haystacks
  (evals/longmemeval, sha256-pinned), when that file is present.

A corpus of N distractors takes the first ``round(N * ENGINEERING_SHARE)`` of
the engineering pool and fills the rest from chat, so a smaller corpus is a
subset of a larger one and the mix stays the same at every size.
"""
from __future__ import annotations

import hashlib
import json
import random
import subprocess
from pathlib import Path

from benchmark.corpus import passages

PINNED_REVISION = '088a054b'  # origin/dev when the dataset was written (2026-12-05)
ENGINEERING_SHARE = 0.15
SEED = 1729
PASSAGE_CHARS = 1200
CHAT_TURN_CHARS = 2000
ENGINEERING_PROJECT = 'imprint-memory-layer'
CHAT_PROJECT = 'personal-chat'


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout


def engineering_pool(repo: Path, revision: str = PINNED_REVISION) -> list[dict]:
    revision = _git(repo, 'rev-parse', revision).strip()
    items = []
    log = _git(repo, 'log', revision, '--format=%H%x1f%s%n%n%b%x1e')
    for entry in log.split('\x1e'):
        if '\x1f' not in entry:
            continue
        sha, message = entry.strip().split('\x1f', 1)
        if message.strip():
            items.append({'content': message.strip()[:PASSAGE_CHARS * 2], 'source': f'git/{sha[:12]}'})
    paths = [p for p in _git(repo, 'ls-tree', '-r', '--name-only', revision).splitlines()
             if (p.startswith(('docs/', 'imprint/', 'cmd/', 'internal/', 'tests/'))
                 and p.endswith(('.md', '.py', '.go', '.ts', '.tsx')) and '/node_modules/' not in p
                 and not p.startswith('docs/assets/') and '/fixtures/' not in p)]
    for path in sorted(paths):
        try:
            text = subprocess.run(['git', '-C', str(repo), 'show', f'{revision}:{path}'], check=True,
                                  capture_output=True).stdout.decode('utf-8')
        except UnicodeDecodeError:
            continue
        for index, passage in enumerate(passages(text, size=PASSAGE_CHARS, overlap=120)):
            items.append({'content': passage, 'source': path, 'chunk_index': index})
    for item in items:
        item['project'] = ENGINEERING_PROJECT
    random.Random(SEED).shuffle(items)
    return items


def chat_pool(path: Path | None) -> list[dict]:
    if not path or not Path(path).exists():
        return []
    from evals.longmemeval import dataset as lme
    seen, items = set(), []
    for question in lme.load(Path(path)):
        for session in question['haystack_sessions']:
            for turn in session:
                text = f"{turn['role']}: {turn['content'].strip()}"[:CHAT_TURN_CHARS]
                digest = hashlib.sha256(text.encode()).hexdigest()
                if len(text) < 40 or digest in seen:
                    continue
                seen.add(digest)
                items.append({'content': text, 'source': f'conversation/{digest[:8]}', 'project': CHAT_PROJECT})
    random.Random(SEED).shuffle(items)
    return items


def build(size: int, engineering: list[dict], chat: list[dict]) -> list[dict]:
    """The first ``size`` distractors, a prefix of every larger corpus."""
    wanted = round(size * ENGINEERING_SHARE) if chat else size
    take = min(wanted, len(engineering))
    rest = size - take
    if rest > len(chat):
        raise ValueError(f'{size} distractors need {rest} chat turns; the pool has {len(chat)}')
    picked = engineering[:take] + chat[:rest]
    random.Random(SEED + size).shuffle(picked)  # interleave the pools over time
    return picked


def manifest(items: list[dict]) -> dict:
    digest = hashlib.sha256()
    for item in items:
        digest.update(json.dumps(item, sort_keys=True).encode())
    return {'count': len(items), 'sha256': digest.hexdigest(),
            'engineering': sum(item['project'] == ENGINEERING_PROJECT for item in items),
            'chat': sum(item['project'] == CHAT_PROJECT for item in items)}
