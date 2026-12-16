"""Whether this installation participates in Board work, across its workspaces."""
from . import config_schema

TOOLS = frozenset({'tasks', 'task_edit'})
SKILLS = frozenset({'imprint-tasks', 'imprint-dispatch'})
OFF = 'Board work is off on this device. Turn it on in Settings under Forge.'


def enabled() -> bool:
    # Windows serves its WSL clients from this same installation.
    return config_schema.resolve('tasks.enabled')[0]
