"""Imprint's MCP server exposing only its core read tools: the agent pilot's
``on-lean`` arm (scorecard finding E3).

Everything else is the shipped server: its instructions, its tools' own
descriptions and parameters, and ``python -m imprint``'s start. Only the
tool list is shorter, so the arm measures what the other tools' schemas
cost on every request and whether agents miss them.
"""
import asyncio
import runpy

from imprint import server

CORE = frozenset({'search', 'recall', 'get_memory', 'read_source'})  # run.LEAN_TOOLS

names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
missing = CORE - names
if missing:
    raise SystemExit(f'the server has no {sorted(missing)} tool')
server.mcp.disable(names=names - CORE)
runpy.run_module('imprint', run_name='__main__', alter_sys=True)
