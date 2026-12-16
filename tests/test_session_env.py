import ast
from pathlib import Path
import unittest

from imprint import session_env


class SessionEnvTests(unittest.TestCase):
    """Imprint's Cursor entries forward IMPRINT_WORKSPACE and IMPRINT_DISPATCH_RUN
    through ${env:NAME} references, which Cursor CLI leaves as written when the
    session has no such variable (ADR 0264)."""

    def test_an_unexpanded_or_empty_reference_is_unset(self):
        environ = {'IMPRINT_WORKSPACE': '${env:IMPRINT_WORKSPACE}', 'IMPRINT_DISPATCH_RUN': ' ',
                   'PATH': '/usr/bin', 'OTHER': '${env:OTHER}'}
        self.assertEqual(session_env.drop_unexpanded(environ), ['IMPRINT_WORKSPACE', 'IMPRINT_DISPATCH_RUN'])
        # Only the forwarded variables: the user's own entries stay as they are.
        self.assertEqual(environ, {'PATH': '/usr/bin', 'OTHER': '${env:OTHER}'})
        environ = {'IMPRINT_DISPATCH_RUN': '${IMPRINT_DISPATCH_RUN}'}
        self.assertEqual(session_env.drop_unexpanded(environ), ['IMPRINT_DISPATCH_RUN'])

    def test_a_forwarded_value_stays(self):
        environ = {'IMPRINT_WORKSPACE': 'work', 'IMPRINT_DISPATCH_RUN': 'r-4f2a'}
        self.assertEqual(session_env.drop_unexpanded(environ), [])
        self.assertEqual(environ, {'IMPRINT_WORKSPACE': 'work', 'IMPRINT_DISPATCH_RUN': 'r-4f2a'})
        self.assertFalse(session_env.unexpanded('${env:A} and more'))

    def test_the_entrys_client_wins_over_the_announced_one_and_is_not_inherited(self):
        # Grok introduces itself as Cursor; its entry says whose session it is (ADR 0446).
        self.addCleanup(session_env.take_client, {})
        environ = {'IMPRINT_CLIENT': ' grok ', 'PATH': '/usr/bin'}
        session_env.take_client(environ)
        self.assertEqual(environ, {'PATH': '/usr/bin'})
        self.assertEqual([session_env.client_name(name) for name in ('Cursor', None)], ['grok', 'grok'])
        for value in ('', '${IMPRINT_CLIENT}', 'Not a client', 'x' * 41):
            environ = {'IMPRINT_CLIENT': value}
            session_env.take_client(environ)
            self.assertEqual((environ, session_env.client_name('codex-mcp-client'), session_env.client_name(None)),
                             ({}, 'codex-mcp-client', None), value)

    def test_the_server_unsets_them_before_it_pins_its_workspace(self):
        main = ast.parse((Path(session_env.__file__).parent / '__main__.py').read_text(encoding='utf-8'))
        calls = [node.lineno for node in ast.walk(main) if isinstance(node, ast.Call)
                 and getattr(node.func, 'id', '') in ('drop_unexpanded', 'take_client')]
        imports = [node.lineno for node in ast.walk(main) if isinstance(node, ast.ImportFrom)
                   and node.module not in ('session_env',) and node.level]
        self.assertTrue(len(calls) == 2 and imports)
        self.assertLess(max(calls), min(imports))


if __name__ == '__main__':
    unittest.main()
