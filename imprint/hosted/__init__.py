"""Agent sessions Imprint hosts over the Agent Client Protocol (ADR 0278).

The person starts one from the Agents page; Imprint starts the client's ACP
server in the project's folder and is its client: the conversation panel
shows the session from Imprint's own redacted record, the person's messages
go to it as prompts, and its permission requests and questions wait in ADR
0249's prompt store, answered wherever the dashboard shows prompts (ADR 0281).

- :mod:`.acp`: JSON-RPC over a process's standard input and output.
- :mod:`.clients`: which clients are hosted, how each starts and where.
- :mod:`.record`: the conversation as Imprint records it.
- :mod:`.sessions`: the running sessions, their turns, requests and ends.
"""

from .sessions import (Full, busy, cards, carry_on, continuable, conversation, get, listing, reopen,  # noqa: F401
                       running, start, stop, stop_all, sweep)
