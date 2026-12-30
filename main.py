#!/usr/bin/env python3
"""Chess Arena entry point.

Starts the local FastAPI server and opens the default web browser.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser

# Ensure the project package is importable when run from any directory.
WORK_DIR = os.path.dirname(os.path.abspath(__file__))
if WORK_DIR not in sys.path:
    sys.path.insert(0, WORK_DIR)

from chess_arena.config import load_dotenv  # noqa: E402
from chess_arena.server import create_app  # noqa: E402


def _open_browser(url: str, delay: float = 1.0) -> None:
    def _open() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url, new=2)
        except Exception:  # noqa: BLE001 - headless environments
            pass

    threading.Thread(target=_open, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chess Arena — agentic AI chess platform")
    parser.add_argument("--host", default=os.environ.get("CHESS_ARENA_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CHESS_ARENA_PORT", "8000")))
    parser.add_argument("--no-browser", action="store_true", help="Do not open the default web browser")
    args = parser.parse_args(argv)

    load_dotenv()
    app = create_app()

    display_host = args.host
    if display_host in ("0.0.0.0", "::"):
        display_host = "localhost"
    url = f"http://{display_host}:{args.port}"
    print(f"Chess Arena starting at {url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser and not os.environ.get("CHESS_ARENA_NO_BROWSER"):
        _open_browser(url)

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
