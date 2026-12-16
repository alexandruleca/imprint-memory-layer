"""A process gives the embedding model's memory back when it stops embedding
(ADR 0464): every open agent chat has an MCP server of its own, and each kept
1 to 2 GB for the hours it lived."""
import sys
import threading
import time
import types
import unittest
import weakref
from unittest.mock import MagicMock, patch

from imprint import config, config_schema, embeddings, llama_runtime, mlx_runtime


@patch('imprint.mlx_runtime.enabled', new=lambda: False)
class IdleModelTests(unittest.TestCase):
    def setUp(self):
        self.loads = []
        for item in (patch.object(embeddings, '_model', None), patch.object(embeddings, '_last_used', 0.0),
                     patch.object(embeddings, '_load_model', side_effect=self.load),
                     patch.object(llama_runtime, '_loaded', weakref.WeakSet()),
                     patch.object(config, 'MODEL_IDLE_SECONDS', 120)):
            item.start()
            self.addCleanup(item.stop)

    def load(self, download):
        model = MagicMock()
        llama_runtime._loaded.add(model)
        self.loads.append(model)
        embeddings._model = model

    def test_an_idle_model_is_freed_and_the_next_call_loads_it_again(self):
        with patch.object(embeddings, '_free_later') as later:
            first = embeddings._load()
            later.assert_called_once_with(first, 120)
            embeddings._last_used = time.monotonic() - 121
            embeddings._free_if_idle(first)
            first.close.assert_called_once_with()
            self.assertIsNone(embeddings._model)
            second = embeddings._load()
        self.assertEqual(self.loads, [first, second])
        second.close.assert_not_called()

    def test_a_model_used_since_is_looked_at_again_when_its_time_is_up(self):
        with patch.object(embeddings, '_free_later') as later:
            model = embeddings._load()
            embeddings._last_used = time.monotonic() - 50
            embeddings._free_if_idle(model)
            again, seconds = later.call_args.args
        self.assertIs(again, model)
        self.assertAlmostEqual(seconds, 70, delta=5)
        self.assertIs(embeddings._model, model)
        model.close.assert_not_called()

    def test_every_embedding_call_counts_as_use(self):
        with patch.object(embeddings, '_free_later'):
            model = embeddings._load()
            embeddings._last_used = 0.0
            model.embed.return_value = [[1.0] * config.EMBEDDING_DIM]
            with patch.object(embeddings, '_fit', side_effect=lambda model, text: text):
                embeddings._embed_raw(['text'])
        self.assertLess(time.monotonic() - embeddings._last_used, 60)

    def test_a_call_in_progress_keeps_its_model(self):
        with patch.object(embeddings, '_free_later') as later:
            model = embeddings._load()
            embeddings._last_used = time.monotonic() - 121
            with embeddings._lock:  # As _embed_raw holds it.
                looking = threading.Thread(target=embeddings._free_if_idle, args=(model,))
                looking.start()
                looking.join(0.2)
                self.assertTrue(looking.is_alive())
                model.close.assert_not_called()
                embeddings._last_used = time.monotonic()
            looking.join(10)
            self.assertEqual(later.call_count, 2)
        model.close.assert_not_called()

    def test_a_timer_of_an_earlier_model_leaves_the_next_one(self):
        with patch.object(embeddings, '_free_later'):
            model = embeddings._load()
            embeddings._last_used = 0.0
            embeddings._free_if_idle(MagicMock())
        self.assertIs(embeddings._model, model)

    def test_zero_keeps_the_model_loaded(self):
        with patch.object(config, 'MODEL_IDLE_SECONDS', 0), patch.object(embeddings, '_free_later') as later:
            embeddings._load()
        later.assert_not_called()

    def test_the_timer_frees_it_by_itself(self):
        with patch.object(config, 'MODEL_IDLE_SECONDS', 0.05):
            model = embeddings._load()
            closed = threading.Event()
            model.close.side_effect = closed.set
            self.assertTrue(closed.wait(10))
            with embeddings._lock:
                self.assertIsNone(embeddings._model)

    def test_a_model_is_closed_once_when_exit_meets_its_timer(self):
        model = embeddings._load()
        llama_runtime.free(model)
        llama_runtime._free_loaded()
        model.close.assert_called_once_with()


class IdleSettingTests(unittest.TestCase):
    def test_it_takes_whole_seconds_up_to_a_day(self):
        self.assertEqual([config_schema.idle_seconds(value) for value in ('0', 120, '86400')], [0, 120, 86400])
        for wrong in (-1, 86401, 1.5, 'soon', True):
            with self.assertRaises(ValueError):
                config_schema.idle_seconds(wrong)


class MlxTests(unittest.TestCase):
    def test_closing_drops_the_weights_before_it_clears_the_cache(self):
        model = object.__new__(mlx_runtime.EmbeddingModel)
        model.backbone, model.tokenizer = object(), object()
        core = types.ModuleType('mlx.core')
        core.clear_cache = MagicMock(side_effect=lambda: self.assertIsNone(model.backbone))
        package = types.ModuleType('mlx')
        package.core = core
        with patch.dict(sys.modules, {'mlx': package, 'mlx.core': core}):
            model.close()
        core.clear_cache.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
