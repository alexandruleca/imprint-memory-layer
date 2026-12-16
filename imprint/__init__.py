"""Imprint – public API surface."""

import os

# Istaryo often runs in the person's project, whose files must not decide what it does (ADR 0450).
# FastMCP would take its settings from the .env there, and Windows would run a git.exe from there.
# The agents Istaryo starts get neither variable (dispatch.dispatched._DROPPED_ENV).
OWN_ENV = {'FASTMCP_ENV_FILE': os.devnull, 'NODEFAULTCURRENTDIRECTORYINEXEPATH': '1'}
os.environ.update(OWN_ENV)

def workspace_stats(workspace: str) -> dict:
    # Importing lightweight helpers must not require the whole model stack.
    from imprint.vectorstore import workspace_stats as stats
    return stats(workspace)

__all__ = ["workspace_stats"]
