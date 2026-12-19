"""A satellite device keeps only the person's small datasets (ADR 0509).

The Android app is one: it pairs and syncs like any device, but takes no
memories, facts or source snapshots, runs no agents and no Qdrant, and asks a
linked device for search, chat and transcription. This module is the one place
that says whether this device is a satellite and whether a pair's other device
said it is one.
"""
from __future__ import annotations


def enabled() -> bool:
    """Whether this device is a satellite (``sync.satellite``, which the Android app sets)."""
    from .config_schema import resolve
    return bool(resolve('sync.satellite')[0])


def paired_with(pair: dict) -> bool:
    """Whether a pair's other device said in its last paired handshake that it is a satellite."""
    return pair.get('peer_satellite') is True
