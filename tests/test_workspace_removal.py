"""What deleting a workspace leaves for later: stores another process has open
(T-stetq). A refused unlink stands in for Windows, where such a file stays."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from imprint import config, imprint_graph as kg, workspace_removal


class WorkspaceRemovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': temp.name, 'IMPRINT_WORKSPACE': ''}),
                     patch.dict(kg._conns, clear=True), patch.dict(kg._files, clear=True)):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(kg._close_all)
        config.register_workspace('trial')
        kg.add('api', 'uses', 'redis', workspace='trial')
        self.facts = config.graph_db_path('trial')

    def in_use(self):
        """Files cannot be deleted while this holds, as on Windows."""
        unlink = Path.unlink

        def refuse(path, missing_ok=False):
            if path.name.startswith('imprint_graph_') and path.exists():
                raise PermissionError(13, 'in use', str(path))
            unlink(path, missing_ok=missing_ok)
        return patch.object(Path, 'unlink', refuse)

    def test_an_open_store_is_emptied_at_once_and_deleted_at_the_next_start(self):
        with self.in_use():
            self.assertEqual(workspace_removal.leave('trial'), [self.facts.name])
            config.remove_workspace('trial')
            workspace_removal.finish()  # still open somewhere: kept for the start after this one
            self.assertTrue(self.facts.exists())
        self.assertEqual(kg.query(subject='api', workspace='trial'), [])  # the connection that held it
        self.assertNotIn(b'redis', b''.join(p.read_bytes() for p in self.data.glob('imprint_graph_trial*')))
        kg._close_all()
        workspace_removal.finish()
        self.assertEqual(list(self.data.glob('*trial*')), [])
        self.assertFalse((self.data / 'removed-workspaces.json').exists())

    def test_a_workspace_made_again_keeps_its_new_facts(self):
        with self.in_use():
            workspace_removal.leave('trial')
        config.remove_workspace('trial')
        config.register_workspace('trial')
        kg.add('web', 'uses', 'sqlite', workspace='trial')
        workspace_removal.finish()
        self.assertEqual([fact['object'] for fact in kg.query(subject='web', workspace='trial')], ['sqlite'])
        self.assertFalse((self.data / 'removed-workspaces.json').exists())

    def test_only_the_noted_workspaces_own_stores_are_deleted(self):
        kg.add('a', 'b', 'c', workspace='default')
        (self.data / 'removed-workspaces.json').write_text(
            '{"trial": ["imprint_graph.sqlite3", "../x.sqlite3"], "../up": ["x"], "default": ["imprint_graph.sqlite3"]}',
            encoding='utf-8')
        config.remove_workspace('trial')
        workspace_removal.finish()
        self.assertTrue(config.graph_db_path('default').exists())
        self.assertTrue(self.facts.exists())

    @unittest.skipIf(os.name == 'nt', 'Windows does not delete an open file')
    def test_facts_go_to_the_new_file_after_the_old_one_was_deleted(self):
        """The dashboard holds a connection to the store a command deleted."""
        for suffix in ('', '-shm', '-wal'):
            Path(f'{self.facts}{suffix}').unlink(missing_ok=True)
        with closing(sqlite3.connect(str(self.facts))) as other:  # another process makes the workspace again
            other.execute('PRAGMA journal_mode=WAL')
            other.execute('CREATE TABLE kept (x)')
            other.commit()
            kg.add('web', 'uses', 'sqlite', workspace='trial')
            self.assertEqual(other.execute('SELECT count(*) FROM facts').fetchone()[0], 1)
            self.assertEqual(other.execute('SELECT count(*) FROM kept').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
