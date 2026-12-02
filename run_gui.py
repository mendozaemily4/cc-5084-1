#!/usr/bin/env python3
"""Convenience launcher for the IIC1 graphical comparison/inspection window.

Usage:
    python run_gui.py [--host 127.0.0.1] [--port 8765] [--no-browser]

The graphical entry is also available via:
    python -m intimg.cli gui
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from intimg.webapp import serve  # noqa: E402

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Launch the IIC1 integer image GUI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    serve(host=args.host, port=args.port, open_browser=not args.no_browser)
