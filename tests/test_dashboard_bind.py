import os

import pytest

from nta_agent.dashboard.server import serve
from nta_agent.runtime.config import RuntimeConfig


@pytest.mark.skipif(os.name != "nt", reason="Windows-only SO_REUSEADDR behaviour")
def test_second_dashboard_cannot_share_the_port(tmp_path):
    """Two dashboards on one port answered at random (2026-12-20); the second must fail."""
    cfg = RuntimeConfig.from_env({"NTA_DISTINCT_ID": "x", "NTA_LOG_DIR": str(tmp_path)})
    first = serve(cfg, 0)
    try:
        with pytest.raises(OSError):
            serve(cfg, first.server_address[1])
    finally:
        first.server_close()
