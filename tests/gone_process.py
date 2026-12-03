"""The PID of a process that has ended, for tests of a holder whose process is gone."""

import subprocess
import sys

# Windows gives an ended process's PID to the next new process unless a handle to the ended
# one stays open. A helper that let its Popen go lost the PID to a process the code under test
# started, and the holder looked alive again (test_a_mending_leaves_a_stale_claim_alone on
# Windows CI, 2026-12-03). Each Popen kept here holds its handle, and so its PID, while the
# tests run; `imprint.processes.is_alive` still sees the process as ended.
_ENDED: list[subprocess.Popen] = []


def gone_pid() -> int:
    ended = subprocess.Popen([sys.executable, '-c', 'pass'])
    ended.wait()
    _ENDED.append(ended)
    return ended.pid
