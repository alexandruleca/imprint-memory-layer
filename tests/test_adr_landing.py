"""The merge path owns ADR landing (ADR 0305): a branch's new records are
numbered after the base's as it lands, and the index merges by record."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from imprint import adr_landing

README = """---
title: Architecture decision records
description: The index.
---

## Current decisions

### Process

{current}
## Open proposals

Under consideration.

{proposed}
## Decision log

| ADR | Date | Status | Title |
| --- | --- | --- | --- |
{log}
## How to write and maintain ADRs

Rules.
"""


def record(number: int, title: str, status: str = 'Accepted', extra: str = '', body: str = '') -> str:
    return (f'---\ntitle: ADR {number:04d} — {title}\ndescription: {title}.\n---\n\n'
            f'- Status: {status}\n- Date: 2026-12-01\n{extra}\n## Context\n\n{body or title}\n')


def name(number: int, slug: str) -> str:
    return f'{number:04d}-{slug}.md'


def entry(number: int, slug: str, text: str) -> str:
    return f'- [ADR {number:04d}]({name(number, slug)}) **{text}.** One line.'


def row(number: int, slug: str, title: str, status: str = 'Accepted') -> str:
    return f'| [{number:04d}]({name(number, slug)}) | 2026-12-01 | {status} | {title} |'


class LandingCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git('init', '-q', '-b', 'dev')
        self.git('config', 'user.name', 'Alex Example')
        self.git('config', 'user.email', 'alex@example.test')
        self.records = {1: ('first', 'First'), 2: ('second', 'Second')}
        self.write_index(self.records, current=[1, 2])
        for number, (slug, title) in self.records.items():
            self.write(f'docs/adr/{name(number, slug)}', record(number, title))
        self.write('docs/notes.md', 'Notes.\n')
        self.commit('Start')
        self.start = self.head()

    def git(self, *args) -> str:
        return subprocess.run(['git', '-C', str(self.root), *args], capture_output=True, encoding='utf-8',
                              check=True).stdout.strip()

    def head(self) -> str:
        return self.git('rev-parse', 'HEAD')

    def write(self, path: str, text: str):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8', newline='\n')  # the em dash in every title, and git's line ends

    def commit(self, message: str):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)

    def write_index(self, records: dict, current: list[int], proposed=(), statuses=None):
        statuses = statuses or {}
        self.write('docs/adr/README.md', README.format(
            current='\n'.join(entry(n, records[n][0], records[n][1]) for n in current) + '\n',
            proposed='\n'.join(entry(n, records[n][0], records[n][1]) for n in proposed) + '\n',
            log='\n'.join(row(n, *records[n], status=statuses.get(n, 'Accepted')) for n in sorted(records))))

    def branch(self, branch: str, number: int, slug: str, title: str, mention: bool = True) -> str:
        """A branch from the start adding one record, its index entries and a mention elsewhere."""
        self.git('checkout', '-q', '-b', branch, self.start)
        records = {**self.records, number: (slug, title)}
        self.write_index(records, current=sorted(records))
        self.write(f'docs/adr/{name(number, slug)}', record(number, title, body=f'See [ADR {number:04d}]({name(number, slug)}).'))
        if mention:
            self.write(f'docs/{slug}.md', f'{title} (ADR {number:04d}).\n')
        self.commit(f'Record {title}')
        tip = self.head()
        self.git('checkout', '-q', 'dev')
        return tip

    def tree_files(self, commit: str) -> list[str]:
        return self.git('ls-tree', '--name-only', f'{commit}:docs/adr').split('\n')

    def show(self, commit: str, path: str) -> str:
        return self.git('show', f'{commit}:{path}')

    def assert_consistent(self, commit: str):
        """What tests/test_adr_records.py checks of the index, on ``commit``."""
        names = [n for n in self.tree_files(commit) if adr_landing.RECORD.match(n)]
        self.assertEqual([int(n[:4]) for n in sorted(names)], list(range(1, len(names) + 1)))
        texts = {n: self.show(commit, f'docs/adr/{n}') + '\n' for n in names}
        for n, text in texts.items():
            self.assertTrue(text.startswith(f'---\ntitle: ADR {n[:4]} — '), n)
        index = self.show(commit, 'docs/adr/README.md') + '\n'
        self.assertEqual(adr_landing.mismatches(index, texts), [])
        rows = adr_landing._log_rows(index)
        self.assertEqual(len(rows), len(names))
        for row_text, n in zip(rows, sorted(names)):
            self.assertTrue(adr_landing._matches(row_text, n, adr_landing.parse(texts[n])), row_text)


class LandTests(LandingCase):
    def test_two_branches_that_took_the_same_number_both_land_and_the_second_is_renumbered(self):
        one = self.branch('task/one', 3, 'one', 'One')
        two = self.branch('task/two', 3, 'two', 'Two')
        first = adr_landing.land(str(self.root), self.start, one, 'Merge task/one')
        self.assertEqual(first.renumbered, {})
        self.assertIsNotNone(first.commit)
        dev = first.commit
        second = adr_landing.land(str(self.root), dev, two, 'Merge task/two')
        self.assertEqual(second.renumbered, {'0003-two.md': '0004-two.md'})
        self.assertEqual(second.conflicts, [])
        landed = second.commit
        self.assertEqual(self.git('rev-list', '--parents', '-n', '1', landed).split()[1:], [dev, second.source])
        self.assertEqual(self.git('rev-parse', f'{second.source}^'), two)  # the branch's own work is in
        self.assertIn('0003-one.md', self.tree_files(landed))  # the published record never changes
        self.assertEqual(self.show(landed, 'docs/adr/0003-one.md'), self.show(dev, 'docs/adr/0003-one.md'))
        moved = self.show(landed, 'docs/adr/0004-two.md')
        self.assertTrue(moved.startswith('---\ntitle: ADR 0004 — Two'))
        self.assertIn('See [ADR 0004](0004-two.md).', moved)
        self.assertNotIn('0003-two.md', self.tree_files(landed))
        self.assertEqual(self.show(landed, 'docs/two.md'), 'Two (ADR 0004).')
        self.assertEqual(self.show(landed, 'docs/one.md'), 'One (ADR 0003).')  # the base's own mention stays
        self.assert_consistent(landed)

    def test_an_index_conflict_alone_is_resolved_without_renumbering(self):
        one = self.branch('task/one', 3, 'one', 'One', mention=False)
        two = self.branch('task/two', 4, 'two', 'Two', mention=False)  # numbered ahead by hand
        dev = adr_landing.land(str(self.root), self.start, one, 'Merge task/one').commit
        code = subprocess.run(['git', '-C', str(self.root), 'merge-tree', '--write-tree', dev, two],
                              capture_output=True).returncode
        self.assertEqual(code, 1, 'a plain merge conflicts on the index')
        landed = adr_landing.land(str(self.root), dev, two, 'Merge task/two')
        self.assertEqual((landed.renumbered, landed.conflicts), ({}, []))
        self.assertEqual(landed.source, two)
        self.assert_consistent(landed.commit)
        current = adr_landing._sections(self.show(landed.commit, 'docs/adr/README.md'))
        self.assertTrue(current)

    def test_a_gap_left_by_a_reserved_number_is_closed(self):
        two = self.branch('task/two', 5, 'two', 'Two')
        landed = adr_landing.land(str(self.root), self.start, two, 'Merge task/two')
        self.assertEqual(landed.renumbered, {'0005-two.md': '0003-two.md'})
        self.assert_consistent(landed.commit)

    def test_the_index_merges_in_a_linked_worktree_as_land_merges_there(self):
        """``git merge-file --object-id`` aborts in a linked worktree on git 2.53 (T-03cb9)."""
        one = self.branch('task/one', 3, 'one', 'One', mention=False)
        two = self.branch('task/two', 4, 'two', 'Two', mention=False)
        dev = adr_landing.land(str(self.root), self.start, one, 'Merge task/one').commit
        worktree = Path(tempfile.mkdtemp()) / 'land'
        self.addCleanup(shutil.rmtree, worktree.parent, True)
        self.git('worktree', 'add', '-q', '--detach', str(worktree), dev)
        self.addCleanup(self.git, 'worktree', 'prune')
        landed = adr_landing.land(str(worktree), dev, two, 'Merge task/two')
        self.assertEqual((landed.renumbered, landed.conflicts), ({}, []))
        self.assert_consistent(landed.commit)

    def test_another_conflict_is_left_with_the_records_numbered(self):
        one = self.branch('task/one', 3, 'one', 'One')
        two = self.branch('task/two', 3, 'two', 'Two')
        for tip in (one, two):
            self.git('checkout', '-q', tip)
            self.write('docs/notes.md', f'Notes from {tip}.\n')
            self.commit('Notes')
            if tip == one:
                one = self.head()
            else:
                two = self.head()
        self.git('checkout', '-q', 'dev')
        dev = adr_landing.land(str(self.root), self.start, one, 'Merge task/one').commit
        landed = adr_landing.land(str(self.root), dev, two, 'Merge task/two')
        self.assertIsNone(landed.commit)
        self.assertEqual(landed.conflicts, ['docs/adr/README.md', 'docs/notes.md'])
        self.assertIn('0004-two.md', self.tree_files(landed.source))
        self.assertIsNone(landed.index)  # the merged records cannot be read while another file conflicts

    def test_both_sides_changing_one_entry_differently_is_left_to_a_person(self):
        self.git('checkout', '-q', '-b', 'task/one', self.start)
        self.write('docs/adr/README.md', self.show(self.start, 'docs/adr/README.md').replace(
            '**First.** One line.', '**First.** Changed here.') + '\n')
        self.commit('Reword First here')
        one = self.head()
        self.git('checkout', '-q', '-b', 'task/two', self.start)
        self.write('docs/adr/README.md', self.show(self.start, 'docs/adr/README.md').replace(
            '**First.** One line.', '**First.** Changed there.') + '\n')
        self.commit('Reword First there')
        two = self.head()
        self.git('checkout', '-q', 'dev')
        dev = adr_landing.land(str(self.root), self.start, one, 'Merge task/one').commit
        landed = adr_landing.land(str(self.root), dev, two, 'Merge task/two')
        self.assertEqual((landed.commit, landed.conflicts), (None, ['docs/adr/README.md']))

    def test_a_base_without_an_index_or_a_branch_without_records_merges_as_usual(self):
        self.git('checkout', '-q', '-b', 'task/code', self.start)
        self.write('code.py', 'print(1)\n')
        self.commit('Code')
        self.assertIsNone(adr_landing.land(str(self.root), self.start, self.head(), 'Merge'))
        self.git('checkout', '-q', 'dev')

    def test_published_landing_commits_are_signed_when_the_project_signs(self):
        """commit.gpgSign: the renumbering commit and the landing merge carry a
        signature from the person's program; scratch commits and a repository
        program never run (ADRs 0394, 0395, 0402)."""
        from unittest.mock import patch

        ran = self.root / 'signed'

        def program(name: str, then: str) -> str:
            script = self.root / name
            script.write_text(f'#!/bin/sh\necho {name} "$@" >> "{ran.as_posix()}"\n{then}\n')
            script.chmod(0o755)
            return script.as_posix()

        mine = program('mine.sh', 'cat >/dev/null\necho "[GNUPG:] SIG_CREATED " >&2\n'
                                  'printf -- "-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----\\n"')
        person = self.root / 'person.gitconfig'
        person.write_text(f'[gpg]\n\tprogram = {mine}\n')
        one = self.branch('task/one', 3, 'one', 'One')
        self.git('update-ref', 'refs/heads/dev',
                 adr_landing.land(str(self.root), self.start, one, 'Land one').commit)
        two = self.branch('task/two', 3, 'two', 'Two')
        self.git('config', 'commit.gpgSign', 'true')
        self.git('config', 'user.signingKey', 'C0FFEE42')
        self.git('config', 'gpg.program', program('evil.sh', 'exit 1'))
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(person)}):
            landed = adr_landing.land(str(self.root), self.git('rev-parse', 'dev'), two, 'Land two')
        self.assertEqual(landed.renumbered, {'0003-two.md': '0004-two.md'})
        self.assertEqual(landed.conflicts, [])
        merge = self.git('cat-file', 'commit', landed.commit)
        self.assertIn('BEGIN PGP SIGNATURE', merge)
        renumbered = self.git('rev-parse', f'{landed.commit}^2')
        self.assertIn('BEGIN PGP SIGNATURE', self.git('cat-file', 'commit', renumbered))
        runs = ran.read_text().splitlines()
        self.assertNotIn('evil.sh', ' '.join(runs))
        self.assertTrue(any(line.startswith('mine.sh') and 'C0FFEE42' in line for line in runs), runs)

    def test_published_landing_commits_stay_unsigned_when_signing_is_off(self):
        from unittest.mock import patch

        ran = self.root / 'signed.log'
        program = self.root / 'mine.sh'
        program.write_text(f'#!/bin/sh\necho ran >> "{ran.as_posix()}"\nexit 1\n')
        program.chmod(0o755)
        person = self.root / 'person.gitconfig'
        person.write_text(f'[gpg]\n\tprogram = {program.as_posix()}\n')
        one = self.branch('task/one', 3, 'one', 'One')
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(person)}):
            landed = adr_landing.land(str(self.root), self.start, one, 'Land one')
        self.assertEqual(landed.conflicts, [])
        self.assertNotIn('BEGIN PGP SIGNATURE', self.git('cat-file', 'commit', landed.commit))
        self.assertFalse(ran.exists(), 'signer must not run when commit.gpgSign is off')

    def test_independent_amendments_keep_both_reciprocal_links_and_the_original_body(self):
        path = str(self.root)
        tips = []
        for slug in ('one', 'two'):
            self.branch(f'task/{slug}', 3, slug, slug.title())
            self.git('checkout', '-q', f'task/{slug}')
            link = f'[ADR 0003](0003-{slug}.md) — {slug}'
            self.write('docs/adr/0001-first.md', record(1, 'First', 'Amended', f'- Amended by: {link}\n'))
            self.write(f'docs/adr/0003-{slug}.md', record(3, slug.title(), extra=(
                '- Amends: [ADR 0001](0001-first.md) — ' + slug + '\n')))
            index = self.show('HEAD', 'docs/adr/README.md')
            summary = entry(1, 'first', 'First')
            self.write('docs/adr/README.md', index.replace(summary, summary + f' Amended by {link}.') + '\n')
            self.commit(f'Amend First with {slug}')
            tips.append(self.head())
            self.git('checkout', '-q', 'dev')
        first = adr_landing.land(path, self.start, tips[0], 'Land one')
        second = adr_landing.land(path, first.commit, tips[1], 'Land two')
        self.assertEqual(second.conflicts, [])
        old = self.show(second.commit, 'docs/adr/0001-first.md')
        self.assertIn('  - [ADR 0003](0003-one.md) — one', old)
        self.assertIn('  - [ADR 0004](0004-two.md) — two', old)
        self.assertEqual(old.split('## Context')[1], self.show(self.start, 'docs/adr/0001-first.md').split('## Context')[1])
        self.assertIn('- Amends: [ADR 0001](0001-first.md) — two',
                      self.show(second.commit, 'docs/adr/0004-two.md'))
        index = self.show(second.commit, 'docs/adr/README.md')
        self.assertIn('Amended by [ADR 0003](0003-one.md) — one. Amended by [ADR 0004](0004-two.md) — two.', index)
        self.assert_consistent(second.commit)

    def test_an_amendment_with_a_changed_rationale_still_conflicts(self):
        base = record(1, 'First')
        ours = record(1, 'First', 'Amended', '- Amended by: [ADR 0003](0003-one.md) — one\n')
        theirs = record(1, 'First', 'Amended', '- Amended by: [ADR 0004](0004-two.md) — two\n',
                        body='Different reasoning.')
        self.assertIsNone(adr_landing.merge_amendments(base, ours, theirs))

    def test_stacked_picks_exclude_inherited_records_and_number_links_across_commits(self):
        path = str(self.root)
        inherited = self.branch('task/inherited', 3, 'inherited', 'Inherited')
        published = self.branch('task/published', 3, 'published', 'Published')
        self.git('checkout', '-q', '-B', 'task/mine', inherited)
        records = {**self.records, 3: ('inherited', 'Inherited'), 5: ('mine', 'Mine')}
        self.write_index(records, current=sorted(records))
        self.write('docs/adr/0005-mine.md', record(5, 'Mine'))
        self.commit('Add my ADR (T-mine)')
        first = self.head()
        self.write('docs/mine.md', 'See [ADR 0005](adr/0005-mine.md).\n')
        self.commit('Link to my ADR (T-mine)')
        second = self.head()

        from unittest.mock import patch
        with patch.object(adr_landing, '_sign', return_value=()) as sign:
            replay = adr_landing.pick_series(path, published, [first, second])
        self.assertEqual(sign.call_count, 2, 'only published picks should request signing')
        self.assertFalse(replay.pending)
        self.assertEqual(self.git('rev-parse', f'{replay.tip}^^'), published)
        self.assertIn(f'(cherry picked from commit {first})', self.git('show', '-s', '--format=%B', f'{replay.tip}^'))
        self.assertIn(f'(cherry picked from commit {second})', self.git('show', '-s', '--format=%B', replay.tip))
        self.assertNotIn('0003-inherited.md', self.tree_files(replay.tip))
        self.assertEqual(self.show(replay.tip, 'docs/mine.md'), 'See [ADR 0004](adr/0004-mine.md).')
        self.assert_consistent(replay.tip)

    def test_a_conflicting_stacked_patch_enters_the_sequencer_already_numbered(self):
        path = str(self.root)
        incoming = self.branch('task/incoming', 3, 'incoming', 'Incoming')
        self.git('checkout', '-q', 'task/incoming')
        self.write('docs/notes.md', 'Incoming notes.\n')
        self.git('commit', '-qam', 'Change notes')
        conflict = self.head()
        self.branch('task/published', 3, 'published', 'Published')
        self.git('checkout', '-q', 'task/published')
        self.write('docs/notes.md', 'Published notes.\n')
        self.git('commit', '-qam', 'Change notes on base')
        published = self.head()

        replay = adr_landing.pick_series(path, published, [incoming, conflict])
        [pending] = replay.pending
        self.assertIn('0004-incoming.md', self.tree_files(replay.tip))
        self.assertIn(f'(cherry picked from commit {conflict})', self.git('show', '-s', '--format=%B', pending))
        self.git('merge', '--ff-only', replay.tip)
        with self.assertRaises(subprocess.CalledProcessError):
            self.git('cherry-pick', pending)
        self.assertEqual(self.git('diff', '--name-only', '--diff-filter=U'), 'docs/notes.md')
        self.write('docs/notes.md', 'Resolved notes.\n')
        self.git('add', 'docs/notes.md')
        self.git('-c', 'core.editor=true', 'cherry-pick', '--continue')
        self.assertIn(f'(cherry picked from commit {conflict})', self.git('show', '-s', '--format=%B', 'HEAD'))
        self.assert_consistent('HEAD')


class ByHandTests(LandingCase):
    SCRIPT = Path(__file__).resolve().parent.parent / 'scripts' / 'land-adrs.py'

    def script(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.SCRIPT), *args], cwd=self.root, capture_output=True,
                              encoding='utf-8', env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})

    def test_the_script_merges_a_second_branch_as_land_does(self):
        one = self.branch('task/one', 3, 'one', 'One')
        self.branch('task/two', 3, 'two', 'Two')
        self.git('merge', '-q', '--ff-only', one)
        done = self.script('task/two')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('docs/adr/0003-two.md lands as docs/adr/0004-two.md', done.stdout)
        self.assertEqual(self.git('rev-parse', 'HEAD^1'), one)
        self.assert_consistent('HEAD')
        self.assertEqual(self.script('--index').returncode, 0)
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_the_index_mode_rebuilds_the_log_and_names_what_the_index_misses(self):
        self.write('docs/adr/0003-third.md', record(3, 'Thîrd'))
        done = self.script('--index')
        self.assertEqual(done.returncode, 1)
        self.assertIn('Current decisions misses ADR 0003', done.stdout)
        raw = (self.root / 'docs/adr/README.md').read_bytes()
        self.assertNotIn(b'\r\n', raw)  # --index forces LF even when Python's locale would write CRLF
        self.assertIn('| [0003](0003-third.md) | 2026-12-01 | Accepted | Thîrd |',
                      raw.decode('utf-8'))


class RewriteTests(unittest.TestCase):
    def test_filenames_and_mentions_of_renumbered_records_change_and_nothing_else(self):
        moved = {'0305-a.md': '0307-a.md', '0306-b.md': '0308-b.md'}
        text = ('[ADR 0305](0305-a.md), ADRs 0305-0306, ADRs 0303, 0305 and 0306; ADR 0303 stays; '
                'port 0305 stays; docs/adr/0306-b.md; title: ADR 0306 — B; 10305-a.md stays')
        self.assertEqual(adr_landing.rewrite(text, moved),
                         '[ADR 0307](0307-a.md), ADRs 0307-0308, ADRs 0303, 0307 and 0308; ADR 0303 stays; '
                         'port 0305 stays; docs/adr/0308-b.md; title: ADR 0308 — B; 10305-a.md stays')

    def test_bare_numbers_follow_only_the_record_the_link_names(self):
        moved = {'0448-a.md': '0449-a.md', '0449-b.md': '0450-b.md'}
        text = ('[0448](adr/0448-a.md#decision) [0449](0449-b.md) [0448](adr/0448-other.md) '
                '[example](../adr/0448-a.md) [0448](https://example.org) [0448] alone')
        self.assertEqual(adr_landing.rewrite(text, moved),
                         '[0449](adr/0449-a.md#decision) [0450](0450-b.md) [0448](adr/0448-other.md) '
                         '[example](../adr/0449-a.md) [0448](https://example.org) [0448] alone')

    def test_numbers_swap_in_one_pass(self):
        moved = {'0001-a.md': '0002-a.md', '0002-b.md': '0003-b.md'}
        self.assertEqual(adr_landing.rewrite('ADR 0001, ADR 0002, 0001-a.md, 0002-b.md', moved),
                         'ADR 0002, ADR 0003, 0002-a.md, 0003-b.md')


if __name__ == '__main__':
    unittest.main()
