"""Graphical entry point for the IIC1 integer image comparison window.

Equivalent to ``python -m intimg.cli gui`` and ``python run_gui.py``::

    python -m intimg.gui --host 127.0.0.1 --port 8765
"""

from __future__ import annotations

import argparse

from .webapp import serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="intimg.gui",
        description="Launch the IIC1 integer image compression comparison window",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true",
                        help="do not attempt to open a browser")
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
