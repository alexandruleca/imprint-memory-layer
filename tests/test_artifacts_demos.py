"""Demos (ADR 0419): a Presentation saved by the person as an Artifact of
Kind demo, its recorded events beside demo.json and the presented Version's
files under presented/, replayed by Imprint's player at the Artifact origin
and in a Public link's bundle, keeping the Version it presents from pruning.
The player itself is tested in imprint/ui/tests/demo-player.spec.ts and
demo-player-safety.spec.ts."""

import contextlib
import io
import json
import os
import re
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from imprint import artifacts, artifacts_tool, cli_artifacts, config
from imprint.artifacts import bundle, demos, files as F, origin, render, search, store, sync as artifact_sync, \
    thumbnails
from imprint.tasks.actors import SYSTEM

import test_artifacts_sync as S
from dashboard_client import dashboard_client
from test_artifacts import AGENT, DESCRIPTION, GITHUB_TOKEN, PNG, ArtifactsTestCase
from test_artifacts_origin import HOST, get

ROOT = Path(__file__).resolve().parent.parent
T0 = 1_765_000_000_000
LINK = 'abcdefghijklmnopqrstuvwx'
PAGE = ('<!DOCTYPE html><html><head><link rel="stylesheet" href="style.css"></head><body><main>'
        '<h1>Launch plan</h1><p id="status">Status: draft</p><img src="img/dot.png"></main></body></html>')


def rr(kind, at, **data):
    return {'k': 'rr', 'e': {'type': kind, 'timestamp': T0 + at, 'data': data}}


def snapshot(at=17, status='Status: draft'):
    """A full snapshot naming the presented Version's files by the stand-in."""
    return rr(2, at, initialOffset={'left': 0, 'top': 0}, node={'type': 0, 'id': 1, 'childNodes': [
        {'type': 2, 'id': 2, 'tagName': 'link', 'attributes': {'rel': 'stylesheet', 'href': demos.STAND_IN + 'style.css'},
         'childNodes': []},
        {'type': 2, 'id': 3, 'tagName': 'p', 'attributes': {'id': 'status'},
         'childNodes': [{'type': 3, 'id': 4, 'textContent': status}]},
        {'type': 2, 'id': 5, 'tagName': 'img', 'attributes': {'src': demos.STAND_IN + 'img/dot.png'}, 'childNodes': []}]})


def recording(version, *, name='Alex'):
    """A Presentation's batches as the dashboard posts them: a key batch,
    events, then a key batch repeating the meta, a snapshot and the current
    Chapter, and the end."""
    meta = {'k': 'meta', 'name': name, 'version': version, 'base': demos.STAND_IN}
    status = {'k': 'chapter', 'title': 'Status', 't': T0 + 1100}
    return [
        {'key': True, 'events': [meta, rr(4, 0, href=demos.STAND_IN, width=1000, height=640), snapshot(),
                                 {'k': 'chapter', 'title': 'Overview', 't': T0}]},
        {'key': False, 'events': [
            {'k': 'where', 'heading': 'Launch plan', 't': T0 + 300},
            {'k': 'annotation', 'id': 'a1', 'op': 'add', 'shape': 'callout', 'text': 'Our launch', 't': T0 + 600,
             'pin': {'type': 'element', 'path': 'main:nth-of-type(1) > h1:nth-of-type(1)', 'x': .1, 'y': .5},
             'to': None},
            status,
            {'k': 'comment', 'id': 'C-7k2pq', 'op': 'add', 'author': 'visitor', 'name': 'Dana', 'label': '1',
             'text': 'Is Monday   firm?', 't': T0 + 1600, 'pin': None},
            rr(3, 1700, source=0, texts=[{'id': 4, 'value': 'Status: ready'}], attributes=[], removes=[], adds=[]),
            {'k': 'nonsense'}, {'k': 'rr', 'e': 'not an event'},
        ]},
        {'key': True, 'events': [meta, snapshot(2400, 'Status: ready'), status]},
        {'key': False, 'events': [
            {'k': 'comment', 'id': 'C-p3rs0', 'op': 'add', 'author': 'person', 'text': 'We ship on Monday',
             't': T0 + 2600, 'pin': None},
            {'k': 'chapter', 'title': '  Risks\n', 't': T0 + 2800},
            rr(3, 3000, source=1, positions=[{'x': 10, 'y': 20, 'id': 1, 'timeOffset': 0}]),
            {'k': 'end', 'reason': 'stopped'}]},
    ]


class DemoTestCase(ArtifactsTestCase):
    def presented(self, **given):
        folder = self.data / 'upload'
        folder.mkdir(exist_ok=True)
        (folder / 'dot.png').write_bytes(PNG)
        return artifacts.create(title='Launch plan', description=DESCRIPTION, actor=AGENT, roots=[os.path.realpath(folder)],
                                project_name='rocket', files={'index.html': PAGE, 'style.css': 'h1{color:#9a3412}',
                                                              'notes.txt': 'Not named by the recording.'},
                                paths={'img/dot.png': str(folder / 'dot.png')}, **given)

    def saved(self, presented=None, **given):
        presented = presented or self.presented()
        given.setdefault('link', LINK)
        return presented, demos.save(presented['id'], recording(presented['latest']), **given)

    def demo_file(self, state, path, workspace='default'):
        item = next(f for f in artifacts.version_of(state, None)['files'] if f['path'] == path)
        return store.get_file(workspace, item['sha256'])


class KindTests(DemoTestCase):
    def test_a_demo_is_a_kind_agents_never_publish(self):
        self.assertNotIn('demo', artifacts.KINDS)
        self.assertEqual(artifacts.SHOWN_KINDS, (*artifacts.KINDS, 'demo'))
        with self.assertRaisesRegex(ValueError, 'saved from a Presentation'):
            artifacts.create(title='Fake', description=DESCRIPTION, actor=AGENT, kind='demo',
                             files={'demo.json': '{}'})
        _, saved = self.saved()
        demo = saved['state']
        with self.assertRaisesRegex(ValueError, 'is a Demo'):
            artifacts.publish(demo['id'], base=demo['latest'], files={'demo.json': '{}'}, note='x', actor=AGENT)
        with self.assertRaisesRegex(ValueError, 'is a Demo'):
            artifacts.edit(demo['id'], base=demo['latest'], edits=[{'old': 'Alex', 'new': 'Bob'}], note='x',
                           actor=AGENT)
        self.assertIn('is a Demo', artifacts_tool.change('publish', artifact=demo['id'], base=demo['latest'],
                                                         files={'a.css': ''}, note='x', actor=AGENT, roots=[],
                                                         session_project=None, workspace='default'))
        # The person's own changes of it stay: renaming, restoring, deleting.
        artifacts.rename(demo['id'], 'Launch walkthrough')
        self.assertEqual(artifacts.get(demo['id'])['title'], 'Launch walkthrough')


class SaveTests(DemoTestCase):
    def test_saving_makes_a_demo_of_the_presented_version(self):
        presented, saved = self.saved()
        demo = saved['state']
        version = artifacts.version_of(demo, None)
        self.assertEqual((demo['kind'], demo['title'], demo['project'], demo['number']),
                         ('demo', 'Demo of Launch plan', 'rocket', 1))
        # Its own files, and the presented Version's under presented/: the same stored files, no second copy.
        self.assertEqual((version['entry'], sorted(f['path'] for f in version['files'])),
                         ('demo.json', ['demo.json', 'events.jsonl', 'presented/img/dot.png', 'presented/index.html',
                                        'presented/notes.txt', 'presented/style.css']))
        shown = {f['path']: f for f in artifacts.version_of(presented, None)['files']}
        for item in version['files']:
            if item['path'].startswith('presented/'):
                self.assertEqual(item, {**shown[item['path'][len('presented/'):]], 'path': item['path']})
        self.assertEqual((saved['carried'], saved['left_out']), (4, []))
        self.assertEqual((version['by']['kind'], version['note']), ('user', 'Saved from a Presentation of v1'))
        self.assertEqual(version['presents'], {'artifact': presented['uid'], 'version': presented['latest'],
                                               'link': LINK})
        self.assertIn('0:03 long', demo['description'])
        manifest = json.loads(self.demo_file(demo, 'demo.json'))
        self.assertEqual(manifest, {
            'format': 1, 'title': 'Demo of Launch plan',
            'presented': {'artifact': presented['id'], 'version': presented['latest'], 'number': 1,
                          'title': 'Launch plan'},
            'link': LINK, 'presenter': 'Alex', 'started_at': T0, 'length': 3000,
            # Each Chapter once, though key batches repeat the current one; titles on one line.
            'chapters': [{'title': 'Overview', 'at': 0}, {'title': 'Status', 'at': 1100}, {'title': 'Risks', 'at': 2800}],
            'events': ['events.jsonl']})
        # One event per line, compact, in the order the dashboard posted them; malformed ones left out.
        posted = [e for batch in recording(presented['latest']) for e in batch['events'] if demos._valid(e)]
        lines = self.demo_file(demo, 'events.jsonl').decode('utf-8').splitlines()
        self.assertEqual([json.loads(line) for line in lines], posted)
        self.assertEqual(lines[0], '{"k":"meta","name":"Alex","version":"%s","base":"%s"}'
                         % (presented['latest'], demos.STAND_IN))
        used = sum(demos.event_bytes(e) for e in posted)
        self.assertEqual(used, len(self.demo_file(demo, 'events.jsonl')))
        self.assertEqual({k: saved[k] for k in ('kept', 'cut', 'dropped', 'redacted', 'length')},
                         {'kept': len(posted), 'cut': 0, 'dropped': 2, 'redacted': {}, 'length': 3000})
        self.assertEqual(saved['usage'], demos.usage(used, sum(shown[path]['size'] for path in shown)))
        # The presented Artifact keeps it, without counting as a change of its own.
        held = artifacts.get(presented['id'])
        self.assertEqual(held['demos'], [{'demo': demo['uid'], 'versions': [presented['latest']]}])
        self.assertEqual(held['updated_at'], presented['updated_at'])

    def test_the_persons_place_and_pointer_are_left_out_of_a_demo_without_counting_as_malformed(self):
        # ADR 0426: a Presentation also carries the person's place and pointer as spots of content, for visitors
        # who follow in their own copy. The player replays the person's own view, whose rrweb events carry both.
        presented = self.presented()
        batches = recording(presented['latest'])
        spot = {'type': 'element', 'path': 'main:nth-of-type(1) > h1:nth-of-type(1)', 'x': .5, 'y': .2}
        batches[0]['events'] += [{'k': 'canvas', 'view': {'screen': 'home'}},
                                 {'k': 'place', 'page': 'index.html', 'spot': spot, 't': T0},
                                 {'k': 'pointer', 'at': {'page': 'index.html', 'spot': spot}, 't': T0}]
        batches.insert(1, {'key': False, 'events': [{'k': 'pointer', 'at': None, 't': T0 + 50}]})
        saved = demos.save(presented['id'], batches, link=LINK)
        lines = self.demo_file(saved['state'], 'events.jsonl').decode('utf-8').splitlines()
        kinds = {json.loads(line)['k'] for line in lines}
        self.assertFalse(kinds & {'place', 'pointer', 'canvas'}, kinds)
        posted = [e for batch in recording(presented['latest']) for e in batch['events'] if demos._valid(e)]
        self.assertEqual((saved['kept'], saved['dropped']), (len(posted), 2))
        self.assertEqual([json.loads(line) for line in lines], posted)

    def test_the_dashboard_and_the_server_leave_the_same_kinds_out_of_a_demo(self):
        source = (ROOT / 'imprint/ui/src/lib/present-protocol.ts').read_text(encoding='utf-8')
        found = re.search(r'export const LIVE_ONLY_KINDS: ReadonlySet<PresentEvent\["k"\]> = new Set\(\[([^\]]*)\]\);', source)
        self.assertIsNotNone(found)
        self.assertEqual(sorted(re.findall(r'"([a-z]+)"', found.group(1))), sorted(demos.LIVE_ONLY))
        self.assertFalse(set(demos.LIVE_ONLY) & set(demos.EVENT_KINDS))
        self.assertIn('LIVE_ONLY_KINDS.has(', (ROOT / 'imprint/ui/src/lib/demo-recording.ts').read_text(encoding='utf-8'))

    def test_saving_again_into_a_chosen_demo_adds_a_version_and_otherwise_makes_another(self):
        presented, first = self.saved()
        demo = first['state']
        later = artifacts.publish(presented['id'], base=presented['latest'], files={'style.css': 'h1{}'}, note='Two',
                                  actor=AGENT)
        again = demos.save(presented['id'], recording(later['latest']), link=LINK, demo=demo['id'], title='')
        state = again['state']
        self.assertEqual((state['id'], state['number'], state['title']), (demo['id'], 2, 'Demo of Launch plan'))
        self.assertEqual(artifacts.version_of(state, None)['note'], 'Saved again from a Presentation of v2')
        self.assertEqual(artifacts.get(presented['id'])['demos'],
                         [{'demo': demo['uid'], 'versions': sorted([presented['latest'], later['latest']])}])
        other = demos.save(presented['id'], recording(later['latest']), title='Second run')['state']
        self.assertNotEqual(other['id'], demo['id'])
        self.assertEqual((other['title'], json.loads(self.demo_file(other, 'demo.json'))['link']), ('Second run', None))
        # The Version may be named, whatever the meta says.
        named = demos.save(presented['id'], recording(later['latest']), version='v1')['state']
        self.assertEqual(artifacts.version_of(named, None)['presents']['version'], presented['latest'])
        with self.assertRaisesRegex(ValueError, 'not a Demo'):
            demos.save(presented['id'], recording(later['latest']), demo=presented['id'])
        with self.assertRaisesRegex(ValueError, 'is a Demo itself'):
            demos.save(demo['id'], recording(later['latest']))

    def test_what_cannot_be_saved_is_refused(self):
        presented = self.presented()
        version = presented['latest']
        cases = {
            'no batches': ([], {}, 'batches'),
            'not batches': ([{'events': 'x'}], {}, 'Each batch'),
            'no full snapshot': ([{'key': True, 'events': [recording(version)[0]['events'][0], rr(4, 0)]}], {},
                                 'no full snapshot'),
            'no Version named': ([{'key': True, 'events': [snapshot()]}], {}, 'Name the presented Version'),
            'a link that is not one': (recording(version), {'link': 'https://share.example/x'}, 'Public link'),
            'a long title': (recording(version), {'title': 'x' * 300}, 'title'),
        }
        for reason, (batches, given, message) in cases.items():
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, message):
                demos.save(presented['id'], batches, **given)
        with self.assertRaises(LookupError):
            demos.save('A-zzzzz', recording(version))
        self.assertEqual(len(artifacts.listing()), 1)

    def test_only_the_person_saves_a_demo(self):
        presented = self.presented()
        for actor in (AGENT, SYSTEM):
            with self.subTest(actor=actor), self.assertRaisesRegex(PermissionError, 'Only the person'):
                demos.save(presented['id'], recording(presented['latest']), actor=actor)
        self.assertEqual(len(artifacts.listing()), 1)

    def test_credentials_in_the_recording_are_redacted_and_pictures_kept_as_recorded(self):
        presented = self.presented()
        batches = recording(presented['latest'])
        blob = 'data:image/webp;base64,' + 'A' * 64
        batches[1]['events'] += [
            rr(3, 1800, source=0, texts=[{'id': 4, 'value': f'token {GITHUB_TOKEN}'}], attributes=[], removes=[],
               adds=[]),
            rr(3, 1900, source=9, id=7, type=0, commands=[{'property': 'drawImage', 'args': [
                {'rr_type': 'ImageBitmap', 'args': [{'rr_type': 'Blob', 'data': [
                    {'rr_type': 'ArrayBuffer', 'base64': 'Z2hwXw' + 'A' * 40}], 'type': 'image/webp'}]}, 0, 0]}]),
            rr(3, 1950, source=0, texts=[], removes=[], adds=[], attributes=[{'id': 5, 'attributes': {'src': blob}}]),
        ]
        saved = demos.save(presented['id'], batches)
        text = self.demo_file(saved['state'], 'events.jsonl').decode('utf-8')
        self.assertNotIn(GITHUB_TOKEN, text)
        self.assertRegex(text, r'token \[REDACTED:[a-z_-]+:\d+\]')
        self.assertEqual(sum(saved['redacted'].values()), 1)
        self.assertIn('Z2hwXw' + 'A' * 40, text)
        self.assertIn(blob, text)

    def test_events_past_the_limit_are_left_out_and_long_recordings_split_into_files(self):
        presented = self.presented()
        batches = recording(presented['latest'])
        everything = [e for batch in batches for e in batch['events'] if demos._valid(e)]
        sizes = [demos.event_bytes(e) for e in everything]
        keep = 6
        room = sum(sizes[:keep]) + sizes[keep] - 1
        with patch.object(demos, 'events_limit', lambda presented=0: room):
            saved = demos.save(presented['id'], batches)
        self.assertEqual((saved['kept'], saved['cut']), (keep, len(everything) - keep))
        lines = self.demo_file(saved['state'], 'events.jsonl').decode('utf-8').splitlines()
        self.assertEqual([json.loads(line) for line in lines], everything[:keep])
        # A file holds at most 25 MB: past it the events go on in events-2.jsonl and onward, cut between lines.
        with patch.object(F, 'MAX_FILE', 1024):
            self.assertLess(max(sizes), 1024)
            parts = demos.save(presented['id'], batches)['state']
        version = artifacts.version_of(parts, None)
        manifest = json.loads(self.demo_file(parts, 'demo.json'))
        self.assertGreater(len(manifest['events']), 1)
        self.assertEqual(manifest['events'], [demos.part_name(n) for n in range(1, len(manifest['events']) + 1)])
        self.assertEqual(manifest['events'][1], 'events-2.jsonl')
        self.assertEqual(sorted(f['path'] for f in demos.own_files(version)), sorted(['demo.json', *manifest['events']]))
        self.assertEqual(list(demos.read_events('default', version)), everything)
        # One event larger than a file may hold cannot be kept.
        with patch.object(F, 'MAX_FILE', 64), self.assertRaisesRegex(ValueError, 'One recorded event'):
            demos.save(presented['id'], batches)

    def test_the_presented_files_leave_the_events_less_room_at_most_half(self):
        presented = self.presented()
        batches = recording(presented['latest'])
        everything = [e for batch in batches for e in batch['events'] if demos._valid(e)]
        sizes = [demos.event_bytes(e) for e in everything]
        files = sum(f['size'] for f in artifacts.version_of(presented, None)['files'])
        keep = 9
        room = sum(sizes[:keep]) + sizes[keep] - 1
        self.assertLessEqual(files, room)  # so the presented files take their whole size, not half the limit
        with patch.object(demos, 'LIMIT', room + files):
            saved = demos.save(presented['id'], batches)
            self.assertEqual(demos.events_limit(files), room)
        self.assertEqual((saved['kept'], saved['cut'], saved['usage']['limit']), (keep, len(everything) - keep, room))
        self.assertEqual(demos.events_limit(0), demos.LIMIT)
        self.assertEqual(demos.events_limit(10), demos.LIMIT - 10)
        self.assertEqual(demos.events_limit(demos.LIMIT * 3), demos.LIMIT - demos.LIMIT // 2)
        self.assertEqual(demos.usage(5, 10)['limit'], demos.LIMIT - 10)
        for wrong in (-1, True, 2.5):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                demos.events_limit(wrong)

    def test_presented_files_that_do_not_fit_beside_the_events_leave_those_the_recording_does_not_name(self):
        presented = self.presented()
        own = 2  # demo.json and events.jsonl

        def carried(state):
            return sorted(f['path'] for f in artifacts.version_of(state, None)['files']
                          if f['path'].startswith('presented/'))

        # Not every file: those the recording names, with the styles; notes.txt and index.html stay behind.
        with patch.object(F, 'MAX_FILES', own + 3):
            saved = demos.save(presented['id'], recording(presented['latest']))
        self.assertEqual(carried(saved['state']), ['presented/img/dot.png', 'presented/style.css'])
        self.assertEqual((saved['carried'], saved['left_out']), (2, []))
        # Not even those: the styles first, then the smallest, and the rest named as left out.
        with patch.object(F, 'MAX_FILES', own + 1):
            saved = demos.save(presented['id'], recording(presented['latest']))
        self.assertEqual(carried(saved['state']), ['presented/style.css'])
        self.assertEqual((saved['carried'], saved['left_out']), (1, ['img/dot.png']))
        # Bytes count as files do.
        own_bytes = sum(f['size'] for f in demos.own_files(artifacts.version_of(saved['state'], None)))
        style = len(b'h1{color:#9a3412}')
        self.assertGreater(len(PNG), 1)
        with patch.object(F, 'MAX_VERSION', own_bytes + style + 1):
            saved = demos.save(presented['id'], recording(presented['latest']))
        self.assertEqual(carried(saved['state']), ['presented/style.css'])
        self.assertEqual(saved['left_out'], ['img/dot.png'])

    def test_a_presented_path_too_long_under_presented_is_left_out_and_named(self):
        # The presented Version holds paths up to the longest a Version may; under presented/ two of
        # them would pass it, and every paired device would refuse the Demo's whole Version.
        def path(letter, length, ext):
            return (letter * 99 + '/') * 2 + letter * (length - 200 - len(ext)) + ext

        longest = path('a', F.MAX_PATH, '.css')
        unnamed = path('b', F.MAX_PATH, '.txt')
        fits = path('c', F.MAX_PATH - len(demos.PRESENTED), '.css')
        presented = artifacts.create(title='Launch plan', description=DESCRIPTION, actor=AGENT, project_name='rocket',
                                     files={'index.html': PAGE, 'style.css': 'h1{color:#9a3412}',
                                            longest: 'p{}', unnamed: 'unnamed', fits: 'i{}'})
        batches = recording(presented['latest'])
        batches[1]['events'].append(rr(3, 1800, source=0, texts=[], removes=[], adds=[], attributes=[
            {'id': 3, 'attributes': {'data-a': demos.STAND_IN + longest, 'data-b': demos.STAND_IN + fits}}]))
        saved = demos.save(presented['id'], batches)
        paths = [f['path'] for f in artifacts.version_of(saved['state'], None)['files']]
        self.assertTrue(all(F.clean_path(path) == path for path in paths), paths)
        self.assertIn(demos.PRESENTED + fits, paths)
        self.assertEqual(saved['left_out'], [longest])

    def test_usage_warns_from_80_percent_and_is_full_at_the_limit(self):
        self.assertEqual(demos.LIMIT, 49 * 1024 * 1024)
        self.assertEqual(demos.usage(0), {'used': 0, 'limit': demos.LIMIT, 'share': 0.0, 'warn': False, 'full': False,
                                          'warn_at': 0.8})
        almost = demos.usage(-(-demos.LIMIT * 4 // 5))
        self.assertEqual((almost['warn'], almost['full'], almost['share']), (True, False, 0.8))
        self.assertFalse(demos.usage(-(-demos.LIMIT * 4 // 5) - 1)['warn'])
        self.assertEqual((demos.usage(demos.LIMIT)['full'], demos.usage(demos.LIMIT * 2)['share']), (True, 1.0))
        for wrong in (-1, True, 1.5, '3'):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                demos.usage(wrong)
        # An event counts as its line in UTF-8 and the line's end.
        self.assertEqual(demos.event_bytes({'k': 'chapter', 'title': 'Été', 't': 1}),
                         len('{"k":"chapter","title":"Été","t":1}'.encode('utf-8')) + 1)
        self.assertEqual(demos.event_bytes({'k': 'chapter', 'title': '\ud800', 't': 1}),
                         len('{"k":"chapter","title":"\\ud800","t":1}') + 1)

    def test_the_dashboards_measure_has_the_servers_numbers(self):
        source = (ROOT / 'imprint/ui/src/lib/demo-recording.ts').read_text(encoding='utf-8')
        limit = re.search(r'export const DEMO_LIMIT = ([0-9 *+-]+);', source).group(1)
        self.assertEqual(eval(limit, {'__builtins__': {}}), demos.LIMIT)
        self.assertEqual(float(re.search(r'export const DEMO_WARN_SHARE = ([0-9.]+);', source).group(1)),
                         demos.WARN_SHARE)
        # The presented files take at most half, as events_limit has it.
        self.assertIn('DEMO_LIMIT - Math.min(Math.max(0, presented), Math.floor(DEMO_LIMIT / 2))', source)
        self.assertIn('return LIMIT - min(_count(presented, \'presented\'), LIMIT // 2)',
                      (ROOT / 'imprint/artifacts/demos.py').read_text(encoding='utf-8'))


class KeepTests(DemoTestCase):
    def test_a_demo_keeps_the_version_it_presents_until_it_is_deleted(self):
        presented, saved = self.saved()
        demo = saved['state']
        first = presented['latest']
        with patch('imprint.artifacts.state.KEEP_VERSIONS', 2):
            state = presented
            for number in range(2, 6):
                state = artifacts.publish(presented['id'], base=state['latest'], files={'style.css': f'h{number}{{}}'},
                                          note=f'v{number}', actor=AGENT)
            pruned = {v['number']: v['pruned'] for v in state['versions']}
            self.assertEqual(pruned, {1: False, 2: True, 3: True, 4: False, 5: False})
            self.assertEqual(get(f'/{origin.TOKEN}/default/{demo["id"]}/{demo["latest"]}/presented/style.css')[1],
                             b'h1{color:#9a3412}')
            self.assertEqual(get(f'/{origin.TOKEN}/default/{presented["id"]}/{first}/index.html')[0], 200)
            # v1's style is its own: later Versions changed it.
            style = F.digest(b'h1{color:#9a3412}')
            self.assertIn(style, self.files_on_disk())
            artifacts.delete(demo['id'])
            after = artifacts.get(presented['id'])
        self.assertEqual({v['number']: v['pruned'] for v in after['versions']}[1], True)
        self.assertEqual(after['demos'], [])
        self.assertNotIn(style, self.files_on_disk())
        self.assertEqual(get(f'/{origin.TOKEN}/default/{presented["id"]}/{first}/index.html')[0], 410)

    def test_deleting_the_presented_artifact_leaves_the_demo_whole(self):
        presented, saved = self.saved()
        demo = saved['state']
        base = f'/{origin.TOKEN}/default/{demo["id"]}/{demo["latest"]}/'
        expected = {'presented/style.css': b'h1{color:#9a3412}', 'presented/img/dot.png': PNG,
                    'presented/index.html': PAGE.encode(), 'presented/notes.txt': b'Not named by the recording.'}
        artifacts.delete(presented['id'])
        with self.assertRaises(LookupError):
            artifacts.get(presented['id'])
        for path, body in expected.items():
            with self.subTest(path=path):
                self.assertEqual(get(base + path)[:2], (200, body))
        self.assertEqual(get(base + 'demo.json', query='view')[0], 200)
        header, contents = bundle.unpack(bundle.pack(artifacts.get(demo['id']), demo['latest'], None, 0))
        self.assertEqual({path: contents[path] for path in expected}, expected)
        self.assertIn('.imprint-view.html', contents)
        # What it replays is still said, from its demo.json.
        told = artifacts_tool.read('get', artifact=demo['id'], workspace='default')
        self.assertIn(f'{presented["id"]} v1 (Launch plan), which is no longer on this device; the Demo carries '
                      f'its files', told)
        # Deleting the Demo then releases the files.
        artifacts.delete(demo['id'])
        self.assertNotIn(F.digest(b'h1{color:#9a3412}'), self.files_on_disk())


class ReadTests(DemoTestCase):
    def test_search_holds_what_it_presents_its_chapters_and_comments(self):
        presented, saved = self.saved()
        demo = saved['state']
        text = search.text(demo, 'default')
        self.assertIn('Demo of Launch plan', text)
        self.assertIn('A Demo of Launch plan v1, 0:03 long.', text)
        self.assertIn('## Chapters\n\n- 0:00 Overview\n- 0:01 Status\n- 0:02 Risks', text)
        self.assertIn('- Visitor "Dana" (unverified) at 0:01: Is Monday firm?', text)
        self.assertIn('- The person at 0:02: We ship on Monday', text)
        self.assertNotIn('rr_type', text)
        self.assertNotIn('"k":', text)  # the events themselves are not text to search

    def test_the_mcp_tool_and_the_cli_say_what_a_demo_replays(self):
        presented, saved = self.saved()
        demo = saved['state']
        told = artifacts_tool.read('get', artifact=demo['id'], workspace='default')
        self.assertIn(f'Demo: a saved Presentation of {presented["id"]} v1 (Launch plan), 0:03 long.', told)
        self.assertIn('Chapters: 0:00 Overview; 0:01 Status; 0:02 Risks', told)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_artifacts.main(['show', demo['id']])
        self.assertIn(f'A Demo of {presented["id"]} v1 ({presented["latest"]}) · Launch plan', out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_artifacts.main(['list', '--kind', 'demo'])
        self.assertIn(demo['id'], out.getvalue())
        self.assertNotIn(presented['id'], out.getvalue())

    def test_the_thumbnail_is_the_players_first_frame_without_controls(self):
        _, saved = self.saved()
        demo = saved['state']
        version = artifacts.version_of(demo, None)
        job = thumbnails.Job('default', demo['uid'], demo['id'], version['id'], 1, 'demo', 'demo.json', 'x', 0.0, True)
        with patch.dict(origin._state, port=8421, server=object()):
            self.assertTrue(job.url().endswith('/demo.json?view&still'), job.url())
            page = thumbnails.Job('default', 'u', 'A-aaaaa', version['id'], 1, 'page', 'index.html', 'x', 0.0, True)
            self.assertTrue(page.url().endswith('/index.html'))


class OriginTests(DemoTestCase):
    def test_the_player_is_served_with_the_origins_own_origin_and_the_presented_files_beside_it(self):
        presented, saved = self.saved()
        demo = saved['state']
        base = f'/{origin.TOKEN}/default/{demo["id"]}/{demo["latest"]}/'
        status, body, headers = get(base + 'demo.json', query='view')
        self.assertEqual((status, headers['Content-Type']), (200, 'text/html; charset=utf-8'))
        page = body.decode('utf-8')
        self.assertIn('<title>Demo of Launch plan</title>', page)
        self.assertIn('data-entry="demo.json" data-presented="presented/"', page)
        self.assertIn('rrwebReplay', page)
        policy = dict(part.split(' ', 1) for part in headers['Content-Security-Policy'].split('; '))
        self.assertEqual(policy['sandbox'], origin.SANDBOX + ' allow-same-origin')
        own = f'http://{HOST}{base}'
        self.assertEqual(policy['connect-src'], own)  # still only its own Version's folder
        # Its files as they are, and the presented Version's beside them; never with allow-same-origin.
        for path, expected in (('demo.json', self.demo_file(demo, 'demo.json')),
                               ('presented/style.css', b'h1{color:#9a3412}'), ('presented/img/dot.png', PNG),
                               ('presented/index.html', PAGE.encode())):
            with self.subTest(path=path):
                status, body, headers = get(base + path, query='' if path == 'demo.json' else 'view')
                self.assertEqual((status, body), (200, expected))
                self.assertNotIn('allow-same-origin', headers['Content-Security-Policy'])
        for missing in ('presented/nope.css', 'presented/../demo.json', 'presented/', 'events-2.jsonl',
                        '.presented/style.css'):
            with self.subTest(missing=missing):
                self.assertEqual(get(base + missing)[0], 404)
        # Only a Demo's player has its own origin: not its files viewed, nor the player under a presenter's folder.
        self.assertNotIn('allow-same-origin', get(base + 'presented/index.html', query='view')[2]
                         ['Content-Security-Policy'])
        presenting = f'{base}.present-{"k" * 20}/demo.json'
        self.assertNotIn('allow-same-origin', get(presenting, query='view')[2]['Content-Security-Policy'])
        page_base = f'/{origin.TOKEN}/default/{presented["id"]}/{presented["latest"]}/'
        self.assertEqual(get(page_base + 'presented/style.css')[0], 404)
        self.assertNotIn('allow-same-origin', get(page_base + 'index.html', query='view')[2]['Content-Security-Policy'])

    def test_the_player_page_holds_the_pinned_replayer_and_nothing_that_ends_its_script(self):
        page = render.demo('A </script><b>title</b>')
        self.assertIn('<title>A &lt;/script&gt;&lt;b&gt;title&lt;/b&gt;</title>', page)
        self.assertEqual(page.lower().count('</script'), 1)
        self.assertEqual(page.count('<!--'), 0)
        for path in (render.RRWEB_REPLAY, render.RRWEB_REPLAY_CSS):
            self.assertTrue(path.is_file(), path)
        with patch.object(render, 'RRWEB_REPLAY_SHA256', '0' * 64), patch.dict(render._demo, page=None), \
                self.assertRaisesRegex(RuntimeError, 'not the pinned rrweb'):
            render.demo('x')
        # The package keeps the vendored files: the release ships them.
        ignored = (ROOT / '.releaseignore').read_text(encoding='utf-8')
        self.assertNotIn('vendor', ignored)


class BundleTests(DemoTestCase):
    def test_a_demos_bundle_carries_the_presented_files_where_the_player_finds_them(self):
        _, saved = self.saved()
        demo = saved['state']
        header, contents = bundle.unpack(bundle.pack(demo, demo['latest'], None, 0))
        self.assertEqual((header['kind'], header['entry']), ('demo', '.imprint-view.html'))
        self.assertEqual(sorted(f['path'] for f in header['files']),
                         ['.imprint-view.html', 'demo.json', 'events.jsonl', 'presented/img/dot.png',
                          'presented/index.html', 'presented/notes.txt', 'presented/style.css'])
        self.assertIn('rrwebReplay', contents['.imprint-view.html'].decode('utf-8'))
        self.assertIn('data-presented="presented/"', contents['.imprint-view.html'].decode('utf-8'))
        self.assertEqual((contents['presented/img/dot.png'], contents['presented/style.css']),
                         (PNG, b'h1{color:#9a3412}'))
        types = {f['path']: f['type'] for f in header['files']}
        self.assertEqual((types['presented/img/dot.png'], types['presented/style.css']), ('image/png', 'text/css'))


class ApiTests(DemoTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.app = app
        self.client = dashboard_client(app)
        self.page = self.presented()
        self.path = f'/api/artifacts/{self.page["id"]}/demos'

    def test_the_person_saves_a_demo_and_the_answer_is_the_demo(self):
        made = self.client.post(self.path, json={'batches': recording(self.page['latest']), 'link': LINK})
        self.assertEqual(made.status_code, 200, made.text)
        answer = made.json()
        self.assertEqual((answer['kind'], answer['title'], answer['number']), ('demo', 'Demo of Launch plan', 1))
        self.assertEqual(answer['versions'][0]['presents'],
                         {'artifact': self.page['id'], 'title': 'Launch plan', 'version': self.page['latest'],
                          'number': 1, 'pruned': False})
        self.assertEqual((answer['saved']['kept'], answer['saved']['dropped'], answer['saved']['length']), (16, 2, 3000))
        listed = self.client.get(self.path).json()['demos']
        self.assertEqual([(d['id'], d['presents'], d['link']) for d in listed],
                         [(answer['id'], [self.page['latest']], LINK)])
        again = self.client.post(self.path, json={'batches': recording(self.page['latest']), 'demo': answer['id'],
                                                  'title': 'Walkthrough'})
        self.assertEqual((again.json()['id'], again.json()['number'], again.json()['title']),
                         (answer['id'], 2, 'Demo of Launch plan'))
        page = self.client.get(f'/api/artifacts/{self.page["id"]}').json()
        self.assertIsNone(page['versions'][0]['presents'])
        for body, status in (({'batches': []}, 400), ({'batches': recording(self.page['latest']), 'title': 3}, 400),
                             ([1], 400), ({'batches': recording(self.page['latest']), 'demo': 'A-zzzzz'}, 404)):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(self.path, json=body).status_code, status)
        self.assertEqual(self.client.post('/api/artifacts/A-zzzzz/demos',
                                          json={'batches': recording(self.page['latest'])}).status_code, 404)

    def test_saving_a_demo_needs_the_dashboard_secret_and_a_request_within_the_limit(self):
        from imprint import dashboard_auth
        self.assertTrue(dashboard_auth.person_action('POST', self.path))
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        self.assertEqual(anyone.post(self.path, json={'batches': recording(self.page['latest'])}).status_code, 403)
        secret = dict(dashboard_client(self.app).headers)
        framed = anyone.post(self.path, json={'batches': recording(self.page['latest'])},
                             headers={'Origin': 'null', 'Sec-Fetch-Site': 'cross-site', **secret})
        self.assertEqual(framed.status_code, 403)
        self.assertEqual(len(artifacts.listing()), 1)
        with patch.object(demos, 'MAX_REQUEST', 100):
            large = self.client.post(self.path, json={'batches': recording(self.page['latest'])})
        self.assertEqual(large.status_code, 413)

    def test_the_library_says_what_waits_on_each_artifact_at_a_glance(self):
        from imprint.artifacts import comments, links
        page = self.page['id']
        quiet = self.make(title='Quiet notes')
        cards = lambda: {card['id']: card for card in self.client.get('/api/artifacts').json()['artifacts']}
        self.assertEqual(cards()[page]['demos'], 0)
        artifacts.publish(page, base=self.page['latest'], files={'style.css': 'h1{color:#1d4ed8}'}, note='Bluer heading',
                          actor=AGENT)
        first = comments.add(page, None, 'Name the launch day')[1]
        comments.add(page, None, 'Bigger heading')
        comments.resolve(page, first['id'])
        links.create(page, None, 24, host='share.example')
        links.revoke(page, links.create(page, None, 24, host='share.example')['link'])
        demo = demos.save(page, recording(self.page['latest']), link=LINK)['state']
        demos.save(page, recording(self.page['latest']))

        listed = cards()
        glance = ('latest_note', 'comments_open', 'links_live', 'demos')
        self.assertEqual([listed[page][key] for key in glance], ['Bluer heading', 1, 1, 2])
        self.assertEqual([listed[quiet['id']][key] for key in glance], ['', 0, 0, 0])
        self.assertEqual(listed[demo['id']]['demos'], 0)
        # The detail says the same, and a deleted Demo is no longer counted.
        self.assertEqual([self.client.get(f'/api/artifacts/{page}').json()[key] for key in glance], ['Bluer heading', 1, 1, 2])
        artifacts.delete(demo['id'])
        self.assertEqual(cards()[page]['demos'], 1)
        self.assertEqual(self.client.get(f'/api/artifacts/{page}').json()['demos'], 1)

    def test_listing_reads_no_artifact_file(self):
        demos.save(self.page['id'], recording(self.page['latest']), link=LINK)
        # Every read of a kept file finds it by its path, as get_file and has_file do.
        with patch('imprint.artifacts.store.file_path', side_effect=AssertionError('a file was read')):
            listed = self.client.get('/api/artifacts')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()['artifacts']), 2)

    def test_usage_answers_as_the_presenter_bar_reads_it(self):
        answer = self.client.get(f'/api/artifacts/demos/usage?bytes={int(demos.LIMIT * 0.9)}')
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), demos.usage(int(demos.LIMIT * 0.9)))
        self.assertEqual(self.client.get('/api/artifacts/demos/usage?bytes=-1').status_code, 400)


class DemoSyncTests(unittest.TestCase):
    """'default' is device A and 'peer' device B, as in test_artifacts_sync."""
    setUp = S.ArtifactsSyncTests.setUp
    exchange = S.ArtifactsSyncTests.exchange
    exchanged = S.ArtifactsSyncTests.exchanged
    events = S.ArtifactsSyncTests.events

    def demo(self):
        folder = self.data / 'upload'
        folder.mkdir(exist_ok=True)
        (folder / 'dot.png').write_bytes(PNG)
        presented = artifacts.create(title='Launch plan', description=DESCRIPTION, actor=AGENT, roots=[os.path.realpath(folder)],
                                     files={'index.html': PAGE, 'style.css': 'h1{}'},
                                     paths={'img/dot.png': str(folder / 'dot.png')})
        return presented, demos.save(presented['id'], recording(presented['latest']), link=LINK)['state']

    def event(self, artifact, kind, data, actor='user'):
        self.ticks = getattr(self, 'ticks', 0) + 1
        return {'type': 'event', 'id': os.urandom(16).hex(), 'artifact': artifact, 'kind': kind, 'data': data,
                'hlc': f'{int(time.time() * 1000) + 1000:013d}.{self.ticks:04d}', 'device': 'device-b',
                'actor': actor, 'session': None, 'agent': None, 'client': None, 'recorded_at': time.time()}

    def test_a_demo_and_the_version_it_keeps_reach_the_other_device_and_a_delete_there_releases_it(self):
        presented, demo = self.demo()
        self.exchanged()
        there = artifacts.get(demo['id'], 'peer')
        self.assertEqual(there['kind'], 'demo')
        self.assertEqual(artifacts.version_of(there, None)['presents'],
                         artifacts.version_of(demo, None)['presents'])
        self.assertEqual(artifacts.get(presented['id'], 'peer')['demos'],
                         [{'demo': demo['uid'], 'versions': [presented['latest']]}])
        self.assertIn('Overview', demos.search_text('peer', artifacts.version_of(there, None)))
        artifacts.delete(demo['id'], workspace='peer')
        self.exchanged()
        self.assertEqual(artifacts.get(presented['id'])['demos'], [])

    def test_demo_events_are_taken_only_in_their_valid_forms(self):
        presented, demo = self.demo()
        self.exchanged()
        version = presented['latest']
        published = {'type': 'event', **next(e for e in self.events() if e['artifact'] == demo['uid']
                                             and e['kind'] == 'published')}
        good = {'demo': demo['uid'], 'version': version, 'held': True}
        sent = {
            'an agent keeps a Version': self.event(presented['uid'], 'demo_ref', good, 'agent'),
            'a Version that is no id': self.event(presented['uid'], 'demo_ref', {**good, 'version': 'v1'}),
            'held without a Version': self.event(presented['uid'], 'demo_ref', {'demo': demo['uid'], 'held': True}),
            'more fields': self.event(presented['uid'], 'demo_ref', {**good, 'why': 'x'}),
            'a released one with a Version': self.event(presented['uid'], 'demo_ref', {**good, 'held': False}),
            'a Demo that is no uid': self.event(presented['uid'], 'demo_ref', {**good, 'demo': demo['id']}),
            'an agent publishes a Demo': {**published, 'id': os.urandom(16).hex(), 'actor': 'agent'},
            'presents with more': {**published, 'id': os.urandom(16).hex(),
                                   'data': {**published['data'], 'presents': {**published['data']['presents'],
                                                                             'path': '/etc'}}},
            'presents a link that is no id': {**published, 'id': os.urandom(16).hex(),
                                              'data': {**published['data'], 'presents': {
                                                  **published['data']['presents'], 'link': 'https://x'}}},
        }
        # Each Version new, so only the check refuses it, not a Version the peer holds already.
        for event in sent.values():
            if event['kind'] == 'published':
                event['data'] = {**event['data'], 'version': store.draw_version_id(), 'number': 9}
        stats = artifact_sync.import_records(list(sent.values()), 'peer')
        held = {e['id'] for e in self.events('peer')}
        for reason, event in sent.items():
            with self.subTest(reason=reason):
                self.assertNotIn(event['id'], held)
        self.assertEqual((stats['inserted'], stats['skipped']), (0, len(sent)))
        released = self.event(presented['uid'], 'demo_ref', {'demo': demo['uid'], 'held': False}, 'system')
        self.assertEqual(artifact_sync.import_records([released], 'peer')['inserted'], 1)
        self.assertEqual(artifacts.get(presented['id'], 'peer')['demos'], [])

    def test_an_agents_version_of_a_demo_is_refused_whatever_its_kind(self):
        presented, demo = self.demo()
        self.exchanged()
        page = next(e for e in self.events() if e['artifact'] == presented['uid'] and e['kind'] == 'published')

        def version_of(artifact, parent, actor, later):
            return {**page, 'type': 'event', 'id': os.urandom(16).hex(), 'artifact': artifact, 'actor': actor,
                    'hlc': f'{int(time.time() * 1000) + later:013d}.0001',
                    'data': {**page['data'], 'version': store.draw_version_id(), 'number': 2, 'parent': parent}}

        # An agent's page Version on the Demo's uid, sent where the Demo is.
        forged = version_of(demo['uid'], demo['latest'], 'agent', 5000)
        stats = artifact_sync.import_records([forged], 'peer')
        self.assertEqual((stats['inserted'], stats['skipped']), (0, 1))
        self.assertNotIn(forged['id'], {e['id'] for e in self.events('peer')})
        there = artifacts.get(demo['id'], 'peer')
        self.assertEqual((there['kind'], there['number']), ('demo', 1))
        # And in the same batch as the Demo itself, to a device that had neither.
        config.register_workspace('third')
        mine = [{'type': 'event', **e} for e in self.events() if e['artifact'] == demo['uid']]
        stats = artifact_sync.import_records([*mine, forged], 'third')
        self.assertEqual((stats['inserted'], stats['skipped']), (len(mine), 1))
        self.assertNotIn(forged['id'], {e['id'] for e in self.events('third')})
        self.assertEqual((artifacts.get(demo['id'], 'third')['kind'], artifacts.get(demo['id'], 'third')['number']),
                         ('demo', 1))
        # An agent's Version of the page itself is taken as ever.
        again = version_of(presented['uid'], page['data']['version'], 'agent', 6000)
        self.assertEqual(artifact_sync.import_records([again], 'peer')['inserted'], 1)

    def test_demos_an_older_release_kept_unread_show_once_it_upgrades(self):
        presented, demo = self.demo()
        self.exchanged()
        # The peer ran a release without Demos: its fold read neither presents nor demo_ref.
        with store.writing('peer') as conn:
            for artifact in (presented, demo):
                uid = store.uid_of(conn, artifact['id'])
                state = store.state_of(conn, uid)
                state.pop('demos', None)
                for version in state['versions']:
                    version.pop('presents', None)
                conn.execute('UPDATE artifacts SET state = ? WHERE uid = ?', (json.dumps(state), uid))
            conn.execute('PRAGMA user_version = 1')
        self.assertEqual(artifacts.get(presented['id'], 'peer')['demos'],
                         [{'demo': demo['uid'], 'versions': [presented['latest']]}])
        self.assertEqual(artifacts.version_of(artifacts.get(demo['id'], 'peer'), None)['presents']['link'], LINK)


if __name__ == '__main__':
    unittest.main()
