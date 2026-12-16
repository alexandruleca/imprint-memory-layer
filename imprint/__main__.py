import os

# A variable the client's entry forwards but the session does not set arrives
# empty or as the unexpanded reference: unset it before anything reads it (ADR 0264).
from .session_env import drop_unexpanded, take_client
drop_unexpanded()
take_client()

# Pin this process's workspace for the session it serves: the directory's
# workspace (ADR 0072), so another window's switch cannot redirect it.
from .server import configure_session_tools, mcp, start_session
configure_session_tools()
start_session(os.getcwd())

from .device import current
from .wsl_paths import client_context
import json
import atexit

# This process is one agent session on the Agents page (ADR 0117).
from . import agent_activity
agent_activity.start_session(os.getcwd(), os.environ.get('IMPRINT_WORKSPACE'))
atexit.register(agent_activity.end_session)

# Its claims on the Board stay alive while it runs (ADR 0210), and a resumed
# conversation shows the name it chose (ADR 0216).
from . import tasks_tool
try:
    agent_activity.set_board(tasks_tool.session(), tasks_tool.actor().get('name'))
except Exception:
    pass
tasks_tool.start_renewing()

mcp.instructions = (mcp.instructions or '') + '\n' + json.dumps({
    'current_device': current(), 'working_directory': os.getcwd(),
    'path_guidance': 'Shared memories and conversations are portable. Original paths are provenance, not local file instructions. Use device_context and project mappings; only local_source_path is a local hint, and verify live files before edits.',
    **client_context()})

# A client may have given up on its first question while this server started.
from .stdio_opening import accept_late_handshake
accept_late_handshake(mcp._mcp_server)

try:
    mcp.run(transport='stdio')
finally:
    # The renewals read the activity database: stop them before it closes,
    # or a pass still reading it crashes the process.
    tasks_tool.stop_renewing()
    # Close the activity database too: Windows cannot delete a data directory
    # whose database this process still holds open.
    agent_activity.end_session()
