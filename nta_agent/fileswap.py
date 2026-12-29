"""Put a freshly written file in place of the old one."""
from __future__ import annotations

import os
import time


def swap_in(tmp, path) -> None:
    """``os.replace``, tried again for half a second: Windows refuses it (WinError 5) while
    another process, the dashboard or the agent, has the old file open for reading."""
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))
