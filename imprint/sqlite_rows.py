"""Fetch a query's result from SQLite in one go.

Python's sqlite3 gives up the interpreter's lock for every row it fetches.
Beside a thread that computes, getting it back takes up to 5 ms, and far
longer on Windows (``thread_switching``), so a result of some thousand rows
that SQLite reads in 20 ms kept a page of the dashboard waiting for a minute.
``fetch`` has SQLite put the result into one JSON text, so it waits once.

For results of more than a few rows that a request or a pass reads.
"""

from __future__ import annotations

import json
import sqlite3


def fetch(conn: sqlite3.Connection, sql: str, params=()) -> list[dict]:
    """Every row ``sql``, a SELECT whose columns all have different names,
    gives, in its order, as a dict. Text, integers, floats and NULL only."""
    names = [column[0] for column in conn.execute(f'SELECT * FROM ({sql}) LIMIT 0', params).description]
    # SQLite writes a float into JSON with 15 digits; a time in seconds takes 17 to come back the same.
    values = ', '.join(f"CASE typeof({name}) WHEN 'real' THEN json(printf('%!.17g', {name})) ELSE {name} END"
                       for name in (f'"{name}"' for name in names))
    [text] = conn.execute(f'SELECT json_group_array(json_array({values})) FROM ({sql})', params).fetchone()
    return [dict(zip(names, row)) for row in json.loads(text)]
