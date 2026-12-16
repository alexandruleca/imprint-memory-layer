"""Verify pinned upstream runtime archives before extraction/execution."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def expected_digest(project: str, version: str, asset: str) -> str:
    manifest = json.loads((Path(__file__).resolve().parents[1] / 'requirements' / 'runtime-manifest.json').read_text(encoding='utf-8'))
    entry = manifest.get(project, {})
    if entry.get('version') != version or asset not in entry.get('assets', {}):
        raise ValueError(f'No pinned checksum for {project} {version} {asset}; update the runtime manifest or provide a managed binary')
    return entry['assets'][asset]


def verify_archive(path: Path, expected: str) -> None:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f'Checksum mismatch for {path.name}; archive was not installed')


def _verified_record(path: Path) -> Path:
    return path.with_name(path.name + '.verified.json')


def _identity(path: Path, expected: str) -> dict:
    """What a verification holds for: the file at this path with this size,
    modification time and inode, checked against this digest. Replacing the
    file (a new download is moved into place) changes the inode; writing it
    changes the modification time."""
    stat = os.stat(path)
    return {'path': os.path.abspath(path), 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns,
            'inode': stat.st_ino, 'sha256': expected}


def verify_once(path: Path, expected: str) -> None:
    """``verify_archive``, skipped while a record beside the file says this
    file, unchanged, already matched ``expected`` (ADR 0358). A missing,
    unreadable or different record verifies again; only a match writes one."""
    path = Path(path)
    record = _verified_record(path)
    before = _identity(path, expected)
    try:
        if json.loads(record.read_text(encoding='utf-8')) == before:
            return
    except (OSError, ValueError):
        pass
    verify_archive(path, expected)
    if _identity(path, expected) != before:
        return  # The file changed while it was read: nothing to vouch for.
    try:
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.' + record.name, suffix='.tmp')
    except OSError:
        return  # A folder Imprint cannot write: verify again next time.
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(before, stream)
        os.replace(temporary, record)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
