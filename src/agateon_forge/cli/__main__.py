"""Support ``python3 -m agateon_forge.cli`` invocation."""

from __future__ import annotations

from .composition import main

if __name__ == "__main__":
    raise SystemExit(main())
