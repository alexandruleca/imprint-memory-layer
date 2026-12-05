"""A config.json or environment value Imprint cannot use is reported and
ignored, never fatal and never silently overwritten (docs/evaluation/reliability.md)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config_schema


class ConfigValidationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.json"
        environment = patch.dict(os.environ, {"IMPRINT_DATA_DIR": directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        for setting in config_schema.SETTINGS:
            os.environ.pop(setting.env, None)
        stopgaps = patch("imprint.dispatch.stopgaps.refuse_dispatched")
        stopgaps.start()
        self.addCleanup(stopgaps.stop)
        config_schema._reported.clear()

    def write(self, text):
        self.path.write_text(text)

    def test_unparseable_config_is_reported_with_its_file_and_its_defaults_apply(self):
        self.write('{"chunker": {"size_prose": 6000,')
        with self.assertLogs("imprint.config", "WARNING") as logs:
            self.assertEqual(config_schema.resolve("chunker.size_prose"), (6000, "default"))
            config_schema.resolve_all()
        self.assertEqual(len(logs.records), 1, "reported once, not on every read")
        self.assertIn(str(self.path), logs.output[0])

    def test_a_change_never_overwrites_a_config_it_cannot_read(self):
        original = '{"model": {"name": "kept"}, "chunker": {"size_prose": 6000,'
        self.write(original)
        with self.assertLogs("imprint.config", "WARNING"):
            with self.assertRaisesRegex(ValueError, "config.json"):
                config_schema.set_value("chunker.overlap", "300")
            with self.assertRaisesRegex(ValueError, "config.json"):
                config_schema.reset_value("model.name")
        self.assertEqual(self.path.read_text(), original)

    def test_a_config_that_is_not_an_object_is_never_overwritten(self):
        self.write("[1, 2, 3]")
        with self.assertLogs("imprint.config", "WARNING"):
            with self.assertRaisesRegex(ValueError, "config.json"):
                config_schema.set_value("chunker.overlap", "300")
        self.assertEqual(self.path.read_text(), "[1, 2, 3]")

    def test_the_dashboard_does_not_overwrite_a_config_it_cannot_read(self):
        from imprint import ui_mode
        self.write('{"model": {"name": "kept"},')
        with self.assertLogs("imprint.config", "WARNING"):
            self.assertIsNone(ui_mode.settle())
        self.assertEqual(self.path.read_text(), '{"model": {"name": "kept"},')

    def test_the_settings_page_reset_explains_a_config_it_cannot_read(self):
        from imprint import api
        self.write('{"model": {"name": "kept"},')
        with self.assertLogs("imprint.config", "WARNING"):
            response = api.api_config_reset("model.name")
        self.assertEqual(response.status_code, 400)
        self.assertIn("config.json", json.loads(response.body)["error"])
        self.assertEqual(self.path.read_text(), '{"model": {"name": "kept"},')

    def test_a_value_of_the_wrong_type_names_its_key_and_file_and_the_default_applies(self):
        self.write(json.dumps({"chunker": {"size_prose": "abc", "overlap": None}, "tagger": {"zero_shot": "maybe"}}))
        with self.assertLogs("imprint.config", "WARNING") as logs:
            rows = {row[0]: row[1:3] for row in config_schema.resolve_all()}
        self.assertEqual(rows["chunker.size_prose"], (6000, "default"))
        self.assertEqual(rows["chunker.overlap"], (400, "default"))
        self.assertEqual(rows["tagger.zero_shot"], (config_schema.SETTINGS_BY_KEY["tagger.zero_shot"].default, "default"))
        for key in ("chunker.size_prose", "chunker.overlap", "tagger.zero_shot"):
            self.assertTrue(any(key in line and str(self.path) in line for line in logs.output), key)

    def test_a_value_out_of_range_in_config_json_is_ignored(self):
        self.write(json.dumps({"chunker": {"hard_max": 0}, "model": {"dim": -5}, "qdrant": {"port": 70000}}))
        with self.assertLogs("imprint.config", "WARNING"):
            self.assertEqual(config_schema.resolve("chunker.hard_max"), (8000, "default"))
            self.assertEqual(config_schema.resolve("model.dim"), (1024, "default"))
            self.assertEqual(config_schema.resolve("qdrant.port"), (6333, "default"))

    def test_an_unusable_environment_variable_is_named_and_ignored(self):
        self.write(json.dumps({"chunker": {"size_prose": 5000}}))
        with patch.dict(os.environ, {"IMPRINT_CHUNK_SIZE_PROSE": "abc"}), \
             self.assertLogs("imprint.config", "WARNING") as logs:
            self.assertEqual(config_schema.resolve("chunker.size_prose"), (5000, "config"))
        self.assertIn("IMPRINT_CHUNK_SIZE_PROSE", logs.output[0])

    def test_config_set_refuses_values_out_of_range(self):
        for key, value in (("model.dim", "-5"), ("chunker.hard_max", "0"), ("chunker.size_prose", "0"),
                           ("qdrant.port", "70000"), ("qdrant.grpc_port", "0")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                config_schema.set_value(key, value)
        self.assertFalse(self.path.exists())
        self.assertEqual(config_schema.set_value("model.dim", "768"), 768)
        self.assertEqual(config_schema.set_value("qdrant.port", "17333"), 17333)
        self.assertEqual(config_schema.read_config(), {"model": {"dim": 768}, "qdrant": {"port": 17333}})

    def test_problems_lists_what_lookups_skip_without_reporting_it(self):
        self.write(json.dumps({"chunker": {"hard_max": 0}, "model": {"dim": 768}}))
        with patch.dict(os.environ, {"IMPRINT_QDRANT_PORT": "70000"}):
            found = config_schema.problems()
        self.assertEqual(len(found), 2, found)
        self.assertIn(f"ignoring chunker.hard_max = 0 in {self.path}", found[1])
        self.assertIn("ignoring IMPRINT_QDRANT_PORT='70000'", found[0])
        self.assertEqual(config_schema._reported, set())
        self.write("{")
        self.assertIn("is not valid JSON", config_schema.problems()[0])

    def test_booleans_in_config_json_keep_their_accepted_spellings(self):
        self.write(json.dumps({"tagger": {"zero_shot": "off", "llm": 1}, "ui": {"tutorials": "no"}}))
        self.assertEqual(config_schema.resolve("tagger.zero_shot"), (False, "config"))
        self.assertEqual(config_schema.resolve("tagger.llm"), (True, "config"))
        self.assertEqual(config_schema.resolve("ui.tutorials"), (False, "config"))

    # A key in config.json that is no setting is named, never silently ignored.

    def test_an_unknown_key_is_named_with_the_setting_it_resembles(self):
        self.write(json.dumps({"chunker": {"hardmax": 9000, "size_prose": 6000}, "modle": {"name": "x"}}))
        found = config_schema.problems()
        self.assertEqual(len(found), 2, found)
        self.assertIn(f"chunker.hardmax in {self.path} is no setting, so Imprint ignores it", found[0])
        self.assertIn("did you mean chunker.hard_max?", found[0])
        self.assertIn(f"modle in {self.path} is no setting", found[1])
        self.assertEqual(config_schema.resolve("chunker.size_prose"), (6000, "config"))

    def test_an_unknown_key_is_named_without_its_value(self):
        # It may be a credential under a mistyped name.
        self.write(json.dumps({"huggingface": {"tokn": "hf_" + "x" * 30}}))
        found = config_schema.problems()
        self.assertEqual(len(found), 1, found)
        self.assertIn("huggingface.tokn", found[0])
        self.assertNotIn("x" * 30, found[0])

    def test_known_settings_and_their_groups_are_not_reported(self):
        self.write(json.dumps({"collection": "memories", "chunker": {"hard_max": 9000},
                               "dispatch": {"github": {"floor": 30}}, "ui": {"mode": "advanced"}}))
        self.assertEqual(config_schema.problems(), [])

    def test_reset_removes_an_unknown_key_and_keeps_the_rest(self):
        self.write(json.dumps({"chunker": {"hardmax": 9000, "size_prose": 6000}}))
        self.assertTrue(config_schema.reset_value("chunker.hardmax"))
        self.assertEqual(json.loads(self.path.read_text()), {"chunker": {"size_prose": 6000}})
        with self.assertRaises(KeyError):
            config_schema.reset_value("chunker.hardmax")

    def test_reset_removes_an_unknown_group_whole(self):
        self.write(json.dumps({"modle": {"name": "x"}, "collection": "memories"}))
        self.assertTrue(config_schema.reset_value("modle"))
        self.assertEqual(json.loads(self.path.read_text()), {"collection": "memories"})

    def test_a_top_level_dotted_key_is_unknown_even_when_it_spells_a_setting(self):
        # Nested settings are nested objects; a literal "qdrant.port" key is ignored.
        self.write(json.dumps({"qdrant.port": 7000, "collection": "memories"}))
        found = config_schema.problems()
        self.assertTrue(any("qdrant.port" in line for line in found), found)
        self.assertEqual(config_schema.resolve("qdrant.port"), (6333, "default"))
        self.assertTrue(config_schema.reset_value("qdrant.port"))
        self.assertEqual(json.loads(self.path.read_text()), {"collection": "memories"})

    def test_reset_removes_a_literal_dotted_unknown_key(self):
        self.write(json.dumps({"chunker.hardmax": 5, "collection": "memories"}))
        self.assertTrue(config_schema.reset_value("chunker.hardmax"))
        self.assertEqual(json.loads(self.path.read_text()), {"collection": "memories"})


if __name__ == "__main__":
    unittest.main()
