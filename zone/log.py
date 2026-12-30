"""The server's log: printed, and the last lines kept for the control page."""
import threading
import time
from collections import deque

## Over _recent and the output.
_lock = threading.Lock()
## What recent_lines() returns.
_recent = deque(maxlen=200)


def log(msg):
    """Prints msg with the time. Never pass it a password or a bridge's key."""
    line = time.strftime('%Y-%m-%d %H:%M:%S ') + msg
    with _lock:
        _recent.append(line)
        print(line, flush=True)


def recent_lines():
    """The last 200 lines, oldest first."""
    with _lock:
        return list(_recent)
