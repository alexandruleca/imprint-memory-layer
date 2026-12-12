"""Imprint Artifacts are agents' first pick for work made to be looked at
(ADR 0411): the MCP handshake in both profiles and every rules block carry
the same rule, and the built-in imprint-artifacts skill says how to write one
with the tools, Kinds and sandbox this release has."""
import asyncio
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import artifacts, config, registry, server

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'imprint/builtin_skills/imprint-artifacts/SKILL.md'


class FirstPickRuleTests(unittest.TestCase):
    def test_both_handshake_profiles_carry_the_rule_and_name_the_skill(self):
        for profile in (server._MCP_INSTRUCTIONS, server._CORE_INSTRUCTIONS):
            self.assertIn(server.ARTIFACT_RULE, profile)
            self.assertIn('imprint-artifacts', profile)

    def test_the_rules_blocks_carry_the_same_sentence(self):
        go = (ROOT / 'internal/instructions/instructions.go').read_text()
        [rule] = re.findall(r'^const ArtifactRule = "(.*)"$', go, re.M)
        self.assertEqual(rule, server.ARTIFACT_RULE)


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text()

    def test_the_release_lists_it_as_a_built_in(self):
        with tempfile.TemporaryDirectory() as data, patch.object(config, 'get_data_dir', return_value=Path(data)):
            [item] = [i for i in registry.list_all() if i['name'] == 'imprint-artifacts']
        self.assertEqual((item['kind'], item['origin'], item['state']), ('skill', 'builtin', 'active'))
        self.assertLessEqual(len(item['description']), registry.MAX_DESCRIPTION)
        self.assertIn('A-xxxxx', item['description'])

    def test_it_calls_only_the_artifact_tools_and_their_actions(self):
        tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
        calls = re.findall(r'`(\w+)\(action="(\w+)"', self.text)
        self.assertTrue(calls)
        for tool, action in calls:
            self.assertIn(tool, ('artifacts', 'artifact_edit'))
            self.assertIn(action, tools[tool].parameters['properties']['action']['enum'], tool)
        changes = re.findall(r'^   - `(\w+)` for', self.text, re.M)
        self.assertEqual(sorted(changes), ['edit', 'publish'])
        for action in changes:
            self.assertIn(action, tools['artifact_edit'].parameters['properties']['action']['enum'])

    def test_it_names_every_kind_and_every_allowed_cdn(self):
        for kind in artifacts.KINDS:
            self.assertIn(f'| `{kind}` |', self.text)
        for origin in artifacts.CDNS:
            self.assertIn(f'`{origin}`', self.text)

    def test_its_limits_are_the_stores(self):
        mb = 1024 * 1024
        self.assertIn(f'{artifacts.MAX_FILE // mb} MB and a Version {artifacts.MAX_VERSION // mb} MB in up to '
                      f'{artifacts.MAX_FILES} files', self.text)


if __name__ == '__main__':
    unittest.main()
