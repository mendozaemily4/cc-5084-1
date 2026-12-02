"""``python3 -m acceptance.run`` entry point."""

from __future__ import annotations

from .runner import main

if __name__ == "__main__":
    raise SystemExit(main())
