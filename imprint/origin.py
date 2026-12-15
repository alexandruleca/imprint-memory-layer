"""Write-path origin of a memory, stamped at store time (ADR 0372).

Callers never pass ``origin``: it is derived from how Imprint wrote the
memory (``source_type`` and ``source``). Trust levels are derived at read
time from origin and other payload fields, never stored.
"""

from __future__ import annotations

# Values written into the payload. Sync keeps a peer's value; missing ones
# become sync-legacy on import and agent-store on local upkeep backfill.
ORIGINS = frozenset({
    'agent-store', 'agent-ingest', 'learned', 'indexed', 'captured',
    'export', 'model-summary', 'recording', 'sync-legacy',
    'artifact',  # an Artifact's latest Version (ADR 0406)
    'note',  # the searchable copy of a Note the person wrote
})

# Trust bands shown next to origin (T4 highest). Derived only.
TRUST = {
    'T4': 'person-approved',
    'T3': 'verified-source',
    'T2': 'learned-conversation',
    'T1': 'agent-authored',
    'T0': 'external-ingest',
}

_INGEST_TYPES = frozenset({'url', 'content', 'code', 'json', 'csv'})
_INDEXED_TYPES = frozenset({'file', 'ocr', 'audio'})
_LEARNED_TYPES = frozenset({'conversation', 'memory'})


def for_write(record: dict, *, imported: bool = False) -> str:
    """Origin for a local write, or for a sync import that carries none.

    ``imported``: keep a peer's valid origin; otherwise stamp ``sync-legacy``.
    Local writes ignore any inbound ``origin`` key so callers cannot set it.
    """
    if imported:
        held = record.get('origin')
        if isinstance(held, str) and held in ORIGINS:
            return held
        return 'sync-legacy'
    source_type = str(record.get('source_type') or '')
    source = str(record.get('source') or '')
    kind = str(record.get('type') or '')
    if source_type in _LEARNED_TYPES or source == 'auto-extract':
        return 'learned'
    if source_type in _INDEXED_TYPES:
        return 'indexed'
    if source_type == 'browser':
        return 'captured'
    if source_type == 'desktop-export':
        return 'export'
    if source_type == 'recording':
        return 'recording'
    if source_type == 'artifact':
        return 'artifact'
    if source_type == 'note':
        return 'note'
    if source_type in _INGEST_TYPES:
        return 'agent-ingest'
    if source.startswith('profile/') or (kind == 'summary' and source.startswith('session/')):
        return 'model-summary'
    return 'agent-store'


def trust(result: dict) -> str:
    """Trust band for a stored memory at read time (never persisted)."""
    if result.get('approved_at') or result.get('person_authored'):
        return 'T4'
    origin = result.get('origin') or for_write(result)
    if origin == 'note':
        return 'T4'
    source_type = str(result.get('source_type') or '')
    if origin == 'indexed' and result.get('source_hash'):
        return 'T3'
    if origin == 'learned' or source_type in _LEARNED_TYPES:
        return 'T2'
    if origin in ('agent-ingest', 'captured', 'export', 'recording') or source_type in _INGEST_TYPES:
        return 'T0'
    if origin == 'artifact':
        # Work an agent made for the person, which the person may have restored.
        return 'T1'
    if origin == 'sync-legacy':
        # Peers without origin: treat like agent-authored until upkeep or a
        # capable peer rewrites them.
        return 'T1'
    return 'T1'


def label(result: dict) -> str:
    """Compact header field: ``origin:<value>`` (trust stays out of the budget)."""
    origin = result.get('origin')
    if not isinstance(origin, str) or origin not in ORIGINS:
        origin = for_write(result)
    return f'origin:{origin}'
