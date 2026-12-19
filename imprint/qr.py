"""A QR Code encoder with no dependencies (ISO/IEC 18004:2015), for the code
that pairs a controller with this device (ADR 0510): the dashboard shows it as
SVG and ``istaryo rc pair`` in the terminal. It does only what that URL needs:
byte mode with UTF-8, error correction level M, versions 1 to 20. A QR library
would add a dependency, with new lock files for every runtime profile, for a
few hundred lines.

A matrix is a list of rows, top row first; ``True`` is a dark module.
"""

from __future__ import annotations

import itertools
import re

# Level M's error correction for versions 1 to 20 (ISO/IEC 18004, Table 9):
# the error correction codewords each block carries, and the blocks as
# (how many, data codewords in each).
_BLOCKS_M = {
    1: (10, ((1, 16),)),
    2: (16, ((1, 28),)),
    3: (26, ((1, 44),)),
    4: (18, ((2, 32),)),
    5: (24, ((2, 43),)),
    6: (16, ((4, 27),)),
    7: (18, ((4, 31),)),
    8: (22, ((2, 38), (2, 39))),
    9: (22, ((3, 36), (2, 37))),
    10: (26, ((4, 43), (1, 44))),
    11: (30, ((1, 50), (4, 51))),
    12: (22, ((6, 36), (2, 37))),
    13: (22, ((8, 37), (1, 38))),
    14: (24, ((4, 40), (5, 41))),
    15: (24, ((5, 41), (5, 42))),
    16: (28, ((7, 45), (3, 46))),
    17: (28, ((10, 46), (1, 47))),
    18: (26, ((9, 43), (4, 44))),
    19: (26, ((3, 44), (11, 45))),
    20: (26, ((3, 41), (13, 42))),
}

# Row and column centres of the alignment patterns (ISO/IEC 18004, Annex E).
_ALIGNMENT = {
    1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34),
    7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50),
    11: (6, 30, 54), 12: (6, 32, 58), 13: (6, 34, 62), 14: (6, 26, 46, 66),
    15: (6, 26, 48, 70), 16: (6, 26, 50, 74), 17: (6, 30, 54, 78),
    18: (6, 30, 56, 82), 19: (6, 30, 58, 86), 20: (6, 34, 62, 90),
}

LARGEST_VERSION = max(_BLOCKS_M)

# Data mask patterns by number, of a module's row and column (Table 10).
_MASKS = (
    lambda row, col: (row + col) % 2 == 0,
    lambda row, col: row % 2 == 0,
    lambda row, col: col % 3 == 0,
    lambda row, col: (row + col) % 3 == 0,
    lambda row, col: (row // 2 + col // 3) % 2 == 0,
    lambda row, col: row * col % 2 + row * col % 3 == 0,
    lambda row, col: (row * col % 2 + row * col % 3) % 2 == 0,
    lambda row, col: ((row + col) % 2 + row * col % 3) % 2 == 0,
)

# Two module rows per character, keyed by (upper dark, lower dark). A dark
# terminal's background is the dark module, so only light ones are drawn.
_HALVES = {(False, False): '█', (False, True): '▀', (True, False): '▄', (True, True): ' '}


def matrix(text: str) -> list[list[bool]]:
    """The QR Code symbol of ``text``, without its quiet zone."""
    return _symbol(text.encode('utf-8'))[2]


def svg(text: str, *, border: int = 4) -> str:
    """A standalone SVG of ``text``'s QR Code with a quiet zone of ``border``
    modules. It has no width or height, so the page sizes it."""
    _check_border(border)
    modules = matrix(text)
    side = len(modules) + 2 * border
    runs = []
    for y, row in enumerate(modules, border):
        x = border
        for dark, run in itertools.groupby(row):
            length = len(list(run))
            if dark:
                runs.append(f'M{x},{y}h{length}v1h-{length}z')
            x += length
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {side} {side}" role="img" aria-label="QR code"'
            f' shape-rendering="crispEdges"><rect width="{side}" height="{side}" fill="#fff"/>'
            f'<path fill="#000" d="{"".join(runs)}"/></svg>')


def terminal(text: str, *, border: int = 2) -> str:
    """``text``'s QR Code for a dark terminal, as ``qrencode -t UTF8`` draws
    it: two module rows per line, light modules and the quiet zone drawn,
    dark modules left to the background."""
    _check_border(border)
    modules = matrix(text)
    side = len(modules) + 2 * border
    rows = [[False] * side for _ in range(border)]
    rows += [[False] * border + row + [False] * border for row in modules]
    rows += [[False] * side for _ in range(border)]
    if len(rows) % 2:
        rows.append([True] * side)  # the last line's lower half is the background
    return ''.join(''.join(_HALVES[pair] for pair in zip(upper, lower)) + '\n'
                   for upper, lower in zip(rows[::2], rows[1::2]))


def _check_border(border: int) -> None:
    if border < 0:
        raise ValueError(f'the quiet zone is a number of modules, not {border}')


def _symbol(data: bytes, mask: int | None = None) -> tuple[int, int, list[list[bool]]]:
    """``data``'s symbol as (version, mask, modules), with the mask the
    penalty rules choose unless ``mask`` names one."""
    version = _version_for(len(data))
    modules, reserved = _function_patterns(version)
    _place(modules, reserved, _codewords(data, version))
    if mask is None:
        # The standard chooses the mask before format and version information
        # are drawn (ISO/IEC 18004, 7.1, steps 6 and 7), so their modules are
        # still light here. Encoders that score them too can pick another
        # mask; any mask reads the same.
        mask = min(range(len(_MASKS)), key=lambda number: _penalty(_masked(modules, reserved, number)))
    modules = _masked(modules, reserved, mask)
    _draw_format(modules, mask)
    if version >= 7:
        _draw_version(modules, version)
    return version, mask, modules


def _data_codewords(version: int) -> int:
    _, groups = _BLOCKS_M[version]
    return sum(count * size for count, size in groups)


def _count_bits(version: int) -> int:
    return 8 if version <= 9 else 16


def _version_for(length: int) -> int:
    """The smallest version whose level M holds ``length`` bytes in byte mode."""
    for version in _BLOCKS_M:
        if 4 + _count_bits(version) + 8 * length <= 8 * _data_codewords(version):
            return version
    most = (8 * _data_codewords(LARGEST_VERSION) - 4 - _count_bits(LARGEST_VERSION)) // 8
    raise ValueError(f'the text is {length} bytes in UTF-8, and a QR code up to version {LARGEST_VERSION} '
                     f'at level M holds at most {most}')


def _codewords(data: bytes, version: int) -> list[int]:
    """The final sequence of data and error correction codewords: the data
    split into blocks, each block given its error correction, then both
    interleaved so damage in one place spreads over many blocks."""
    bits = '0100' + format(len(data), f'0{_count_bits(version)}b') + ''.join(format(byte, '08b') for byte in data)
    capacity = 8 * _data_codewords(version)
    bits += '0' * min(4, capacity - len(bits))  # the terminator, cut short when the symbol is full
    bits += '0' * (-len(bits) % 8)
    stream = [int(bits[at:at + 8], 2) for at in range(0, len(bits), 8)]
    stream += itertools.islice(itertools.cycle((0xEC, 0x11)), _data_codewords(version) - len(stream))

    degree, groups = _BLOCKS_M[version]
    blocks, at = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(stream[at:at + size])
            at += size
    corrections = [_error_correction(block, degree) for block in blocks]
    longest = max(len(block) for block in blocks)
    return ([block[i] for i in range(longest) for block in blocks if i < len(block)]
            + [correction[i] for i in range(degree) for correction in corrections])


def _gf_tables() -> tuple[list[int], list[int]]:
    """Powers and logarithms of α = 2 in GF(256) with the polynomial 0x11d;
    the powers repeat once so a product needs no modulo."""
    exp, log = [0] * 510, [0] * 256
    value = 1
    for power in range(255):
        exp[power] = exp[power + 255] = value
        log[value] = power
        value <<= 1
        if value & 0x100:
            value ^= 0x11D
    return exp, log


_EXP, _LOG = _gf_tables()


def _gf_multiply(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _error_correction(block: list[int], degree: int) -> list[int]:
    """Reed–Solomon: the remainder of the block, times x^degree, divided by
    (x - α^0)(x - α^1)…(x - α^(degree-1)). Coefficients come highest power
    first, and subtraction is XOR in GF(256)."""
    generator = [1]
    for power in range(degree):
        generator = [a ^ _gf_multiply(b, _EXP[power]) for a, b in zip(generator + [0], [0] + generator)]
    remainder = list(block) + [0] * degree
    for i in range(len(block)):
        factor = remainder[i]
        if factor:
            for j, coefficient in enumerate(generator):
                remainder[i + j] ^= _gf_multiply(coefficient, factor)
    return remainder[len(block):]


def _function_patterns(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    """A symbol's fixed patterns, and which modules data may not take: the
    patterns and the format and version information, which stay light until
    the mask is chosen."""
    size = 17 + 4 * version
    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def put(row: int, col: int, dark: bool) -> None:
        modules[row][col] = dark
        reserved[row][col] = True

    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        # The 7×7 finder and its light separator: rings at distance 2 and 4
        # from the centre are light.
        for row in range(top - 1, top + 8):
            for col in range(left - 1, left + 8):
                if 0 <= row < size and 0 <= col < size:
                    put(row, col, max(abs(row - top - 3), abs(col - left - 3)) not in (2, 4))
    centres = _ALIGNMENT[version]
    for row, col in itertools.product(centres, repeat=2):
        # The three corners where a finder pattern sits get none.
        if (row, col) in ((6, 6), (6, size - 7), (size - 7, 6)):
            continue
        for dy, dx in itertools.product(range(-2, 3), repeat=2):
            put(row + dy, col + dx, max(abs(dy), abs(dx)) != 1)
    for i in range(9):
        reserved[8][i] = reserved[i][8] = True
    for i in range(1, 9):  # the second copy of the format, and the dark module
        reserved[8][size - i] = reserved[size - i][8] = True
    if version >= 7:
        for i in range(6):
            for j in range(size - 11, size - 8):
                reserved[i][j] = reserved[j][i] = True
    return modules, reserved


def _place(modules: list[list[bool]], reserved: list[list[bool]], codewords: list[int]) -> None:
    """Puts the codewords' bits, most significant first, in two-module-wide
    columns from the bottom right, upward and downward in turn, past every
    reserved module. Modules left over are remainder bits, 0."""
    bits = [(codeword >> shift) & 1 == 1 for codeword in codewords for shift in range(7, -1, -1)]
    size = len(modules)
    at = 0
    right, upward = size - 1, True
    while right > 0:
        if right == 6:
            right = 5  # the vertical timing pattern takes a column of its own
        for row in (range(size - 1, -1, -1) if upward else range(size)):
            for col in (right, right - 1):
                if not reserved[row][col]:
                    modules[row][col] = at < len(bits) and bits[at]
                    at += 1
        right -= 2
        upward = not upward


def _masked(modules: list[list[bool]], reserved: list[list[bool]], mask: int) -> list[list[bool]]:
    flip = _MASKS[mask]
    return [[dark != (not reserved[row][col] and flip(row, col)) for col, dark in enumerate(line)]
            for row, line in enumerate(modules)]


# Rule 1: five or more modules of one colour in a row or column cost 3, and
# 1 more for each module past five.
_RUNS = re.compile(r'0{5,}|1{5,}')


def _penalty(modules: list[list[bool]]) -> int:
    """The penalty of a masked symbol by the four rules of ISO/IEC 18004,
    7.8.3.1; the mask with the lowest wins."""
    rows = [''.join('1' if dark else '0' for dark in row) for row in modules]
    lines = rows + [''.join(column) for column in zip(*rows)]
    score = 0
    for line in lines:
        score += sum(len(run) - 2 for run in _RUNS.findall(line))
        score += 40 * _finder_like(line)
    # Rule 2: 3 for each 2×2 block of one colour, which charges an m×n block
    # 3 × (m-1) × (n-1) as the standard asks.
    for upper, lower in zip(rows, rows[1:]):
        score += 3 * sum(1 for col in range(len(upper) - 1)
                         if upper[col] == upper[col + 1] == lower[col] == lower[col + 1])
    dark, total = sum(row.count('1') for row in rows), len(rows) ** 2
    # 10 points for each full 5% by which the dark modules stray from half.
    score += 10 * (abs(20 * dark - 10 * total) // total)
    return score


def _finder_like(line: str) -> int:
    """Rule 3: dark-light-dark-dark-dark-light-dark, as across a finder,
    with four light modules before or after it. The quiet zone around the
    symbol is light, so a pattern at an edge counts. The search goes on
    after a counted pattern, so one overlapping it is not counted, as in
    segno, the encoder this one was checked against."""
    count = 0
    at = line.find('1011101')
    while at != -1:
        if '1' not in line[max(at - 4, 0):at] or '1' not in line[at + 7:at + 11]:
            count += 1
            at = line.find('1011101', at + 7)
        else:
            at = line.find('1011101', at + 1)
    return count


def _format_bits(mask: int) -> int:
    """The 15 bits of format information: level M (00) and the mask number,
    a BCH(15,5) code with generator 0x537, XORed with 0x5412 so they are
    never all light."""
    remainder = mask
    for _ in range(10):
        remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
    return (mask << 10 | remainder) ^ 0x5412


def _draw_format(modules: list[list[bool]], mask: int) -> None:
    size = len(modules)
    bits = _format_bits(mask)
    # Two copies, bit 0 first, so a reader finds one when a corner is damaged.
    around_finder = [(i, 8) for i in range(6)] + [(7, 8), (8, 8), (8, 7)] + [(8, i) for i in range(5, -1, -1)]
    split = [(8, size - 1 - i) for i in range(8)] + [(size - 7 + i, 8) for i in range(7)]
    for i, ((row, col), (row2, col2)) in enumerate(zip(around_finder, split)):
        modules[row][col] = modules[row2][col2] = (bits >> i) & 1 == 1
    modules[size - 8][8] = True  # the dark module, always dark


def _draw_version(modules: list[list[bool]], version: int) -> None:
    """The 18 bits of version information, a BCH(18,6) code with generator
    0x1f25, in a 6×3 block beside the top right finder and its mirror beside
    the bottom left one."""
    remainder = version
    for _ in range(12):
        remainder = (remainder << 1) ^ ((remainder >> 11) * 0x1F25)
    bits = version << 12 | remainder
    size = len(modules)
    for i in range(18):
        row, col = i // 3, size - 11 + i % 3
        modules[row][col] = modules[col][row] = (bits >> i) & 1 == 1
