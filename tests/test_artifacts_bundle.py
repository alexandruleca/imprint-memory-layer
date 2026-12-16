"""The encrypted bundle a Public link serves (ADR 0412): a Version packed and
sealed, every way a bundle must fail to open, and the test vector the share
viewer's JavaScript decrypts.

``PYTHONPATH=tests python -m test_artifacts_bundle --write-vector`` writes
tests/fixtures/share-bundle-v1.json again; the tests below fail whenever the
file and this module disagree.
"""

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from imprint import artifacts, config, tasks
from imprint.artifacts import bundle, changes, store
from imprint.artifacts.bundle import BundleError

from test_artifacts import AGENT, DESCRIPTION, PNG, ArtifactsTestCase


KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))
RECORD = bundle.CHUNK + 16
HEAD = 24


def link_id_by_the_adr(proof: bytes) -> str:
    return base64.b32encode(hashlib.sha256(b'imprint-share-v1' + b'\x00' + proof).digest()[:15]).decode().lower()


def open_by_the_adr(data: bytes, key: bytes) -> bytes:
    """The ADR's decryption written out on its own, so this module cannot
    agree with itself on a misreading."""
    assert data[:16] == b'imprint-share-1\n'
    prefix, body = data[16:24], data[24:]
    records = [body[at:at + RECORD] for at in range(0, len(body), RECORD)]
    cipher = AESGCM(key)
    return b''.join(cipher.decrypt(prefix + number.to_bytes(4, 'big'), record,
                                   b'\x01' if number == len(records) - 1 else b'\x00')
                    for number, record in enumerate(records))


# ── The test vector ──

VECTOR = Path(__file__).parent / 'fixtures' / 'share-bundle-v1.json'
VECTOR_KEY = hashlib.sha256(b'imprint share-bundle-v1 vector: key').digest()
VECTOR_PROOF = hashlib.sha256(b'imprint share-bundle-v1 vector: proof').digest()
VECTOR_PREFIX = hashlib.sha256(b'imprint share-bundle-v1 vector: nonce prefix').digest()[:8]
VECTOR_EXPIRES = 1797638400
# The vectors' Version id, so the header they pack is the same each time.
VECTOR_VERSION = 'vt3stvect0r'
VECTOR_TITLE = 'Pricing plans — test vector'
VECTOR_ABOUT = ('A Public link bundle (ADR 0412) for checking a decryptor. key, proof and nonce_prefix are '
                'base64url without padding, as in a link; bundle and each file are standard base64 with padding; '
                'link is the id the proof gives; header is the packed header. Written by '
                '`PYTHONPATH=tests python -m test_artifacts_bundle --write-vector`.')


def _vector_files() -> dict[str, str]:
    page = ('<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>Plans</title>\n'
            '<link rel="stylesheet" href="style.css">\n</head>\n<body>\n<h1>Plans</h1>\n<ul id="plans"></ul>\n'
            '<script>\nfetch("data.json").then(r => r.json()).then(data => {\n'
            '  const list = document.getElementById("plans");\n'
            '  for (const plan of data.plans) {\n'
            '    const item = document.createElement("li");\n'
            '    item.textContent = plan.name + ": " + plan.price;\n'
            '    list.appendChild(item);\n  }\n});\n</script>\n</body>\n</html>\n')
    style = 'body { font-family: sans-serif; margin: 2rem; }\nh1 { color: #7a3; }\nli { padding: 0.25rem 0; }\n'
    plans, data = [], ''
    while len(data) < 70_000:
        number = len(plans) + 1
        plans.append({'name': f'Plan {number:04d}', 'price': f'{number * 7 % 500} EUR a month',
                      'note': 'padding so the packed Version spans two chunks'})
        data = json.dumps({'plans': plans}, indent=1) + '\n'
    return {'index.html': page, 'style.css': style, 'data.json': data}


# The second vector: a document, which travels with its view as its entry,
# packed to exactly two chunks, so its last chunk is full (ADR 0412).
VIEW_VECTOR = Path(__file__).parent / 'fixtures' / 'share-bundle-v1-view.json'
VIEW_TITLE = 'Release notes — test vector'


def _view_files(padding: int, newline: bool) -> dict[str, str]:
    rows = ''.join(f'| Plan {n:04d} | {n * 7 % 500} EUR a month |\n' for n in range(1, 1100))
    return {'notes.md': f'# Release notes\n\n| Plan | Price |\n|---|---|\n{rows}\n{"a" * padding}\n'
                        + ('\n' if newline else '')}


def _packed_in_a_folder(title: str, files: dict, **given) -> bytes:
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        for patcher in (patch.object(config, 'get_data_dir', return_value=Path(folder)),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.object(store, '_device', return_value='device-a'),
                        patch.object(changes, 'draw_version_id', return_value=VECTOR_VERSION),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            stack.enter_context(patcher)
        state = artifacts.create(title=title, description=DESCRIPTION, files=files, actor=AGENT, **given)
        return bundle.pack(state, state['latest'], None, VECTOR_EXPIRES)


def _vector(plain: bytes) -> dict:
    header, contents = bundle.unpack(plain)
    return {'about': VECTOR_ABOUT, 'key': bundle.b64(VECTOR_KEY), 'proof': bundle.b64(VECTOR_PROOF),
            'link': bundle.link_id(VECTOR_PROOF), 'nonce_prefix': bundle.b64(VECTOR_PREFIX),
            'bundle': base64.b64encode(bundle.seal(plain, VECTOR_KEY, prefix=VECTOR_PREFIX)).decode('ascii'),
            'header': header,
            'files': {path: base64.b64encode(data).decode('ascii') for path, data in contents.items()}}


def share_vector() -> dict:
    """The test vector, made by this module from a real Version in a data
    folder of its own."""
    return _vector(_packed_in_a_folder(VECTOR_TITLE, _vector_files()))


def view_vector() -> dict:
    """The second vector: a padding of letters adds a byte to the source and
    one to its view, a closing newline only to the source."""
    padding, newline = 0, False
    for _ in range(40):
        plain = _packed_in_a_folder(VIEW_TITLE, _view_files(padding, newline), kind='document')
        short = 2 * bundle.CHUNK - len(plain)
        if short == 0:
            return _vector(plain)
        padding, newline = padding + short // 2, bool(short % 2) if short > 0 else newline
    raise AssertionError('no padding packs the notes to exactly two chunks')


class LinkTests(unittest.TestCase):
    def test_a_link_id_is_24_base32_characters_of_the_proofs_hash(self):
        proof = bytes(range(32))
        found = bundle.link_id(proof)
        self.assertEqual(found, link_id_by_the_adr(proof))
        self.assertRegex(found, r'^[a-z2-7]{24}$')
        self.assertNotEqual(found, bundle.link_id(bytes(range(1, 33))))
        for wrong in (bytes(31), bytes(33), 'a' * 32):
            with self.assertRaises(ValueError):
                bundle.link_id(wrong)

    def test_new_secrets_are_two_random_32_byte_values(self):
        key, proof = bundle.new_secrets()
        self.assertEqual((len(key), len(proof)), (32, 32))
        self.assertNotEqual(key, proof)
        self.assertNotEqual(bundle.new_secrets(), (key, proof))

    def test_secrets_are_base64url_without_padding(self):
        for length in range(0, 40):
            data = bytes(range(256 - length, 256))
            text = bundle.b64(data)
            self.assertRegex(text, r'^[A-Za-z0-9_-]*$')
            self.assertEqual(bundle.unb64(text), data)
        self.assertEqual(len(bundle.b64(KEY)), 43)
        self.assertEqual(bundle.b64(b'\xfb\xff'), '-_8')
        # Padding, the other alphabet, a length no bytes give, unused bits set.
        for wrong in ('-_8=', '+/8', 'AAAAA', 'AB', 'A A', 'AA\u00e9', None):
            with self.assertRaises(ValueError, msg=wrong):
                bundle.unb64(wrong)


class PackTests(ArtifactsTestCase):
    def make_page(self):
        folder = self.data / 'upload'
        folder.mkdir()
        (folder / 'logo.png').write_bytes(PNG)
        return artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT, roots=[os.path.realpath(folder)],
                                files={'index.html': '<!DOCTYPE html><link rel="stylesheet" href="css/site.css">'
                                                     '<img src="logo.png"><script src="app.js"></script>',
                                       'css/site.css': 'h1{color:red}', 'app.js': 'fetch("app.js")'},
                                paths={'logo.png': str(folder / 'logo.png')})

    def test_a_multi_file_version_round_trips(self):
        state = self.make_page()
        version = artifacts.version_of(state, None)
        plain = bundle.pack(state, version, 'default', 1797638400)
        header, contents = bundle.unpack(bundle.open_sealed(bundle.seal(plain, KEY), KEY))
        self.assertEqual({k: v for k, v in header.items() if k != 'files'},
                         {'format': 1, 'title': 'Pricing page', 'kind': 'page', 'number': 1,
                          'version': version['id'], 'entry': 'index.html', 'expires_at': 1797638400})
        self.assertEqual([f['path'] for f in header['files']], [f['path'] for f in version['files']])
        self.assertEqual(list(contents), [f['path'] for f in version['files']])
        for entry in header['files']:
            self.assertEqual(contents[entry['path']], store.get_file('default', entry['sha256']))
            self.assertEqual(entry['size'], len(contents[entry['path']]))
        self.assertEqual(contents['logo.png'], PNG)
        types = {f['path']: f['type'] for f in header['files']}
        self.assertEqual((types['logo.png'], types['css/site.css'], types['app.js']),
                         ('image/png', 'text/css', 'text/javascript'))
        # The header is the 4-byte length, then UTF-8 JSON, then the files in its order.
        length = int.from_bytes(plain[:4], 'big')
        self.assertEqual(json.loads(plain[4:4 + length].decode('utf-8')), header)
        self.assertEqual(plain[4 + length:], b''.join(contents[f['path']] for f in header['files']))

    def test_a_version_that_is_not_a_page_carries_the_dashboards_view_of_it_as_its_entry(self):
        notes = artifacts.create(title='Notes', description=DESCRIPTION, actor=AGENT, kind='document',
                                 entry='docs/notes.md', files={'docs/notes.md': '# Plans\n\n| a | b |\n|---|---|\n'})
        header, contents = bundle.unpack(bundle.pack(notes, notes['latest'], None, 0))
        self.assertEqual((header['kind'], header['entry']), ('document', 'docs/.imprint-view.html'))
        self.assertEqual([f['path'] for f in header['files']], ['docs/notes.md', 'docs/.imprint-view.html'])
        view = contents['docs/.imprint-view.html'].decode('utf-8')
        self.assertIn('<table>', view)
        self.assertEqual(header['files'][1]['type'], 'text/html')  # the view says its charset itself
        # An image's view sits beside it, so its relative address reaches it.
        shot = artifacts.create(title='Shot', description=DESCRIPTION, actor=AGENT, kind='image', entry='shot.png',
                                files={'shot.png': PNG})
        header, contents = bundle.unpack(bundle.pack(shot, shot['latest'], None, 0))
        self.assertEqual(header['entry'], '.imprint-view.html')
        self.assertIn('src="shot.png"', contents['.imprint-view.html'].decode('utf-8'))

    def test_a_view_too_large_to_travel_leaves_the_entry_to_show_itself(self):
        data = artifacts.create(title='Results', description=DESCRIPTION, actor=AGENT, kind='code',
                                entry='results.json', files={'results.json': json.dumps({'rows': list(range(5000))},
                                                                                         indent=2)})
        with_view = bundle.pack(data, data['latest'], None, 0)
        self.assertEqual(bundle.unpack(with_view)[0]['entry'], '.imprint-view.html')
        source = data['versions'][0]['files'][0]['size']
        # A limit the view does not fit under, though the source does.
        with patch.object(bundle, 'MAX_BUNDLE', bundle.sealed_size(len(with_view)) - 1):
            header, contents = bundle.unpack(bundle.pack(data, data['latest'], None, 0))
        self.assertEqual((header['entry'], list(contents)), ('results.json', ['results.json']))
        self.assertEqual(len(contents['results.json']), source)

    def test_a_type_a_header_cannot_carry_gives_way_to_the_files_name(self):
        state = self.make_page()
        version = state['versions'][0]
        odd = {**version, 'files': [{**f, 'type': 'text/html; charset=utf-7'} for f in version['files']]}
        header, _ = bundle.unpack(bundle.pack(state, odd, None, 0))
        self.assertEqual({f['path']: f['type'] for f in header['files']},
                         {'app.js': 'text/javascript', 'css/site.css': 'text/css', 'index.html': 'text/html',
                          'logo.png': 'image/png'})

    def test_pack_takes_a_version_or_its_id_only(self):
        first = self.make_page()
        state = artifacts.publish(first['id'], base=first['latest'], files={'app.js': 'console.log(2)'},
                                  note='Log two', actor=AGENT)
        self.assertEqual(bundle.pack(state, first['latest'], None, 0),
                         bundle.pack(state, state['versions'][0], None, 0))
        packed = [bundle.pack(state, ref, None, 0) for ref in (first['latest'], state['latest'])]
        self.assertEqual([bundle.unpack(plain)[0]['number'] for plain in packed], [1, 2])
        for wrong in ('v1', '1', 'latest', 'V-nothing'):
            with self.assertRaises(LookupError, msg=wrong):
                bundle.pack(state, wrong, None, 0)

    def test_pack_refuses_a_pruned_version_and_a_file_not_held_intact(self):
        state = self.make_page()
        version = state['versions'][0]
        with self.assertRaisesRegex(LookupError, 'pruned'):
            bundle.pack(state, {**version, 'pruned': True}, None, 0)
        css = next(f for f in version['files'] if f['path'] == 'css/site.css')
        target = store.file_path('default', css['sha256'])
        target.write_bytes(b'h1{color:blue}')
        with self.assertRaisesRegex(LookupError, 'does not match'):
            bundle.pack(state, version, None, 0)
        target.unlink()
        with self.assertRaisesRegex(LookupError, 'does not hold'):
            bundle.pack(state, version, None, 0)

    def test_an_expiry_is_a_number_of_seconds(self):
        state = self.make_page()
        for wrong in ('2026-12-13', None, True, float('nan')):
            with self.assertRaises(ValueError, msg=wrong):
                bundle.pack(state, state['latest'], None, wrong)


class SealTests(unittest.TestCase):
    def assertRefused(self, data, key=KEY, pattern=''):
        with self.assertRaisesRegex(BundleError, pattern):
            bundle.open_sealed(data, key)

    def test_a_bundle_smaller_than_a_chunk_is_one_last_chunk(self):
        plain = b'small' * 20
        sealed = bundle.seal(plain, KEY)
        self.assertEqual(len(sealed), HEAD + len(plain) + 16)
        self.assertEqual(len(sealed), bundle.sealed_size(len(plain)))
        self.assertEqual(sealed[:16], b'imprint-share-1\n')
        self.assertEqual(open_by_the_adr(sealed, KEY), plain)
        self.assertEqual(bundle.open_sealed(sealed, KEY), plain)

    def test_a_bundle_of_whole_chunks_ends_on_a_full_last_chunk(self):
        plain = os.urandom(2 * bundle.CHUNK)
        sealed = bundle.seal(plain, KEY)
        self.assertEqual(len(sealed), HEAD + 2 * RECORD)
        self.assertEqual(len(sealed), bundle.sealed_size(len(plain)))
        self.assertEqual(open_by_the_adr(sealed, KEY), plain)
        self.assertEqual(bundle.open_sealed(sealed, KEY), plain)
        one_more = bundle.seal(plain + b'!', KEY)
        self.assertEqual(len(one_more), HEAD + 2 * RECORD + 1 + 16)
        self.assertEqual(bundle.open_sealed(one_more, KEY), plain + b'!')

    def test_the_pieces_are_the_bundle_and_each_bundle_draws_its_own_prefix(self):
        plain = os.urandom(3 * bundle.CHUNK + 5)
        prefix = b'12345678'
        pieces = list(bundle.iter_sealed(plain, KEY, prefix=prefix))
        self.assertEqual([len(p) for p in pieces], [HEAD, RECORD, RECORD, RECORD, 5 + 16])
        self.assertEqual(b''.join(pieces), bundle.seal(plain, KEY, prefix=prefix))
        self.assertNotEqual(bundle.seal(plain, KEY)[16:24], bundle.seal(plain, KEY)[16:24])
        with self.assertRaises(BundleError):
            bundle.iter_sealed(plain, KEY[:16])  # before the first piece is asked for
        with self.assertRaises(ValueError):
            bundle.iter_sealed(plain, KEY, prefix=b'short')

    def test_a_wrong_key_fails(self):
        sealed = bundle.seal(b'secret page', KEY)
        self.assertRefused(sealed, OTHER_KEY, 'does not decrypt')
        self.assertRefused(sealed, KEY[:16], '32 bytes')

    def test_a_bad_magic_fails(self):
        sealed = bytearray(bundle.seal(b'page', KEY))
        sealed[14] ^= 1
        self.assertRefused(bytes(sealed), pattern='Not a Public link bundle')
        self.assertRefused(b'', pattern='Not a Public link bundle')

    def test_a_tampered_bundle_fails(self):
        sealed = bundle.seal(os.urandom(2 * bundle.CHUNK + 100), KEY)
        for at in (16, 23, HEAD, HEAD + RECORD - 1, HEAD + RECORD + 7, len(sealed) - 1):
            changed = bytearray(sealed)
            changed[at] ^= 0x80
            self.assertRefused(bytes(changed), pattern='does not decrypt')

    def test_a_cut_bundle_fails(self):
        sealed = bundle.seal(os.urandom(2 * bundle.CHUNK + 100), KEY)
        for length in (HEAD - 1, HEAD, HEAD + 10, HEAD + RECORD, HEAD + RECORD + 1, HEAD + 2 * RECORD,
                       len(sealed) - 1):
            self.assertRefused(sealed[:length])
        whole = bundle.seal(os.urandom(2 * bundle.CHUNK), KEY)
        self.assertRefused(whole[:HEAD + RECORD], pattern='Chunk 0')

    def test_reordered_chunks_fail(self):
        sealed = bundle.seal(os.urandom(3 * bundle.CHUNK + 100), KEY)
        head, records = sealed[:HEAD], [sealed[at:at + RECORD] for at in range(HEAD, len(sealed), RECORD)]
        swapped = head + records[1] + records[0] + records[2] + records[3]
        self.assertRefused(swapped, pattern='Chunk 0')
        self.assertRefused(head + records[0] + records[1] + records[3], pattern='Chunk 2')

    def test_an_extended_bundle_and_data_after_the_last_chunk_fail(self):
        short = bundle.seal(os.urandom(bundle.CHUNK + 100), KEY)
        whole = bundle.seal(os.urandom(2 * bundle.CHUNK), KEY)
        for sealed in (short, whole):
            for extra in (b'\x00', bytes(16), os.urandom(RECORD), sealed[HEAD:HEAD + RECORD]):
                self.assertRefused(sealed + extra)
        # The last chunk of one bundle followed by another of the same key and prefix.
        prefix = b'samepfx!'
        first = bundle.seal(os.urandom(100), KEY, prefix=prefix)
        self.assertRefused(first + bundle.seal(os.urandom(100), KEY, prefix=prefix)[HEAD:])

    def test_a_bundle_holds_at_most_64_mib(self):
        self.assertEqual(bundle.MAX_BUNDLE, 64 * 1024 * 1024)
        chunks, rest = divmod(bundle.MAX_BUNDLE - HEAD, RECORD)
        largest = chunks * bundle.CHUNK + rest - 16
        self.assertEqual(bundle.sealed_size(largest), bundle.MAX_BUNDLE)
        plain = bytes(largest)
        sealed = bundle.seal(plain, KEY)
        self.assertEqual(len(sealed), bundle.MAX_BUNDLE)
        self.assertEqual(bundle.open_sealed(sealed, KEY), plain)
        del sealed
        with self.assertRaisesRegex(BundleError, 'at most'):
            bundle.seal(plain + b'!', KEY)
        with self.assertRaisesRegex(BundleError, 'at most'):
            bundle.iter_sealed(plain + b'!', KEY)

    def test_a_bundle_over_the_limit_does_not_open(self):
        sealed = bundle.seal(b'page' * 100, KEY)
        with patch.object(bundle, 'MAX_BUNDLE', len(sealed)):
            self.assertEqual(bundle.open_sealed(sealed, KEY), b'page' * 100)
        with patch.object(bundle, 'MAX_BUNDLE', len(sealed) - 1):
            self.assertRefused(sealed, pattern='at most')
            with self.assertRaisesRegex(BundleError, 'at most'):
                bundle.seal(b'page' * 100, KEY)


class UnpackTests(unittest.TestCase):
    PAGE, STYLE = b'<!DOCTYPE html><h1>Plans</h1>', b'h1{color:red}'

    def header(self, **changes):
        files = [{'path': 'index.html', 'type': 'text/html', 'size': len(self.PAGE),
                  'sha256': hashlib.sha256(self.PAGE).hexdigest()},
                 {'path': 'style.css', 'type': 'text/css', 'size': len(self.STYLE),
                  'sha256': hashlib.sha256(self.STYLE).hexdigest()}]
        found = {'format': 1, 'title': 'Plans', 'kind': 'page', 'number': 1, 'entry': 'index.html',
                 'expires_at': 1797638400, 'files': files}
        found.update(changes)
        return found

    def packed(self, header=None, contents=None):
        return bundle._packed(header or self.header(), [self.PAGE, self.STYLE] if contents is None else contents)

    def assertRefused(self, plain, pattern=''):
        with self.assertRaisesRegex(BundleError, pattern):
            bundle.unpack(plain)

    def test_a_packed_version_unpacks(self):
        header, contents = bundle.unpack(self.packed())
        self.assertEqual(header, self.header())
        self.assertEqual(contents, {'index.html': self.PAGE, 'style.css': self.STYLE})

    def test_a_header_that_is_cut_or_not_json_fails(self):
        plain = self.packed()
        self.assertRefused(plain[:3], 'no header')
        self.assertRefused(plain[:20], 'header is cut')
        self.assertRefused((5).to_bytes(4, 'big') + b'{"a":' + self.PAGE, 'not JSON')
        self.assertRefused((2).to_bytes(4, 'big') + b'\xff\xfe', 'not JSON')

    def test_a_header_nested_too_deep_or_with_an_entry_that_is_not_a_path_fails(self):
        self.assertRefused((200_000).to_bytes(4, 'big') + b'[' * 200_000, 'not JSON')
        for entry in (['index.html'], {'index.html': 1}, None, 3):
            self.assertRefused(self.packed(self.header(entry=entry)), 'entry is not one of its files')

    def test_another_format_fails(self):
        self.assertRefused(self.packed(self.header(format=2)), 'format 2')
        self.assertRefused(self.packed(self.header(format=True)), 'not a header')
        self.assertRefused(self.packed(['format', 1]), 'not a header')

    def test_files_the_header_does_not_describe_fail(self):
        good = self.header()['files']
        self.assertRefused(self.packed(self.header(files=[]), []), 'no files')
        for broken in ({'sha256': 'A' * 64}, {'size': -1}, {'size': True}, {'size': '29'}, {'path': ''},
                       {'type': None}):
            self.assertRefused(self.packed(self.header(files=[{**good[0], **broken}, good[1]])), 'does not describe')
        self.assertRefused(self.packed(self.header(files=[good[0], {**good[1], 'path': 'index.html'}])), 'twice')
        self.assertRefused(self.packed(self.header(entry='main.html')), 'entry')

    def test_files_that_do_not_match_the_header_fail(self):
        self.assertRefused(self.packed() + b'!', 'do not add up')
        self.assertRefused(self.packed()[:-1], 'do not add up')
        self.assertRefused(self.packed(contents=[self.STYLE, self.PAGE]), 'index.html does not match')
        self.assertRefused(self.packed(contents=[self.PAGE, b'h1{color:RED}']), 'style.css does not match')


class VectorTests(unittest.TestCase):
    """The file the share viewer's JavaScript tests decrypt."""

    def setUp(self):
        self.vector = json.loads(VECTOR.read_text('utf-8'))
        self.sealed = base64.b64decode(self.vector['bundle'], validate=True)
        self.key = bundle.unb64(self.vector['key'])

    def test_the_vector_decrypts_with_this_module(self):
        header, contents = bundle.unpack(bundle.open_sealed(self.sealed, self.key))
        self.assertEqual(header, self.vector['header'])
        self.assertEqual(contents, {p: base64.b64decode(d, validate=True) for p, d in self.vector['files'].items()})
        self.assertEqual(bundle.link_id(bundle.unb64(self.vector['proof'])), self.vector['link'])
        self.assertEqual(self.sealed[16:24], bundle.unb64(self.vector['nonce_prefix']))

    def test_the_vector_follows_the_adr_byte_for_byte(self):
        self.assertEqual(self.vector['link'], link_id_by_the_adr(bundle.unb64(self.vector['proof'])))
        plain = open_by_the_adr(self.sealed, self.key)
        self.assertGreater(len(plain), bundle.CHUNK)  # it spans two chunks
        self.assertLess(len(plain), 2 * bundle.CHUNK)
        length = int.from_bytes(plain[:4], 'big')
        header = json.loads(plain[4:4 + length].decode('utf-8'))
        self.assertEqual(header, self.vector['header'])
        self.assertGreater(length, len(plain[4:4 + length].decode('utf-8')))  # the length counts bytes
        at, files = 4 + length, header['files']
        self.assertEqual([f['path'] for f in files], ['data.json', 'index.html', 'style.css'])
        for entry in files:
            data = plain[at:at + entry['size']]
            at += entry['size']
            self.assertEqual(hashlib.sha256(data).hexdigest(), entry['sha256'])
            self.assertEqual(base64.b64encode(data).decode('ascii'), self.vector['files'][entry['path']])
        self.assertEqual(at, len(plain))
        page = base64.b64decode(self.vector['files']['index.html']).decode('utf-8')
        self.assertTrue(re.search(r'href="style\.css"', page) and re.search(r'fetch\("data\.json"\)', page))

    def test_the_vector_is_what_this_module_seals(self):
        self.assertEqual(share_vector(), self.vector)

    def test_the_view_vector_is_a_document_whose_last_chunk_is_full(self):
        vector = json.loads(VIEW_VECTOR.read_text('utf-8'))
        sealed = base64.b64decode(vector['bundle'], validate=True)
        plain = open_by_the_adr(sealed, bundle.unb64(vector['key']))
        self.assertEqual(len(plain), 2 * 65536)
        self.assertEqual(len(sealed), 16 + 8 + 2 * (65536 + 16))  # no empty chunk after the last
        header, contents = bundle.unpack(plain)
        self.assertEqual(header, vector['header'])
        self.assertEqual((header['kind'], header['entry']), ('document', '.imprint-view.html'))
        self.assertEqual([(f['path'], f['type']) for f in header['files']],
                         [('notes.md', 'text/markdown'), ('.imprint-view.html', 'text/html')])
        self.assertIn('<table>', contents['.imprint-view.html'].decode('utf-8'))
        self.assertEqual(view_vector(), vector)


if __name__ == '__main__':
    if sys.argv[1:] == ['--write-vector']:
        VECTOR.write_text(json.dumps(share_vector(), indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        VIEW_VECTOR.write_text(json.dumps(view_vector(), indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    else:
        unittest.main()
