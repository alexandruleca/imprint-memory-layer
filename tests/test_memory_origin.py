"""Write-path origin on memories (ADR 0372)."""
import unittest
from unittest.mock import patch

from imprint import mcp_output, origin, vectorstore


class OriginDerivationTests(unittest.TestCase):
    def test_mcp_store_shaped_decision_is_agent_store(self):
        self.assertEqual(
            origin.for_write({'type': 'decision', 'source': 'conversation/abc12345', 'source_type': ''}),
            'agent-store')

    def test_learned_conversation_is_learned(self):
        self.assertEqual(
            origin.for_write({'type': '', 'source': 'conversation/abc12345', 'source_type': 'conversation'}),
            'learned')

    def test_import_keeps_peer_origin_else_sync_legacy(self):
        self.assertEqual(origin.for_write({'origin': 'learned'}, imported=True), 'learned')
        self.assertEqual(origin.for_write({}, imported=True), 'sync-legacy')
        self.assertEqual(origin.for_write({'origin': 'forged'}, imported=True), 'sync-legacy')

    def test_local_write_ignores_caller_origin(self):
        self.assertEqual(
            origin.for_write({'origin': 'learned', 'type': 'decision', 'source': 'x', 'source_type': ''}),
            'agent-store')


class OriginStoreTests(unittest.TestCase):
    def test_store_stamps_agent_store_and_meta_shows_it(self):
        captured = {}

        def fake_persist(client, coll, points, workspace):
            captured['payload'] = points[0].payload

        with patch.object(vectorstore, '_ensure_collection', return_value=(object(), 'memories')), \
             patch.object(vectorstore, '_live_existing_ids', return_value=set()), \
             patch.object(vectorstore, '_redacted', side_effect=lambda records, workspace: records), \
             patch.object(vectorstore, '_retire_superseded'), \
             patch.object(vectorstore, '_persist_points', side_effect=fake_persist), \
             patch.object(vectorstore.embeddings, 'embed_document', return_value=[0.0] * 8), \
             patch.object(vectorstore, '_wal_log'):
            memory_id = vectorstore.store(
                'A durable decision about origin',
                project='imprint-memory-layer',
                type='decision',
                source='conversation/deadbeef',
            )

        self.assertEqual(captured['payload']['origin'], 'agent-store')
        self.assertEqual(captured['payload']['_mid'], memory_id)
        meta = mcp_output.memory_meta({**captured['payload'], 'id': memory_id}, f'id:{memory_id}')
        self.assertIn('origin:agent-store', meta)
        learned = mcp_output.memory_meta(
            {'id': 'x', 'project': 'p', 'type': 'finding', 'source': 'conversation/deadbeef',
             'source_type': 'conversation', 'origin': 'learned'}, 'id:x')
        self.assertIn('origin:learned', learned)
        self.assertNotEqual(
            [line for line in meta if line.startswith('origin:')],
            [line for line in learned if line.startswith('origin:')])


    def test_store_ignores_caller_source_type_for_origin(self):
        captured = {}

        def fake_persist(client, coll, points, workspace):
            captured['payload'] = points[0].payload

        with patch.object(vectorstore, '_ensure_collection', return_value=(object(), 'memories')), \
             patch.object(vectorstore, '_live_existing_ids', return_value=set()), \
             patch.object(vectorstore, '_redacted', side_effect=lambda records, workspace: records), \
             patch.object(vectorstore, '_retire_superseded'), \
             patch.object(vectorstore, '_persist_points', side_effect=fake_persist), \
             patch.object(vectorstore.embeddings, 'embed_document', return_value=[0.0] * 8), \
             patch.object(vectorstore, '_wal_log'):
            vectorstore.store(
                'Spoofed as learned',
                project='imprint-memory-layer',
                type='decision',
                source='conversation/deadbeef',
                source_type='conversation',
            )
            vectorstore.store(
                'Trusted learned note',
                project='imprint-memory-layer',
                type='decision',
                source='memory/note.md',
                source_type='memory',
                origin='learned',
            )

        # Last persist wins in captured; re-run first alone below.
        self.assertEqual(captured['payload']['origin'], 'learned')
        captured.clear()
        with patch.object(vectorstore, '_ensure_collection', return_value=(object(), 'memories')), \
             patch.object(vectorstore, '_live_existing_ids', return_value=set()), \
             patch.object(vectorstore, '_redacted', side_effect=lambda records, workspace: records), \
             patch.object(vectorstore, '_retire_superseded'), \
             patch.object(vectorstore, '_persist_points', side_effect=fake_persist), \
             patch.object(vectorstore.embeddings, 'embed_document', return_value=[0.0] * 8), \
             patch.object(vectorstore, '_wal_log'):
            vectorstore.store(
                'Spoofed as learned',
                project='imprint-memory-layer',
                type='decision',
                source='conversation/deadbeef',
                source_type='conversation',
            )
        self.assertEqual(captured['payload']['origin'], 'agent-store')

if __name__ == '__main__':
    unittest.main()
