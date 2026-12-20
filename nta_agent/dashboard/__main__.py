"""CLI: `python -m nta_agent.dashboard` serves the monitoring dashboard."""
from __future__ import annotations

import argparse
import sys

from nta_agent import settings
from nta_agent.dashboard.server import serve
from nta_agent.runtime.config import ConfigError, RuntimeConfig


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nta_agent.dashboard", description="NTA monitoring dashboard.")
    from nta_agent.env import load_dotenv
    load_dotenv()
    ap.add_argument("--port", type=int, default=int(settings.get("dashboard_port") or 8787))
    args = ap.parse_args(argv)
    try:
        cfg = RuntimeConfig.from_env(require_distinct=False)
    except ConfigError as e:
        sys.stderr.write(f"config error: {e}\n")
        return 2
    try:
        srv = serve(cfg, args.port)
    except OSError as e:  # the port is taken (another dashboard?) — never share it
        sys.stderr.write(f"port {args.port} unavailable ({e}); is a dashboard already running?\n")
        return 3
    port = srv.server_address[1]
    srv.game_update.start_periodic()   # keeps "is there a newer game build?" fresh (no emulator)
    sys.stdout.write(f"dashboard on http://127.0.0.1:{port}\n")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
