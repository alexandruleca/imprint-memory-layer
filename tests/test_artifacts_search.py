"""Artifacts in memory search (ADR 0406): the source ``artifact/<id>`` holds
an Artifact's latest Version, search and recall name it with its link, the
library ranks Artifacts by the same search, and upkeep catches up what a
change left out."""

import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import models as qm

import test_upkeep
from imprint import artifacts, artifacts_tool, config, mcp_output, origin, read_api, recall, upkeep, \
    vectorstore as vs
from imprint.artifacts import search, store
from imprint.embeddings import ModelNotDownloaded
from imprint.tasks import USER, agent


AGENT = agent('conversation:one', name='artificer', client='claude-code')
DESCRIPTION = 'A pricing page with three plans. The person reviews its layout and copy.'
PAGE = ('<!DOCTYPE html><html><head><title>Plans</title><style>.card{color:red}</style></head><body>'
        '<nav>Home</nav><h1>Pricing for Grimforge Smithy</h1><p>The apprentice plan costs five crowns.</p>'
        '<script>console.log("hidden-script-text")</script><footer>Forged by hand</footer></body></html>')
PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 64


class SearchStore(test_upkeep.Store):
    """An in-memory vector store, fake embeddings, a data folder and the
    Artifacts' stores in two workspaces."""

    def setUp(self):
        super().setUp()
        config.register_workspace('work')
        query = patch('imprint.embeddings.embed_query', return_value=[1., 0., 0.])
        query.start()
        self.addCleanup(query.stop)

    def make(self, workspace='default', **overrides):
        given = dict(title='Pricing page', description=DESCRIPTION, files={'index.html': PAGE},
                     project_name='demo', actor=AGENT, workspace=workspace)
        given.update(overrides)
        return artifacts.create(**given)

    def chunks(self, artifact, workspace='default'):
        client, coll = vs._ensure_collection(workspace)
        points, _ = client.scroll(coll, scroll_filter=qm.Filter(must=[qm.FieldCondition(
            key='source', match=qm.MatchValue(value=search.source_of(artifact)))]), limit=500, with_payload=True)
        return sorted((point.payload for point in points), key=lambda p: p.get('chunk_index', 0))

    def held(self, artifact, workspace='default'):
        return '\n'.join(payload['content'] for payload in self.chunks(artifact, workspace))


class IndexTests(SearchStore):
    def test_publishing_replaces_the_source_with_the_latest_version_s_readable_text(self):
        state = self.make()
        self.assertEqual(search.pending(), [(state['id'], search._key(state))])
        self.assertGreater(search.index('default', state['id']), 0)
        payloads = self.chunks(state['id'])
        self.assertEqual({(p['project'], p['source_type'], p['origin']) for p in payloads},
                         {('demo', 'artifact', 'artifact')})
        held = self.held(state['id'])
        for shown in ('# Pricing page', f'Artifact {state["id"]} · page', DESCRIPTION,
                      'Pricing for Grimforge Smithy', 'The apprentice plan costs five crowns.', 'Forged by hand'):
            self.assertIn(shown, held)
        for markup in ('<h1>', 'hidden-script-text', 'color:red', '<!DOCTYPE'):
            self.assertNotIn(markup, held)
        self.assertEqual(search.pending(), [])

        state = artifacts.publish(state['id'], base=state['latest'], note='Name the guild plan',
                                  files={'index.html': PAGE.replace('apprentice plan costs five crowns',
                                                                    'guild plan costs nine crowns')}, actor=AGENT)
        self.assertEqual(search.pending(), [(state['id'], search._key(state))])
        search.index('default', state['id'])
        held = self.held(state['id'])
        self.assertIn('The guild plan costs nine crowns.', held)
        self.assertIn('Latest change: Name the guild plan', held)
        self.assertNotIn('apprentice', held)
        self.assertEqual(search.pending(), [])

    def test_each_kind_gives_its_readable_text_and_an_image_only_its_words(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'shot.png').write_bytes(PNG)
            image = self.make(title='Forge photo', files=None, paths={'shot.png': str(Path(folder) / 'shot.png')},
                              roots=[os.path.realpath(folder)])
        cases = {
            'document': (self.make(title='Rune notes', files={'notes.md': '# Runes\n\nThe rune of binding holds.'}),
                         ['# Runes', 'The rune of binding holds.']),
            'diagram': (self.make(title='Smelting flow', files={'flow.mmd': 'graph TD; Smelt --> Forge'}),
                        ['graph TD; Smelt --> Forge']),
            'svg': (self.make(title='Order flow', files={'flow.svg': (
                '<svg xmlns="http://www.w3.org/2000/svg"><title>Order flow</title><style>.a{fill:red}</style>'
                '<path d="M0 0L10 10"/><text x="1">Checkout <tspan>step</tspan></text></svg>')}),
                    ['Order flow', 'Checkout', 'step']),
            'code': (self.make(title='Forge script', files={'forge.py': 'def forge():\n    return "anvil"\n'}),
                     ['def forge():\n    return "anvil"']),
        }
        for kind, (state, shown) in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(state['kind'], kind)
                search.index('default', state['id'])
                held = self.held(state['id'])
                for text in shown:
                    self.assertIn(text, held)
                self.assertNotIn('fill:red', held)
                self.assertNotIn('<text', held)
        search.index('default', image['id'])
        held = self.held(image['id'])
        self.assertIn('# Forge photo', held)
        self.assertIn(DESCRIPTION, held)
        self.assertNotIn('PNG', held)

    def test_a_page_s_scripts_and_styles_stay_out_and_its_other_pages_come_in(self):
        state = self.make(files={'index.html': PAGE, 'about.html': '<p>Founded in the Iron Hills.</p>',
                                 'app.js': 'const secretSauce = 1', 'style.css': '.x{color:blue}'})
        search.index('default', state['id'])
        held = self.held(state['id'])
        self.assertIn('## index.html', held)
        self.assertIn('## about.html\n\nFounded in the Iron Hills.', held)
        self.assertLess(held.index('## index.html'), held.index('## about.html'))
        self.assertNotIn('secretSauce', held)
        self.assertNotIn('color:blue', held)

    def test_a_long_version_is_cut_and_says_so(self):
        state = self.make(title='Saga', files={'saga.md': 'Verse of the deep forge. ' * 400})
        with patch.object(search, 'TEXT_CHARS', 1000):
            body = search.text(state, 'default')
        self.assertIn('[The rest of this Version is not indexed.]', body)
        self.assertLess(len(body), 1500)

    def test_renaming_and_moving_index_it_again_under_its_new_project(self):
        state = self.make()
        search.index('default', state['id'])
        artifacts.rename(state['id'], 'Guild prices', actor=AGENT)
        state = artifacts.move(state['id'], 'ledger', actor=AGENT)
        self.assertEqual([artifact for artifact, _ in search.pending()], [state['id']])
        search.index('default', state['id'])
        self.assertEqual({p['project'] for p in self.chunks(state['id'])}, {'ledger'})
        self.assertIn('# Guild prices', self.held(state['id']))
        no_project = artifacts.move(state['id'], None, actor=AGENT)
        search.index('default', no_project['id'])
        self.assertEqual({p['project'] for p in self.chunks(state['id'])}, {search.NO_PROJECT})

    def test_deleting_purges_the_source_and_a_purge_can_also_come_from_catch_up(self):
        first, second = self.make(), self.make(title='Rune notes', files={'notes.md': 'The rune of binding holds.'})
        for state in (first, second):
            search.index('default', state['id'])
        artifacts.delete(first['id'], actor=USER)
        search.purge('default', first['id'])
        self.assertEqual(self.chunks(first['id']), [])
        self.assertEqual(search.pending(), [])
        # A delete that arrived by sync, or a dashboard that did not purge: catch-up does.
        artifacts.delete(second['id'], actor=USER)
        self.assertEqual(search.pending(), [(second['id'], '')])
        self.assertEqual(search.catch_up('default'), 1)
        self.assertEqual(self.chunks(second['id']), [])
        self.assertEqual(search.pending(), [])

    def test_each_workspace_indexes_into_its_own_collection(self):
        state = self.make(workspace='work')
        self.assertEqual(search.pending('default'), [])
        search.index('work', state['id'])
        self.assertTrue(self.chunks(state['id'], 'work'))
        self.assertEqual(self.chunks(state['id'], 'default'), [])

    def test_a_version_whose_files_have_not_arrived_waits_for_them(self):
        state = self.make()
        entry = artifacts.version_of(state, None)['files'][0]
        store.file_path('default', entry['sha256']).unlink()
        self.assertEqual(search.pending(), [])
        with self.assertRaisesRegex(LookupError, 'does not hold file'):
            search.index('default', state['id'])


class ReidentifiedTests(SearchStore):
    """Sync gives one of two Artifacts that drew the same id a new one
    (ADR 0408): search follows each to the id it now has."""

    def swap(self):
        from imprint.artifacts.sync import SYSTEM, _actor
        forge = self.make(title='Forge ledger', files={'notes.md': 'The forge ledger counts every anvil sold.'},
                          project_name='alpha')
        search.index('default', forge['id'])
        rune = self.make(title='Rune notes', files={'notes.md': 'The rune of binding holds the anvil.'},
                         project_name='beta')
        old = forge['id']
        with store.writing('default') as conn:
            store.append(conn, forge['uid'], 'reidentified', {'id': 'A-zzzzz', 'was': old}, _actor(SYSTEM))
            store.project(conn, forge['uid'])
            store.append(conn, rune['uid'], 'reidentified', {'id': old, 'was': rune['id']}, _actor(SYSTEM))
            store.project(conn, rune['uid'])
        return old

    def test_each_artifact_is_found_under_the_id_it_now_has(self):
        old = self.swap()
        self.assertEqual(sorted(artifact for artifact, _ in search.pending()), sorted([old, 'A-zzzzz']))
        self.assertEqual(search.catch_up('default'), 2)
        self.assertEqual(search.pending(), [])
        self.assertIn('forge ledger counts', self.held('A-zzzzz'))
        self.assertEqual({p['project'] for p in self.chunks('A-zzzzz')}, {'alpha'})
        self.assertNotIn('forge ledger', self.held(old))
        self.assertIn('rune of binding', self.held(old))
        self.assertEqual({p['project'] for p in self.chunks(old)}, {'beta'})
        self.assertIn('Rune notes', search.hit_label(search.source_of(old), 'default'))
        self.assertEqual(search.rank('forge ledger anvil sold', 'default')[0][0], 'A-zzzzz')

    def test_either_order_of_indexing_ends_the_same(self):
        old = self.swap()
        search.index('default', old)
        search.index('default', 'A-zzzzz')
        self.assertEqual(search.pending(), [])
        self.assertNotIn('forge ledger', self.held(old))
        self.assertIn('forge ledger counts', self.held('A-zzzzz'))

    def test_deleting_the_one_with_the_new_id_settles_in_one_catch_up(self):
        old = self.swap()
        search.catch_up('default')
        artifacts.delete('A-zzzzz', actor=USER)
        search.purge('default', 'A-zzzzz')
        search.catch_up('default')
        self.assertEqual(search.pending(), [])
        self.assertEqual(self.chunks('A-zzzzz'), [])
        self.assertIn('rune of binding', self.held(old))

    def test_deleting_it_before_search_follows_it_leaves_no_old_text_behind(self):
        old = self.swap()
        artifacts.delete('A-zzzzz', actor=USER)
        search.catch_up('default')
        self.assertEqual(search.pending(), [])
        self.assertNotIn('forge ledger', self.held(old))
        self.assertIn('rune of binding', self.held(old))


class OriginTests(unittest.TestCase):
    def test_artifact_sources_have_their_own_origin_and_the_agent_authored_tier(self):
        record = {'source': 'artifact/A-7k2pq', 'source_type': 'artifact', 'type': 'architecture'}
        self.assertEqual(origin.for_write(record), 'artifact')
        self.assertEqual(origin.for_write({'origin': 'artifact'}, imported=True), 'artifact')
        self.assertEqual(origin.trust({**record, 'origin': 'artifact'}), 'T1')
        self.assertEqual(origin.label({**record, 'origin': 'artifact'}), 'origin:artifact')


class AfterChangeTests(SearchStore):
    def settle(self):
        worker = search._worker
        if worker is not None:
            worker.join(30)
            self.assertFalse(worker.is_alive())

    def change(self, action, **given):
        return artifacts_tool.change(action, actor=AGENT, roots=[], session_project='demo', workspace='default',
                                     **given)

    def test_an_agent_s_changes_are_indexed_in_the_background(self):
        with patch.object(search, '_model_here', return_value=True):
            text = self.change('create', title='Pricing page', description=DESCRIPTION, files={'index.html': PAGE})
            self.settle()
            state = artifacts.listing()[0]
            self.assertTrue(text.startswith(f'Created {state["id"]} v1'))
            self.assertIn('Pricing for Grimforge Smithy', self.held(state['id']))
            self.change('edit', artifact=state['id'], base=state['latest'], note='Rename the smithy',
                        edits=[{'old': 'Grimforge', 'new': 'Runehall'}])
            self.settle()
            self.assertIn('Pricing for Runehall Smithy', self.held(state['id']))
            self.change('rename', artifact=state['id'], title='Runehall prices')
            self.settle()
            self.assertIn('# Runehall prices', self.held(state['id']))
        self.assertEqual(search.pending(), [])

    def test_a_failure_to_index_never_fails_the_change_and_upkeep_catches_up(self):
        with patch.object(search, '_model_here', return_value=True), \
                patch.object(search, 'index', side_effect=RuntimeError('the store is down')), \
                self.assertLogs('imprint.artifacts.search', 'WARNING') as logs:
            text = self.change('create', title='Pricing page', description=DESCRIPTION, files={'index.html': PAGE})
            self.settle()
        self.assertTrue(text.startswith('Created A-'), text)
        self.assertIn('the store is down', '\n'.join(logs.output))
        state = artifacts.listing()[0]
        self.assertEqual([artifact for artifact, _ in search.pending()], [state['id']])
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn(f'{state["id"]}: ', out)
        self.assertIn('Pricing for Grimforge Smithy', self.held(state['id']))

    def test_without_the_embedding_model_a_change_leaves_the_artifact_to_upkeep(self):
        self.assertFalse(search._model_here())  # a data folder that never downloaded it
        with patch.object(search, 'index', side_effect=AssertionError('indexed during the change')):
            self.change('create', title='Pricing page', description=DESCRIPTION, files={'index.html': PAGE})
        self.assertIsNone(search._worker)
        self.assertEqual(len(search.pending()), 1)


class UpkeepTests(SearchStore):
    def test_what_is_due_is_read_from_the_artifacts_store_never_the_vector_store(self):
        state = self.make()
        with patch.object(vs, '_get_client', side_effect=AssertionError('store reached')), \
                patch.object(vs, '_ensure_collection', side_effect=AssertionError('store reached')):
            self.assertIn(('default', 'artifacts'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn(f'{state["id"]}: ', out)
        self.assertNotIn(('default', 'artifacts'), upkeep.due(fresh=True))
        self.assertTrue(self.chunks(state['id']))

    def test_a_dry_run_names_the_artifact_and_changes_nothing(self):
        state = self.make()
        code, out = self.run_upkeep(dry_run=True)
        self.assertIn(f'would index {state["id"]} for search', out)
        self.assertEqual(self.chunks(state['id']), [])

    def test_one_that_fails_waits_a_week_or_until_it_changes(self):
        state = self.make()
        with patch.object(search, 'index', side_effect=ValueError('cannot chunk it')):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn('not indexed: cannot chunk it', out)
        self.assertNotIn(('default', 'artifacts'), upkeep.due(fresh=True))
        later = time.time() + (upkeep.RETRY_DAYS + 1) * 86400
        with patch.object(upkeep.time, 'time', return_value=later):
            self.assertIn(('default', 'artifacts'), upkeep.due(fresh=True))
        artifacts.rename(state['id'], 'Guild prices', actor=AGENT)
        self.assertIn(('default', 'artifacts'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn('# Guild prices', self.held(state['id']))
        self.assertEqual(self.ledger('artifacts').get('failed'), {})

    def test_a_store_too_busy_to_answer_ends_the_run_without_marking_the_artifact(self):
        self.make()
        with patch.object(search, 'index', side_effect=TimeoutError('timed out')):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn('too busy', out)
        self.assertEqual(self.ledger('artifacts').get('failed'), {})


class SearchOutputTests(SearchStore):
    def setUp(self):
        super().setUp()
        self.state = self.make(workspace='work')
        search.index('work', self.state['id'])
        self.label = (f'artifact:{self.state["id"]} "Pricing page" '
                      f'http://127.0.0.1:8420/artifacts/?id={self.state["id"]}&workspace=work')

    def test_search_names_an_artifact_hit_with_its_title_and_link(self):
        for detail in ('compact', 'full'):
            with self.subTest(detail=detail):
                text = read_api.search('Grimforge Smithy pricing', workspace='work', detail=detail, max_chars=6000)
                self.assertIn(self.label, text)

    def test_recall_names_it_in_its_own_workspace_with_or_without_a_plan(self):
        with patch.object(recall, 'local_model', return_value=('', '')):
            plain = recall.run('Grimforge Smithy pricing', None, 6000, False, 'work')
            planned = recall.run('Grimforge Smithy pricing', [
                {'tool': 'search', 'args': {'query': 'Grimforge Smithy'}},
                {'tool': 'file_chunks', 'args': {'source': search.source_of(self.state['id'])}}], 6000, False, 'work')
        self.assertIn(self.label, plain)
        self.assertIn(self.label, planned)

    def test_a_deleted_artifact_s_leftover_hit_says_so(self):
        artifacts.delete(self.state['id'], actor=USER, workspace='work')
        meta = mcp_output.memory_meta({'id': 'x', 'source': search.source_of(self.state['id'])}, 'id:x', 'work')
        self.assertIn(f'artifact:{self.state["id"]} (deleted)', meta)
        self.assertEqual(search.hit_label('artifact/A-zzzzz', 'work'),
                         'artifact:A-zzzzz http://127.0.0.1:8420/artifacts/?id=A-zzzzz&workspace=work')

    def test_other_sources_get_no_artifact_label(self):
        meta = mcp_output.memory_meta({'id': 'x', 'source': 'src/artifact.py'}, 'id:x', 'work')
        self.assertFalse(any(item.startswith('artifact:') for item in meta))


class RankTests(SearchStore):
    def setUp(self):
        super().setUp()
        self.page = self.make()
        self.notes = self.make(title='Rune notes', files={'notes.md': 'The rune of binding holds the anvil.'})
        for state in (self.page, self.notes):
            search.index('default', state['id'])
        vs.store('Grimforge Smithy pricing was argued over at length.', project='demo', source='notes/meeting')

    def test_only_artifacts_rank_best_first_by_the_same_hybrid_search(self):
        ranked = search.rank('Grimforge Smithy', 'default')
        self.assertEqual(ranked[0][0], self.page['id'])
        self.assertEqual({artifact for artifact, _ in ranked}, {self.page['id'], self.notes['id']})
        self.assertEqual([score for _, score in ranked], sorted((score for _, score in ranked), reverse=True))
        self.assertEqual(search.rank('Grimforge Smithy', 'default', limit=1), ranked[:1])

    def test_without_the_model_exact_terms_rank_and_unrelated_artifacts_drop_out(self):
        # Qdrant's in-memory text match is case-sensitive; the server's full-text index is not.
        with patch('imprint.embeddings.embed_query', side_effect=ModelNotDownloaded('not here')):
            ranked = search.rank('five crowns', 'default')
        self.assertEqual([artifact for artifact, _ in ranked], [self.page['id']])

    def test_a_deleted_artifact_never_ranks_and_an_empty_library_reads_nothing(self):
        artifacts.delete(self.page['id'], actor=USER)
        self.assertEqual([artifact for artifact, _ in search.rank('Grimforge Smithy', 'default')], [self.notes['id']])
        self.assertEqual(search.rank('   ', 'default'), [])
        with patch.object(vs, 'search', side_effect=AssertionError('searched')):
            self.assertEqual(search.rank('Grimforge', 'work'), [])


class SourceNameTests(unittest.TestCase):
    def test_sources_name_artifacts_in_their_stored_form(self):
        self.assertEqual(search.source_of('a-7K2PQ'), 'artifact/A-7k2pq')
        self.assertEqual(search.artifact_of('artifact/A-7k2pq'), 'A-7k2pq')
        self.assertIsNone(search.artifact_of('recording/abc'))
        self.assertIsNone(search.artifact_of('artifact/'))


if __name__ == '__main__':
    logging.basicConfig()
    unittest.main()
