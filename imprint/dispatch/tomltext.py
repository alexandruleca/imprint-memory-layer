"""Values as TOML text: Python reads TOML and writes none."""

from __future__ import annotations


def string(text: str) -> str:
    """``text`` as a TOML basic string: a path with a quote or a backslash
    stays one string."""
    escaped = ''.join('\\' + char if char in '"\\' else f'\\u{ord(char):04x}' if char < ' ' or char == '\x7f'
                      else char for char in text)
    return f'"{escaped}"'


def value(given) -> str:
    """What ``tomllib`` reads, as TOML on one line."""
    if isinstance(given, str):
        return string(given)
    if isinstance(given, bool):
        return 'true' if given else 'false'
    if isinstance(given, (int, float)):
        return repr(given)
    if isinstance(given, dict):
        return '{' + ', '.join(f'{string(key)} = {value(of)}' for key, of in given.items()) + '}'
    if isinstance(given, list):
        return '[' + ', '.join(map(value, given)) + ']'
    return given.isoformat()  # a date, a time, or both


def document(given: dict) -> str:
    return ''.join(f'{string(key)} = {value(of)}\n' for key, of in given.items())
