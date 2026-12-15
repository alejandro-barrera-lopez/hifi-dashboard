"""Run the production dashboard on the dedicated Tailscale Serve upstream."""

import argparse

import uvicorn

from .config import Settings
from .main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    settings = Settings.from_env()
    if settings.mode != "live" or not 1 <= args.port <= 65535:
        parser.error("production launcher requires HIFI_MODE=live and a valid port")
    app = create_app(settings, serve_listener=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
