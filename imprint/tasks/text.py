"""Board text shown to a reader that goes by lines: a notice, a Task's
detail, a Dispatched prompt.

Titles, comments, checkpoints and Questions come from agents and paired
devices and may hold line breaks. Kept on its own line (``one_line``) or with
each further line indented under its first (``indented``), such text cannot
start a line that reads as Imprint's own, such as a notice of a comment from
the user."""
from __future__ import annotations

import re

# Line breaks and other control characters.
BREAKS = re.compile(r'[\x00-\x1f\x7f-\x9f  ]+')


def one_line(text) -> str:
    """``text`` on one line."""
    return BREAKS.sub(' ', str(text)).strip()


def indented(text, indent: str = '  ') -> str:
    """``text`` with each line after the first indented by ``indent``."""
    lines = [BREAKS.sub(' ', line).rstrip() for line in str(text).strip().splitlines()]
    return '\n'.join([lines[0], *(f'{indent}{line}' if line else '' for line in lines[1:])]) if lines else ''
