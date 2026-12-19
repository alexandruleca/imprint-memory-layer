"""imprint.qr draws the QR code that pairs a controller with this device (ADR 0510).

The golden symbols come from an independent encoder, Nayuki's qrcodegen 1.8.0:
``QrCode.encode_segments([QrSegment.make_bytes(data)], QrCode.Ecc.MEDIUM, 1,
40, mask, False)``, with the mask that segno 1.6.6 chooses. segno's own
symbols differ in padding alone: when the terminator already ends on a
codeword boundary it adds a 0x00 codeword before the pad codewords, which
ISO/IEC 18004, 7.4.10, does not. With that line fixed, segno draws the same
symbols and chooses the same masks.
A symbol is stored as its rows, top first, packed into bytes, base64.
"""

import base64
import math
import re
import unittest
import xml.etree.ElementTree as ET

from imprint import qr

# Made-up base64url values of the length the pairing URL carries.
DEVICE = 'q7Wm3xZ0bN2vK8sLr4TfY6hJp1cGd9eA5uMiOwXyQzE'
TOKEN = 'Hk2_Vb8nR0tPq5sXw-Lc3mJf7yAe1zUg9dKo4iNhB6S'
SHORT = 'Istaryo'
PAIRING = f'https://quentistaryo.com/remote#v=1&r=wss%3A%2F%2Fquentistaryo.com&d={DEVICE}&t={TOKEN}'
LONG = (f'https://quentistaryo.com/remote#v=1&r=wss%3A%2F%2Frelay-eu-west.quentistaryo.com%3A8443%2F_remote'
        f'&d={DEVICE}&t={TOKEN}&n=Work%20laptop%20%28WSL%29')
WORDS = 'Łukasz’s café – naïve “quotes” ✓ 東京'

# text: (version, the mask the penalty rules choose, symbol)
GOLDEN = {
    SHORT: (1, 0, '/hv8FRBumrt0tduqrsE1B/qv4AsAqhCXTBpM2jcZxQXqtABay/he8EeButYd0BauonsERy/urYA='),
    PAIRING: (9, 6, (
        '/osWEy5j/BasIq0zkG69KUjrhLt0gwZZbdXbqPOvuX4uwRJmx8NxB/qqqqqqr+AHF7HbdgCf8zv9Xvy8Z6suX3fZr5v10Tsi4arB'
        '3bNBVxB1dKjPygk+otyG71RIbi7Urg92OTPA3oYNRPKXUZGKRd6LYlQZpTW7w8mKaTsqmUH74OI6Tal/8mHsyR4QU2/SHzOtE8vT'
        '6E2KJAr7UQMK/9Rm+LjfzURMdHLXRdaiAaoiorLxKv0ZJdHD/p5PtOL8LFHyRX6Wcaw7x5nnaLobD+RTdlWbmWLGPZ0h7bwjWT8N'
        'iMItXqudcHqgjj+uo711/DrcybGOM0mn/VL7fhZCxeEeLT6dL4pkju/aq7nvRcLnoxWzQYb3tDTNNu7CwZaIbhYQ8SWR76FL+oBe'
        'gkWzvHP7xhaig+rQVMHRIKcbuoNG/9qvndZeIbYTLa6QdcpDxe0EBogazOXf6/Ao2LU0AA==')),
    LONG: (11, 2, (
        '/lpZjwRxW/wSrpzjnDbQbrCMU8vyzrt11Dk49C/V26nEqvvsqy7BT2o8bBqxB/qqqqqqqq/gHc2bFvcoAL5Q68+MVcPh7rOFlu/O'
        'GpPjwdJKoao6oEvWDePSo7Y/3nG04x6i1giLcOI0q8tvfQr86Hr5YDflrMeCkfBeIVyGiSaqfGJ4ZSzDrjcosbJkG8iZlhtNIobZ'
        'xlc+t4bg1ZcIsgaHBerOWKEr320DBQEzgegQegqqJ5IxGkm5g5xh4WpJRQeSxaocOK2e+2daJA/bZEHNn7q7CPx6hPn1HPmUUA/0'
        'angkeGt/u6u6LKthHJbpEvUrE2/Qkd/eYc/wpnjcLq/O+Wjf5heq153OibXZsNYCsAGkrqF5ScsajKpO9wL0II0qvLHNS2JJSpUH'
        '9Oh3yIFHkFb//nf7rsmeaCpjxNCP9kWHLpXPx0A5onxvpto7q3ilfqF5/qhVM88fJUcNbaEDDyTQqvywrdHCuYyCZu2RQuh2tfHp'
        'nAVw4QYhj/bFTs7k/tvRvBwYDVQDHz1zpfzBf/mAVQtcbHhka/hfpmrrL+swUxT1F4YnG7rK3B+tJP/918132OGM9G67ioYKUfnT'
        'BLIbmiwx7B/rsdhW4H1bgA==')),
    WORDS: (4, 5, (
        '/mouP8FTphBuv13rt10BxdukkkrsECUNB/qqqv4BSFQAgvlb5zCV1Ym71G0nxYFQle0t/5UcxRaE8ZqRTjvR7n8fHlZWqTgO8Mvi'
        'jGJYviM+sMB3GMqeBJXL5qkmxhcR8J0s1mdb+IBk3sS/l+3rMEhhsdunIg+F0TT9/ugCnL8E34Ts/qJg0QA=')),
}

# SHORT with each mask in turn, so every mask pattern is pinned.
SHORT_BY_MASK = (
    '/hv8FRBumrt0tduqrsE1B/qv4AsAqhCXTBpM2jcZxQXqtABay/he8EeButYd0BauonsERy/urYA=',
    '/sv8E5Burrt0FdunrsFdB/qv4AEAo0Et5rDZj2Ozb6C/4QBwY/sLsE0rugNN0rwuty8E7Y/r+IA=',
    '/nv8EdBuort1hdusrsF5B/qv4BgAvnPhZPnC4tST/eZkjIBU8/nQ0FQPurWV1PUuupkEf8/olQA=',
    '/vv8FxBumLt1hduhLsENB/qv4BMAtxpZZPnv1A8hJoZkjIB5R/pmEFQPum7915iuupkEyR/uTgA=',
    '/rv8E9BujLt19duorsFZB/qv4B8Ai7fK6sEh7O2LjCF4/QB3f/szUEMTuvKN0s3ulKEEDg/s5IA=',
    '/kv8F9Buort1RdukrsEZB/qv4BAAgvZwo+WC4tSzf+C/4QB0c/nQ0Eh+ujWV0v0uly8E/c/olQA=',
    '/sv8F9Buqrt0RdutrsEBB/qv4AAAn9S4o+WLxkarHmC/4QB3f/tCkFh+uqfd13suly8E8f/q3AA=',
    '/hv8EBBunrt0tdugrsF9B/qv4A8AloUHTBpekxNQ4ZXqtABIg/gX0FeBunKN1ITugnsEDg/viQA=',
)

# The most bytes each version holds at level M in byte mode (ISO/IEC 18004, Table 7).
CAPACITY = (14, 26, 42, 62, 84, 106, 122, 152, 180, 213, 251, 287, 331, 362, 412, 450, 504, 560, 624, 666)

# The modules left over after the last codeword (ISO/IEC 18004, Table 1).
REMAINDER_BITS = {1: 0, **dict.fromkeys(range(2, 7), 7), **dict.fromkeys(range(7, 14), 0), **dict.fromkeys(range(14, 21), 3)}

RUN = re.compile(r'M(\d+),(\d+)h(\d+)v1h-\3z')
HALVES = {'█': (False, False), '▀': (False, True), '▄': (True, False), ' ': (True, True)}


def unpack(packed: str, version: int) -> list[list[bool]]:
    size = 17 + 4 * version
    data = base64.b64decode(packed)
    bits = format(int.from_bytes(data, 'big'), f'0{8 * len(data)}b')
    return [[bit == '1' for bit in bits[row * size:(row + 1) * size]] for row in range(size)]


def bordered(modules: list[list[bool]], border: int) -> list[list[bool]]:
    side = len(modules) + 2 * border
    return ([[False] * side for _ in range(border)]
            + [[False] * border + row + [False] * border for row in modules]
            + [[False] * side for _ in range(border)])


class GoldenSymbolTests(unittest.TestCase):
    def test_each_text_gets_the_independent_encoders_symbol_version_and_mask(self):
        for text, (version, mask, packed) in GOLDEN.items():
            with self.subTest(text=text[:20]):
                self.assertEqual(qr._symbol(text.encode('utf-8'))[:2], (version, mask))
                self.assertEqual(qr.matrix(text), unpack(packed, version))

    def test_each_mask_pattern_draws_the_independent_encoders_symbol(self):
        for mask, packed in enumerate(SHORT_BY_MASK):
            with self.subTest(mask=mask):
                self.assertEqual(qr._symbol(SHORT.encode('utf-8'), mask), (1, mask, unpack(packed, 1)))

    def test_the_cases_cover_version_information_two_block_groups_and_utf_8(self):
        self.assertGreaterEqual(GOLDEN[PAIRING][0], 7)
        self.assertGreaterEqual(GOLDEN[LONG][0], 10)  # a 16-bit character count
        self.assertEqual(len(qr._BLOCKS_M[GOLDEN[LONG][0]][1]), 2)
        self.assertNotEqual(len(WORDS.encode('utf-8')), len(WORDS))


class VersionTests(unittest.TestCase):
    def test_the_smallest_version_that_holds_the_bytes_is_chosen(self):
        for version, most in enumerate(CAPACITY, 1):
            with self.subTest(version=version):
                self.assertEqual(qr._version_for(most), version)
                if version > 1:
                    self.assertEqual(qr._version_for(CAPACITY[version - 2] + 1), version)

    def test_the_blocks_fill_every_module_left_for_data(self):
        for version, (degree, groups) in qr._BLOCKS_M.items():
            with self.subTest(version=version):
                free = sum(row.count(False) for row in qr._function_patterns(version)[1])
                codewords = sum(count * (size + degree) for count, size in groups)
                self.assertEqual(free, 8 * codewords + REMAINDER_BITS[version])

    def test_text_too_long_for_version_20_at_level_m_is_refused(self):
        self.assertEqual(len(qr.matrix('a' * 666)), 97)
        with self.assertRaisesRegex(ValueError, '667 bytes'):
            qr.matrix('a' * 667)
        # UTF-8 bytes count, not characters.
        with self.assertRaisesRegex(ValueError, '668 bytes'):
            qr.matrix('é' * 334)


class RenderingTests(unittest.TestCase):
    def test_svg_draws_the_symbols_modules_inside_its_quiet_zone(self):
        for text, border in ((SHORT, 4), (LONG, 4), (WORDS, 0), (PAIRING, 1)):
            with self.subTest(text=text[:20], border=border):
                modules = qr.matrix(text)
                side = len(modules) + 2 * border
                drawing = qr.svg(text) if border == 4 else qr.svg(text, border=border)
                root = ET.fromstring(drawing)
                self.assertEqual(root.tag, '{http://www.w3.org/2000/svg}svg')
                self.assertEqual(root.get('viewBox'), f'0 0 {side} {side}')
                self.assertEqual(root.get('role'), 'img')
                self.assertEqual(root.get('shape-rendering'), 'crispEdges')
                self.assertNotIn('width', root.attrib)
                self.assertNotIn('height', root.attrib)
                rect, path = list(root)
                self.assertEqual((rect.get('width'), rect.get('height'), rect.get('fill')), (str(side), str(side), '#fff'))
                self.assertEqual(path.tag, '{http://www.w3.org/2000/svg}path')
                d = path.get('d')
                self.assertRegex(d, rf'\A(?:{RUN.pattern})+\Z')
                drawn = [[False] * side for _ in range(side)]
                previous = None
                for x, y, length in ((int(x), int(y), int(n)) for x, y, n in RUN.findall(d)):
                    self.assertGreater(length, 0)
                    for col in range(x, x + length):
                        self.assertFalse(drawn[y][col], 'runs overlap')
                        drawn[y][col] = True
                    if previous and previous[1] == y:
                        self.assertGreater(x, previous[0] + previous[2], 'touching runs are merged')
                    previous = (x, y, length)
                self.assertEqual(drawn, bordered(modules, border))

    def test_terminal_draws_light_modules_two_rows_a_line_for_a_dark_terminal(self):
        for text, border in ((SHORT, 2), (PAIRING, 2), (WORDS, 1), (LONG, 0)):
            with self.subTest(text=text[:20], border=border):
                modules = qr.matrix(text)
                side = len(modules) + 2 * border
                drawing = qr.terminal(text) if border == 2 else qr.terminal(text, border=border)
                self.assertTrue(drawing.endswith('\n'))
                lines = drawing.split('\n')[:-1]
                self.assertEqual(len(lines), math.ceil(side / 2))
                dark = []
                for line in lines:
                    self.assertEqual(len(line), side)
                    halves = [HALVES[char] for char in line]
                    dark += [[upper for upper, _ in halves], [lower for _, lower in halves]]
                if side % 2:
                    self.assertEqual(dark.pop(), [True] * side, 'below the symbol is the background')
                self.assertEqual(dark, bordered(modules, border))
                if border == 2:
                    self.assertEqual(lines[0], '█' * side, 'the two light rows above the symbol')

    def test_a_negative_quiet_zone_is_refused(self):
        with self.assertRaises(ValueError):
            qr.svg(SHORT, border=-1)
        with self.assertRaises(ValueError):
            qr.terminal(SHORT, border=-1)


if __name__ == '__main__':
    unittest.main()
