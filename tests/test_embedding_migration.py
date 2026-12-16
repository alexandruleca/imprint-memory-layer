import copy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from qdrant_client import models

from imprint import config, embedding_migration as migration, mlx_runtime, queue, vectorstore


class AppleSiliconMigrationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"IMPRINT_DATA_DIR": directory}))
        self.enterContext(patch.object(mlx_runtime, "enabled", return_value=True))
        self.enterContext(patch.multiple(config, MODEL_NAME=mlx_runtime.EMBEDDING[0],
                                        MODEL_REVISION=mlx_runtime.EMBEDDING[1],
                                        MODEL_FILE="", QDRANT_HOST="127.0.0.1", QDRANT_NO_SPAWN=False,
                                        EMBEDDING_DIM=2, POOLING="auto"))
        self.info = SimpleNamespace(config=SimpleNamespace(
            metadata={"imprint_embedding_identity": config.embedding_identity(legacy_mlx=True), "other": "keep"},
            params=SimpleNamespace(vectors={config.QDRANT_VECTOR_NAME: SimpleNamespace(size=2)}),
        ))
        self.points = [SimpleNamespace(id=1, payload={"content": "manual memory", "created": 1}),
                       SimpleNamespace(id=2, payload={"content": "missing source", "tags": {"lang": "en"}})]
        self.client = Mock()
        self.client.get_collection.return_value = self.info
        self.client.count.return_value.count = 2
        self.client.update_vectors.return_value.status = models.UpdateStatus.COMPLETED
        self.client.update_collection.side_effect = self.save_metadata
        self.enterContext(patch.object(vectorstore, "_get_client", return_value=self.client))

    def save_metadata(self, name, metadata):
        self.info.config.metadata = copy.deepcopy(metadata)
        return True

    def test_interruption_preserves_memory_ids_and_resumes_at_acknowledged_cursor(self):
        old_payloads = copy.deepcopy(self.points)
        self.client.scroll.side_effect = [([self.points[0]], 2), RuntimeError("interrupted"),
                                          ([self.points[1]], None)]
        with patch("imprint.embeddings.embed_documents_batch", return_value=[[0.0, 1.0]]) as embed:
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                migration.run()
            self.assertTrue(migration.pending(self.info))
            self.assertEqual(self.info.config.metadata["imprint_embedding_migration"]["offset"], 2)
            self.assertTrue(self.info.config.metadata["imprint_embedding_identity"].startswith("reindexing:"))
            migration.run()

        self.assertEqual([call.args[0] for call in embed.call_args_list], [["manual memory"], ["missing source"]])
        self.assertEqual([call.kwargs["offset"] for call in self.client.scroll.call_args_list], [None, 2, 2])
        self.assertEqual([call.args[1][0].id for call in self.client.update_vectors.call_args_list], [1, 2])
        self.assertEqual(self.points, old_payloads)
        self.assertEqual(self.info.config.metadata["imprint_embedding_identity"], config.embedding_identity())
        self.assertIsNone(self.info.config.metadata["imprint_embedding_migration"])
        self.assertEqual(self.info.config.metadata["other"], "keep")
        self.assertFalse(migration.pending(self.info))
        self.client.upsert.assert_not_called()
        self.client.delete.assert_not_called()

    def test_migration_discards_both_provisional_and_saved_vectors(self):
        self.points[0].payload.update(vector_identity='mlx', vector_provisional=True)
        self.points[1].payload.update(received_identity='mlx', received_vector='saved')
        self.client.scroll.return_value = (self.points, None)
        self.client.set_payload.return_value.status = models.UpdateStatus.COMPLETED
        self.client.delete_payload.return_value.status = models.UpdateStatus.COMPLETED
        with patch("imprint.embeddings.embed_documents_batch", return_value=[[0., 1.], [1., 0.]]):
            migration.run()
        # Both are relabelled before their vectors are written, so neither is
        # forwarded as the other runtime's: a migration keeps no saved copy.
        name, payload, ids = self.client.set_payload.call_args.args
        self.assertEqual((payload, ids), ({'vector_identity': 're-embedding'}, [1, 2]))
        fields = self.client.scroll.call_args.kwargs['with_payload']
        self.assertFalse(self.client.scroll.call_args.kwargs['with_vectors'])
        expected = ['vector_provisional', 'vector_identity', 'received_identity', 'received_vector']
        self.assertTrue(set(expected).issubset(fields))
        name, keys, ids = self.client.delete_payload.call_args.args
        self.assertEqual((name, ids), (config.collection_name(), [1, 2]))
        self.assertCountEqual(keys, expected)

    def test_schedule_enqueues_only_eligible_managed_workspaces(self):
        (config.get_data_dir() / "qdrant_storage").mkdir()
        self.client.get_collections.return_value.collections = [SimpleNamespace(name=config.collection_name("default"))]
        with patch.object(queue, "submit") as submit, patch.object(config, "get_known_workspaces", return_value=["default", "other"]):
            migration.schedule()
            submit.assert_called_once_with(migration.COMMAND, {}, "default")
            submit.reset_mock()
            with patch.object(config, "QDRANT_NO_SPAWN", True):
                migration.schedule()
            submit.assert_not_called()
        argv = queue._build_argv(migration.COMMAND, {}, job_id="a" * 32)
        self.assertEqual(argv[1:4], ["-P", "-m", "imprint.embedding_migration"])

    def test_read_only_embedding_does_not_download_the_mlx_checkpoint(self):
        from imprint import embeddings

        with patch.object(mlx_runtime, "snapshot") as download, patch.object(embeddings, "_model", None):
            with self.assertRaises(embeddings.ModelNotDownloaded):
                embeddings.embed_query("look up a memory")
            download.assert_not_called()
